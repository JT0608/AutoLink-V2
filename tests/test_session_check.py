import json
import subprocess
import sys


def test_deadline_with_departure_seconds():
    from autolink.session_check import validate

    option = {
        "id": "A",
        "station": "A",
        "drive_seconds": 59,
        "extra_seconds": 0,
        "arrival": "2026-12-16T19:00:00+08:00",
        "slack_seconds": 0,
        "feasible": True,
    }
    row = {
        "revision": 2,
        "mode": "live",
        "status": "recommended",
        "best_id": "A",
        "options": [option],
        "excluded": [],
        "direct_seconds": 59,
        "map_calls": 2,
        "coverage": {
            "total": 1,
            "failed": 0,
            "succeeded": 1,
            "routes": [{"id": "A", "ok": True}],
        },
        "departure": "2026-12-16T18:59:01+08:00",
        "intent": {
            "destination": "北京南站",
            "stop": "fast_charge",
            "max_extra_minutes": 10,
            "charge_minutes": None,
            "pickup_minutes": None,
            "deadline": "19:00",
        },
    }
    assert not validate("context", 2, row, {}, True)
    option["slack_seconds"] = 1
    assert "deadline" in validate("context", 2, row, {}, True)


def test_acceptance_replay(tmp_path):
    path = tmp_path / "runs.json"
    run = subprocess.run(
        [sys.executable, "-m", "autolink.session_check", "--output", str(path)],
        capture_output=True,
        encoding="utf8",
        check=False,
    )
    assert run.returncode == 0, run.stderr
    raw = path.read_text(encoding="utf8")
    rows = json.loads(raw)["rows"]
    assert len(rows) == 14 and all(r["passed"] for r in rows)
    from autolink.session_check import validate

    invalid = next(r for r in rows if r["case"] == "deadline")
    invalid["intent"]["stop"] = "none"
    assert "retained" in validate("deadline", 1, invalid, {}, False)
    assert "session_id" not in raw and "location" not in raw
    assert any(r["status"] == "no_feasible" for r in rows)
    assert any(r["status"] == "unavailable" for r in rows)


def test_cli_demo():
    run = subprocess.run(
        [sys.executable, "-m", "autolink.chat", "--demo"],
        capture_output=True,
        encoding="utf8",
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert (
        "18:59:00" in run.stdout
        and "no_feasible" in run.stdout
        and "recommended" in run.stdout
    )
