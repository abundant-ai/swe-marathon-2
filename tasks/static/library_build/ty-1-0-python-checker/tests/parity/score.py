"""Scores from run results.

Small units: a unit counts when its clean base and its accepted version (if it has one) print
nothing and exit 0, and its error version prints exactly the recorded multiset of
(path, line, column, rule) and exits 1. A family scores (units that count) / (its fixed number
of units).

Full-size projects: each scores 2*TP / (2*TP + FP + FN) over the multiset of diagnostics; a
failed run scores 0; a project whose recorded set is matched exactly scores 1.

score_raw is the plain share: (small units that count + the sum of the full-size scores) /
(small units + full-size projects). The reward weights the families by WEIGHTS.
"""

from collections import Counter

FORMULA = "ty-parity-units-f1"
FORMULA_VERSION = 1


def f1(got, want):
    if got is None:
        return 0.0, 0, 0, len(want)
    g, w = Counter(got), Counter(want)
    tp = sum((g & w).values())
    fp = sum(g.values()) - tp
    fn = sum(w.values()) - tp
    if tp == 0 and fp == 0 and fn == 0:
        return 1.0, 0, 0, 0
    return 2 * tp / (2 * tp + fp + fn), tp, fp, fn


def unit_counts(res_base, res_accepted, res_error, gold):
    """(counts, reason) for one small unit. Each res is (diagnostics or None, why) or None
    when the project was not run."""
    for name, res in (("base", res_base), ("accepted", res_accepted)):
        if res is None:
            continue
        diags, why = res
        if diags is None:
            return False, f"{name}: failed run ({why})"
        if diags:
            return False, f"{name}: {len(diags)} diagnostics on a project ty accepts"
    if res_error is None:
        return False, "error version not run"
    diags, why = res_error
    if diags is None:
        return False, f"error version: failed run ({why})"
    if Counter(diags) != Counter(gold):
        return False, "error version: diagnostics differ"
    return True, ""
