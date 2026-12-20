import json
import logging
import re

import pytest
from fastapi.testclient import TestClient

from autolink.api import app


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("AUTOLINK_MODE", "replay")
    with TestClient(app) as client:
        yield client


def test_http_privacy(api, caplog, monkeypatch):
    caplog.set_level(logging.INFO)
    secret = "private-example"
    bad = api.post("/sessions/messages", json={"text": secret, "revision": 1})
    assert bad.status_code == 422 and secret not in bad.text
    assert re.fullmatch("[0-9a-f]{32}", bad.headers["X-Request-ID"])

    async def fail(*args):
        raise RuntimeError(secret)

    monkeypatch.setattr(app.state.sessions, "catalog", fail)
    err = api.get("/sessions?key=" + secret)
    assert err.status_code == 500 and secret not in err.text + caplog.text
    assert err.json()["request_id"] == err.headers["X-Request-ID"]
    assert err.headers["X-Request-ID"] in caplog.text
    assert err.headers["X-Request-ID"] != bad.headers["X-Request-ID"]


def test_ready(api, monkeypatch):
    assert api.get("/ready").status_code == 200
    monkeypatch.setattr(app.state.config, "mode", "live")
    from pydantic import SecretStr

    monkeypatch.setattr(app.state.config, "amap_key", SecretStr(""))
    assert api.get("/ready").status_code == 503


def test_receipt_trace(api):
    from autolink.session_replay import EXAMPLE

    response = api.post("/sessions/messages", json={"text": EXAMPLE})
    result = response.json()
    run = result["execution"]
    assert run["request_id"] == response.headers["X-Request-ID"]
    assert run["source"] == "probe-01" and result["model_calls"] == 0
    assert run["usage"] == {"input": 1262, "output": 145, "cached": 1024}
    assert (
        run["raw"]["order"] == "charge_first"
        and run["normalized"]["priority"] == "charge"
    )
    assert "东直门" not in json.dumps(run, ensure_ascii=False)
    assert result["status"] == "recommended" and result["coverage"]["total"] == 4
    assert all(step["ms"] >= 0 for step in run["steps"])
    sid = result["session_id"]
    again = api.post(
        "/sessions/stream", json={"text": "重新规划", "session_id": sid, "revision": 1}
    )
    assert "event: result" in again.text
    new, old = api.get(f"/sessions/{sid}/history").json()
    assert old["execution"] == run
    assert new["execution"]["usage"] is None
    assert new["execution"]["request_id"] == again.headers["X-Request-ID"]


def test_stream_failure(api, monkeypatch):
    async def broken(*args):
        yield "start", {}
        raise RuntimeError("private-error")

    monkeypatch.setattr(app.state.sessions, "events", broken)
    res = api.post("/sessions/stream", json={"text": "回家"})
    assert "event: error" in res.text and "private-error" not in res.text
    assert res.headers["x-request-id"] in res.text


@pytest.mark.parametrize(
    ("text", "event", "status", "last"),
    [
        ("取消整个行程", "normal", "cancelled", "context"),
        ("直接回家", "timeout", "unavailable", "locate"),
        ("直接回家", "normal", "direct", "decision"),
        ("请支付", "normal", "clarify", "context"),
    ],
)
def test_terminal_trace(api, text, event, status, last):
    r = api.post("/sessions/messages", json={"text": text, "event": event}).json()
    assert r["status"] == status
    assert r["execution"]["steps"][-1]["name"] == last
    assert (
        sum(s["result"].get("calls", 0) for s in r["execution"]["steps"])
        == r["map_calls"]
    )


def test_model_usage():
    import asyncio

    from autolink.evaluation.engine import reply, run_arm
    from autolink.session_replay import RECEIPT

    payload = reply(RECEIPT["edit"])
    payload["usage"] = {
        "prompt_tokens": 1262,
        "completion_tokens": 145,
        "prompt_cache_hit_tokens": 1024,
        "secret": "ignored",
    }
    result, route, _ = asyncio.run(
        run_arm(
            {"text": RECEIPT["text"], "prior": None, "world": "normal"}, "C", payload
        )
    )
    assert route == "PB" and result["execution"]["usage"] == RECEIPT["usage"]
    assert result["model_calls"] == 1
    assert [s["name"] for s in result["execution"]["steps"]] == [
        "parse",
        "normalize",
        "context",
        "locate",
        "search",
        "calculate",
        "decision",
    ]


def test_isolated_ids(api):
    from concurrent.futures import ThreadPoolExecutor

    def one(_):
        res = api.post("/sessions/messages", json={"text": "直接回家"})
        assert res.headers["x-request-id"] == res.json()["execution"]["request_id"]
        return res.headers["x-request-id"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(one, range(4)))) == 4


@pytest.mark.parametrize(
    "key,expected,checked",
    [("probe-01", "recommended", 4), ("probe-02", "no_feasible", 2)],
)
def test_replay_pair_and_incremental_steps(api, key, expected, checked):
    from autolink.session_replay import RECEIPTS

    row = next(r for name, r in RECEIPTS.values() if name == key)
    response = api.post("/sessions/stream", json={"text": row["text"]})
    frames = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    final = frames[-1]
    run = final["execution"]
    assert run["source"] == key and run["usage"] == row["usage"]
    assert run["historical_ms"] == row["ms"]
    assert final["model_calls"] == 0 and final["status"] == expected
    assert final["coverage"]["total"] == checked
    assert run["steps"] == [step for frame in frames[1:-1] for step in frame["steps"]]
    assert final["intent"]["deadline"] == "18:56"
    if key == "probe-02":
        assert final["intent"]["order"] == "charge_first"
        assert not final["best_id"] and not any(o["feasible"] for o in final["options"])
    else:
        assert final["intent"]["priority"] == "charge"
        assert final["options"][0]["stops"][0] == "东直门"
    follow = api.post(
        "/sessions/messages",
        json={"text": row["text"], "session_id": final["session_id"], "revision": 1},
    ).json()
    assert (
        follow["execution"]["source"] == "script"
        and follow["execution"]["usage"] is None
    )
