import argparse
import asyncio
import sys
from time import perf_counter

import httpx

from .agent import plan
from .config import load_settings
from .network import make_client
from .replay import CASES


class TimedClient(httpx.AsyncClient):
    async def send(self, request, **kwargs):
        start = perf_counter()
        try:
            return await super().send(request, **kwargs)
        finally:
            label = (
                request.url.path if request.url.host == "restapi.amap.com" else "LLM"
            )
            print(
                f"{label}  {perf_counter() - start:.2f}s", file=sys.stderr, flush=True
            )


def duration(seconds):
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes}分{seconds}秒"


async def run():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="AutoLink V2 · 查询直达与经停行车时间")
    parser.add_argument(
        "text", nargs="?", help="在线模式输入自然语言，回放模式仅支持预置文本"
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--live", action="store_true", help="调用真实模型与高德服务，可能消耗额度"
    )
    modes.add_argument("--case", choices=CASES, help="使用合成回放，不会联网")
    parser.add_argument("--json", action="store_true", help="输出完整结构化结果")
    parser.add_argument(
        "--timing", action="store_true", help="将在线各次请求耗时和总耗时写入标准错误"
    )
    args = parser.parse_args()
    if args.case and args.text is not None:
        parser.error("请选择预置样例或输入文本，不可同时使用")
    text = args.text.strip() if args.text is not None else CASES[args.case or "ok"]
    if not 1 <= len(text) <= 500:
        parser.error("请输入 1 至 500 字")
    settings = load_settings("live" if args.live else "replay")
    start = perf_counter()
    client_class = TimedClient if args.timing else httpx.AsyncClient
    async with make_client(settings, client_class) as client:
        result = await plan(text, settings, client)
    if args.timing:
        print(f"total  {perf_counter() - start:.2f}s", file=sys.stderr)
    if args.json:
        print(result.model_dump_json(indent=2))
    else:
        print(
            "AutoLink V2  |  "
            + ("在线查询" if args.live else "合成回放 · 未调用真实服务")
        )
        print(f"需求  {text}")
        if result.destination:
            print(f"终点  {result.destination.name} [{result.destination.id}]")
        if result.direct_seconds is not None:
            print(f"直达  {duration(result.direct_seconds)}")
        for item in result.options:
            tag = "符合" if item.feasible else "超限"
            print(
                f"  {tag}  {item.name} [{item.id}]  行车 {duration(item.drive_seconds)}"
                f"  额外 {duration(item.extra_seconds)}"
            )
        print(result.message)
        for warning in result.warnings:
            print("注意  " + warning)
        print("调用  " + " → ".join(result.trace))
    return 1 if result.status in ("partial", "unavailable") else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
