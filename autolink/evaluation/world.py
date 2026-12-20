"""本文件为赛事Demo模拟模块。量产拓展：单独维护脱敏的版本化地图快照。"""

from collections import Counter

import httpx

from ..domain import TripError

POINTS = {"A": "116.42,39.91", "B": "116.43,39.92", "P": "116.41,39.90"}
DEFAULT = dict(
    zip(
        ("D", "A", "B", "P", "PA", "PB", "AP", "BP"),
        (25, 31, 29, 28, 32, 29, 34, 33),
        strict=True,
    )
)
RUSH = dict(zip(DEFAULT, (25, 30, 37, 28, 36, 39, 31, 40), strict=True))
TRANSIENT = {"once_429", "once_limit", "once_timeout"}
LOSS = {"lost_b", "long_loss", "bad_b"}


def durations(world):
    minutes = RUSH if world == "rush" else DEFAULT
    if world in {"long", "long_loss"}:
        minutes = {**minutes, "PA": 57, "PB": 60}
    return {k: 60 * v + int(k == "B" and world == "edge") for k, v in minutes.items()}


def snapshot(world):
    # Direct generation sees only available observations, never the target answer.
    table = durations(world)
    if world in {"direct_timeout", "denied"}:
        return {"error": "无法取得直达路线"}
    missing = set()
    if world in LOSS or world in TRANSIENT:
        missing.add("B")
    if world == "lost_a":
        missing.add("A")
    if world in {"all_lost", "empty", "fallback"}:
        missing.update("AB")
    return {
        "seconds": {k: v for k, v in table.items() if not missing.intersection(k)},
        "unresolved": sorted(missing) if world not in {"empty", "fallback"} else [],
        "no_stations": world in {"empty", "fallback"},
    }


class LocalWorld:
    def __init__(self, world, model_reply, robust):
        self.world = world
        self.model_reply = model_reply
        self.robust = robust
        self.counts = Counter()
        self.trace = []

    def __call__(self, req):
        if req.method == "POST" and req.url.host == "api.deepseek.com":
            return httpx.Response(200, json=self.model_reply)
        if req.method != "GET" or req.url.host != "restapi.amap.com":
            raise AssertionError("未注册的本地模拟请求")
        world = self.world
        p = req.url.params
        path = req.url.path.split("/")[-1]
        self.trace.append(path)
        self.counts[path] += 1

        def ok(**values):
            return httpx.Response(200, json={"status": "1", **values})

        if path == "text":
            if world == "denied":
                return httpx.Response(200, json={"status": "0", "infocode": "10001"})
            return ok(
                pois=[{"id": "P", "location": POINTS["P"], "name": p["keywords"]}]
            )
        if path == "around":
            if world == "empty" or (world == "fallback" and self.counts[path] == 1):
                return ok(pois=[])
            pois = [{"id": k, "name": "快充 " + k, "location": POINTS[k]} for k in "AB"]
            if world == "bike":
                pois.insert(
                    0, {"id": "X", "name": "电动自行车快充", "location": "116.45,39.92"}
                )
            return ok(pois=pois)
        if path != "driving":
            raise AssertionError("未知地图接口")
        lookup = {v: k for k, v in POINTS.items()}
        route = (
            "".join(lookup.get(loc, "X") for loc in p["waypoints"].split(";"))
            if "waypoints" in p
            else "D"
        )
        self.counts[route] += 1
        if world == "bad_b" and "B" in route:
            return ok(route={"paths": []})
        temporary = world in TRANSIENT and route == "B" and self.counts[route] == 1
        permanent = (
            world in LOSS
            and "B" in route
            or world == "lost_a"
            and "A" in route
            or world == "all_lost"
            and route != "D"
            or world == "direct_timeout"
            and route == "D"
        )
        if temporary or permanent:
            if not self.robust:
                raise TripError("模拟工具首次失败，单次尝试结束")
            if world in {"once_timeout", "direct_timeout"}:
                raise httpx.ReadTimeout("模拟超时")
            if world == "once_429":
                return httpx.Response(429)
            return httpx.Response(200, json={"status": "0", "infocode": "10021"})
        seconds = durations(world).get(route, 1501)
        return ok(route={"paths": [{"duration": str(seconds)}]})
