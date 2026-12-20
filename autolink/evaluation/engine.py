"""Exercise production parsing, graph nodes and scoring against an in-memory transport."""

import json
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
from langgraph.checkpoint.memory import InMemorySaver

from ..config import Settings
from ..domain import Place, Result
from ..itinerary import evaluate
from ..revision import Intent, parse_edit
from ..sessions import Message, Sessions
from .cases import START, previous
from .world import LocalWorld

# Live protocol shape with dummy credentials only. This client never has network access.
LOCAL = Settings(mode="live", llm_key="fixture", amap_key="fixture")


def reply(edit):
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "local",
                            "type": "function",
                            "function": {
                                "name": "revise",
                                "arguments": json.dumps(edit, ensure_ascii=False),
                            },
                        }
                    ],
                }
            }
        ]
    }


async def tool_request(case, model):
    payload = {}

    def capture(req):
        payload.update(json.loads(req.content))
        return httpx.Response(200, json=reply({}))

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        await parse_edit(
            client,
            LOCAL.model_copy(update={"model": model}),
            Result(mode="live"),
            case["text"],
            previous(case),
        )
    return payload


class NoDelay:
    async def wait(self):
        return


class Experiment(Sessions):
    async def interpret(self, state):
        result = await super().interpret(state)
        result["answer"]["departure"] = START
        return result

    @asynccontextmanager
    async def maps(self, state, r):
        async with super().maps(state, r) as service:
            service.pacer = NoDelay()
            yield service


class Basic(Experiment):
    """Reduced policy: fastest within the detour cap, no deadline/priority filter or completeness gate."""

    async def calculate(self, state):
        geo = state["geo"]
        r = state["answer"].copy()
        r["trace"] = [*r["trace"], "route_options", "detour_only"]
        intent = Intent.model_validate(
            {**r["intent"], "deadline": None, "priority": None}
        )
        async with self.maps(state, r) as maps:
            options = await evaluate(
                maps,
                Place(**geo["origin"]),
                Place(**geo["destination"]),
                Place(**geo["pickup"]) if "pickup" in geo else None,
                [Place(**p) for p in geo["stations"]],
                intent,
                r,
            )
            for opt in options:
                opt.pop("_via")
            r["options"] = options
            choices = [
                o for o in options if not r["selected"] or o["id"] == r["selected"]
            ]
            if not choices:
                r["status"] = "clarify"
            elif not choices[0]["feasible"]:
                r["status"] = (
                    "clarify" if any(o["feasible"] for o in options) else "no_feasible"
                )
            elif not choices[0]["stops"]:
                r["status"] = "direct"
            else:
                r.update(status="recommended", best_id=choices[0]["id"])
        return {"answer": r}


async def linear(service, state):
    for name in ["interpret", "locate", "search", "calculate"]:
        if name == "search" and state["answer"]["intent"]["stop"] not in {
            "charge",
            "fast_charge",
        }:
            continue
        state.update(await getattr(service, name)(state))
        r = state["answer"]
        if r["status"] != "planning":
            break
        if name == "search" and not state["geo"]["stations"]:
            r["status"] = "no_candidates"
            break
    return r


def route_code(r):
    if r["status"] == "direct":
        return "D"
    if r["status"] != "recommended":
        return None
    o = next(x for x in r["options"] if x["id"] == r["best_id"])
    return "".join(o["id"] if stop == o["station"] else "P" for stop in o["stops"])


async def run_arm(case, arm, model_reply):
    world = LocalWorld(case["world"], model_reply, arm == "C")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(world), trust_env=False
    ) as client:
        cls = Experiment if arm == "C" else Basic
        service = cls(LOCAL, client, None, InMemorySaver())
        sid = uuid4().hex
        prior = previous(case)
        if arm == "A":
            r = await linear(
                service,
                {
                    "request": {
                        "text": case["text"],
                        "event": "normal",
                        "session_id": sid,
                        "revision": prior.get("revision"),
                    },
                    "answer": prior,
                },
            )
        else:
            if prior:
                await service.graph.aupdate_state(
                    service.key(sid), {"answer": prior}, as_node="calculate"
                )
            r = await service.send(
                Message(
                    text=case["text"],
                    session_id=sid if prior else None,
                    revision=prior.get("revision"),
                )
            )
        return r, route_code(r), world.trace
