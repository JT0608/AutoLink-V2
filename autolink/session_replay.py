"""本文件为赛事Demo模拟模块。量产拓展：用实时地点及路况替代本地样例。"""

import json
from pathlib import Path

import httpx

from .revision import Edit

RECEIPT = json.loads(
    Path(__file__).with_name("example.json").read_text(encoding="utf8")
)
EXAMPLE = RECEIPT["text"]
STRICT = json.loads(Path(__file__).with_name("strict.json").read_text(encoding="utf8"))
RECEIPTS = {EXAMPLE: ("probe-01", RECEIPT), STRICT["text"]: ("probe-02", STRICT)}
FULL = "先取快递，再快充15分钟，回家，最多绕10分钟，19:00前到家"
SAMPLES = {
    **{text: row["edit"] for text, (_, row) in RECEIPTS.items()},
    FULL: {
        "destination": "家",
        "pickup": "快递点",
        "pickup_minutes": 5,
        "stop": "fast_charge",
        "charge_minutes": 15,
        "max_extra_minutes": 10,
        "deadline": "19:00",
        "order": "pickup_first",
    },
    "顺路找快充，最多绕十分钟": {"stop": "fast_charge", "max_extra_minutes": 10},
    "北京南站": {"destination": "北京南站"},
    "终点改成北京南站": {"destination": "北京南站"},
    "回家，顺路找快充，最多绕10分钟": {
        "destination": "家",
        "stop": "fast_charge",
        "max_extra_minutes": 10,
    },
    "直接回家": {"destination": "家", "action": "direct"},
    "第二个太远了，换一家": {"reject": 2},
    "换第二家": {"select": 2},
    "选第一家": {"select": 1},
    "选第二家": {"select": 2},
    "算了，不充电了，直接过去": {"action": "direct"},
    "快递明天拿，充电时间不变": {"remove_pickup": True},
    "充电改成10分钟": {"charge_minutes": 10},
    "取消整个行程": {"action": "cancel"},
    "重新规划": {"action": "refresh"},
    "帮我预约支付": {"action": "unsupported"},
    "先充电再取件": {"order": "charge_first"},
    "顺序不限": {"order": "auto"},
}


def parse_sample(text):
    return Edit(**SAMPLES.get(text, {"action": "unclear"}))


def transport(event, traffic):
    points = {"P": "116.4,39.90", "A": "116.41,39.91", "B": "116.42,39.92"}

    def respond(req):
        if event == "timeout":
            raise httpx.ReadTimeout("demo")
        path = req.url.path
        if path.endswith("/text"):
            name = req.url.params["keywords"]
            data = {
                "pois": [
                    {
                        "name": name,
                        "id": "P" if name in ("快递点", "东直门") else "D",
                        "location": points["P"]
                        if name in ("快递点", "东直门")
                        else "116.38,39.87",
                    }
                ]
            }
        elif path.endswith("/around"):
            data = {
                "pois": [
                    {"id": i, "name": "快充 " + i, "location": points[i]} for i in "AB"
                ]
            }
        else:
            way = req.url.params.get("waypoints", "")
            if event == "partial" and points["B"] in way:
                return httpx.Response(200, json={"status": "0", "infocode": "10021"})
            key = "".join(
                i for loc in way.split(";") for i, p in points.items() if loc == p
            )
            value = {
                "": 25,
                "P": 28,
                "A": 31,
                "B": 29,
                "PA": 32,
                "PB": 29,
                "AP": 34,
                "BP": 33,
            }[key]
            if traffic and "B" in key:
                value += 6
            data = {"route": {"paths": [{"duration": str(value * 60)}]}}
        return httpx.Response(200, json={"status": "1", **data})

    return httpx.MockTransport(respond)
