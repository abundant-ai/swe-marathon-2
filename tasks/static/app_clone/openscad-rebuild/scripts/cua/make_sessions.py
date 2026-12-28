#!/usr/bin/env python3
"""Writes tests/cua/sessions/*.toml, the rubric for the central CUA runtime (cua-verify).

Inputs (in scripts/cua/): rubric.json (16 criteria, each a list of binary checks; written by
make_rubric.py) and sessions.json (which criteria share one explorer session, and turn budgets).
What every session is told about the two programs and the evidence rules is tests/cua/context.md,
which cua-verify puts before each session's description (--context-file).

Each check becomes one binary criterion `<criterion>.<n>`, prefixed with its criterion's label
and setup. Its weight is the criterion's weight divided by its number of checks, so
cua-verify's weighted mean equals rubric v2's reward: the weighted mean over criteria of the
share of checks that hold.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parents[1] / "tests" / "cua" / "sessions"


def toml_str(s: str) -> str:
    """A TOML multi-line basic string."""
    body = s.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    return f'"""\n{body.rstrip()}\n"""'


def main() -> None:
    rubric = json.loads((HERE / "rubric.json").read_text())
    cfg = json.loads((HERE / "sessions.json").read_text())
    by_id = {c["id"]: c for c in rubric["criteria"]}
    ids = [i for g in cfg["groups"] for i in g]
    if sorted(ids) != sorted(by_id):
        raise SystemExit("sessions.json groups must name every rubric criterion exactly once")
    turns = cfg["turns_per_criterion"]

    def budget(cid: str) -> int:
        return int(turns.get(cid, turns["default"]))

    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    total = 0
    for n, group in enumerate(cfg["groups"], 1):
        max_turns = sum(budget(c) for c in group) + int(cfg["turns_overhead"])
        split = "; ".join(f"about {budget(c)} turns on `{c}` ({len(by_id[c]['checks'])} checks)"
                          for c in group)
        setups = "\n".join(f"- `{c}` ({by_id[c]['label']}): {by_id[c]['setup']}" for c in group)
        desc = (f"## This session\n\nThis session tests only the checks below; "
                f"other sessions test the rest. Budget: {split}.\n\nSetup for each criterion "
                f"(each check's id starts with its criterion's id):\n{setups}\n")
        lines = ["[cua]",
                 f"description = {toml_str(desc)}", f"max_turns = {max_turns}", ""]
        for cid in group:
            c = by_id[cid]
            for k, check in enumerate(c["checks"], 1):
                lines += ["[[criterion]]", f'id = "{cid}.{k}"',
                          f"description = {toml_str(f'[{c['label']}. Setup: {c['setup']}] {check}')}",
                          'type = "binary"', f"weight = {c['weight'] / len(c['checks']):.6f}", ""]
                total += 1
        (OUT / f"{n:02d}-{'-'.join(group).replace('_', '-')}.toml").write_text("\n".join(lines))
    print(f"wrote {len(cfg['groups'])} sessions, {total} checks to {OUT}")


if __name__ == "__main__":
    main()
