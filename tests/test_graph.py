import asyncio
import json

import httpx
import pytest
from test_live import call, ok, poi

from autolink.amap import PlaceCache
from autolink.config import Settings
from autolink.sessions import Message, session_service


def test_connection_error_retried_once():
    from test_live import ask, handler

    attempts = []

    def fail_once(req):
        if req.url.path.endswith("/around"):
            attempts.append(1)
            if len(attempts) == 1:
                raise httpx.ConnectError("failed")
        return handler(req)

    result = ask(fail_once)
    assert result.status == "recommended" and len(attempts) == 2
    assert result.map_calls == 6 and any("around" in t for t in result.trace)


def test_live_tool_feedback_and_preference(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOLINK_DB", str(tmp_path / "test.sqlite"))
    edits = iter(
        [
            {
                "destination": "家",
                "pickup": "北京南站",
                "pickup_minutes": 5,
                "charge_minutes": 15,
                "stop": "charge",
                "priority": "pickup",
                "max_extra_minutes": 10,
            },
            {"remove_pickup": True},
            {"action": "cancel"},
        ]
    )

    def mock(req):
        if req.method == "POST":
            body = json.loads(req.content)
            assert body["tools"][0]["function"]["name"] == "revise"
            assert "amap-secret" not in str(body)
            return call("revise", **next(edits))
        if req.url.path.endswith("/text"):
            return ok(pois=[poi("P", "北京南站", "116.38,39.87")])
        if req.url.path.endswith("/around"):
            return ok(pois=[poi("A", "汽车充电站", "116.42,39.9")])
        assert req.url.path.endswith("/driving")
        seconds = {
            None: 1500,
            "116.38,39.87;116.42,39.9": 1900,
            "116.42,39.9;116.38,39.87": 1800,
            "116.42,39.9": 1600,
        }[req.url.params.get("waypoints")]
        assert req.url.params["nosteps"] == "0"
        return ok(
            route={
                "paths": [
                    {
                        "duration": str(seconds),
                        "steps": [
                            {"polyline": "116.48,39.996;116.42,39.9;116.33,39.94"}
                        ],
                    }
                ]
            }
        )

    async def run():
        cfg = Settings(mode="live", llm_key="test", amap_key="amap-secret")
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client,
            session_service(cfg, client, PlaceCache()) as s,
        ):
            a = await s.send(
                Message(text="回家，优先去北京南站取件5分钟，充电15分钟，最多绕10分钟")
            )
            assert a["status"] == "recommended"
            assert a["options"][0]["stops"] == ["北京南站", "汽车充电站"]
            assert a["options"][0]["dwell_minutes"] == 20
            geo = await s.read(a["session_id"], "map", 1)
            assert geo["A"]["line"][1] == [116.42, 39.9]
            assert "116.42" not in json.dumps(a)
            b = await s.send(
                Message(text="取消取件", session_id=a["session_id"], revision=1)
            )
            assert b["options"][0]["drive_seconds"] == 1600
            assert b["intent"]["max_extra_minutes"] == 10
            d = await s.send(
                Message(text="继续", session_id=a["session_id"], revision=2)
            )
            assert d["status"] == "clarify" and d["intent"] == b["intent"]

    asyncio.run(run())


def test_recover_interrupted_graph(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOLINK_DB", str(tmp_path / "db.sqlite"))

    async def run():
        async with httpx.AsyncClient() as client:
            async with session_service(Settings(), client, None) as s:
                sid = "a" * 32
                data = Message(text="回家，顺路找快充，最多绕10分钟").model_dump()
                data["session_id"] = sid
                await s.graph.ainvoke(
                    {"request": data}, s.key(sid), interrupt_after=["locate"]
                )
                assert (await s.graph.aget_state(s.key(sid))).next == ("search",)
            async with session_service(Settings(), client, None) as s:
                a = await s.read(sid, "resume")
                assert a["map_calls"] == 4 and a["best_id"] == "B"
                assert await s.read(sid, "resume") == a

    asyncio.run(run())


@pytest.mark.parametrize(
    ("command", "expected"), [("先充电再取件", 1980), ("顺序不限", 1740)]
)
def test_orders(tmp_path, monkeypatch, command, expected):
    from test_sessions import open_app, say

    from autolink.session_replay import FULL

    async def run():
        async with open_app(tmp_path / "db.sqlite", monkeypatch) as c:
            first = await say(c, FULL)
            result = await say(c, command, first)
            assert result["options"][0]["drive_seconds"] == expected

    asyncio.run(run())
