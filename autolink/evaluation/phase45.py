"""Read frozen Phase 4 receipts. Only --probe can issue up to eight model requests."""

import argparse
import asyncio
import hashlib
import json
from contextlib import AsyncExitStack
from html import escape
from pathlib import Path

import httpx

from ..domain import TripError
from ..policy import normalize
from ..revision import Edit
from .cases import ROOT, load_cases, previous
from .engine import reply, run_arm, tool_request
from .provider import baseline_request, credentials, fetch
from .report import consumption
from .runner import save_rows
from .scoring import grade

REPORTS = Path(__file__).resolve().parents[2] / "reports"


def read(path):
    return [json.loads(s) for s in path.read_text(encoding="utf8").splitlines()]


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")


async def score(case, receipt):
    edit = receipt["edit"]
    response = reply(edit) if edit is not None else {"choices": []}
    answer, route, trace = await run_arm(case, "C", response)
    row = grade(case, "C", edit, answer["status"], route, trace, answer)
    row.update(
        reason=receipt.get("reason", receipt.get("error")),
        coverage=answer["coverage"],
        usage=receipt["usage"],
        model_ms=receipt["ms"],
    )
    cleaned = None
    if edit is not None:
        try:
            cleaned = normalize(previous(case), case["text"], Edit(**edit)).model_dump(
                exclude_defaults=True
            )
        except TripError:
            row["reason"] = "order_conflict"
    post = grade(case, "C", cleaned, answer["status"], route, trace, answer)
    row["post_errors"] = post["errors"]
    row["post_passed"] = post["passed"]
    row["changes"] = [
        k for k in Edit.model_fields if (edit or {}).get(k) != (cleaned or {}).get(k)
    ]
    return row


def totals(rows):
    return {
        k: sum(bool(r.get(k)) for r in rows)
        for k in ("passed", "outcome_ok", "tool_ok", "violation", "post_passed")
    } | {
        "n": len(rows),
        "plans": sum(r["status"] in {"recommended", "direct"} for r in rows),
    }


def chart(folder, old, new, changes):
    parts = [
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>AutoLink · 约束复核</title>',
        "<style>body{background:#101b2b;color:#eef6ff;font:16px/1.65 system-ui;max-width:850px;margin:6vh auto;padding:20px}h1{letter-spacing:-1px}p,small{color:#afc3db}div{display:grid;grid-template-columns:60px 1fr 72px;gap:14px;align-items:center;margin:6px 0}span{background:#25354b;border-radius:8px}b{height:14px;display:block;border-radius:8px}details{padding:12px 0;border-top:1px solid #34475b}summary{cursor:pointer}</style>",
        "<small>AUTOLINK　 /　 PHASE 4.5</small><h1>同一模型回执，规则更新前后</h1><p>99 道主评测题 · 本地模拟地图 · 无新增模型请求。点击下方用例查看变化。</p>",
    ]
    for field, label in [
        ("passed", "严格通过（原始参数）"),
        ("outcome_ok", "决策与路线匹配"),
        ("tool_ok", "工具链匹配"),
    ]:
        parts.append(f"<h3>{label}</h3>")
        for name, stats, color in [("原版", old, "#91a6c2"), ("新版", new, "#5adaca")]:
            n = stats[field]
            parts.append(
                f'<div>{name}<span><b style="width:{100 * n / stats["n"]:.2f}%;background:{color}"></b></span>{n}/{stats["n"]}</div>'
            )
    parts.append("<h2>参数处理与决策变化</h2>")
    for item in changes:
        parts.append(
            "<details><summary>"
            + escape(item["id"] + "　" + item["before"] + " → " + item["after"])
            + "</summary><p>"
            + escape(item["text"])
            + "</p>调整字段　"
            + escape(", ".join(item["changes"]) or "无")
            + "<br>原始严格错误　"
            + escape(", ".join(item["errors"]) or "无")
            + "</details>"
        )
    (folder / "compare.html").write_text("".join(parts) + "</html>", encoding="utf8")


async def compare(root=REPORTS, prices=None):
    source = root / "phase4_deepseek"
    out = root / "phase45_replay"
    model = json.loads((source / "manifest.json").read_text(encoding="utf8"))["model"]
    before = {r["id"]: r for r in read(source / "rows.jsonl") if r["arm"] == "C"}
    rows = []
    receipts = []
    changes = []
    for case in load_cases():
        key = case["id"]
        for kind, body in [
            ("baseline", baseline_request(case, model)),
            ("fc", await tool_request(case, model)),
        ]:
            receipt = await fetch(
                None, None, source / "receipts", kind, key, body, replay=True
            )
            receipts.append(receipt)
        row = await score(case, receipt)
        rows.append(row)
        old = before[key]
        if row["changes"] or row["errors"] != old["errors"]:
            changes.append(
                {
                    "id": key,
                    "text": case["text"],
                    "changes": row["changes"],
                    "errors": row["errors"],
                    "before": old["status"] + " " + (old["route"] or ""),
                    "after": row["status"] + " " + (row["route"] or ""),
                }
            )
    main = [r for r in rows if r["split"] == "evaluation"]
    old = totals([before[r["id"]] for r in main])
    old.pop("post_passed")
    new = totals(main)
    out.mkdir(exist_ok=True)
    save_rows(out, rows)
    summary = {
        "model": model,
        "original": old,
        "current": new,
        "historical_usage": consumption(receipts, prices),
        "regression": [r["passed"] for r in rows if r["split"] == "regression"],
        "changes": changes,
        "outcome_regressions": [
            r["id"]
            for r in rows
            if before[r["id"]]["outcome_ok"] and not r["outcome_ok"]
        ],
    }
    dump(out / "summary.json", summary)
    chart(out, old, new, changes)
    print(out / "compare.html", old, new)
    return rows


async def probes(out, live):
    cases = read(ROOT / "probes.jsonl")
    if {c["id"] for c in cases} != {f"probe-{i:02}" for i in range(1, 9)} or len(
        cases
    ) != 8:
        raise SystemExit("精简题集编号或数量异常")
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    async with AsyncExitStack() as stack:
        if live:
            key, model = credentials()
            client = await stack.enter_async_context(
                httpx.AsyncClient(timeout=45, trust_env=False)
            )
        else:
            model = "scripted"
        meta = {
            "model": model,
            "map": "local-only",
            "cases": len(cases),
            "digest": hashlib.sha256((ROOT / "probes.jsonl").read_bytes()).hexdigest(),
        }
        path = out / "manifest.json"
        if path.exists() and json.loads(path.read_text(encoding="utf8")) != meta:
            raise SystemExit("不可混用精简评测记录")
        dump(path, meta)
        for case in cases:
            if live:
                receipt = await fetch(
                    client, key, out, "fc", case["id"], await tool_request(case, model)
                )
            else:
                receipt = {"edit": case["edit"], "usage": {}, "ms": 0}
            row = await score(case, receipt)
            rows.append(row)
            save_rows(out, rows)
            print(row["id"], row["status"], row["errors"], flush=True)
    dump(
        out / "summary.json",
        totals(rows) | {"usage": consumption(rows, None) if live else None},
    )
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="默认只读 200 份历史回执重算 C，地图始终离线"
    )
    parser.add_argument(
        "--probe", action="store_true", help="最多八次新 DeepSeek 结构化请求"
    )
    args = parser.parse_args()
    if args.probe:
        asyncio.run(probes(REPORTS / "phase45_probe", True))
    else:
        asyncio.run(compare())
