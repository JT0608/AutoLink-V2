"""Only this module may contact a remote service, at a single fixed endpoint."""

import hashlib
import json
import os
from pathlib import Path
from time import perf_counter

import httpx
from dotenv import dotenv_values
from pydantic import ValidationError

from ..model import usage
from ..revision import PROMPT, Edit
from .cases import START, previous
from .world import snapshot

URL = "https://api.deepseek.com/chat/completions"


def credentials():
    # No load_settings: never use the project map key or a custom API host.
    file = dotenv_values(
        Path(__file__).resolve().parents[2] / ".env", interpolate=False
    )
    key = os.getenv("LLM_API_KEY") or file.get("LLM_API_KEY")
    model = os.getenv("LLM_MODEL") or file.get("LLM_MODEL") or "deepseek-flash"
    if not key or not key.isascii() or any(x.isspace() for x in key):
        raise SystemExit("缺少有效的 LLM_API_KEY")
    return key, model


def baseline_request(case, model):
    prev = previous(case)
    query = {
        "context": {k: prev.get(k) for k in ("intent", "message", "options")},
        "input": case["text"],
        "departure": START,
        "map": snapshot(case["world"]),
    }
    spec = PROMPT.replace("每次只能调用一次 revise。", "只输出 JSON，不调用工具。")
    spec += """
请直接完成规划，返回 {"edit":本句变更对象,"status":结果,"route":路线代码或null}。edit 遵守下方字段规范。
map.seconds 是行车秒数。D 直达，P 取件，A、B 是两个汽车快充站，也可普通充电。组合代码按经过顺序。终点不写进路线代码。
额外行车相对 D，截止时间按今天 HH:MM:00 且计入所有停留。无截止时未指定停留算零。
优先满足硬约束，再看偏好，再选行车时间最短。选中或排除的站点按上轮序号处理。
可行则 status 为 direct 或 recommended，route 填路线代码。其它状态 route 为 null。
目的地缺失、取件点不具体、有截止却缺时长、超出能力、指代不明用 clarify。取消整个行程用 cancelled。
no_stations 表示 no_candidates；全部不满足用 no_feasible；unresolved 表示缺失站点，部分缺失且无可行解用 partial，全部查询失败用 unavailable。
"""
    return {
        "model": model,
        "temperature": 0,
        "thinking": {"type": "disabled"},
        "messages": [
            {
                "role": "system",
                "content": spec
                + json.dumps(Edit.model_json_schema(), ensure_ascii=False),
            },
            {"role": "user", "content": json.dumps(query, ensure_ascii=False)},
        ],
    }


class ProtocolError(ValueError):
    """Only fixed diagnostic codes are persisted."""


def decode(data, kind):
    message = data["choices"][0]["message"]
    if kind == "fc":
        calls = message.get("tool_calls") if isinstance(message, dict) else None
        if not isinstance(calls, list) or len(calls) != 1:
            raise ProtocolError("tool_count")
        [call] = calls
        if (
            call["type"] != "function"
            or call["function"]["name"] != "revise"
            or not isinstance(call["id"], str)
        ):
            raise ProtocolError("tool_name")
        edit = json.loads(call["function"]["arguments"])
        output = {}
    else:
        obj = json.loads(message["content"])
        edit = obj["edit"]
        if obj["status"] not in (
            "recommended",
            "direct",
            "clarify",
            "partial",
            "no_feasible",
            "unavailable",
            "cancelled",
            "no_candidates",
        ):
            raise ProtocolError("invalid_status")
        route = obj["route"]
        if route not in (None, "D", "P", "A", "B", "PA", "PB", "AP", "BP"):
            raise ProtocolError("invalid_route")
        output = {"status": obj["status"], "route": route}
    output["edit"] = Edit.model_validate(edit).model_dump(exclude_defaults=True)
    return output


async def fetch(client, key, folder, kind, case_id, payload, replay=False):
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    path = folder / (case_id + "-" + kind + ".json")
    if path.exists():
        row = json.loads(path.read_text(encoding="utf8"))
        if row["digest"] != digest:
            raise SystemExit("评测输入变更，拒绝混用旧回执")
        return row
    if replay:
        raise SystemExit("缺少回执，仅回放模式禁止联网")
    marker = folder / (case_id + "-" + kind + ".sent")
    try:
        marker.touch(exist_ok=False)
    except FileExistsError:
        raise SystemExit("上次请求状态未知，停止以免重复扣费") from None
    start = perf_counter()
    try:
        res = await client.post(
            URL,
            json=payload,
            headers={"Authorization": "Bearer " + key},
            follow_redirects=False,
        )
        if res.status_code != 200:
            raise SystemExit(f"DeepSeek HTTP {res.status_code}，已停止，保留发送记录")
        data = res.json()
    except (httpx.HTTPError, ValueError):
        raise SystemExit("DeepSeek 连接或响应异常，已停止，未重试") from None
    row = {
        "digest": digest,
        "ms": round((perf_counter() - start) * 1000),
        "usage": usage(data),
    }
    try:
        row.update(decode(data, kind))
    except (TypeError, ValueError, KeyError, IndexError) as exc:
        reason = "response_structure"
        if isinstance(exc, ProtocolError):
            reason = str(exc)
        elif isinstance(exc, json.JSONDecodeError):
            reason = "json_syntax"
        elif isinstance(exc, ValidationError):
            reason = "edit_schema"
        row.update(error="invalid_output", reason=reason, edit=None)
    with path.open("x", encoding="utf8") as f:
        json.dump(row, f, ensure_ascii=False)
    return row
