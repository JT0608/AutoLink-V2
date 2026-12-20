"""Count evaluated route permutations separately from HTTP attempts."""

import asyncio
from time import monotonic
from weakref import WeakKeyDictionary

_pacers = WeakKeyDictionary()


class Pacer:
    """Share request spacing across turns using the same HTTP client."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.next_start = 0.0

    @classmethod
    def for_client(cls, client):
        if client not in _pacers:
            _pacers[client] = cls()
        return _pacers[client]

    async def wait(self):
        async with self.lock:
            await asyncio.sleep(max(0, self.next_start - monotonic()))
            self.next_start = monotonic() + 0.11


def empty_coverage():
    return {"total": 0, "succeeded": 0, "failed": 0, "routes": []}


def record_batch(coverage, ids, values):
    for key, value in zip(ids, values, strict=True):
        ok = isinstance(value, int) and value > 0
        coverage["total"] += 1
        coverage["succeeded" if ok else "failed"] += 1
        coverage["routes"].append(
            {
                "id": key,
                "ok": ok,
                "error": None if ok else (str(value) if value else "无路线数据"),
            }
        )


def complete(coverage, ids):
    if not coverage:
        return False
    rows = coverage["routes"]
    return (
        coverage["total"] == coverage["succeeded"] == len(rows)
        and not coverage["failed"]
        and all(x["ok"] for x in rows)
        and {x["id"] for x in rows} == set(ids)
    )


PARTIAL = "部分路线查询失败，已查路线均超限，暂时无法判断是否有可行方案。请重新查询。"
