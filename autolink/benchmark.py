"""Run with python -m autolink.benchmark. Live calls require --live."""

import argparse
import asyncio
import json
import math
import statistics
import time
from datetime import datetime
from pathlib import Path

import httpx

from .agent import plan
from .amap import INCOMPATIBLE, PlaceCache
from .config import load_settings
from .network import make_client
from .reliability import complete
from .replay import CASES

SCENARIOS = {
    "A": (CASES["ok"], 10, "家", "fast_charge"),
    "B": ("去北京南站，顺路找个充电站，最多绕15分钟", 15, "北京南站", "charge"),
}
SPECIAL = {
    "negative": (CASES["direct"], "direct"),
    "missing": (CASES["missing"], "clarify"),
    "tight": ("回家，顺路找个快充站，最多绕1分钟", "no_feasible"),
    "direct": ("导航到北京大学", "direct"),
    "chinese": ("回家路上找个快充站，最多多开十分钟", "recommended"),
    "payment": ("帮我预订充电桩并自动支付充电费用", "clarify"),
    "multi": ("下班回家，先取快递，再充电十五分钟，晚上七点之前必须到家", "clarify"),
}


class Probe(httpx.AsyncClient):
    async def send(self, request, **kwargs):
        t = time.perf_counter()
        entry = {
            "tool": request.url.path
            if request.url.host == "restapi.amap.com"
            else "LLM",
            "start": round(t - self.start, 3),
        }
        self.events.append(entry)

        async def trace(event, info):
            if event.endswith(("connect_tcp.complete", "start_tls.complete")):
                entry[event] = round(time.perf_counter() - t, 3)

        request.extensions["trace"] = trace
        try:
            res = await super().send(request, **kwargs)
            entry["status"] = res.status_code
            return res
        finally:
            entry["seconds"] = round(time.perf_counter() - t, 3)


def summarize(rows):
    times = sorted(r["seconds"] for r in rows)
    return {
        "count": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "mean": round(statistics.mean(times), 3),
        "median": round(statistics.median(times), 3),
        "p95": times[math.ceil(0.95 * len(times)) - 1],
    }


def accepted(case, r):
    if not complete(r.coverage, [o.id for o in r.options]):
        return False
    if r.status == "unavailable" or any(INCOMPATIBLE.search(o.name) for o in r.options):
        return False
    if case in ("negative", "direct"):
        target = "家" if case == "negative" else "北京大学"
        return bool(
            r.status == "direct"
            and r.trip
            and r.trip.destination == target
            and r.direct_seconds
            and not r.options
        )
    if case in ("payment", "multi", "missing"):
        hint = {"payment": "支付", "multi": "多站", "missing": "哪里"}[case]
        return r.status == "clarify" and r.map_calls == 0 and hint in r.message
    if case == "empty":
        return r.status == "no_candidates"
    if case in ("tight", "chinese"):
        limit, dest, stop = (
            (
                3
                if r.mode == "replay" and case == "tight"
                else 1
                if case == "tight"
                else 10
            ),
            "家",
            "fast_charge",
        )
    else:
        _, limit, dest, stop = SCENARIOS[case]
    if not (
        r.trip
        and r.trip.destination == dest
        and r.trip.stop == stop
        and r.trip.max_extra_minutes == limit
        and r.direct_seconds
        and r.options
    ):
        return False
    valid = []
    for o in r.options:
        extra = max(0, o.drive_seconds - r.direct_seconds)
        if extra != o.extra_seconds or (extra <= 60 * limit) != o.feasible:
            return False
        if o.feasible:
            valid.append(o)
    if not valid:
        return r.status == "no_feasible" and not r.best_id
    return (
        r.status == "recommended"
        and r.best_id == min(valid, key=lambda o: o.drive_seconds).id
    )


async def run(args):
    config = load_settings("live" if args.live else "replay")
    if args.live:
        config.check()
    scenarios = (
        {k: v[0] for k, v in SCENARIOS.items()}
        if args.live
        else {"A": CASES["ok"], "tight": CASES["tight"]}
    )
    rows = []
    report = {
        "mode": config.mode,
        "network": config.network,
        "repeat": args.repeat,
        "special": args.special,
        "poi_ttl": config.poi_ttl,
        "connect_timeout": config.connect_timeout,
        "rows": rows,
        "summary": {},
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.touch(exist_ok=False)

    async def sample(group, case, text, client, cache, start):
        client.start = start
        client.events = []
        r = await plan(text, config, client, cache)
        elapsed = round(time.perf_counter() - start, 3)
        row = {
            "group": group,
            "case": case,
            "time": datetime.now().astimezone().isoformat(),
            "seconds": elapsed,
            "passed": accepted(case, r),
            "requests": client.events,
            **r.model_dump(
                mode="json",
                exclude={"origin", "destination", "queried_at", "message"},
            ),
        }
        if r.status in ("unavailable", "clarify", "partial"):
            row["reason"] = r.message
        rows.append(row)
        key = group + "/" + case
        report["summary"][key] = summarize(
            [x for x in rows if (x["group"], x["case"]) == (group, case)]
        )
        await asyncio.to_thread(
            output.write_text,
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf8",
        )
        print(key, elapsed, r.status, "PASS" if row["passed"] else "CHECK", flush=True)
        if r.status == "unavailable":
            raise SystemExit("服务不可用，已保存数据并停止。")
        if args.live:
            await asyncio.sleep(2)

    for _ in range(args.repeat):
        for case, text in scenarios.items():
            start = time.perf_counter()
            async with make_client(config, Probe) as client:
                await sample("cold", case, text, client, None, start)
    cache = PlaceCache(config.poi_ttl)
    async with make_client(config, Probe) as client:
        for i in range(args.repeat + 1):
            for case, text in scenarios.items():
                await sample(
                    "warm" if i else "prime",
                    case,
                    text,
                    client,
                    cache,
                    time.perf_counter(),
                )
        if args.live and args.special:
            for case, (text, _) in SPECIAL.items():
                await sample("special", case, text, client, cache, time.perf_counter())
    if not all(row["passed"] for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AutoLink 只读复测，默认合成回放。")
    parser.add_argument("--live", action="store_true", help="调用真实 API 并消耗额度")
    parser.add_argument("--special", action="store_true", help="在线模式追加七条专项")
    parser.add_argument("--repeat", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--output", required=True, help="指定一个尚不存在的 JSON 路径")
    asyncio.run(run(parser.parse_args()))
