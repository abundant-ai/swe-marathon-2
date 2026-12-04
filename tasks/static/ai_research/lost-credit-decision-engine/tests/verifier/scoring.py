"""The reward: per-family decision, line, score and reason credit, weighted by family, with the
stub baseline removed.

Per family F (N_F files, fixed):
- D_F, decision, chance-corrected: max(0, (acc_F - m_F) / (1 - m_F)), acc_F the share of exact
  decisions (a refer or decline counts only with its line of 0, as C6 states), m_F the share of
  the family's most common expected decision;
- L_F, line: over the family's expected approvals, the share approved with exactly that line
  (1 for a family without approvals);
- S_F, score: the share with exactly the expected score (no score equals no score);
- Q_F, reasons: the mean over files of the longest common prefix of the two code lists, each
  padded to four places with a marker that is not a code, divided by 4.
V_F = 0.10 D_F + 0.10 L_F + 0.30 S_F + 0.50 Q_F; raw = sum_F w_F V_F;
reward = max(0, (raw - b) / (1 - b)).

A result that is missing or not of the stated form earns nothing for its file, and its decision
counts as matching nothing. Of the stated form: exactly the five keys application_id,
decision, score, line and reasons; an application ID that is the file's, one of the three
decisions, an integer score or null, a non-negative integer line, and at most four reasons, each
a code of the reason table (M4 of model-2019.md: "01" to "32", K1 to K7 and U1).
"""

from __future__ import annotations

from collections import Counter

FAMILY_WEIGHTS = {"F1": 0.10, "F2": 0.10, "F3": 0.15, "F4": 0.45, "F5": 0.20}
PART_WEIGHTS = {"decision": 0.10, "line": 0.10, "score": 0.30, "reasons": 0.50}
DECISIONS = ("approve", "refer", "decline")
# The keys of a result line, all of them and no other.
KEYS = frozenset({"application_id", "decision", "score", "line", "reasons"})
# The codes of the reason table (M4): the 32 scorecard codes, the policy codes and U1.
CODES = frozenset(
    [f"{i:02d}" for i in range(1, 33)] + [f"K{i}" for i in range(1, 8)] + ["U1"]
)
# Pads a short list; None is not a JSON string, so no submitted code can equal it.
PAD = None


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


def prefix(a: list, b: list) -> int:
    pa = list(a) + [PAD] * (4 - len(a))
    pb = list(b) + [PAD] * (4 - len(b))
    n = 0
    for x, y in zip(pa, pb):
        if x != y:
            break
        n += 1
    return n


def file_parts(gold: dict, got) -> dict:
    """The four exact-match parts of one file (decision, line, score, reasons in [0, 1]); line
    is None when the expected decision is not an approval."""
    ok = valid(got, gold["application_id"])
    approve = gold["decision"] == "approve"
    if not ok:
        return {
            "decision": 0,
            "line": 0 if approve else None,
            "score": 0,
            "reasons": 0.0,
        }
    # C6: a refer or a decline carries a line of 0; any other line makes the decision wrong
    decided = got["decision"] == gold["decision"] and (approve or got["line"] == 0)
    return {
        "decision": int(decided),
        "line": (
            int(got["decision"] == "approve" and got["line"] == gold["line"])
            if approve
            else None
        ),
        "score": int(got["score"] == gold["score"]),
        "reasons": prefix(got["reasons"], gold["reasons"]) / 4,
    }


def family_values(golds: list, gots: list) -> dict:
    n = len(golds)
    parts = [file_parts(g, r) for g, r in zip(golds, gots)]
    acc = sum(p["decision"] for p in parts) / n
    m = Counter(g["decision"] for g in golds).most_common(1)[0][1] / n
    d = max(0.0, (acc - m) / (1 - m)) if m < 1 else float(acc == 1)
    lines = [p["line"] for p in parts if p["line"] is not None]
    lv = sum(lines) / len(lines) if lines else 1.0
    s = sum(p["score"] for p in parts) / n
    q = sum(p["reasons"] for p in parts) / n
    v = (
        PART_WEIGHTS["decision"] * d
        + PART_WEIGHTS["line"] * lv
        + PART_WEIGHTS["score"] * s
        + PART_WEIGHTS["reasons"] * q
    )
    return {
        "n": n,
        "decision_accuracy": acc,
        "majority_share": m,
        "D": d,
        "L": lv,
        "approvals": len(lines),
        "S": s,
        "Q": q,
        "V": v,
    }


def raw_reward(golds: list, gots: list, families: list) -> dict:
    by: dict[str, tuple[list, list]] = {}
    for g, r, f in zip(golds, gots, families):
        by.setdefault(f, ([], []))
        by[f][0].append(g)
        by[f][1].append(r)
    fams = {f: family_values(*by[f]) for f in sorted(by)}
    raw = sum(FAMILY_WEIGHTS[f] * fams[f]["V"] for f in fams)
    return {"raw": raw, "families": fams}


def reward(raw: float, b: float) -> float:
    return max(0.0, (raw - b) / (1 - b))
