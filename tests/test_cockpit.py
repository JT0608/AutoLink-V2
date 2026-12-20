import asyncio
import json

from test_sessions import FULL, open_app, say


def test_bad_line_uses_waypoint_fallback():
    from autolink.amap import route_line

    for polyline in ("NaN,0;100,10", "116,40", "181,50;110,30", None):
        assert route_line({"steps": [{"polyline": polyline}]}) == []


def test_stream_and_confirm(tmp_path, monkeypatch):
    async def run():
        db = tmp_path / "a.sqlite"
        async with open_app(db, monkeypatch) as c:
            res = await c.post("/sessions/stream", json={"text": FULL})
            assert res.headers["content-type"].startswith("text/event-stream")
            frames = [
                json.loads(x[6:])
                for x in res.text.splitlines()
                if x.startswith("data: ")
            ]
            assert [f["node"] for f in frames[1:-1]] == [
                "interpret",
                "locate",
                "search",
                "calculate",
            ]
            r = frames[-1]
            url = "/sessions/" + r["session_id"]
            assert frames[0]["session_id"] == r["session_id"]
            assert (await c.get(url)).json() == r
            assert (await c.get("/sessions")).json()[0]["text"] == FULL
            assert (await c.get(url + "/map?revision=1")).json()["B"]["names"] == [
                "起点",
                "快递点",
                "快充 B",
                "家",
            ]
            confirm = url + "/confirm"
            body = {"revision": 1, "option_id": "B"}
            assert (
                await c.post(confirm, json={**body, "option_id": "A"})
            ).status_code == 409
            assert (
                await c.post(confirm, json={**body, "drive_seconds": 1})
            ).status_code == 422
            for _ in range(2):
                saved = (await c.post(confirm, json=body)).raise_for_status().json()
                assert saved["route"]["id"] == "B"
            b = await say(c, "重新规划", r, event="traffic")
            assert b["status"] == "no_feasible"
            assert (await c.post(confirm, json=body)).status_code == 409
            assert (
                await c.post(confirm, json={**body, "revision": 2})
            ).status_code == 409
            assert (await c.get(url + "/map?revision=1")).status_code == 409
            previous = await c.get(url + "/map?revision=1&historical=true")
            assert previous.json()["B"]["names"][1] == "快递点"
            assert (
                await c.get(url + "/map?revision=9&historical=true")
            ).status_code == 404
            assert (
                await c.post(
                    "/sessions/stream",
                    json={
                        "text": "北京南站",
                        "session_id": r["session_id"],
                        "revision": 1,
                    },
                )
            ).status_code == 409
        async with open_app(db, monkeypatch) as c:
            assert (await c.get("/trips")).json() == [saved]
            assert (await c.delete(url)).status_code == 204
            assert (await c.get("/trips")).json() == []
            assert (await c.get("/sessions")).json() == []

    asyncio.run(run())


def test_direct_and_clarification(tmp_path, monkeypatch):
    async def run():
        async with open_app(tmp_path / "b.sqlite", monkeypatch) as c:
            r = await say(c, "顺路找快充，最多绕十分钟")
            url = "/sessions/" + r["session_id"] + "/confirm"
            assert (
                await c.post(url, json={"revision": 1, "option_id": "route"})
            ).status_code == 409
            await say(c, "直接回家", r)
            assert (
                await c.post(url, json={"revision": 2, "option_id": "route"})
            ).json()["route"]["stops"] == []

    asyncio.run(run())
