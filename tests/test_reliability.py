import asyncio

import httpx
from test_live import ask, handler
from test_sessions import FULL, open_app, say


def limited():
    return httpx.Response(200, json={"status": "0", "infocode": "10021"})


def test_all_candidates_unavailable():
    def fail(req):
        if "waypoints" in req.url.params:
            return httpx.Response(429, headers={"Retry-After": "60"})
        return handler(req)

    r = ask(fail)
    assert r.status == "unavailable" and not r.best_id
    assert r.coverage["failed"] == r.coverage["total"] == 2
    assert r.map_calls == 5


def test_budget_and_nonretryable_errors():
    import pytest

    from autolink.amap import AMap
    from autolink.config import Settings
    from autolink.domain import Result, TripError

    async def run():
        def reply(req):
            if req.url.path.endswith("/denied"):
                return httpx.Response(200, json={"status": "0", "infocode": "10001"})
            return limited()

        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            r = Result(mode="live", map_calls=10)
            maps = AMap(Settings(), client, r)
            with pytest.raises(TripError, match="10001"):
                await maps._get("denied")
            with pytest.raises(TripError, match="10021"):
                await maps._get("limited")
            with pytest.raises(TripError, match="上限"):
                await maps._get("limited")
            assert r.map_calls == 12 and len(r.calls) == 2
            assert r.calls[-1]["wait_ms"] >= 90

    asyncio.run(run())


def test_partial_with_feasible_is_degraded():
    from autolink.benchmark import accepted

    def fail(req):
        if req.url.params.get("waypoints") == "116.42,39.9":
            return httpx.Response(200, json={"status": "1", "route": {"paths": []}})
        return handler(req)

    r = ask(fail)
    assert r.status == "recommended" and r.best_id == "B"
    assert r.coverage["failed"] == 1
    assert not accepted("B", r)


def test_partial_cannot_prove_no_feasible():
    def fail(req):
        if req.url.params.get("waypoints") == "116.43,39.91":
            return limited()
        return handler(req)

    r = ask(fail)
    assert r.status == "partial" and not r.best_id
    assert r.coverage["failed"] == 1 and r.coverage["total"] == 2
    assert [e["attempt"] for e in r.calls if e["error"] == "10021"] == [1, 2, 3]
    assert len(r.calls) == r.map_calls + r.model_calls
    assert "secret" not in str(r.calls)


def test_recovers_after_limit():
    count = []

    def fail(req):
        if req.url.params.get("waypoints") == "116.43,39.91" and not count:
            count.append(1)
            return limited()
        return handler(req)

    r = ask(fail)
    assert r.best_id == "B" and r.coverage["failed"] == 0
    assert r.map_calls == 6


def test_partial_replay(tmp_path, monkeypatch):
    from autolink.session_check import validate

    async def run():
        async with open_app(tmp_path / "partial.sqlite", monkeypatch) as c:
            a = await say(c, FULL, event="partial")
            assert a["status"] == "partial" and not a["best_id"]
            assert a["coverage"]["failed"] == 1
            spoof = {**a, "status": "no_feasible", "revision": 2}
            assert "coverage" in validate("deadline", 2, spoof, {}, False)
            assert (
                await c.post(
                    "/sessions/" + a["session_id"] + "/confirm",
                    json={"option_id": "A", "revision": 1},
                )
            ).status_code == 409
            b = await say(c, "重新规划", a)
            assert b["best_id"] == "B" and b["coverage"]["failed"] == 0

    asyncio.run(run())
