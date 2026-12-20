"""Offline and opt-in live phase 2 evaluation using isolated SQLite state."""

import argparse
import asyncio
import json
import os
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from time import perf_counter

import httpx

from .api import app
from .reliability import complete
from .session_replay import FULL

BASE = "回家，顺路找快充，最多绕10分钟"
LIVE_FULL = "先去北京南站取快递，取件5分钟，再充电15分钟，最后回家，最多绕30分钟，今天23:59前到家"


def scenarios(live):
    return {
        "context": [
            ("顺路找快充，最多绕十分钟", "normal"),
            ("北京南站", "normal"),
            ("算了，不充电了，直接过去", "normal"),
        ],
        "choice": [
            (BASE, "normal"),
            ("第二个太远了，换一家", "normal"),
            ("终点改成北京南站", "normal"),
        ],
        "deadline": [
            (LIVE_FULL if live else FULL, "normal"),
            ("重新规划", "normal" if live else "traffic"),
            ("快递明天拿，充电时间不变", "normal"),
            ("重新规划", "normal" if live else "timeout"),
            ("重新规划", "normal"),
        ],
        "boundary": [
            ("换第二家", "normal"),
            ("帮我预约支付", "normal"),
            ("取消整个行程", "normal"),
        ],
    }


def validate(case, n, r, prev, live):
    errors = []

    def check(condition, reason):
        if not condition:
            errors.append(reason)

    i = r["intent"]
    status = r["status"]
    opts = r["options"]
    check(r["revision"] == n, "revision")
    check(r["mode"] == ("live" if live else "replay"), "mode")
    check(r["map_calls"] <= 12, "budget")
    ids = [o["id"] for o in opts if o["station"] or o["stops"]]
    check(complete(r.get("coverage"), ids), "coverage")
    if status in ("direct", "recommended", "no_feasible"):
        check(r["direct_seconds"] is not None and r["map_calls"] > 0, "route_data")
    for o in opts:
        extra = max(0, o["drive_seconds"] - r["direct_seconds"])
        cap = i["max_extra_minutes"]
        allowed = cap is None or extra <= 60 * cap
        dwell = (i["charge_minutes"] or 0) + (i["pickup_minutes"] or 0)
        start = datetime.fromisoformat(r["departure"])
        end = datetime.fromisoformat(o["arrival"])
        check((end - start).total_seconds() == o["drive_seconds"] + dwell * 60, "eta")
        if i["deadline"]:
            h, m = map(int, i["deadline"].split(":"))
            slack = (
                start.replace(hour=h, minute=m, second=0, microsecond=0) - end
            ).total_seconds()
            check(o["slack_seconds"] == slack, "deadline")
            allowed = allowed and slack >= 0
        check(extra == o["extra_seconds"] and allowed == o["feasible"], "constraint")
        check(o["id"] not in r["excluded"], "rejected")
    if status == "recommended":
        check(any(o["feasible"] and o["id"] == r["best_id"] for o in opts), "best_id")
    else:
        check(not r["best_id"], "stale_best")
    if status == "no_feasible":
        check(opts and not any(o["feasible"] for o in opts), "false_conflict")
    if case == "boundary":
        check(
            status == ("cancelled" if n == 3 else "clarify") and not r["map_calls"],
            "scope",
        )
        if n == 2:
            check("支付" in r["message"], "payment")
    elif case == "context" and n == 1:
        check(
            status == "clarify"
            and not r["map_calls"]
            and i["stop"] == "fast_charge"
            and i["max_extra_minutes"] == 10,
            "missing_destination",
        )
    elif case == "context" and n == 3:
        check(
            status == "direct"
            and i["destination"] == "北京南站"
            and not opts
            and i["stop"] == "none",
            "direct",
        )
    elif case == "deadline":
        check(
            i["destination"] == "家"
            and i["stop"] == ("charge" if live else "fast_charge")
            and i["charge_minutes"] == 15
            and i["deadline"] == ("23:59" if live else "19:00")
            and i["max_extra_minutes"] == (30 if live else 10),
            "retained",
        )
        if n <= 2:
            check(
                i["pickup"] == ("北京南站" if live else "快递点")
                and i["pickup_minutes"] == 5
                and i["order"] == "pickup_first",
                "pickup",
            )
            check(
                all(
                    len(o["stops"]) == 2 and i["pickup"] in o["stops"][0] for o in opts
                ),
                "order",
            )
        else:
            check(not i["pickup"] and not i["pickup_minutes"], "removed")
        if live:
            check(status in ("recommended", "no_feasible"), "live_route")
        else:
            check(
                status
                == [
                    "recommended",
                    "no_feasible",
                    "recommended",
                    "unavailable",
                    "recommended",
                ][n - 1],
                "event",
            )
    else:
        dest = "北京南站" if case == "context" or n == 3 else "家"
        check(
            i["destination"] == dest
            and i["stop"] == "fast_charge"
            and i["max_extra_minutes"] == 10,
            "retained",
        )
        check(status in ("recommended", "no_feasible"), "route")
        if case == "choice" and n == 2:
            check(
                len(prev["options"]) >= 2 and prev["options"][1]["id"] in r["excluded"],
                "rank",
            )
        if case == "choice" and n == 3:
            check(not r["excluded"], "reset")
    return errors


@asynccontextmanager
async def api():
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client,
    ):
        yield client


async def run(args):
    rows = []
    data = {"mode": "live" if args.live else "replay", "rows": rows}
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=False)
    os.environ["AUTOLINK_MODE"] = data["mode"]
    with tempfile.TemporaryDirectory() as directory:
        os.environ["AUTOLINK_DB"] = str(Path(directory) / "check.sqlite")
        for case, steps in scenarios(args.live).items():
            prev = {}
            for n, (text, event) in enumerate(steps, 1):
                body = {"text": text, "event": event}
                async with api() as c:
                    if prev:
                        sid = prev["session_id"]
                        body.update(session_id=sid, revision=prev["revision"])
                        restored = (
                            (await c.get("/sessions/" + sid)).raise_for_status().json()
                        )
                        if restored != prev:
                            raise SystemExit("恢复结果与前轮不一致")
                    start = perf_counter()
                    r = (
                        (await c.post("/sessions/messages", json=body))
                        .raise_for_status()
                        .json()
                    )
                    elapsed = round(perf_counter() - start, 3)
                errors = validate(case, n, r, prev, args.live)
                row = {k: v for k, v in r.items() if k != "session_id"}
                row.update(
                    case=case,
                    text=text,
                    event=event,
                    seconds=elapsed,
                    passed=not errors,
                    errors=errors,
                )
                rows.append(row)
                data["passed"] = sum(x["passed"] for x in rows)
                await asyncio.to_thread(
                    path.write_text,
                    json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf8",
                )
                print(case, n, r["status"], elapsed, errors, flush=True)
                prev = r
                if args.live:
                    if r["status"] == "unavailable":
                        raise SystemExit("在线服务不可用，已保存记录，请检查最后一行。")
                    await asyncio.sleep(2)
    if data["passed"] != len(rows):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--live", action="store_true", help="真实模型与地图，消耗额度")
    asyncio.run(run(parser.parse_args()))
