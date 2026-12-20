import asyncio
import json

import httpx
import pytest


def ask(handler, text="去北京南站，顺路找快充，最多绕10分钟"):
    from autolink.agent import plan
    from autolink.config import Settings

    config = Settings(mode="live", llm_key="llm-secret", amap_key="amap-secret")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await plan(text, config, client)

    return asyncio.run(run())


def call(name, **kwargs):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "abc-" + name,
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": json.dumps(kwargs),
                                },
                            }
                        ],
                    }
                }
            ]
        },
    )


def ok(**kwargs):
    return httpx.Response(200, json={"status": "1", "info": "OK", **kwargs})


def poi(id, name, location):
    return {"id": id, "name": name, "location": location}


def handler(req):
    if req.method == "POST":
        assert req.url.path.endswith("/chat/completions")
        assert req.headers["Authorization"] == "Bearer llm-secret"
        body = json.loads(req.content)
        assert req.url.host == "api.deepseek.com"
        assert body["thinking"] == {"type": "disabled"}
        assert "amap-secret" not in str(body)
        if body["messages"][-1]["role"] == "user":
            return call(
                "resolve_trip",
                destination="北京南站",
                stop="fast_charge",
                max_extra_minutes=10,
            )
        feedback = body["messages"][-1]
        assert feedback["role"] == "tool"
        assert feedback["tool_call_id"] == "abc-resolve_trip"
        assert json.loads(feedback["content"])["direct_seconds"] == 1500
        return call("compare_stations", area="midpoint")
    assert req.url.host == "restapi.amap.com"
    p = req.url.params
    assert p["key"] == "amap-secret"
    match req.url.path:
        case "/v3/place/text":
            assert p["keywords"] == "北京南站"
            return ok(pois=[poi("D", "北京南站", "116.38,39.87")])
        case "/v3/place/around":
            return ok(
                pois=[
                    poi("A", "快充A", "116.42,39.9"),
                    poi("B", "快充B", "116.43,39.91"),
                    poi("B", "快充B", "116.43,39.91"),
                ]
            )
        case "/v3/direction/driving":
            assert p["destination"] == "116.38,39.87"
            seconds = {None: 1500, "116.42,39.9": 2101, "116.43,39.91": 2100}[
                p.get("waypoints")
            ]
            return ok(route={"paths": [{"duration": str(seconds)}]})
    raise AssertionError(req.url.path)


def test_live_wire_boundary_no_rounding():
    result = ask(handler)
    assert result.mode == "live" and result.best_id == "B"
    assert len(result.options) == 2
    assert result.options[0].extra_seconds == 600
    assert not result.options[1].feasible
    assert result.destination.id == "D"
    assert result.map_calls == 5
    assert "secret" not in result.model_dump_json()


def test_no_fabricated_destination():
    def bad(req):
        if req.method == "POST":
            return call("resolve_trip", destination="西山公园", stop="none")
        raise AssertionError("unrequested destination")

    assert ask(bad).status == "clarify"


def test_direct_trip_skips_stations():
    def direct(req):
        if req.method == "POST":
            return call("resolve_trip", destination="北京南站", stop="none")
        assert "around" not in req.url.path
        return handler(req)

    result = ask(direct, "去北京南站，不用充电")
    assert result.direct_seconds == 1500 and not result.options
    assert result.status == "direct"


@pytest.mark.parametrize("kind", ["malformed", "invented", "payment", "no_tools"])
def test_reject_untrusted_model_output(kind):
    def bad(req):
        assert req.method == "POST"
        if kind == "payment":
            return call("payment", amount=1)
        if kind == "malformed":
            return httpx.Response(200, json={"choices": []})
        if kind == "no_tools":
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "已支付"}}]}
            )
        return call(
            "resolve_trip", destination="北京南站", stop="fast_charge", drive_seconds=15
        )

    result = ask(bad)
    assert result.status == "unavailable" and result.map_calls == 0
    assert "已支付" not in result.message


def ask_unconfigured(config):
    from autolink.agent import plan

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await plan("回家", config, client)

    return asyncio.run(run())


def test_missing_credentials_do_not_use_replay():
    from autolink.config import Settings

    result = ask_unconfigured(Settings(mode="live"))
    assert result.mode == "live" and result.status == "unavailable"
    assert "LLM_API_KEY" in result.message and "AMAP_API_KEY" in result.message


def test_bad_map_key_redacted():
    def fail(req):
        if req.method == "POST":
            return handler(req)
        return httpx.Response(
            200, json={"status": "0", "info": "amap-secret", "infocode": "10001"}
        )

    result = ask(fail)
    assert result.status == "unavailable" and "10001" in result.message
    assert "secret" not in result.model_dump_json()


def test_missing_route_never_counts_as_zero():
    def missing(req):
        if "waypoints" in req.url.params:
            return ok(route={"paths": []})
        if req.method == "POST" and "abc-compare_stations" in req.content.decode():
            obs = json.loads(json.loads(req.content)["messages"][-1]["content"])
            assert obs["no_routes"] is True
            return call("compare_stations", area="destination")
        return handler(req)

    result = ask(missing)
    assert result.status == "unavailable" and not result.options


def test_recover_from_empty():
    def retry(req):
        if req.method == "POST" and "abc-compare_stations" in req.content.decode():
            return call("compare_stations", area="origin")
        if (
            req.url.path.endswith("around")
            and req.url.params["location"] == "116.430000,39.933000"
        ):
            return ok(pois=[])
        return handler(req)

    result = ask(retry)
    assert result.best_id == "B" and result.model_calls == 3


@pytest.mark.parametrize(
    ("text", "stop"),
    [
        ("去北京南站，不用充电", "charge"),
        ("去北京南站，顺路找快充", "none"),
        ("去北京南站，顺路找快充", "charge"),
        ("去北京南站，顺路找快充，最多绕10分钟", "fast_charge"),
    ],
)
def test_contradictory_tool_calls_need_clarification(text, stop):
    def wrong(req):
        if req.method == "POST":
            return call("resolve_trip", destination="北京南站", stop=stop)
        return handler(req)

    result = ask(wrong, text)
    assert result.status == "clarify"
    assert result.map_calls == 0


def test_ambiguous_poi_requires_clarification():
    def ambiguous(req):
        if req.url.path.endswith("/text"):
            return ok(
                pois=[
                    poi("east", "北京南站东门", "116.39,39.87"),
                    poi("west", "北京南站西门", "116.37,39.87"),
                ]
            )
        return handler(req)

    assert ask(ambiguous).status == "clarify"


def test_invalid_api_key_is_not_reflected():
    from autolink.config import Settings

    config = Settings(mode="live", llm_key="private\napi", amap_key="foo")
    result = ask_unconfigured(config)
    assert result.status == "unavailable"
    assert "private" not in result.model_dump_json()
