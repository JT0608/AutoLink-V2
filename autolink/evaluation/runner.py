"""Paired requests: one function call response is replayed identically for A/B/C."""

import hashlib
import json
from contextlib import AsyncExitStack
from time import perf_counter

import httpx

from .cases import ROOT, load_cases
from .engine import reply, run_arm, tool_request
from .provider import baseline_request, credentials, fetch
from .report import write_report
from .scoring import grade


def save_rows(folder, rows):
    tmp = folder / "rows.tmp"
    with tmp.open("w", encoding="utf8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    tmp.replace(folder / "rows.jsonl")


async def execute(folder, mode, prices=None):
    if mode not in {"offline", "deepseek", "replay"}:
        raise ValueError("未知评测模式")
    folder.mkdir(exist_ok=True, parents=True)
    cases = load_cases()
    offline = mode == "offline"
    replay = mode == "replay"
    key = None
    manifest = folder / "manifest.json"
    if mode == "deepseek":
        key, model = credentials()
    elif replay:
        if not manifest.exists():
            raise SystemExit("没有可回放的模型记录")
        model = json.loads(manifest.read_text(encoding="utf8"))["model"]
    else:
        model = "scripted"
    digest = hashlib.sha256()
    for name in [
        "context.json",
        "holdout.jsonl",
        "world.py",
        "engine.py",
        "provider.py",
        "../revision.py",
        "../model.py",
    ]:
        digest.update((ROOT / name).read_bytes())
    meta = {
        "model": model,
        "dataset_and_protocol": digest.hexdigest(),
        "cases": len(cases),
        "map": "local-only",
        "arms": ["A", "B", "C"] if offline else ["baseline", "A", "B", "C"],
    }
    if manifest.exists():
        if json.loads(manifest.read_text(encoding="utf8")) != meta:
            raise SystemExit("实验配置变化，拒绝覆盖原结果")
    else:
        with manifest.open("x", encoding="utf8") as f:
            json.dump(meta, f, indent=2)
    receipts = folder / "receipts"
    receipts.mkdir(exist_ok=True)
    rows = []
    async with AsyncExitStack() as stack:
        client = None
        if mode == "deepseek":
            client = await stack.enter_async_context(
                httpx.AsyncClient(timeout=45, trust_env=False)
            )
        for j, c in enumerate(cases):
            if offline:
                fc = {"edit": c["edit"], "ms": 0, "usage": {}}
            else:
                # Alternate order across the dataset. No gold edit or target is sent.
                requests = [
                    ("baseline", baseline_request(c, model)),
                    ("fc", await tool_request(c, model)),
                ]
                answers = {}
                for kind, payload in requests if j % 2 == 0 else reversed(requests):
                    answers[kind] = await fetch(
                        client, key, receipts, kind, c["id"], payload, replay
                    )
                b = answers["baseline"]
                row = grade(
                    c,
                    "baseline",
                    b["edit"],
                    b.get("status", "invalid"),
                    b.get("route"),
                    None,
                )
                if b.get("error"):
                    row["errors"].append("invalid_output")
                row.update(usage=b["usage"], ms=b["ms"], model_ms=b["ms"])
                rows.append(row)
                fc = answers["fc"]
            for arm in ("A", "B", "C"):
                started = perf_counter()
                model_reply = (
                    reply(fc["edit"]) if fc["edit"] is not None else {"choices": []}
                )
                answer, route, trace = await run_arm(c, arm, model_reply)
                elapsed = round((perf_counter() - started) * 1000, 2)
                row = grade(c, arm, fc["edit"], answer["status"], route, trace, answer)
                if fc.get("error"):
                    row["errors"].append("invalid_output")
                row.update(
                    usage=fc["usage"],
                    model_ms=fc["ms"],
                    ms=round(elapsed + fc["ms"], 2),
                    coverage=answer["coverage"],
                    local_ms=elapsed,
                    trace=answer["trace"],
                )
                rows.append(row)
            if not offline or (j + 1) % 20 == 0:
                save_rows(folder, rows)
                print(j + 1, c["id"], "done", flush=True)
    write_report(folder, rows, meta, prices)
    return rows
