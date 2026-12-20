import asyncio
import json

import httpx
import pytest
from test_live import ask, call, handler, ok, poi


def test_bike_stations_excluded_before_top_three():
    def mixed(req):
        if req.url.path.endswith("around"):
            return ok(
                pois=[
                    poi("bike", "仓4-10电动自行车充电桩", "116.42,39.9"),
                    poi("bike2", "北小街4-12单元门口电动自行车充电桩", "116.42,39.9"),
                    dict(poi("bike3", "汽车快充", "116.42,39.9"), type="两轮车充电站"),
                    poi("car", "汽车快充", "116.43,39.91"),
                ]
            )
        if (
            req.method == "POST"
            and json.loads(req.content)["messages"][-1]["role"] == "user"
        ):
            return call(
                "resolve_trip",
                destination="北京南站",
                stop="charge",
                max_extra_minutes=10,
            )
        return handler(req)

    r = ask(mixed, "去北京南站，顺路充电，最多绕十分钟")
    assert [x.id for x in r.options] == ["car"]
    assert r.map_calls == 4


@pytest.mark.parametrize("word", ["十", "二十五", "两", "一百零五", "零", "三十"])
def test_wrong_chinese_limit(word):
    def wrong(req):
        return call(
            "resolve_trip", destination="家", stop="charge", max_extra_minutes=1
        )

    result = ask(wrong, f"回家充电，最多多开{word}分钟")
    assert result.status == "clarify" and not result.map_calls


@pytest.mark.parametrize(
    ("text", "expected"), [("预订并支付", "支付"), ("先取快递再充电七点前回家", "多站")]
)
def test_scope_reason(text, expected):
    result = ask(lambda req: call("clarify", reason="scope"), text)
    assert expected in result.message


def test_parallel_routes_and_cache():
    from autolink.agent import plan
    from autolink.amap import PlaceCache
    from autolink.config import Settings

    async def check():
        arrived = asyncio.Event()

        async def serve(req):
            if "waypoints" in req.url.params:
                if req.url.params["waypoints"] == "116.42,39.9":
                    await asyncio.wait_for(arrived.wait(), 1)
                else:
                    arrived.set()
            return handler(req)

        config = Settings(mode="live", llm_key="llm-secret", amap_key="amap-secret")
        clock = [0]
        cache = PlaceCache(ttl=10, clock=lambda: clock[0])
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            for time, count in [(0, 5), (1, 3), (11, 5)]:
                clock[0] = time
                arrived.clear()
                result = await plan(
                    "去北京南站，顺路找快充，最多绕十分钟", config, client, cache
                )
                assert result.map_calls == count and result.best_id == "B"
                assert result.cache_hits == 5 - count

    asyncio.run(check())


def test_one_bad_route_keeps_good_result():
    def partial(req):
        if req.url.params.get("waypoints") == "116.42,39.9":
            raise httpx.ReadTimeout("timeout")
        return handler(req)

    result = ask(partial)
    assert result.best_id == "B" and any("超时" in msg for msg in result.warnings)


def test_benchmark_aggregates():
    from autolink.benchmark import summarize

    rows = [{"seconds": n, "passed": n != 9} for n in [1, 2, 3, 9]]
    assert summarize(rows) == {
        "count": 4,
        "passed": 3,
        "mean": 3.75,
        "median": 2.5,
        "p95": 9,
    }
