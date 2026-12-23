"""The scorer on small documents built by hand from the rules in tests/gsqlscore/score.py (not from
any recorded result). Run: python3 -m pytest checks/ (or python3 checks/test_scoring.py)."""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tests"))

from gsqlscore import output, score

Q = {
    "status": "ok",
    "kind": "query",
    "columns": [["region", "STRING"], ["", "FLOAT64"]],
    "value_table": False,
}
FN = {"status": "ok", "kind": "create_function", "returns": "INT64"}
ERR = {
    "status": "error",
    "line": 4,
    "column": 9,
    "message": "Unrecognized name: regoin",
}
ERR_FREE = {
    "status": "error",
    "line": 7,
    "column": 3,
    "message": "Array elements of types {INT64, STRING} do not have a common supertype",
    "pattern": "Array elements of types \\{.*\\} do not have a common supertype",
}

GOLD = {
    "planned": {"B": 1, "V": 2, "E": 2, "S": 2},
    "documents": [
        {
            "id": "a",
            "statements": [
                {"start": "1:1", "family": "V", "gold": Q},
                {"start": "3:1", "family": "V", "gold": FN},
                {
                    "start": "6:1",
                    "family": "B",
                    "gold": {
                        "status": "ok",
                        "kind": "query",
                        "columns": [["n", "INT64"]],
                        "value_table": False,
                    },
                },
            ],
        },
        {
            "id": "b",
            "statements": [
                {"start": "4:1", "family": "E", "gold": ERR, "twin": ["a", "1:1"]},
                {"start": "7:1", "family": "E", "gold": ERR_FREE, "twin": ["a", "3:1"]},
            ],
        },
        {
            "id": "s",
            "statements": [
                {"start": "1:1", "family": "S", "gold": FN},
                {
                    "start": "2:1",
                    "family": "S",
                    "gold": dict(ERR, line=2, column=5),
                    "twin": ["a", "6:1"],
                },
            ],
        },
    ],
}


def line(start, **kw):
    return {"start": start, **kw}


def right():
    return {
        "a": {
            "1:1": line(
                "1:1",
                status="ok",
                kind="query",
                columns=[
                    {"name": "region", "type": "STRING"},
                    {"name": "", "type": "FLOAT64"},
                ],
                value_table=False,
            ),
            "3:1": line("3:1", status="ok", kind="create_function", returns="INT64"),
            "6:1": line(
                "6:1",
                status="ok",
                kind="query",
                columns=[{"name": "n", "type": "INT64"}],
                value_table=False,
            ),
        },
        "b": {
            "4:1": line(
                "4:1",
                status="error",
                line=4,
                column=9,
                message="Unrecognized name: regoin; Did you mean region?",
            ),
            "7:1": line(
                "7:1",
                status="error",
                line=7,
                column=3,
                message="Array elements of types {DOUBLE, STRING} do not have a common supertype",
            ),
        },
        "s": {
            "1:1": line("1:1", status="ok", kind="create_function", returns="INT64"),
            "2:1": line(
                "2:1",
                status="error",
                line=2,
                column=5,
                message="Unrecognized name: regoin",
            ),
        },
    }


def test_all_right_is_one():
    r, raw, _ = score.score(GOLD, right())
    assert r == 1.0 and raw["score_raw"] == 1.0 and raw["twin_voided"] == 0


def test_nothing_is_zero():
    r, raw, _ = score.score(GOLD, {})
    assert r == 0.0 and raw["score_raw"] == 0.0 and raw["twin_voided"] == 3


def test_twin_rule_voids_errors():
    p = right()
    p["a"]["1:1"] = line("1:1", status="error", line=1, column=1, message="x")
    _, raw, _ = score.score(GOLD, p)
    assert (
        raw["families"]["EP"]["credit"] == 1.0
        and raw["families"]["EM"]["credit"] == 1.0
    )
    assert raw["families"]["V"]["credit"] == 1.0 and raw["twin_voided"] == 1


def test_position_without_message():
    p = right()
    p["b"]["4:1"]["message"] = "Unrecognized name: region"
    _, raw, _ = score.score(GOLD, p)
    assert (
        raw["families"]["EP"]["credit"] == 2.0
        and raw["families"]["EM"]["credit"] == 1.0
    )


def test_message_needs_position():
    p = right()
    p["b"]["4:1"]["column"] = 10
    _, raw, _ = score.score(GOLD, p)
    assert (
        raw["families"]["EP"]["credit"] == 1.0
        and raw["families"]["EM"]["credit"] == 1.0
    )


def test_session_error_half_credit():
    p = right()
    p["s"]["2:1"]["message"] = "Unrecognized name: other"
    _, raw, _ = score.score(GOLD, p)
    assert raw["families"]["S"]["credit"] == 1.5


def test_types_and_names_exact():
    p = right()
    p["a"]["1:1"]["columns"][1]["type"] = "DOUBLE"
    p["a"]["3:1"]["returns"] = "int64"
    _, raw, _ = score.score(GOLD, p)
    assert raw["families"]["V"]["credit"] == 0.0


def test_value_table_must_be_boolean():
    p = right()
    p["a"]["1:1"]["value_table"] = 0
    _, raw, _ = score.score(GOLD, p)
    assert raw["families"]["V"]["credit"] == 1.0


def test_free_part_is_free_but_rest_is_not():
    p = right()
    p["b"]["7:1"]["message"] = (
        "Array elements of type {INT64, STRING} do not have a common supertype"
    )
    _, raw, _ = score.score(GOLD, p)
    assert raw["families"]["EM"]["credit"] == 1.0


def test_weights():
    p = right()
    p["s"] = {}
    r, _raw, _ = score.score(GOLD, p)
    assert abs(r - (100 - score.WEIGHTS["S"]) / 100) < 1e-9
    assert sum(score.WEIGHTS.values()) == 100


def test_hostile_lines_are_unreadable_not_errors():
    deep = b'{"start":"9:1","a":' + b"[" * 500_000 + b"]" * 500_000 + b"}"
    data = b"\n".join(
        [
            deep,
            b'{"start":"1:1","status":"ok","columns":'
            + b"[" * 100_000
            + b"]" * 100_000
            + b"}",
            b'{"start":"2:1","status":"error","line":2,"column":1,"message":"m"}',
        ]
    )
    got = output.read_lines(data)
    assert set(got) == {"2:1"}


def test_hostile_values_score_nothing_and_never_raise():
    p = right()
    p["a"]["1:1"]["columns"] = [[[[["x"]]]]]
    p["a"]["3:1"]["returns"] = {"nested": [1, 2, {"a": None}]}
    p["b"]["4:1"]["message"] = "; Did you mean " * 400_000
    p["b"]["7:1"]["message"] = {"not": "text"}
    p["a"]["6:1"]["kind"] = ["query"]
    r, raw, _ = score.score(GOLD, p)
    assert raw["families"]["V"]["credit"] == 0.0
    assert raw["families"]["B"]["credit"] == 0.0
    assert raw["families"]["EP"]["credit"] == 2.0
    assert raw["families"]["EM"]["credit"] == 0.0
    assert 0.0 <= r < 1.0


def test_output_reading():
    data = b"\n".join(
        [
            b'{"start":"1:1","status":"ok"}',
            b'{"start":"1:1","status":"error"}',
            b"not json",
            b"[1, 2]",
            b'{"start": 5}',
            b'   {"start":"2:1","status":"error","line":2,"column":1,"message":"m"}   ',
        ]
    )
    got = output.read_lines(data)
    assert set(got) == {"1:1", "2:1"} and got["1:1"]["status"] == "ok"


def test_ints_only_for_positions():
    p = right()
    p["b"]["4:1"]["line"] = 4.0
    p["b"]["7:1"]["column"] = True
    _, raw, _ = score.score(GOLD, p)
    assert raw["families"]["EP"]["credit"] == 0.0


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print(json.dumps({"ok": True}))
