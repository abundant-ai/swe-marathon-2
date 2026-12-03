"""Credit for one family of projects.

Every project is either broken (it has expected reports) or a clean twin (none). Within a project
the expected and produced reports are matched as multisets on their key (marker, title, path,
line, column). A matched report earns 1.0, or, for a title with type text, 0.4 plus 0.6 times
the share of its blocks that are equal in position (over the larger of the two block counts).
Every produced report left unmatched is a false report; a project counts at most twice its number
of expected reports plus two (so at most two on a clean twin). A family's score is
max(0, credit - 0.5 * false reports) over its fixed number of expected reports. A run that did not
finish (stopped, over its limits) earns nothing for that project and counts no false report.

With these rules a checker that prints many reports everywhere loses more on every pair than it
can earn there: a broken project with e expected reports earns at most e and, flooded, counts
2e + 2 false reports (e + 1 after weighting), and its clean twin one more.
"""

from collections import defaultdict

POINTS = {"F1": 26, "F2": 19, "F3": 15, "F4": 9, "F5": 13, "F6": 8, "F7": 10}
NAMES = {
    "F1": "type mismatches: records, tag unions, functions, annotations, nominal backing",
    "F2": "static dispatch: methods, where clauses, operators, equality",
    "F3": "exhaustiveness and redundancy",
    "F4": "effects",
    "F5": "generalisation, recursion, nominal and alias types, numbers",
    "F6": "names, scope and definitions",
    "F7": "the plain subset",
}
HEADER_SHARE = 0.4
FALSE_WEIGHT = 0.5
FALSE_PER_EXPECTED = 2
FALSE_BASE = 2


def false_cap(expected_count):
    """The most false reports one project can count."""
    return FALSE_PER_EXPECTED * expected_count + FALSE_BASE


def report_credit(want, got):
    if want["types"] is None:
        return 1.0
    a, b = want["types"], got["types"] or []
    n = max(len(a), len(b))
    if n == 0:
        return 1.0
    same = sum(1 for x, y in zip(a, b) if x == y)
    return HEADER_SHARE + (1 - HEADER_SHARE) * same / n


def project_credit(expected, produced):
    """(credit, false reports, matched count) for one project. produced is None for a run that failed."""
    if produced is None:
        return 0.0, 0, 0
    pool = defaultdict(list)
    for r in produced:
        pool[tuple(r["key"])].append(r)
    credit, matched = 0.0, 0
    for w in expected:
        k = tuple(w["key"])
        if pool[k]:
            # the produced report with the best type text for this expected one
            best = max(range(len(pool[k])), key=lambda i: report_credit(w, pool[k][i]))
            credit += report_credit(w, pool[k].pop(best))
            matched += 1
    left = sum(len(v) for v in pool.values())
    return credit, min(false_cap(len(expected)), left), matched


def family_scores(projects, results):
    """projects: [{id, family, expected}]; results: {id: produced or None}. Returns {family: detail}."""
    acc = {
        f: {
            "credit": 0.0,
            "false": 0,
            "matched": 0,
            "expected": 0,
            "projects": 0,
            "failed": 0,
        }
        for f in POINTS
    }
    for p in projects:
        a = acc[p["family"]]
        produced = results.get(p["id"])
        c, fp, m = project_credit(p["expected"], produced)
        a["credit"] += c
        a["false"] += fp
        a["matched"] += m
        a["expected"] += len(p["expected"])
        a["projects"] += 1
        a["failed"] += produced is None
    for a in acc.values():
        a["score"] = (
            max(0.0, a["credit"] - FALSE_WEIGHT * a["false"]) / a["expected"]
            if a["expected"]
            else 0.0
        )
    return acc


def reward(scores):
    return sum(POINTS[f] * scores[f]["score"] for f in POINTS) / 100.0
