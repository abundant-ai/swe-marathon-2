"""Matching a checker's diagnostics against the expected ones, and the reward.

Within one unit (a package version, or one check of a session) every expected diagnostic
is paired with at most one reported diagnostic, at one of these tiers:
    column  - severity, file, line, column and message all equal          (credit 1.0)
    message - severity, file, line and message equal                       (credit 0.5)
    line    - severity, file and line equal, same message kind             (credit 0.3)
    kind    - severity and file equal, same message kind, line within 2    (credit 0.1)
A reported diagnostic left unpaired is a false report. Exact copies of an expected diagnostic
(all five fields equal) beyond the number of times it is expected in the unit are set aside
first and cost FALSE_REPORT_CHARGE each. Any other unpaired report whose best tier against an
expected diagnostic is t costs 1 - credit(t) (a second report of a matched diagnostic with the
wrong column costs 0.5); one that matches no expected diagnostic at any tier costs
FALSE_REPORT_CHARGE. The reports are put in a fixed order first, and the pairing is the one that
makes the credit less these charges as large as possible (an optimal assignment, ties to the
better tier), so the result never depends on the order of the reports, adding a report never
lowers the net credit by more than its own charge, and adding the exact report of an expected
diagnostic reported exactly fewer times than it is expected never lowers it. A failed run of a
unit with nothing expected costs one false report. Per unit, the largest BASE_CAP + (expected
diagnostics in the unit) charges are counted. A family's score is
    max(0, sum of weighted credit - sum of counted charges) / fixed expected weight
and the reward is the weighted mean of the family scores.

In a session, a diagnostic expected (same severity, file, line, column and message) at k of its
checks carries weight 1/k at each of them, so each distinct diagnostic of a session counts once
in the family's expected weight; false reports are charged at every check.
"""

import functools

from . import kinds

TIERS = (("column", 1.0), ("message", 0.5), ("line", 0.3), ("kind", 0.1))
TIER_VALUE = dict(TIERS)
KIND_LINE_WINDOW = 2
FALSE_REPORT_CHARGE = 1.0
BASE_CAP = 5
FORMULA = "noir-check-tiered"
FORMULA_VERSION = 4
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


@functools.lru_cache(maxsize=1 << 12)
def _kind(severity, message):
    return kinds.classify(severity, message)


def key(d):
    return (d["file"], d["line"], d["column"], d["severity"], d["message"])


def session_weights(golds):
    """Per check, the weight of each expected diagnostic: 1 / (checks of the session that expect
    the same diagnostic)."""
    seen = {}
    for g in golds:
        for k in set(map(key, g)):
            seen[k] = seen.get(k, 0) + 1
    return [[1.0 / seen[key(d)] for d in g] for g in golds]


def session_expected(golds):
    """The expected weight of a session: its count of distinct diagnostics."""
    return len({key(d) for g in golds for d in g})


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
    if g["kind"] is None or g["kind"] != c["kind"]:
        return False
    if tier == "line":
        return g["line"] == c["line"]
    return abs(g["line"] - c["line"]) <= KIND_LINE_WINDOW


def _with_kinds(gold, cand):
    """Expected and reported diagnostics with their message kinds. A report gets a kind when it
    sits within KIND_LINE_WINDOW lines of an expected diagnostic of the same severity and file
    (no other report can match by kind); every such report is classified."""
    g = [dict(d, kind=_kind(d["severity"], d["message"])) for d in gold]
    near = {}
    for d in gold:
        near.setdefault((d["severity"], d["file"]), set()).update(
            range(d["line"] - KIND_LINE_WINDOW, d["line"] + KIND_LINE_WINDOW + 1)
        )
    c = []
    for d in cand:
        kind = None
        if d["line"] in near.get((d["severity"], d["file"]), ()):
            kind = _kind(d["severity"], d["message"])
        c.append(dict(d, kind=kind))
    return g, c


def surplus_copies(gold, cand):
    """Split the reports into (kept, surplus): surplus are the exact copies of an expected
    diagnostic beyond the number of times it is expected. The reports are in a fixed order
    (sorted by their five fields), so which copies are kept never matters: they are equal."""
    expected = {}
    for d in gold:
        expected[key(d)] = expected.get(key(d), 0) + 1
    kept, surplus = [], []
    for d in sorted(cand, key=key):
        k = key(d)
        if k in expected:
            if expected[k] == 0:
                surplus.append(d)
                continue
            expected[k] -= 1
        kept.append(d)
    return kept, surplus


def _assign(cost):
    """Minimum-cost assignment of every row to a distinct column (rows <= columns), by the
    Hungarian method on integer costs. Returns the column of each row."""
    n, m = len(cost), len(cost[0])
    inf = float("inf")
    u, v = [0] * (n + 1), [0] * (m + 1)
    p, way = [0] * (m + 1), [0] * (m + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [inf] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], inf, 0
            for j in range(1, m + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
    out = [-1] * n
    for j in range(1, m + 1):
        if p[j]:
            out[p[j] - 1] = j - 1
    return out


_TENTHS = {name: round(value * 10) for name, value in TIERS}


def _tier(g, c):
    """The best tier at which report c matches expected g, or None."""
    for name, _ in TIERS:
        if _same(name, g, c):
            return name
    return None


def _cost_tenths(best):
    """The charge of an unpaired (kept) report whose best tier is worth best tenths."""
    return 10 - best if best else round(FALSE_REPORT_CHARGE * 10)


def match_unit(gold, cand, weights=None):
    """Return (credit, tier_counts, charges) for one unit.

    Surplus exact copies are set aside and charged in full; the other reports are paired one to
    one with the expected diagnostics so that the credit less the false-report charges is as
    large as possible (ties go to the better tier). weights: per expected diagnostic (default 1
    each). charges: one entry per unmatched report.
    """
    if weights is None:
        weights = [1.0] * len(gold)
    kept, surplus = surplus_copies(gold, cand)
    g, c = _with_kinds(gold, kept)
    tiers = [[_tier(gd, cd) for cd in c] for gd in g]
    best = [
        max((_TENTHS[tiers[i][j]] for i in range(len(g)) if tiers[i][j]), default=0)
        for j in range(len(c))
    ]
    cost = [_cost_tenths(b) for b in best]

    def gain(i, j):
        """What pairing i with j adds: its credit plus the charge it saves, then (to break
        ties) its tier."""
        v = _TENTHS[tiers[i][j]]
        return 1000 * (v + cost[j]) + v

    pairs = {}
    if g and any(best):
        n = len(g)
        keep = set()
        for i in range(n):
            ranked = sorted(
                (j for j in range(len(c)) if tiers[i][j]),
                key=lambda j, i=i: (-gain(i, j), j),
            )
            keep.update(ranked[:n])
        cols = sorted(keep)
        big = 10**6
        matrix = [
            [big - gain(i, j) if tiers[i][j] else big for j in cols] + [big] * n
            for i in range(n)
        ]
        for i, k in enumerate(_assign(matrix)):
            if k < len(cols) and tiers[i][cols[k]]:
                pairs[i] = cols[k]
    counts = {name: 0 for name, _ in TIERS}
    credit = 0.0
    used = set()
    for i, j in pairs.items():
        counts[tiers[i][j]] += 1
        credit += TIER_VALUE[tiers[i][j]] * weights[i]
        used.add(j)
    charges = [FALSE_REPORT_CHARGE] * len(surplus)
    for j in range(len(c)):
        if j not in used:
            charges.append(cost[j] / 10)
    return credit, counts, charges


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
        "charge": 0.0,
        "clean_units": 0,
        "clean_units_with_reports": 0,
        "clean_units_passed": 0,
        "clean_units_failed": 0,
        "graded_units": 0,
        "graded_units_exact": 0,
        "units_exact": 0,
        "tiers": {name: 0 for name, _ in TIERS},
    }


def add_unit(fam, gold, cand, clean, weights=None):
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
        if clean:
            fam["clean_units_failed"] += 1
            fam["charged_false_reports"] += 1
            fam["charge"] += FALSE_REPORT_CHARGE
        return
    credit, counts, charges = match_unit(gold, cand, weights)
    fam["credit"] += credit
    for k, v in counts.items():
        fam["tiers"][k] += v
    fps = len(charges)
    counted = sorted(charges, reverse=True)[: cap_for(len(gold))]
    fam["false_reports"] += fps
    fam["charged_false_reports"] += len(counted)
    fam["charge"] += sum(counted)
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
    return max(0.0, fam["credit"] - fam["charge"]) / expected_gold


def reward(families, expected):
    """families: name -> tally; expected: name -> fixed expected weight."""
    total_w = sum(WEIGHTS.values())
    scores = {f: family_score(families[f], expected[f]) for f in WEIGHTS}
    return sum(WEIGHTS[f] * scores[f] for f in WEIGHTS) / total_w, scores
