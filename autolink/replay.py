"""固定的合成工具调用与地图回放。没有模型推理，不会发送网络请求。"""

import httpx

from .domain import Clarify, Search, Trip, TripError

CASES = {
    "ok": "回家，顺路找快充，最多绕10分钟",
    "tight": "回家，顺路找快充，最多绕3分钟",
    "empty": "去北京南站，顺路找快充",
    "timeout": "去北京西站，顺路找快充",
    "missing": "帮我找家顺路的快充站，最多绕十分钟",
    "direct": "下班回家，不用充电，也不要取快递",
}


class Recording:
    def __init__(self, text):
        self.case = next((case for case, value in CASES.items() if text == value), None)
        if not self.case:
            raise TripError(
                "回放只支持固定样例，请用 --case 选择，或配置密钥后用 --live。"
            )
        self.areas = iter(["midpoint", "origin"])

    async def next_call(self, allowed):
        if self.case == "missing":
            return "clarify", Clarify(reason="destination")
        if "resolve_trip" in allowed:
            return "resolve_trip", Trip(
                destination={"empty": "北京南站", "timeout": "北京西站"}.get(
                    self.case, "家"
                ),
                stop="none" if self.case == "direct" else "fast_charge",
                max_extra_minutes={"ok": 10, "tight": 3}.get(self.case),
            )
        return "compare_stations", Search(area=next(self.areas))

    def observe(self, **data):
        pass

    def respond(self, req):
        path = req.url.path
        params = req.url.params
        if self.case == "timeout":
            raise httpx.ReadTimeout("replay")
        if path.endswith("/text"):
            data = {
                "pois": [
                    {
                        "name": params["keywords"],
                        "id": "demo-d",
                        "location": "116.38,39.87",
                    }
                ]
            }
        elif path.endswith("/around"):
            data = {
                "pois": []
                if self.case == "empty"
                else [
                    {"name": "回放快充 A", "id": "demo-a", "location": "116.40,39.97"},
                    {"name": "回放快充 B", "id": "demo-b", "location": "116.41,39.98"},
                ]
            }
        elif path.endswith("/driving"):
            duration = {None: 1500, "116.40,39.97": 2220, "116.41,39.98": 1740}[
                params.get("waypoints")
            ]
            data = {"route": {"paths": [{"duration": str(duration)}]}}
        else:
            raise TripError("回放未覆盖该接口。")
        return httpx.Response(200, json={"status": "1", **data})
