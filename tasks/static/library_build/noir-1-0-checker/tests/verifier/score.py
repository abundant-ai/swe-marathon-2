"""Matching a checker's diagnostics against the expected ones, and the reward.

Within one unit (a package version, or one check of a session) every expected diagnostic
is matched to at most one reported diagnostic, at the best tier available:
    column  - severity, file, line, column and message all equal   (credit 1.00)
    message - severity, file, line and message equal                (credit 0.85)
    line    - severity, file and line equal, same message kind      (credit 0.60)
    kind    - severity and file equal, same message kind            (credit 0.30)
Reported diagnostics left unmatched are false reports. Each costs FALSE_REPORT_CHARGE, at
most BASE_CAP + (expected diagnostics in the unit) of them per unit. A family's score is
    max(0, sum of credit - charge * sum over units of charged false reports) / expected count
and the reward is the weighted mean of the family scores.
"""

import functools

from . import kinds

TIERS = (("column", 1.00), ("message", 0.85), ("line", 0.60), ("kind", 0.30))
FALSE_REPORT_CHARGE = 1.0
BASE_CAP = 5
FORMULA = "noir-check-tiered"
FORMULA_VERSION = 2
WEIGHTS = {
    "F0": 6,
    "F1": 4,
    "F2": 3,
    "F3": 3,
    "F4": 3,
    "F5": 16,
    "F6": 6,
    "F7": 10,
    "F8": 18,
    "F9": 2,
    "F10": 2,
    "P": 16,
    "S": 11,
}


@functools.lru_cache(maxsize=1 << 16)
def _kind(severity, message):
    return kinds.classify(severity, message)


def _same(tier, g, c):
    if g["severity"] != c["severity"] or g["file"] != c["file"]:
        return False
    if tier == "column":
        return (
            g["line"] == c["line"]
            and g["column"] == c["column"]
            and g["message"] == c["message"]
        )
    if tier == "message":
        return g["line"] == c["line"] and g["message"] == c["message"]
    if tier == "line":
        return (
            g["line"] == c["line"] and g["kind"] is not None and g["kind"] == c["kind"]
        )
    return g["kind"] is not None and g["kind"] == c["kind"]


def match_unit(gold, cand):
    """Return (credit, tier_counts, false_reports) for one unit."""
    g = [dict(d, kind=_kind(d["severity"], d["message"])) for d in gold]
    files = {(d["severity"], d["file"]) for d in gold}
    c = [
        dict(
            d,
            kind=_kind(d["severity"], d["message"])
            if (d["severity"], d["file"]) in files
            else None,
        )
        for d in cand
    ]
    used = [False] * len(c)
    done = [False] * len(g)
    counts = {name: 0 for name, _ in TIERS}
    credit = 0.0
    for name, value in TIERS:
        for i, gd in enumerate(g):
            if done[i]:
                continue
            for j, cd in enumerate(c):
                if not used[j] and _same(name, gd, cd):
                    used[j] = True
                    done[i] = True
                    counts[name] += 1
                    credit += value
                    break
    return credit, counts, used.count(False)


def cap_for(n_gold):
    """How many false reports of one unit are charged."""
    return BASE_CAP + n_gold


def new_family():
    return {
        "gold": 0,
        "units": 0,
        "failed_runs": 0,
        "credit": 0.0,
        "false_reports": 0,
        "charged_false_reports": 0,
        "clean_units": 0,
        "clean_units_with_reports": 0,
        "clean_units_passed": 0,
        "graded_units": 0,
        "graded_units_exact": 0,
        "units_exact": 0,
        "tiers": {name: 0 for name, _ in TIERS},
    }


def add_unit(fam, gold, cand, clean):
    """Fold one unit into a family tally. cand is None when the run failed.

    clean marks a unit with nothing expected (a clean package, an accepted change, or a session
    check with nothing to report); every other unit is a graded unit.
    """
    fam["units"] += 1
    fam["gold"] += len(gold)
    if clean:
        fam["clean_units"] += 1
    else:
        fam["graded_units"] += 1
    if cand is None:
        fam["failed_runs"] += 1
        return
    credit, counts, fps = match_unit(gold, cand)
    fam["credit"] += credit
    for k, v in counts.items():
        fam["tiers"][k] += v
    fam["false_reports"] += fps
    fam["charged_false_reports"] += min(cap_for(len(gold)), fps)
    exact = fps == 0 and counts["column"] == len(gold)
    if exact:
        fam["units_exact"] += 1
    if clean:
        if fps:
            fam["clean_units_with_reports"] += 1
        else:
            fam["clean_units_passed"] += 1
    elif exact:
        fam["graded_units_exact"] += 1


def family_score(fam, expected_gold):
    if expected_gold <= 0:
        return 0.0
    return (
        max(0.0, fam["credit"] - FALSE_REPORT_CHARGE * fam["charged_false_reports"])
        / expected_gold
    )


def reward(families, expected):
    """families: name -> tally; expected: name -> fixed expected-diagnostic count."""
    total_w = sum(WEIGHTS.values())
    scores = {f: family_score(families[f], expected[f]) for f in WEIGHTS}
    return sum(WEIGHTS[f] * scores[f] for f in WEIGHTS) / total_w, scores
