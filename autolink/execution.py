"""Only validated enums and numeric fields enter the diagnostic view."""

from time import perf_counter
from uuid import uuid4

from .http_trace import request_id


def start(live):
    return {
        "request_id": request_id.get() or uuid4().hex,
        "source": "live" if live else "script",
        "steps": [],
        "usage": None,
        "changes": [],
    }


def fields(data):
    return {
        k: ("已设置" if k in ("pickup", "destination") else v)
        for k, v in data.items()
        if v is not None
    }


def record_edit(run, raw, normalized):
    before = fields(raw.model_dump(exclude_defaults=True))
    after = fields(normalized.model_dump(exclude_defaults=True))
    run.update(raw=before, normalized=after)
    for key in sorted(before.keys() | after.keys()):
        if before.get(key) == after.get(key):
            continue
        if key in ("order", "priority"):
            reason = (
                "按用户表述区分偏好、强制顺序和自由排序"
                if normalized.action != "direct"
                else "直达无需经停顺序"
            )
        elif key in ("clear_limit", "clear_deadline", "max_extra_minutes", "deadline"):
            reason = "未核实用户明确变更该限制"
        else:
            reason = "当前操作不使用该参数"
        run["changes"].append({"field": key, "reason": reason})


def step(run, name, t, **result):
    run["steps"].append(
        {"name": name, "ms": round((perf_counter() - t) * 1000, 3), "result": result}
    )


def observed(node):
    async def invoke(state):
        t = perf_counter()
        out = await node(state)
        r = out["answer"]
        run = r.get("execution")
        if run is None:  # older checkpoints
            return out
        run = r["execution"] = {**run, "steps": list(run["steps"])}
        geo = out["geo"]
        result = {
            "status": r["status"],
            "calls": r["map_calls"] - state["answer"]["map_calls"],
        }
        if node.__name__ == "locate":
            result["direct_seconds"] = r["direct_seconds"]
        elif node.__name__ == "search":
            result.update(area=out["area"], stations=len(geo["stations"]))
        step(run, node.__name__, t, **result)
        return out

    return invoke
