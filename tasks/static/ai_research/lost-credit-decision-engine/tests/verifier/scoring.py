"""The reward: per-family exact-match credit for the decision, line, score and reasons, weighted
by family, with a charge on every family that is not exact in full, and the stub baseline removed.

Per file, for a result of the stated form:
- decision: 1 when the decision is the expected one (a refer or decline only with its line of 0,
  as C6 states);
- line (expected approvals only), score and reasons count only together with the decision: line
  1 when the line is exactly the expected one, score 1 when the score is (no score equals no
  score), reasons 1 when the list of codes is exactly the expected list, in order;
- the file is exact when its result equals the expected result in every field.

Per family F (N_F files, fixed):
- D_F = max(0, (acc_F - m_F) / (1 - m_F)), acc_F the share of files with decision credit, m_F
  the share of the family's most common expected decision;
- L_F = the mean line credit over the family's expected approvals (for a family without any,
  the share of files with decision credit);
- S_F and Q_F = the mean score and reasons credit;
- V_F = 0.10 D_F + 0.10 L_F + 0.30 S_F + 0.50 Q_F;
- G_F = 1 when every file of the family is exact, and 1 - 0.05 / w_F otherwise, so that a family
  with any result that is not exact gives up at least 0.05 of the total.
raw = sum_F w_F V_F G_F; reward = max(0, (raw - b) / (1 - b)).

A result that is missing or not of the stated form earns nothing for its file, and its decision
counts as matching nothing. Of the stated form: exactly the five keys application_id,
decision, score, line and reasons; an application ID that is the file's, one of the three
decisions, an integer score or null, a non-negative integer line, and at most four reasons, each
a code of the reason table (M4 of model-2019.md: "01" to "32", K1 to K7 and U1).

Beside the reward, `counts` holds the plain per-family counts the reward is computed from, and
score_raw is the share of all applications whose result is exact, before any weight, gate or
baseline.
"""

from __future__ import annotations

from collections import Counter

FAMILY_WEIGHTS = {"F1": 0.10, "F2": 0.10, "F3": 0.15, "F4": 0.45, "F5": 0.20}
PART_WEIGHTS = {"decision": 0.10, "line": 0.10, "score": 0.30, "reasons": 0.50}
# The share of the total reward a family gives up when any of its results is not exact.
EXACT_CHARGE = 0.05
FORMULA = {
    "name": "family-weighted exact parts, decision-gated, family exactness charge, "
    "stub baseline removed",
    "version": 2,
}
DECISIONS = ("approve", "refer", "decline")
# The keys of a result line, all of them and no other.
KEYS = frozenset({"application_id", "decision", "score", "line", "reasons"})
# The codes of the reason table (M4): the 32 scorecard codes, the policy codes and U1.
CODES = frozenset(
    [f"{i:02d}" for i in range(1, 33)] + [f"K{i}" for i in range(1, 8)] + ["U1"]
)


def valid(result, app_id: str) -> bool:
    """Whether one result line has the stated form for this application."""
    if not isinstance(result, dict) or set(result) != KEYS:
        return False
    if result.get("application_id") != app_id:
        return False
    if result.get("decision") not in DECISIONS:
        return False
    score = result.get("score", ...)
    if score is ... or not (score is None or (type(score) is int)):
        return False
    line = result.get("line")
    if type(line) is not int or line < 0:
        return False
    reasons = result.get("reasons")
    if type(reasons) is not list or len(reasons) > 4:
        return False
    return all(type(c) is str and c in CODES for c in reasons)


def file_parts(gold: dict, got) -> dict:
    """The exact-match parts of one file, each 0 or 1: decision, line (None when the expected
    decision is not an approval), score, reasons, and exact (the whole result)."""
    approve = gold["decision"] == "approve"
    if not valid(got, gold["application_id"]):
        return {
            "decision": 0,
            "line": 0 if approve else None,
            "score": 0,
            "reasons": 0,
            "exact": 0,
        }
    # C6: a refer or a decline carries a line of 0; any other line makes the decision wrong
    decided = got["decision"] == gold["decision"] and (approve or got["line"] == 0)
    line = int(decided and got["line"] == gold["line"]) if approve else None
    score = int(decided and got["score"] == gold["score"])
    reasons = int(decided and got["reasons"] == gold["reasons"])
    line_ok = line == 1 if approve else True
    return {
        "decision": int(decided),
        "line": line,
        "score": score,
        "reasons": reasons,
        "exact": int(decided and line_ok and score == 1 and reasons == 1),
    }


def family_counts(golds: list, gots: list) -> dict:
    """The plain counts of one family that its value is computed from."""
    parts = [file_parts(g, r) for g, r in zip(golds, gots)]
    lines = [p["line"] for p in parts if p["line"] is not None]
    return {
        "files": len(parts),
        "exact": sum(p["exact"] for p in parts),
        "decision": sum(p["decision"] for p in parts),
        "majority": Counter(g["decision"] for g in golds).most_common(1)[0][1],
        "approvals": len(lines),
        "line": sum(lines),
        "score": sum(p["score"] for p in parts),
        "reasons": sum(p["reasons"] for p in parts),
    }


def family_value(fam: str, c: dict) -> dict:
    """D, L, S, Q, V and the exactness gate G of family `fam`, from its counts."""
    n = c["files"]
    acc = c["decision"] / n
    m = c["majority"] / n
    d = max(0.0, (acc - m) / (1 - m)) if m < 1 else float(acc == 1)
    lv = c["line"] / c["approvals"] if c["approvals"] else acc
    s = c["score"] / n
    q = c["reasons"] / n
    v = (
        PART_WEIGHTS["decision"] * d
        + PART_WEIGHTS["line"] * lv
        + PART_WEIGHTS["score"] * s
        + PART_WEIGHTS["reasons"] * q
    )
    g = 1.0 if c["exact"] == n else 1.0 - EXACT_CHARGE / FAMILY_WEIGHTS[fam]
    return {
        "n": n,
        "decision_accuracy": acc,
        "majority_share": m,
        "D": d,
        "L": lv,
        "approvals": c["approvals"],
        "S": s,
        "Q": q,
        "V": v,
        "exact_share": c["exact"] / n,
        "G": g,
    }


def raw_from_counts(counts: dict) -> float:
    """raw from the per-family counts alone."""
    total = 0.0
    for f in sorted(counts):
        fv = family_value(f, counts[f])
        total += FAMILY_WEIGHTS[f] * fv["V"] * fv["G"]
    return total


def raw_reward(golds: list, gots: list, families: list) -> dict:
    by: dict[str, tuple[list, list]] = {}
    for g, r, f in zip(golds, gots, families):
        by.setdefault(f, ([], []))
        by[f][0].append(g)
        by[f][1].append(r)
    counts = {f: family_counts(*by[f]) for f in sorted(by)}
    files = sum(c["files"] for c in counts.values())
    exact = sum(c["exact"] for c in counts.values())
    return {
        "raw": raw_from_counts(counts),
        "families": {f: family_value(f, c) for f, c in counts.items()},
        "counts": counts,
        "score_raw": exact / files if files else 0.0,
    }


def reward(raw: float, b: float) -> float:
    return max(0.0, (raw - b) / (1 - b))
