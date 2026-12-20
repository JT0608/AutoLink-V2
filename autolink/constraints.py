import re

DIGITS = "零一二三四五六七八九"
LIMIT = re.compile(
    r"(?:绕[行路]?|多开|不超过|最多增加)\s*([0-9零〇一二两三四五六七八九十百]+)\s*分钟"
)


def minutes(word: str) -> int | None:
    if word.isdecimal():
        return int(word)
    word = word.replace("两", "二").replace("〇", "零")
    if word == "零":
        return 0
    match = re.fullmatch(
        r"(?:([一二三四五六七八九])百)?(零)?(?:([一二三四五六七八九]?)十)?([一二三四五六七八九])?",
        word,
    )
    if not match:
        return None
    hundreds, zero, tens, units = match.groups()
    if zero and not (hundreds and units and tens is None):
        return None
    if hundreds and (tens == "" or (units and tens is None and not zero)):
        return None
    return (
        DIGITS.index(hundreds or "零") * 100
        + (0 if tens is None else DIGITS.index(tens or "一") * 10)
        + DIGITS.index(units or "零")
    )


def inconsistent_limit(text, limit):
    for token in LIMIT.findall(text):
        value = minutes(token)
        if value is None or value != limit:
            return True
    return False


def scope_message(text):
    if re.search("预订|预约|支付|付款|扣款", text):
        return "目前只提供路线查询，无法预约充电桩或支付费用。要先查找沿途充电站吗？"
    if re.search("快递|然后|再去|先去|途经", text):
        return "暂不支持多站行程和到达时限。请先选择一个终点，途中可查一次充电。"
    if re.search("点前|之前|截止|准时", text):
        return "目前无法保证到达时限，可以先查询预计行车时间。"
    return "当前支持一个目的地及一次充电经停，请简化需求。"
