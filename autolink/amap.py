import asyncio
import re
from collections import OrderedDict
from time import monotonic

import httpx
from pydantic import ValidationError

from .config import Settings
from .domain import Place, Result, TripError
from .reliability import Pacer


class PlaceCache:
    """仅在同一事件循环内共享，缓存已解析的只读地点。"""

    def __init__(self, ttl=60, clock=monotonic):
        self.ttl = ttl
        self.clock = clock
        self.entries = OrderedDict()

    def get(self, key):
        entry = self.entries.get(key)
        if entry is None:
            return None
        if entry[0] <= self.clock():
            del self.entries[key]
            return None
        self.entries.move_to_end(key)
        return entry[1]

    def put(self, key, places):
        if self.ttl and places:
            self.entries[key] = (self.clock() + self.ttl, places)
            self.entries.move_to_end(key)
            if len(self.entries) > 128:
                self.entries.popitem(last=False)


INCOMPATIBLE = re.compile(
    "自行车|两轮|二轮|三轮|电瓶车|电单车|助动车|摩托|电摩|电驴|换电站|非机动车"
)


class AMap:
    def __init__(
        self, config: Settings, client: httpx.AsyncClient, result: Result, cache=None
    ):
        self.client = client
        self.key = config.amap_key.get_secret_value()
        self.city = config.city
        self.cache = cache
        self.result = result
        self.lines = None
        self.pacer = Pacer.for_client(client)

    async def _get(self, path, **params):
        for attempt in range(3):
            if self.result.map_calls >= 12:
                raise TripError("本次地图请求已达上限，请缩小搜索范围。")
            self.result.map_calls += 1
            start = monotonic()
            row = {"tool": path, "attempt": attempt + 1, "error": None}
            self.result.calls.append(row)
            if self.result.mode == "live":
                await self.pacer.wait()
            sent = monotonic()
            row["wait_ms"] = round((sent - start) * 1000)
            try:
                response = await self.client.get(
                    "https://restapi.amap.com/v3/" + path,
                    params={"key": self.key, "extensions": "base", **params},
                    timeout=6,
                )
                if response.status_code == 429:
                    data = {"status": "0", "infocode": "429"}
                else:
                    response.raise_for_status()
                    data = response.json()
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                reason = (
                    "超时" if isinstance(exc, httpx.TimeoutException) else "连接失败"
                )
                row["error"] = reason
                row["ms"] = round((monotonic() - sent) * 1000)
                if not attempt and self.result.map_calls < 12:
                    self.result.trace.append(f"高德 {path} {reason}，重试一次")
                    row["backoff_ms"] = 200
                    await asyncio.sleep(0.2)
                    continue
                raise TripError(f"高德 {path} {reason}，未取得完整路线。") from None
            except (httpx.HTTPError, ValueError) as exc:
                row["error"] = type(exc).__name__
                raise TripError("高德地图请求失败，请检查网络与服务状态。") from None
            finally:
                row.setdefault("ms", round((monotonic() - sent) * 1000))
            if not isinstance(data, dict):
                row["error"] = "invalid_response"
                raise TripError("高德地图响应格式异常。")
            if data.get("status") != "1":
                code = str(data.get("infocode", ""))
                code = code if re.fullmatch("[0-9]{5}|429", code) else "未知"
                row["error"] = code
                if code == "429" and response.headers.get("Retry-After"):
                    raise TripError("高德 HTTP 429，服务要求稍后再试，已停止本次重试。")
                if (
                    code in {"10021", "429"}
                    and attempt < 2
                    and self.result.map_calls < 12
                ):
                    delay = 250 * 2**attempt
                    row["backoff_ms"] = delay
                    self.result.trace.append(f"高德 {path} {code}，{delay}ms 后重试")
                    await asyncio.sleep(delay / 1000)
                    continue
                raise TripError(f"高德地图返回错误 {code}，请检查 Web 服务权限及配额。")
            return data

    async def _places(self, path, **params):
        key = (path, tuple(sorted(params.items())))
        if self.cache is not None:
            cached = self.cache.get(key)
            if cached is not None:
                self.result.cache_hits += 1
                return cached
        raw = (await self._get(path, **params)).get("pois")
        if not isinstance(raw, list):
            raise TripError("地图缺少地点列表。")
        places = {}
        for item in raw:
            try:
                p = Place.model_validate(item)
            except ValidationError:
                continue
            p.category = str(item.get("type", ""))
            places[p.id] = p
        if raw and not places:
            raise TripError("地图地点缺少有效坐标或编号。")
        values = list(places.values())
        if self.cache is not None:
            self.cache.put(key, values)
        return values

    async def resolve(self, keyword):
        places = await self._places(
            "place/text", keywords=keyword, city=self.city, citylimit="true", offset=5
        )
        exact = [p for p in places if p.name == keyword]
        return exact or [p for p in places if keyword in p.name]

    async def nearby(self, point, stop, excluded=()):
        places = await self._places(
            "place/around",
            location=point,
            keywords="充电站",
            types="011100",
            radius=4000,
            sortrule="distance",
            offset=20,
        )
        compatible = [
            p for p in places if not INCOMPATIBLE.search(p.name + " " + p.category)
        ]
        self.result.filtered_stations += len(places) - len(compatible)
        places = compatible
        if stop == "fast_charge":
            places = [
                p for p in places if re.search("快充|超充|超级充电|极速充电", p.name)
            ]
        return [p for p in places if p.id not in excluded][:3]

    async def drive(self, origin, destination, via=None):
        params = {
            "origin": origin.location,
            "destination": destination.location,
            "strategy": 0,
            "cartype": 1,
            "nosteps": 1 if self.lines is None else 0,
        }
        if via:
            points = via if isinstance(via, list) else [via]
            params["waypoints"] = ";".join(p.location for p in points)
        data = await self._get("direction/driving", **params)
        try:
            paths = data["route"]["paths"]
            if paths == []:
                return None
            value = paths[0]["duration"]
            if self.lines is not None:
                stops = via or []
                self.lines[tuple(p.id for p in stops)] = route_line(paths[0])
            if re.fullmatch(r"[0-9]{1,7}", str(value)) and int(value) > 0:
                return int(value)
        except (KeyError, IndexError, TypeError):
            pass
        raise TripError("高德未返回有效的驾车时间。")


def route_line(path):
    """Missing or malformed optional geometry must not invalidate the duration."""
    points = []
    try:
        for step in path.get("steps", []):
            for pair in step["polyline"].split(";"):
                x, y = map(float, pair.split(","))
                if not (-180 <= x <= 180 and -90 <= y <= 90):
                    return []
                points.append([x, y])
    except (AttributeError, KeyError, TypeError, ValueError):
        return []
    return points if len(points) > 1 else []
