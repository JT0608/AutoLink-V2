import asyncio
import json
import subprocess
import sys

import httpx
import pytest

SAMPLE = "回家，顺路找快充，最多绕10分钟"


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "autolink", *args],
        check=False,
        capture_output=True,
        encoding="utf-8",
    )


def test_replay_has_auditable_durations():
    result = cli("--json")
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["mode"] == "replay"
    assert data["direct_seconds"] == 1500
    assert data["best_id"] == "demo-b"
    assert [
        (s["id"], s["drive_seconds"], s["extra_seconds"], s["feasible"])
        for s in data["options"]
    ] == [("demo-b", 1740, 240, True), ("demo-a", 2220, 720, False)]
    assert data["map_calls"] == 4


def test_timing_preserves_json():
    run = cli("--timing", "--json")
    assert run.returncode == 0
    assert json.loads(run.stdout)["mode"] == "replay"
    assert "total" in run.stderr


def test_timings_exclude_request_secrets(capsys):
    from autolink.__main__ import TimedClient

    async def check():
        async with TimedClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(200))
        ) as client:
            await client.get("https://restapi.amap.com/v3/place/around?key=private")

    asyncio.run(check())
    output = capsys.readouterr().err
    assert "around" in output and "private" not in output


@pytest.mark.parametrize(
    "case,status",
    [
        ("empty", "no_candidates"),
        ("timeout", "unavailable"),
        ("tight", "no_feasible"),
        ("missing", "clarify"),
    ],
)
def test_cannot_claim_success(case, status):
    data = json.loads(cli("--case", case, "--json").stdout)
    assert data["status"] == status
    assert not data["best_id"]


def test_unknown_replay_does_not_pretend_to_understand():
    result = cli("请导航到一个回放中不存在的城市", "--json")
    assert result.returncode != 0
    assert "回放" in result.stdout


def test_api(monkeypatch):
    monkeypatch.setenv("AUTOLINK_MODE", "replay")
    from autolink.api import app

    async def check():
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            assert (await client.get("/health")).json()["mode"] == "replay"
            assert (await client.post("/plan", json={"text": " "})).status_code == 422
            assert (
                await client.post("/plan", json={"text": SAMPLE, "mode": "live"})
            ).status_code == 422
            result = await client.post("/plan", json={"text": SAMPLE})
            assert result.status_code == 200
            assert result.json()["best_id"] == "demo-b"

    asyncio.run(check())
