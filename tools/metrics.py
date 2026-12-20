"""Read only historical scores. Export a projection without prompts or responses."""

import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "docs" / "scores.csv"
SOURCES = {
    "p4": "phase4_deepseek",
    "replay": "phase45_replay",
    "probe": "phase45_probe",
}
FLAGS = ["passed", "outcome_ok", "tool_ok", "violation", "post_passed", "recovery"]
HEADER = ["set", "arm", "id", "status", "route", *FLAGS]
EXPECTED = {
    "baseline": (99, 49, 54, None, 25, 81, None, 0, 5),
    "A": (99, 72, 85, 84, 6, 66, None, 0, 5),
    "B": (99, 75, 87, 87, 6, 68, None, 2, 5),
    "C": (99, 89, 98, 96, 0, 62, None, 5, 5),
    "replay": (99, 89, 99, 99, 0, 63, 99, 5, 5),
    "probe": (8, 3, 8, 8, 0, 6, 8, 0, 0),
    "probe-no07": (7, 2, 7, 7, 0, 5, 7, 0, 0),
}


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


def project():
    for tag, folder in SOURCES.items():
        for row in read(ROOT / "reports" / folder / "rows.jsonl"):
            if row["split"] == "regression":
                if row["id"] != "context-08":
                    raise ValueError("unexpected excluded case")
                continue
            yield [
                tag,
                row["arm"],
                row["id"],
                row["status"],
                row["route"] or "",
                *["" if row.get(k) is None else str(int(row[k])) for k in FLAGS],
            ]


def metrics(rows):
    def count(key):
        return sum(r[key] == "1" for r in rows) if any(r[key] for r in rows) else None

    return (
        len(rows),
        count("passed"),
        count("outcome_ok"),
        count("tool_ok"),
        count("violation"),
        sum(r["status"] in ("direct", "recommended") for r in rows),
        count("post_passed"),
        sum(r["recovery"] == r["passed"] == "1" for r in rows),
        count("recovery"),
    )


def verify(rows):
    root = ROOT / "autolink" / "evaluation"
    main = {r["id"] for r in read(root / "holdout.jsonl")} - {"context-08"}
    probes = {r["id"] for r in read(root / "probes.jsonl")}
    if len(rows) != 503:
        raise ValueError("expected 99 x 5 + 8")
    for key, want in EXPECTED.items():
        tag = "p4" if key in ("A", "B", "C", "baseline") else key.split("-")[0]
        subset = [
            r
            for r in rows
            if r["set"] == tag and r["arm"] == (key if tag == "p4" else "C")
        ]
        ids = probes if tag == "probe" else main
        if key == "probe-no07":
            subset = [r for r in subset if r["id"] != "probe-07"]
            ids = ids - {"probe-07"}
        actual = metrics(subset)
        if actual != want or {r["id"] for r in subset} != ids:
            raise ValueError(f"{key}: {actual} or case IDs differ from the report")
        print(key, actual)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--export",
        action="store_true",
        help="regenerate CSV from private local reports",
    )
    parser.add_argument(
        "--compare", action="store_true", help="compare with local originals"
    )
    args = parser.parse_args()
    if args.export:
        exported = list(project())
        verify([dict(zip(HEADER, r, strict=True)) for r in exported])
        with FILE.open("w", encoding="utf8", newline="") as f:
            csv.writer(f, lineterminator="\n").writerows([HEADER, *exported])
    with FILE.open(encoding="utf8", newline="") as f:
        rows = list(csv.DictReader(f))
    if args.compare and [list(r.values()) for r in rows] != list(project()):
        raise SystemExit("local report mismatch")
    verify(rows)
