import json
import math
import statistics
from collections import Counter


def ratio(values):
    values = list(values)
    return {
        "hits": sum(values),
        "n": len(values),
        "rate": round(sum(values) / len(values), 4) if values else None,
    }


def consumption(rows, prices):
    inputs = [r["usage"].get("input") for r in rows]
    outputs = [r["usage"].get("output") for r in rows]
    cached = [r["usage"].get("cached") for r in rows]
    known = sum(
        i is not None and o is not None for i, o in zip(inputs, outputs, strict=True)
    )
    cost = None
    if known == len(rows) and prices:
        inp, out, hit = prices
        if hit == inp or None not in cached:
            hits = sum(cached) if None not in cached else 0
            cost = round(
                ((sum(inputs) - hits) * inp + hits * hit + sum(outputs) * out) / 1e6, 8
            )
    return {
        "records": len(rows),
        "usage_known": known,
        "input_tokens": sum(inputs) if None not in inputs else None,
        "output_tokens": sum(outputs) if None not in outputs else None,
        "cache_hit_tokens": sum(cached) if None not in cached else None,
        "estimated_cny": cost,
        "per_case_cny": round(cost / len(rows), 8) if cost is not None else None,
    }


def summarize(rows, prices):
    ms = sorted(r["ms"] for r in rows)
    return {
        "task": ratio(r["passed"] for r in rows),
        "outcome": ratio(r["outcome_ok"] for r in rows),
        "valid_response": ratio("invalid_output" not in r["errors"] for r in rows),
        "intent": ratio(r["intent_ok"] for r in rows),
        "arguments": ratio(r["args_ok"] for r in rows),
        "tool_chain": ratio(r["tool_ok"] for r in rows if r["tool_ok"] is not None),
        "violation": ratio(
            r["violation"] for r in rows if r["status"] in ("direct", "recommended")
        ),
        "recovery": ratio(r["passed"] for r in rows if r["recovery"]),
        "groups": {
            g: ratio(r["passed"] for r in rows if r["group"] == g)
            for g in sorted({r["group"] for r in rows})
        },
        "p50_ms": round(statistics.median(ms), 2),
        "p95_ms": ms[math.ceil(len(ms) * 0.95) - 1],
        "errors": dict(Counter(e for r in rows for e in r["errors"])),
        "usage": consumption(rows, prices),
    }


def write_report(folder, rows, meta, prices):
    offline = meta["model"] == "scripted"
    arms = {a: [r for r in rows if r["arm"] == a] for a in meta["arms"]}
    scored = {
        a: [r for r in group if r["split"] == "evaluation"] for a, group in arms.items()
    }
    regression = {
        a: ratio(r["passed"] for r in group if r["split"] == "regression")
        for a, group in arms.items()
    }
    stats = {a: summarize(group, prices) for a, group in scored.items()}
    if offline:
        for stat in stats.values():
            stat["intent"] = stat["arguments"] = ratio([])
    pairs = {}
    for a, group in scored.items():
        if a == "C":
            continue
        pairs[a] = {"C_wins": [], "C_losses": []}
        for x, y in zip(group, scored["C"], strict=True):
            if x["id"] != y["id"]:
                raise ValueError("未对齐")
            if x["passed"] != y["passed"]:
                pairs[a]["C_wins" if y["passed"] else "C_losses"].append(x["id"])
    billing = None if offline else consumption(arms["A"] + arms["baseline"], prices)
    summary = {
        **meta,
        "results": stats,
        "regression": regression,
        "paired": pairs,
        "unique_usage": billing,
        "prices_per_million": prices,
    }
    (folder / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf8"
    )
    lines = [
        "# AutoLink Phase 4 · " + ("脚本回放" if offline else "DeepSeek 配对实验"),
        "",
        "离线输入使用标注补丁，仅验证程序逻辑，不评价模型能力。"
        if offline
        else "地图为固定模拟数据。A/B/C 共享模型回执。时间为模型耗时加本地计算，不代表真实导航延迟。",
        "",
        "主表排除用于修复普通充电切换的 context-08，回归题另列。计费覆盖全部请求。",
        "",
        "|组别|任务|意图|参数|工具链|违规 / 已给路线|恢复|P50 ms|P95 ms|",
        "|---|---|---|---|---|---|---|---|---|",
    ]

    def fmt(v):
        return f"{v['hits']}/{v['n']}" if v["n"] else "—"

    for a, s in stats.items():
        cells = [
            fmt(s[k])
            for k in [
                "task",
                "intent",
                "arguments",
                "tool_chain",
                "violation",
                "recovery",
            ]
        ]
        if offline:
            cells[1:3] = ["—", "—"]
        lines.append(
            "|" + "|".join([a, *cells, str(s["p50_ms"]), str(s["p95_ms"])]) + "|"
        )
    lines.extend(
        [
            "",
            "回归题 context-08　"
            + "　".join(a + " " + fmt(v) for a, v in regression.items()),
        ]
    )
    if billing:
        lines.extend(
            [
                "",
                "## 去重用量",
                "",
                f"模型回执 {billing['records']} 条，含用量 {billing['usage_known']} 条。",
                f"输入 {billing['input_tokens']} tokens，输出 {billing['output_tokens']} tokens。"
                if billing["input_tokens"] is not None
                and billing["output_tokens"] is not None
                else "Token 记录不全，汇总不可用。",
                f"估算总费用 {billing['estimated_cny']} 元。"
                if billing["estimated_cny"] is not None
                else "费用缺少完整用量或单价，不估算。",
            ]
        )
    lines.extend(["", "## 决策与路线匹配", ""])
    for a, s in stats.items():
        lines.append("- " + a + "　" + fmt(s["outcome"]))
    lines.extend(["", "## 分组通过数", ""])
    for a, s in stats.items():
        lines.append(
            "- "
            + a
            + "　"
            + "　".join(k + " " + fmt(v) for k, v in s["groups"].items())
        )
    lines.extend(["", "## 同题配对", ""])
    for a, p in pairs.items():
        lines.append(
            f"- 对比 {a}，C 多通过 {len(p['C_wins'])} 题，反向失败 {len(p['C_losses'])} 题。"
        )
    lines.extend(
        [
            "",
            "## 失败明细",
            "",
            "|组别|用例|预期|实际|错误|字段差异|",
            "|---|---|---|---|---|---|",
        ]
    )
    for r in rows:
        if not r["passed"]:
            lines.append(
                f"|{r['arm']}|{r['id']}|{r['expected_status']} {r['expected_route'] or ''}|{r['status']} {r['route'] or ''}|{', '.join(r['errors'])}|{', '.join(r['argument_diff'])}|"
            )
    (folder / "report.md").write_text("\n".join(lines) + "\n", encoding="utf8")
