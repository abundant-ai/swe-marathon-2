#!/usr/bin/env python3
"""Writes tests/cua/sessions/*.toml and tests/cua/context.md, the rubric for the central CUA
runtime (cua-verify).

Inputs (all in scripts/cua/): rubric.json (22 criteria: label, steps, grading text, weight),
sessions.json (which criteria share one explorer session, and turn budgets) and
explorer_context.md (what the explorer and the judge are told about the two programs, the
evidence rules and how a criterion is graded; copied to tests/cua/context.md, which cua-verify
places before every session's description).

Each criterion becomes one three-level criterion (FAIL 0, PARTIAL 0.5, PASS 1) with its weight,
so cua-verify's weighted mean is the rubric's reward. The values make_models.py draws for a run
({L}, {W}, ... in rubric.json) become cua-verify placeholders ({P:L}, ...), filled from
params.json at run time.

    make_sessions.py                          the task's sessions (tests/cua/sessions)
    make_sessions.py --out DIR --only ID,...  one session per named criterion, for a debug run
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parents[1] / "tests" / "cua" / "sessions"
LEVELS = [
    "FAIL: the grading text's FAIL case, or any outcome that is neither its PASS nor its PARTIAL case.",
    "PARTIAL: exactly the PARTIAL case the grading text names.",
    "PASS: every condition the grading text requires for PASS is shown for the submission and "
    "matches the reference.",
]
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def toml_str(s: str) -> str:
    """A TOML multi-line basic string."""
    body = s.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    return f'"""\n{body.rstrip()}\n"""'


def params(text: str) -> str:
    return PLACEHOLDER.sub(lambda m: "{P:" + m.group(1) + "}", text)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--only", help="comma-separated criterion ids: one session each")
    args = ap.parse_args()
    rubric = json.loads((HERE / "rubric.json").read_text())
    cfg = json.loads((HERE / "sessions.json").read_text())
    context = (HERE / "explorer_context.md").read_text().rstrip()
    if PLACEHOLDER.search(context):
        raise SystemExit("explorer_context.md must not contain {name} placeholders")
    by_id = {c["id"]: c for c in rubric["criteria"]}
    ids = [i for g in cfg["groups"] for i in g]
    if sorted(ids) != sorted(by_id):
        raise SystemExit("sessions.json groups must name every rubric criterion exactly once")
    turns = cfg["turns"]
    groups = cfg["groups"]
    if args.only:
        ids = args.only.split(",")
        if any(i not in by_id for i in ids):
            raise SystemExit("--only names an unknown criterion")
        groups = [[i] for i in ids]

    shutil.rmtree(args.out, ignore_errors=True)
    args.out.mkdir(parents=True)
    (args.out.parent / "context.md").write_text(context + "\n")
    for n, group in enumerate(groups, 1):
        max_turns = max(int(turns.get(c, turns["default"])) for c in group)
        desc = (f"## This session\n\nThis session tests only the criteria below; "
                f"other sessions test the rest. It starts with only the models in `/cua/sub` and "
                f"`/cua/ref`: no file of another session exists.\n")
        lines = ["[cua]", f"description = {toml_str(desc)}", f"max_turns = {max_turns}", ""]
        for cid in group:
            c = by_id[cid]
            text = (f"{c['label']}.\nSteps (do all of them, in both programs): {c['procedure']}\n"
                    f"Grading: {c['passing_definition']}")
            lines += ["[[criterion]]", f'id = "{cid}"', f"description = {toml_str(params(text))}",
                      'type = "rubric"', "levels = [", *[f"  {json.dumps(lv)}," for lv in LEVELS], "]",
                      f"weight = {float(c['weight'])}", ""]
        (args.out / f"{n:02d}-{'-'.join(group).replace('_', '-')}.toml").write_text("\n".join(lines))
    print(f"wrote {len(groups)} sessions, {len(ids)} criteria to {args.out}")


if __name__ == "__main__":
    main()
