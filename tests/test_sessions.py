import asyncio
from contextlib import asynccontextmanager

import httpx
import pytest


@asynccontextmanager
async def open_app(path, monkeypatch):
    monkeypatch.setenv("AUTOLINK_MODE", "replay")
    monkeypatch.setenv("AUTOLINK_DB", str(path))
    from autolink.api import app

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client,
    ):
        yield client


async def say(c, text, prev=None, **kwargs):
    data = {"text": text, **kwargs}
    if prev:
        data.update(session_id=prev["session_id"], revision=prev["revision"])
    response = await c.post("/sessions/messages", json=data)
    assert response.status_code == 200, response.text
    return response.json()


def test_session_recovery_and_selection(tmp_path, monkeypatch):
    async def run():
        path = tmp_path / "sessions.sqlite"
        async with open_app(path, monkeypatch) as c:
            q = await say(c, "顺路找快充，最多绕十分钟")
            assert q["status"] == "clarify" and not q["map_calls"]
            a = await say(c, "北京南站", q)
            assert a["intent"]["max_extra_minutes"] == 10
            assert a["best_id"] == "B"
            stale = await c.post(
                "/sessions/messages",
                json={"session_id": q["session_id"], "revision": 1, "text": "回家"},
            )
            assert stale.status_code == 409
        async with open_app(path, monkeypatch) as c:
            url = "/sessions/" + a["session_id"]
            assert (await c.get(url)).json() == a
            b = await say(c, "第二个太远了，换一家", a)
            assert b["excluded"] == ["A"] and all(x["id"] != "A" for x in b["options"])
            d = await say(c, "算了，不充电了，直接过去", b)
            assert d["status"] == "direct" and d["intent"]["destination"] == "北京南站"
            assert not d["options"] and not d["excluded"]
            assert len((await c.get(url + "/history")).json()) == 4
            other = await say(c, "换第二家")
            assert (
                other["status"] == "clarify" and other["session_id"] != d["session_id"]
            )
            assert (await c.delete(url)).status_code == 204
            assert (await c.get(url)).status_code == 404

    asyncio.run(run())


FULL = "先取快递，再快充15分钟，回家，最多绕10分钟，19:00前到家"


def test_deadline_replanning(tmp_path, monkeypatch):
    async def run():
        async with open_app(tmp_path / "a.sqlite", monkeypatch) as c:
            a = await say(c, FULL)
            assert a["best_id"] == "B" and a["direct_seconds"] == 1500
            assert [o["slack_seconds"] for o in a["options"]] == [60, -120]
            assert a["options"][0]["stops"] == ["快递点", "快充 B"]
            b = await say(c, "重新规划", a, event="traffic")
            assert b["status"] == "no_feasible" and not b["best_id"]
            assert b["intent"]["charge_minutes"] == 15
            d = await say(c, "快递明天拿，充电时间不变", b)
            assert d["intent"]["pickup"] is None and d["intent"]["deadline"] == "19:00"
            assert d["intent"]["charge_minutes"] == 15 and d["best_id"]
            assert all("快递点" not in o["stops"] for o in d["options"])
            f = await say(c, "重新规划", d, event="timeout")
            assert (
                f["status"] == "unavailable" and not f["options"] and not f["best_id"]
            )
            recovered = await say(c, "重新规划", f)
            assert recovered["best_id"] and recovered["intent"] == d["intent"]

    asyncio.run(run())


def test_change_and_cancel(tmp_path, monkeypatch):
    async def run():
        async with open_app(tmp_path / "c.sqlite", monkeypatch) as c:
            a = await say(c, "回家，顺路找快充，最多绕10分钟")
            b = await say(c, "换第二家", a)
            assert b["best_id"] == "A"
            d = await say(c, "终点改成北京南站", b)
            assert (
                d["intent"]["destination"] == "北京南站"
                and d["intent"]["stop"] == "fast_charge"
            )
            assert d["best_id"] == "B"
            e = await say(c, "取消整个行程", d)
            assert e["status"] == "cancelled" and not e["intent"]["destination"]

    asyncio.run(run())


@pytest.mark.parametrize("text", ["帮我预约支付", "换第二家", "我没有录入这个样例"])
def test_unsupported_does_not_invent(tmp_path, monkeypatch, text):
    async def run():
        async with open_app(tmp_path / "b.sqlite", monkeypatch) as c:
            r = await say(c, text)
            assert not r["map_calls"] and not r["best_id"]
            assert r["status"] == "clarify"

    asyncio.run(run())
