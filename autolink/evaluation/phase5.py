"""Read-only trace regression. No credentials, writes or external transport."""

import asyncio
import json
from unittest.mock import patch

import httpx

from .cases import ROOT
from .engine import reply, run_arm, tool_request
from .phase45 import REPORTS, read
from .provider import fetch


async def verify():
    folder = REPORTS / "phase45_probe"
    cases = read(ROOT / "probes.jsonl")
    old = {r["id"]: r for r in read(folder / "rows.jsonl")}
    model = json.loads((folder / "manifest.json").read_text(encoding="utf8"))["model"]
    if len(cases) != 8 or set(old) != {c["id"] for c in cases}:
        raise SystemExit("精简回执集不完整")
    for case in cases:
        key = case["id"]
        receipt = await fetch(
            None, None, folder, "fc", key, await tool_request(case, model), replay=True
        )
        u = receipt["usage"]
        response = reply(receipt["edit"])
        response["usage"] = {
            "prompt_tokens": u["input"],
            "completion_tokens": u["output"],
            "prompt_cache_hit_tokens": u["cached"],
        }
        answer, route, tools = await run_arm(case, "C", response)
        run = answer["execution"]
        previous = old[key]
        checks = {
            "route": route == previous["route"] == case["route"],
            "status": answer["status"] == previous["status"] == case["status"],
            "usage": run["usage"] == u,
            "tools": tools == previous["tools"],
            "changes": sorted(c["field"] for c in run["changes"])
            == sorted(previous["changes"]),
            "steps": [s["name"] for s in run["steps"]]
            == [
                "parse",
                "normalize",
                "context",
                "locate",
                "search",
                "calculate",
                "decision",
            ],
            "coverage": answer["coverage"] == previous["coverage"],
        }
        failed = [k for k, v in checks.items() if not v]
        if failed:
            raise SystemExit(f"{key} mismatch {failed}")
        print(key, answer["status"], len(run["changes"]), "changes")
    print("8/8 trace checks passed, local only")


if __name__ == "__main__":
    with patch.object(
        httpx.AsyncHTTPTransport,
        "handle_async_request",
        side_effect=AssertionError("network disabled"),
    ):
        asyncio.run(verify())
