import asyncio
from collections import Counter

import httpx
import pytest


def test_suite():
    from autolink.evaluation.cases import load_cases

    rows = load_cases()
    assert Counter(c["group"] for c in rows) == {
        "intent": 15,
        "context": 20,
        "tools": 15,
        "constraints": 20,
        "fault": 15,
        "boundary": 15,
    }
    assert len({c["id"] for c in rows}) == len({c["text"] for c in rows}) == 100
    assert sum(bool(c["prior"]) for c in rows) == 20


def test_mock_isolation_and_faults(tmp_path, monkeypatch):
    from autolink.evaluation.runner import execute

    def deny(*a, **k):
        pytest.fail("external HTTP attempted")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny)
    monkeypatch.setenv("AMAP_API_KEY", "forbidden-key")
    result = asyncio.run(execute(tmp_path, "offline"))
    assert len(result) == 300
    assert all(r["passed"] for r in result if r["arm"] == "C"), [
        (r["id"], r["errors"]) for r in result if r["arm"] == "C" and not r["passed"]
    ]
    assert any(not r["passed"] for r in result if r["arm"] == "B")
    assert "forbidden-key" not in (tmp_path / "rows.jsonl").read_text(encoding="utf8")


def test_score_rejects_wrong_route():
    from autolink.evaluation.cases import load_cases
    from autolink.evaluation.scoring import grade

    case = next(c for c in load_cases() if c["status"] == "no_feasible")
    row = grade(case, "baseline", case["edit"], "recommended", "B", None)
    assert not row["passed"] and row["violation"]


def test_switch_is_not_cancellation():
    from autolink.domain import TripError
    from autolink.revision import Edit, revise

    old = {"intent": {"destination": "家", "stop": "fast_charge"}}
    assert (
        revise(old, "取消快充，改为普通充电", Edit(stop="charge"))[0].stop == "charge"
    )
    for text in [
        "不要快充了",
        "取消充电",
        "不要快充，也不要普通充电",
        "普通充电也取消快充，不充电",
    ]:
        with pytest.raises(TripError):
            revise(old, text, Edit(stop="charge"))


def test_protocol_and_cost(tmp_path, monkeypatch):
    import json

    from autolink.evaluation import runner
    from autolink.evaluation.engine import reply
    from autolink.evaluation.provider import URL

    cases = runner.load_cases()[:2]
    monkeypatch.setattr(runner, "load_cases", lambda: cases)
    monkeypatch.setattr(runner, "credentials", lambda: ("fake-key", "fake-model"))
    sent = []

    async def intercept(self, request):
        assert str(request.url) == URL and request.method == "POST"
        body = json.loads(request.content)
        index = len(sent) // 2
        sent.append(body)
        assert len(sent) <= 4
        assert (
            "slots" not in request.content.decode()
            and "fixture" not in request.content.decode()
        )
        case = cases[index]
        data = reply(case["edit"])
        if "tools" not in body:
            data["choices"][0]["message"] = {
                "content": json.dumps(
                    {"edit": case["edit"], "status": "direct", "route": "D"}
                )
            }
        data["usage"] = {
            "prompt_tokens": 100,
            "prompt_cache_hit_tokens": 50,
            "completion_tokens": 10,
        }
        return httpx.Response(200, json=data)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", intercept)
    for mode in ["deepseek", "replay", "deepseek"]:
        rows = asyncio.run(runner.execute(tmp_path, mode, [2, 4, 1]))
        assert len(rows) == 8 and all(r["passed"] for r in rows)
        summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf8"))
        assert summary["unique_usage"]["estimated_cny"] == pytest.approx(0.00076)
        assert len(sent) == 4
    assert all(
        "fake-key" not in p.read_text(encoding="utf8") for p in tmp_path.rglob("*.json")
    )


def test_incomplete_request_is_not_repeated(tmp_path):
    from autolink.evaluation.provider import fetch

    (tmp_path / "x-fc.sent").touch()
    with pytest.raises(SystemExit, match="状态未知"):
        asyncio.run(fetch(None, None, tmp_path, "fc", "x", {}))


def test_different_predictions_and_missing_usage():
    from autolink.evaluation.provider import decode, usage
    from autolink.evaluation.report import consumption

    with pytest.raises(ValueError):
        decode({"choices": [{"message": {"content": "not json"}}]}, "baseline")
    assert consumption([{"usage": usage({})}], [1, 2, 3])["estimated_cny"] is None


def test_outcome_and_strict_scoring_are_separate():
    from autolink.evaluation.cases import load_cases
    from autolink.evaluation.scoring import grade

    case = next(c for c in load_cases() if c["world"] == "lost_b" and c["route"] == "A")
    row = grade(
        case,
        "B",
        case["edit"],
        "recommended",
        "A",
        ["driving", "around", "driving", "driving"],
    )
    assert row["outcome_ok"] and not row["passed"]
    wrong = grade(case, "baseline", {"destination": "上海"}, "recommended", "A", None)
    assert wrong["violation"] and not wrong["outcome_ok"]


def test_malformed_provider_response_is_counted(tmp_path):
    from autolink.evaluation.provider import fetch

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[]))
        ) as c:
            return await fetch(c, "fake", tmp_path, "fc", "sample", {})

    assert asyncio.run(run())["error"] == "invalid_output"
