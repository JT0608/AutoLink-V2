import json
from pathlib import Path

from ..revision import Edit, Intent

ROOT = Path(__file__).parent
PRIORS = json.loads((ROOT / "context.json").read_text(encoding="utf8"))
START = "2026-12-16T18:10:00+08:00"


def load_cases():
    rows = [
        json.loads(s)
        for s in (ROOT / "holdout.jsonl").read_text(encoding="utf8").splitlines()
    ]
    if len(rows) != 100 or len({c["id"] for c in rows}) != 100:
        raise ValueError("评测集缺失或编号重复")
    for c in rows:
        Edit.model_validate(c["edit"])
        Intent.model_validate(c["slots"])
        if c["prior"] and c["prior"] not in PRIORS:
            raise ValueError("未知上文")
    return rows


def previous(case):
    key = case["prior"]
    if not key:
        return {}
    options = (
        []
        if key == "missing"
        else [{"id": x, "station": "快充 " + x, "feasible": True} for x in "BA"]
    )
    return {
        "intent": Intent(**PRIORS[key]).model_dump(),
        "revision": 1,
        "message": "请提供目的地" if not options else "先前方案按 B、A 排列",
        "options": options,
        "selected": None,
        "excluded": [],
    }
