import argparse
import asyncio
import math
from pathlib import Path

from .runner import execute


def main():
    parser = argparse.ArgumentParser(description="Phase 4，所有模式均使用本地地图")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--deepseek",
        action="store_true",
        help="最多 200 次真实 DeepSeek 请求，已有记录自动复用",
    )
    group.add_argument("--replay", action="store_true", help="仅从已有模型记录重算")
    parser.add_argument(
        "--prices",
        type=float,
        nargs=3,
        metavar=("INPUT", "OUTPUT", "CACHED"),
        help="人民币/百万 Token",
    )
    args = parser.parse_args()
    if args.prices and any(not math.isfinite(v) or v < 0 for v in args.prices):
        parser.error("单价格式不合法")
    mode = "deepseek" if args.deepseek else "replay" if args.replay else "offline"
    root = Path(__file__).resolve().parents[2] / "reports"
    if mode == "replay":
        from .phase45 import compare

        asyncio.run(compare(root, args.prices))
        return
    folder = root / ("phase45_scripted" if mode == "offline" else "phase4_deepseek")
    asyncio.run(execute(folder, mode, args.prices))
    print(folder / "report.md")


if __name__ == "__main__":
    main()
