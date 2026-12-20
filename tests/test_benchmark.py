import asyncio
import json
from types import SimpleNamespace

from autolink.benchmark import accepted, run
from autolink.domain import Option, Result, Trip


def test_replay_benchmark(tmp_path):
    path = tmp_path / "data.json"
    asyncio.run(run(SimpleNamespace(live=False, repeat=1, output=path, special=False)))
    data = json.loads(path.read_text(encoding="utf8"))
    assert len(data["rows"]) == 6
    assert all(i["passed"] for i in data["rows"])
    assert all(
        "warnings" in i and len(i["calls"]) == i["map_calls"] for i in data["rows"]
    )
    assert "location" not in path.read_text(encoding="utf8")


def test_valid_no_feasible_is_not_a_failure():
    result = Result(
        mode="live",
        status="no_feasible",
        direct_seconds=1000,
        trip=Trip(destination="家", stop="fast_charge", max_extra_minutes=10),
        options=[
            Option(
                id="a",
                name="汽车快充站",
                drive_seconds=1601,
                extra_seconds=601,
                feasible=False,
            )
        ],
    )
    assert not accepted("A", result)
    result.coverage = {
        "total": 1,
        "succeeded": 1,
        "failed": 0,
        "routes": [{"id": "a", "ok": True}],
    }
    assert accepted("A", result)
    result.options[0].drive_seconds = 1600
    assert not accepted("A", result)
