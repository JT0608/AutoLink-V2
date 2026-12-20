"""Interactive session CLI. Use --demo to run the offline walk-through."""

import argparse
import asyncio
import sys

from fastapi import HTTPException

from .amap import PlaceCache
from .config import load_settings
from .network import make_client
from .session_replay import FULL, SAMPLES
from .sessions import Message, session_service

DEMO = [
    (FULL, "normal"),
    ("重新规划", "traffic"),
    ("快递明天拿，充电时间不变", "normal"),
]


def display(r):
    print(f"\n{r['mode']} · 第 {r['revision']} 轮 · {r['status']} · {r['message']}")
    for index, o in enumerate(r["options"], 1):
        tag = "推荐" if o["id"] == r["best_id"] else "、".join(o["conflicts"]) or "可行"
        print(
            f"{index}. {' → '.join(o['stops'])}  额外行车 {o['extra_seconds']} 秒  停留 {o['dwell_minutes']} 分  到达 {o['arrival'][11:19]}  {tag}"
        )
    for warning in r["warnings"]:
        print(warning)
    print(" → ".join(r["trace"]))


async def run():
    sys.stdout.reconfigure(encoding="utf8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--session")
    args = parser.parse_args()
    if args.demo and (args.live or args.session):
        parser.error("--demo 只支持新建回放会话")
    cfg = load_settings("live" if args.live else "replay")
    async with (
        make_client(cfg) as client,
        session_service(cfg, client, PlaceCache(cfg.poi_ttl)) as service,
    ):
        current = {}
        if args.session:
            import re

            if not re.fullmatch("[0-9a-f]{32}", args.session):
                parser.error("会话 ID 格式错误")
            current = await service.read(args.session, "resume")
            display(current)
        if not args.live:
            print("合成回放，18:10 出发，取件默认停留 5 分钟。")
            if not args.demo:
                print("可选输入", *SAMPLES, sep="\n")
        demo = iter(DEMO)
        while True:
            if args.demo:
                step = next(demo, None)
                if not step:
                    return
                text, event = step
                print("用户", text, "事件", event)
            else:
                try:
                    text = (
                        await asyncio.to_thread(input, "输入需求，/quit 退出 > ")
                    ).strip()
                except EOFError:
                    return
                if text == "/quit":
                    return
                if not 1 <= len(text) <= 500:
                    continue
                event = "normal"
                if not args.live and text in ("/traffic", "/timeout", "/clear"):
                    event = text[1:]
                    text = "重新规划"
            current = await service.send(
                Message(
                    text=text,
                    event=event,
                    session_id=current.get("session_id"),
                    revision=current.get("revision"),
                )
            )
            display(current)
            if not args.demo:
                print("恢复用会话 ID", current["session_id"])


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except HTTPException as exc:
        raise SystemExit(exc.detail) from None
