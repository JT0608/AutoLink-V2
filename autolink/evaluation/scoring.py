"""Frozen labels drive scoring. Model output does not act as the judge."""

from datetime import datetime

from ..revision import Edit
from .cases import START, previous
from .world import TRANSIENT, durations


def compact(d):
    return {
        k: v
        for k, v in d.items()
        if v is not None
        and not (isinstance(v, bool) and not v)
        and not (k == "action" and v == "update")
    }


def intent(d):
    if d is None:
        return None
    if d.get("action", "update") != "update":
        return d["action"]
    for key in ["select", "reject", "remove_pickup", "clear_limit", "clear_deadline"]:
        if d.get(key):
            return key
    return sorted(
        k
        for k in compact(d)
        if k
        in (
            "destination",
            "pickup",
            "stop",
            "order",
            "priority",
            "deadline",
            "max_extra_minutes",
            "charge_minutes",
            "pickup_minutes",
        )
    )


def check_chain(case, trace):
    slots = case["slots"]
    world = case["world"]
    if case["status"] in ("clarify", "cancelled"):
        return not trace
    paths = []
    if slots["destination"] != "家":
        paths.append("text")
    if slots.get("pickup"):
        paths.append("text")
    if world == "denied":
        return trace == ["text"]
    paths.append("driving")
    if world == "direct_timeout":
        return trace == paths + ["driving"]
    charge = slots.get("stop") in ("charge", "fast_charge")
    if charge:
        paths.append("around")
        if world in {"fallback", "empty"}:
            paths.append("around")
        if world == "empty":
            return trace == paths
    n = (
        (1 if case["edit"].get("reject") else 2)
        if charge
        else int(bool(slots.get("pickup")))
    )
    if (
        charge
        and slots.get("pickup")
        and slots.get("order") not in {"pickup_first", "charge_first"}
    ):
        n *= 2
    if world in TRANSIENT:
        n += 1
    if world in {"lost_a", "lost_b", "long_loss", "all_lost"}:
        n += 4 if world == "all_lost" else 2
    return trace == paths + ["driving"] * n


def violates(case, status, route):
    if status not in {"recommended", "direct"}:
        return False
    slots = case["slots"]
    times = durations(case["world"])
    if route not in times or case["status"] not in {"recommended", "direct"}:
        return True
    pickup = bool(slots.get("pickup"))
    charge = slots.get("stop") in {"charge", "fast_charge"}
    if pickup != ("P" in route) or charge != bool(set(route) & set("AB")):
        return True
    if (route == "D") != (status == "direct"):
        return True
    if slots.get("order") == "pickup_first" and not route.startswith("P"):
        return True
    if slots.get("order") == "charge_first" and not route.endswith("P"):
        return True
    if case["edit"].get("select") and route != case["route"]:
        return True
    if case["edit"].get("reject") and route != case["route"]:
        return True
    if (
        case["world"] == "lost_b"
        and "B" in route
        or case["world"] == "lost_a"
        and "A" in route
    ):
        return True
    if times[route] - times["D"] > 60 * slots.get("max_extra_minutes", 10000):
        return True
    if slots.get("deadline"):
        h, m = map(int, slots["deadline"].split(":"))
        start = datetime.fromisoformat(START)
        available = (start.replace(hour=h, minute=m) - start).total_seconds()
        return (
            times[route]
            + 60 * (slots.get("pickup_minutes", 0) + slots.get("charge_minutes", 0))
            > available
        )
    return False


def grade(case, arm, edit, status, route, trace, answer=None):
    expected = case["edit"]
    errors = []
    try:
        edit = compact(Edit.model_validate(edit).model_dump())
    except ValueError:
        edit = None
    action_ok = edit is not None and intent(edit) == intent(expected)
    args_ok = edit == compact(expected)
    if not action_ok:
        errors.append("intent")
    if not args_ok:
        errors.append("arguments")
    if status != case["status"]:
        errors.append("status")
    if route != case["route"]:
        errors.append("route")
    tools = None if arm == "baseline" else check_chain(case, trace or [])
    if tools is False:
        errors.append("tools")
    if answer is not None and compact(answer["intent"]) != compact(case["slots"]):
        errors.append("state")
    violation = violates(case, status, route)
    if status in {"direct", "recommended"}:
        actual = (
            answer["intent"]
            if answer is not None
            else {**previous(case).get("intent", {}), **(edit or {})}
        )
        for k in ("destination", "pickup", "charge_minutes", "pickup_minutes"):
            if case["slots"].get(k) is not None and case["slots"][k] != actual.get(k):
                violation = True
        if (
            case["slots"].get("stop") == "fast_charge"
            and actual.get("stop") != "fast_charge"
        ):
            violation = True
    if violation:
        errors.append("constraint")
    if status == "no_feasible" and answer and answer["coverage"]["failed"]:
        errors.append("incomplete")
    return {
        "split": "regression" if case["id"] == "context-08" else "evaluation",
        "id": case["id"],
        "group": case["group"],
        "world": case["world"],
        "arm": arm,
        "passed": not errors,
        "outcome_ok": status == case["status"]
        and route == case["route"]
        and not violation
        and edit is not None,
        "errors": errors,
        "intent_ok": action_ok,
        "args_ok": args_ok,
        "tool_ok": tools,
        "violation": violation,
        "status": status,
        "route": route,
        "expected_status": case["status"],
        "expected_route": case["route"],
        "argument_diff": [
            k
            for k in Edit.model_fields
            if (edit or {}).get(k) != compact(expected).get(k)
        ],
        "tools": trace,
        "recovery": case["world"] in TRANSIENT | {"fallback"},
    }
