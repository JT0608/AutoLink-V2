"""Validate changes against the current utterance before merging session state."""

import re

from .domain import TripError

TASK = r"充电|快充|超充|充完电|补电|取件|取快递|拿快递|拿包裹|取包裹"
TASK_RE = re.compile(TASK)
SOFT = re.compile(r"优先|尽量|最好|倾向|偏好|希望|可以的话|能否|方便的话|更想|能先")
FREE = re.compile(
    r"顺序(?:不限|随意|无所谓|都行|不重要)|不分先后|先后不限|谁先都行|取消顺序限制"
    r"|(?:不用|无需|不再|不必)再?限制(?:先后)?顺序"
)
HARD = re.compile(r"必须|务必|一定要|只能先|非得|才(?:能|可以)")
CLEAR = r"(?:取消|解除|去掉|撤销|不再限制|不限(?:制)?|不用限制|无需限制|不设|清除|放开)"


def cleared(text, subject):
    return bool(
        re.search(
            rf"{CLEAR}(?:原来|之前|的|对|了)*{subject}|{subject}(?:的|时间|时长|限制|上限|分钟数|要求|了)*{CLEAR}",
            text,
        )
    )


def kind(word):
    return "charge" if "充" in word or "补电" in word else "pickup"


def sequence(text):
    """Return explicit hard order plus any softer preference."""
    free = bool(FREE.search(text))
    hard = set()
    prefer = None
    text = re.sub(r"(?<=后)[，,](?=再|才|接着)", "", text)
    for clause in re.split(r"[，,。；;！!]", text):
        matches = list(TASK_RE.finditer(clause))
        if not matches:
            continue
        if re.search(r"不要优先|不用优先|不必优先|不一定先|不能先|禁止先", clause):
            raise TripError("请确认经停顺序是否有限制。")
        soft = SOFT.search(clause)
        forced = HARD.search(clause)
        if soft and not forced:
            target = next((m for m in matches if m.start() >= soft.end()), matches[0])
            prefer = kind(target.group())
            continue
        if re.search(r"(?:不用|不必|不需要|不要|无需)先", clause):
            raise TripError("请确认经停顺序是否有限制。")
        first = matches[0]
        lead = clause[: first.start()]
        if "先" in lead or re.search("放在第一|排在第一|在前面", clause):
            hard.add(kind(first.group()))
        if len(matches) > 1 and kind(matches[1].group()) != kind(first.group()):
            middle = clause[first.end() : matches[1].start()]
            if "前" in middle:
                hard.add(kind(matches[1].group()))
            elif re.search("后|再|然后|才|接着", middle) or first.group() == "充完电":
                hard.add(kind(first.group()))
    if len(hard) > 1 or (free and hard):
        raise TripError("经停顺序有冲突，请确认先取件还是先充电。")
    return ("auto" if free else next(iter(hard)) + "_first" if hard else None), prefer


def normalize(previous, text, edit):
    old = previous.get("intent") or {}
    if edit.action in {"cancel", "unsupported", "unclear"}:
        return type(edit)(action=edit.action)
    out = edit.model_copy()
    if out.action == "direct":
        out.stop = None
        out.charge_minutes = None
        out.pickup = None
        out.pickup_minutes = None
        out.remove_pickup = False
    if out.clear_limit and not cleared(text, r"(?:绕行|绕路|多开|额外行车|绕行上限)"):
        out.clear_limit = False
    if out.clear_deadline and not cleared(
        text, r"(?:到达截止|到达时间|截止时间|到家时间|截止|时限)"
    ):
        out.clear_deadline = False
    if not re.search("绕|多开|额外行车|多花|增加|多走|上限", text):
        out.max_extra_minutes = None
    if not re.search(
        r"\d{1,2}[:：]\d{2}|[0-9一二三四五六七八九十两零]+[点时]|半夜|中午|午夜", text
    ):
        out.deadline = None
    pickup = (out.pickup or old.get("pickup")) and not out.remove_pickup
    charge = (out.stop or old.get("stop")) in ("charge", "fast_charge") or (
        out.stop is None and out.charge_minutes
    )
    if not (pickup and charge) or out.action == "direct":
        out.order = None
        if out.priority != "fastest":
            out.priority = None
        return out
    order, prefer = sequence(text)
    if order and order != "auto" and out.order not in (None, order):
        raise TripError("模型识别的先后顺序与输入不一致，请确认。")
    if prefer:
        out.priority = prefer
    elif out.priority in ("pickup", "charge") and not SOFT.search(text):
        out.priority = None
    if not order and not prefer and out.order and HARD.search(text):
        raise TripError("请明确必须先取件还是先充电。")
    out.order = order
    return out
