"""Credit per statement, per family, and the reward.

Each graded statement belongs to one family:
  B  simple statements (exact result), and errors of the two plainest forms (exact position);
  V  valid statements beyond the simple ones (exact result);
  E  invalid statements: position (EP) and message (EM) credit, scored as two families of their own;
  S  statements of notebook sessions: a valid one earns its exact result, an invalid one half for
     its position and half for its message.

A valid statement earns 1 when the line for its start says `ok`, names the same kind, and gives the
same content (columns with names and types in order and value_table for a query; columns for a
table; the return type for a function). An invalid statement is eligible only when the line for its
valid twin, in another file, says `ok`; then its position earns when line and column are the same,
and its message when, in addition, the first line of the message with any trailing
"; Did you mean ...?" removed is the same text (a form's free part, listed in MESSAGES.md, is not compared). Missing or unreadable lines earn
nothing, and no value on a produced line can make the comparison fail with an error: anything that is not of
the expected shape is simply not equal.

The reward is sum_f weight_f * credit_f / planned_f over 100, with the denominators fixed before any
run. score_raw is the plain fraction of checks passed (one check per valid statement, two per
invalid one), before weights.
"""

import re

FORMULA = "gsql-sa-v2 sum_f w_f*credit_f/N_f"
FORMULA_VERSION = "2"
WEIGHTS = {"B": 5, "V": 15, "EP": 20, "EM": 25, "S": 35}
NAMES = {
    "B": "simple statements and plain-form error positions",
    "V": "valid statements: exact columns, types and kinds",
    "EP": "invalid statements: exact error position",
    "EM": "invalid statements: exact error message",
    "S": "notebook sessions: results, positions and messages",
}
DID_YOU_MEAN = re.compile(r"; Did you mean [^;]*\?$")
# No analyzer message's first line is this long; a longer produced message cannot be equal to one, and
# is not searched.
MESSAGE_CHARS = 4096


def norm_message(m):
    if not isinstance(m, str):
        return None
    first = m.split("\n", 1)[0].split("\r", 1)[0]
    if len(first) > MESSAGE_CHARS:
        return None
    return DID_YOU_MEAN.sub("", first)


def columns_of(value):
    """[(name, type)] from a result's column list, or None if it is not well formed."""
    if value is None:
        return None
    if not isinstance(value, list):
        return False
    out = []
    for c in value:
        if (
            not isinstance(c, dict)
            or not isinstance(c.get("name"), str)
            or not isinstance(c.get("type"), str)
        ):
            return False
        out.append((c["name"], c["type"]))
    return out


def ok_match(got, gold):
    """Whether a produced line gives the gold result of a valid statement."""
    if (
        not isinstance(got, dict)
        or got.get("status") != "ok"
        or got.get("kind") != gold["kind"]
    ):
        return False
    kind = gold["kind"]
    if kind == "query":
        return (
            columns_of(got.get("columns")) == [tuple(c) for c in gold["columns"]]
            and got.get("value_table") is gold["value_table"]
        )
    if kind in ("create_table", "create_table_function"):
        want = None if gold["columns"] is None else [tuple(c) for c in gold["columns"]]
        return columns_of(got.get("columns")) == want
    if kind == "create_function":
        return got.get("returns") == gold["returns"]
    return False


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def err_position(got, gold):
    return (
        isinstance(got, dict)
        and got.get("status") == "error"
        and is_int(got.get("line"))
        and is_int(got.get("column"))
        and got["line"] == gold["line"]
        and got["column"] == gold["column"]
    )


def err_message(got, gold):
    if not err_position(got, gold):
        return False
    text = norm_message(got.get("message"))
    if text is None:
        return False
    if "pattern" in gold:
        return re.fullmatch(gold["pattern"], text, re.DOTALL) is not None
    return text == gold["message"]


def twin_ok(produced, stmt):
    doc, start = stmt["twin"]
    got = produced.get(doc, {}).get(start)
    return isinstance(got, dict) and got.get("status") == "ok"


def statement_credit(produced, doc, stmt):
    """{family: credit} for one statement, plus check counts for score_raw and a twin flag."""
    got = produced.get(doc, {}).get(stmt["start"])
    gold = stmt["gold"]
    fam = stmt["family"]
    if gold["status"] == "ok":
        ok = 1.0 if ok_match(got, gold) else 0.0
        return {fam: ok}, (ok, 1), False
    voided = not twin_ok(produced, stmt)
    pos = 0.0 if voided else float(err_position(got, gold))
    msg = 0.0 if voided else float(err_message(got, gold))
    if fam == "E":
        return {"EP": pos, "EM": msg}, (pos + msg, 2), voided
    if fam == "S":
        return {"S": 0.5 * pos + 0.5 * msg}, (pos + msg, 2), voided
    return {fam: pos}, (pos, 1), voided


def _nothing(stmt):
    fam = stmt["family"]
    if stmt["gold"]["status"] == "ok":
        return {fam: 0.0}, (0.0, 1), False
    if fam == "E":
        return {"EP": 0.0, "EM": 0.0}, (0.0, 2), False
    if fam == "S":
        return {"S": 0.0}, (0.0, 2), False
    return {fam: 0.0}, (0.0, 1), False


def score(gold_doc, produced):
    """Family credits, the reward and the raw counts. produced: {doc: {start: first line object}}."""
    planned = dict(gold_doc["planned"])
    denom = {
        "B": planned["B"],
        "V": planned["V"],
        "EP": planned["E"],
        "EM": planned["E"],
        "S": planned["S"],
    }
    credit = {f: 0.0 for f in WEIGHTS}
    passed = {f: 0.0 for f in WEIGHTS}
    checks = 0
    checks_passed = 0.0
    voided = 0
    tiers = {}
    per_stmt = []
    for d in gold_doc["documents"]:
        for s in d["statements"]:
            try:
                c, (p, n), v = statement_credit(produced, d["id"], s)
            except (TypeError, ValueError, RecursionError, MemoryError):
                # A produced value of a shape no comparison expects earns nothing.
                c, (p, n), v = _nothing(s)
            for f, x in c.items():
                credit[f] += x
                passed[f] += x
            checks += n
            checks_passed += p
            voided += int(v)
            t = tiers.setdefault(s.get("tier", "P"), {"checks": 0, "passed": 0.0})
            t["checks"] += n
            t["passed"] += p
            per_stmt.append((d["id"], s, c, v))
    fam_score = {f: (credit[f] / denom[f] if denom[f] else 0.0) for f in WEIGHTS}
    reward = sum(WEIGHTS[f] * fam_score[f] for f in WEIGHTS) / 100.0
    raw = {
        "score_raw": round(checks_passed / checks, 6) if checks else 0.0,
        "checks_passed": round(checks_passed, 3),
        "checks": checks,
        "families": {
            f: {
                "credit": round(credit[f], 3),
                "planned": denom[f],
                "weight": WEIGHTS[f],
                "score": round(fam_score[f], 6),
            }
            for f in WEIGHTS
        },
        "tiers": {
            k: {"checks": v["checks"], "passed": round(v["passed"], 3)}
            for k, v in sorted(tiers.items())
        },
        "twin_voided": voided,
        "formula": FORMULA,
        "formula_version": FORMULA_VERSION,
        "reward_formula": "weighted families (formula), not identity of score_raw",
    }
    return round(reward, 6), raw, per_stmt
