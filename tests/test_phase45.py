import asyncio

import pytest

from autolink.domain import TripError
from autolink.revision import Edit, revise


def test_preference_from_cached_failure():
    from autolink.evaluation.cases import load_cases
    from autolink.evaluation.engine import reply, run_arm

    case = next(c for c in load_cases() if c["id"] == "constraints-18")
    raw = {**case["edit"], "order": "charge_first"}
    answer, route, _ = asyncio.run(run_arm(case, "C", reply(raw)))
    assert route == "PB" and answer["coverage"]["total"] == 4
    assert answer["intent"]["priority"] == "charge" and not answer["intent"]["order"]


@pytest.mark.parametrize(
    "text,order",
    [
        ("优先充电", None),
        ("尽量先充电再取件", None),
        ("最好先去充电", None),
        ("必须先充电再取件", "charge_first"),
        ("先充电再取件", "charge_first"),
        ("充完电后才能取件", "charge_first"),
        ("充电和取件都要", None),
        ("充电后，再取快递", "charge_first"),
        ("顺序随意，优先充电", "auto"),
    ],
)
def test_order(text, order):
    before = {"intent": {"pickup": "西单", "destination": "家", "stop": "charge"}}
    result, *_ = revise(before, text, Edit(order="charge_first", priority="charge"))
    assert result.order == order


def test_keep_previous_constraints():
    old = {
        "intent": {
            "pickup": "西单",
            "destination": "家",
            "stop": "charge",
            "order": "pickup_first",
            "max_extra_minutes": 6,
            "deadline": "20:00",
        }
    }
    r, *_ = revise(
        old,
        "停留不限时，优先充电",
        Edit(
            order="charge_first",
            priority="charge",
            clear_limit=True,
            clear_deadline=True,
        ),
    )
    assert (r.order, r.max_extra_minutes, r.deadline) == ("pickup_first", 6, "20:00")
    r, *_ = revise(
        old,
        "不限制绕行时间，取消到达截止时间",
        Edit(clear_limit=True, clear_deadline=True),
    )
    assert r.deadline is None and r.max_extra_minutes is None
    with pytest.raises(TripError):
        revise(old, "必须先取件再充电", Edit(order="charge_first"))


def test_keep_fastest():
    r, *_ = revise(
        {},
        "回家途中充电，尽快到",
        Edit(destination="家", stop="charge", priority="fastest"),
    )
    assert r.priority == "fastest"


def test_invalid_priority_and_invented_time():
    old = {"intent": {"pickup": "西单", "destination": "家", "stop": "charge"}}
    with pytest.raises(TripError):
        revise(old, "不能先充电", Edit(order="charge_first"))
    r, *_ = revise(
        old,
        "终点改成北京站",
        Edit(destination="北京站", deadline="19:00", max_extra_minutes=1),
    )
    assert r.deadline is None and r.max_extra_minutes is None


def test_probe_reuses_receipts(tmp_path, monkeypatch):
    import json

    import httpx

    from autolink.evaluation import phase45
    from autolink.evaluation.engine import reply
    from autolink.evaluation.provider import URL

    sent = []
    cases = phase45.read(phase45.ROOT / "probes.jsonl")
    monkeypatch.setattr(phase45, "credentials", lambda: ("dummy", "mock"))

    async def intercept(self, req):
        assert str(req.url) == URL and req.method == "POST"
        case = cases[len(sent)]
        sent.append(1)
        q = json.loads(json.loads(req.content)["messages"][1]["content"])
        assert set(q) == {"context", "input"} and q["input"] == case["text"]
        return httpx.Response(200, json=reply(case["edit"]))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", intercept)
    for _ in range(2):
        rows = asyncio.run(phase45.probes(tmp_path, True))
        assert len(sent) == 8 and all(r["passed"] for r in rows)


@pytest.mark.parametrize(
    "body,code",
    [
        ({"content": "invalid"}, "json_syntax"),
        ({"tool_calls": []}, "tool_count"),
        (
            {
                "tool_calls": [
                    {"type": "function", "id": "a", "function": {"name": "other"}}
                ]
            },
            "tool_name",
        ),
        (
            {
                "tool_calls": [
                    {
                        "type": "function",
                        "id": "a",
                        "function": {
                            "name": "revise",
                            "arguments": '{"charge_minutes":-1}',
                        },
                    }
                ]
            },
            "edit_schema",
        ),
    ],
)
def test_safe_failure_details(tmp_path, body, code):
    import httpx

    from autolink.evaluation.provider import fetch

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={"choices": [{"message": body}]})
            )
        ) as client:
            return await fetch(
                client,
                "dummy",
                tmp_path,
                "fc" if "tool_calls" in body else "baseline",
                "probe",
                {},
            )

    assert asyncio.run(run())["reason"] == code


def test_small_suite(tmp_path, monkeypatch):
    import httpx

    from autolink.evaluation.phase45 import probes

    def deny(*args, **kwargs):
        pytest.fail("unexpected network")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny)
    rows = asyncio.run(probes(tmp_path, False))
    assert len(rows) == 8 and all(x["outcome_ok"] and x["tool_ok"] for x in rows), [
        (x["id"], x["errors"]) for x in rows
    ]
    assert not list(tmp_path.glob("*.sent"))
