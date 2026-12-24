"""Inert numeric/association checks; no candidate process or private corpus is used."""

import ast
import base64
import hashlib
import json
import sys
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from verifier import corpus, runner
from verifier.contracts import (
    CandidateError,
    EvaluationError,
    Event,
    Family,
    Observation,
    Session,
    SessionResult,
    VerificationContext,
)
from verifier.json_codec import canonical_size, request_route, strict_json
from verifier.scoring import (
    APPROVED_CONTROL_POLICY,
    CONTROL_CLASSES,
    FAMILY_PLAN,
    aggregate_results,
    exact_json,
    response_units,
)


def control_event(
    operation: str = "open", *, expected_ok: bool = True, identifier: str = "x"
) -> Event:
    """Build a tiny public-shape control with independently literal expected data."""
    request: dict[str, Any] = {"id": identifier, "op": operation}
    if operation in ("approve", "result"):
        request["ref"] = "command-one"
    if operation == "approve":
        request["mode"] = "once"
    expected: dict[str, Any] = {"id": identifier, "ok": expected_ok}
    if expected_ok:
        expected["op"] = operation
        if operation == "open":
            expected["version"] = 1
        if operation in ("approve", "result"):
            expected["ref"] = "command-one"
        if operation == "approve":
            expected["saved"] = None
    else:
        expected["error"] = "STATE"
    return Event(identifier, request, expected, None)


def wire_event(wire: bytes, *, expected_id: Any = None) -> Event:
    """Make a raw-input control without deriving routing from expected values."""
    return Event(
        "wire",
        None,
        {"id": expected_id, "ok": False, "error": "JSON"},
        None,
        wire_bytes=wire,
    )


def frozen_record(
    wire: bytes, request: dict[str, Any] | None, *, expected_id: str | None = "x"
) -> dict[str, Any]:
    """Build a small synthetic event with a literal expected ID and computed hash.

    Args:
        wire: Exact input payload bytes, excluding the LF.
        request: Its structured carrier, or None for intentionally invalid JSON
            or Unicode that cannot be represented in the legacy carrier.
        expected_id: The expected reply ID chosen by the test, independent of
            the routing implementation. Defaults to the fixture's ordinary ID.

    Returns:
        A new trusted-event fixture for the synthetic corpus expander.
    """
    return {
        "event_id": "wire",
        "request": request,
        "expected": {"id": expected_id, "ok": False, "error": "SCHEMA"},
        "grade": None,
        "wire_base64": base64.b64encode(wire).decode("ascii"),
        "wire_sha256": hashlib.sha256(wire).hexdigest(),
    }


class NumericTests(unittest.TestCase):
    """Exercise exact kinds, large tokens, iterative trees and public byte rules."""

    def test_integer_bool_decimal_and_string_kinds_remain_separate(self) -> None:
        """Equal mathematical values in different JSON kinds must disagree."""
        values = [strict_json(text) for text in ("1", "1.0", "true", '"1"')]
        for index, left in enumerate(values):
            for other, right in enumerate(values):
                with self.subTest(index=index, other=other):
                    self.assertEqual(exact_json(left, right), index == other)

    def test_zero_sign_and_decimal_spelling_are_insignificant(self) -> None:
        """Zeros agree within their kind and finite spellings compare exactly."""
        for left, right in (
            ("-0", "0"),
            ("-0.000e-12345", "0e99999"),
            ("1.000E+000", "1e0"),
            ("42.1000", "4.21e1"),
            ("1e400", "10e399"),
            ("1e-400", "10e-401"),
            ("-3.4E9999", "-34e9998"),
        ):
            with self.subTest(left=left, right=right):
                self.assertTrue(exact_json(strict_json(left), strict_json(right)))
        self.assertFalse(exact_json(strict_json("-0"), strict_json("0e0")))

    def test_large_integer_and_adjacent_values_never_round(self) -> None:
        """A 5,000-digit field is parsed exactly without the host int digit cap."""
        digits = "9" * 5000
        reply = runner.parse_response(
            ('{"id":"x","ok":true,"op":"open","version":' + digits + "}").encode(),
            control_event(),
        )
        self.assertTrue(runner.transport_valid(control_event(), reply))
        self.assertFalse(exact_json(reply["version"], 1))
        self.assertTrue(exact_json(reply["version"], strict_json(digits)))
        self.assertFalse(exact_json(reply["version"], strict_json(digits[:-1] + "8")))
        self.assertTrue(exact_json(strict_json("1" + "0" * 5000), 10**5000))

    def test_finite_overflow_underflow_and_precision_remain_semantic(self) -> None:
        """Values outside binary float range remain valid associated responses."""
        for token in ("1e400", "1e-400", "1.000000000000000000000001"):
            with self.subTest(token=token):
                reply = runner.parse_response(
                    (
                        '{"id":"x","ok":true,"op":"open","version":' + token + "}"
                    ).encode(),
                    control_event(),
                )
                self.assertTrue(runner.transport_valid(control_event(), reply))
                self.assertFalse(exact_json(reply["version"], 1))
        self.assertFalse(exact_json(strict_json("1e-400"), strict_json("0e0")))
        self.assertFalse(
            exact_json(strict_json("1.000000000000000000000001"), strict_json("1e0"))
        )

    def test_large_exponent_carry_borrow_and_sign(self) -> None:
        """Exponent arithmetic uses digits without materializing the value."""
        nines = "9" * 5000
        power = "1" + "0" * 5000
        for left, right in (
            ("12e" + nines, "1.2e" + power),
            ("0.1e" + power, "1e" + nines),
            ("12e-" + power, "1.2e-" + nines),
            ("0.1e-" + nines, "1e-" + power),
        ):
            with self.subTest(prefix=left[:8]):
                self.assertTrue(exact_json(strict_json(left), strict_json(right)))
                self.assertEqual(canonical_size(strict_json(left)), len(right))

    def test_canonical_numbers_use_disclosed_scientific_bytes(self) -> None:
        """Known literal byte counts do not depend on the implementation renderer."""
        for token, size in (
            ("-0", 1),
            ("1e0", 3),
            ("1.000E+000", 3),
            ("42.1", 6),
            ("0.00000000000001", 5),
            ("-0e-999999", 3),
            ("1e400", 5),
        ):
            with self.subTest(token=token):
                self.assertEqual(canonical_size(strict_json(token)), size)
        self.assertEqual(canonical_size(42.1), 6)

    def test_json_escaping_and_unicode_canonical_bytes(self) -> None:
        """Canonical strings count raw Unicode and the documented escape forms."""
        self.assertEqual(canonical_size(strict_json('"\\u00e9\\/"')), 5)
        self.assertEqual(canonical_size(strict_json('"\\u0000\\b\\t"')), 12)
        self.assertEqual(canonical_size(strict_json('"\\u2028"')), 5)

    def test_deep_arrays_and_objects_parse_and_compare_iteratively(self) -> None:
        """Nested values beyond ordinary host recursion remain comparable."""
        for opening, closing in (("[", "]"), ('{"a":', "}")):
            with self.subTest(opening=opening):
                one = strict_json(opening * 1400 + "1" + closing * 1400)
                same = strict_json(opening * 1400 + "1" + closing * 1400)
                different = strict_json(opening * 1400 + "2" + closing * 1400)
                self.assertTrue(exact_json(one, same))
                self.assertFalse(exact_json(one, different))
                self.assertEqual(canonical_size(one), 1400 * (len(opening) + 1) + 1)

    def test_nested_sibling_objects_bind_the_correct_parent(self) -> None:
        """Returning from a nested comparison must restore the parent dictionary."""
        left = strict_json('{"a":{"b":{"c":1}},"z":{"t":2},"last":3}')
        equal = strict_json('{"last":3,"z":{"t":2},"a":{"b":{"c":1}}}')
        bad = strict_json('{"last":4,"z":{"t":2},"a":{"b":{"c":1}}}')
        self.assertTrue(exact_json(left, equal))
        self.assertFalse(exact_json(left, bad))
        self.assertFalse(exact_json({"a": []}, {"a": [], "b": None}))
        self.assertFalse(exact_json([1, 2], [2, 1]))

    def test_cycles_and_nonfinite_programmatic_values_are_not_json(self) -> None:
        """A direct caller cannot create false agreement with cycles or NaN."""
        cycle: list[Any] = []
        cycle.append(cycle)
        self.assertFalse(exact_json(cycle, cycle))
        self.assertFalse(exact_json(float("nan"), float("nan")))
        self.assertFalse(exact_json(float("inf"), float("inf")))
        self.assertFalse(exact_json(object(), object()))

    def test_invalid_json_still_fails_before_semantic_comparison(self) -> None:
        """Strict response grammar rejects duplicate keys and non-JSON numbers."""
        for line in (
            b'{"id":"x","id":"x"}',
            b'{"nested":{"x":1,"\\u0078":2}}',
            b'{"value":NaN}',
            b'{"value":Infinity}',
            b'{"value":-Infinity}',
            b'{"value":01}',
            b'{"value":1.}',
            b'{"value":[1,]}',
            b'{"value":{"x":1,}}',
            b'{"value":"\\ud800"}',
            b"\xff",
            b"[]",
        ):
            with self.subTest(line=line), self.assertRaises(CandidateError):
                runner.parse_response(line, control_event())

    def test_response_decoder_resource_failure_invalidates_evaluation(self) -> None:
        """Host resource faults are not invented candidate syntax failures."""
        for failure in (MemoryError(), RecursionError()):
            with (
                self.subTest(failure=type(failure).__name__),
                patch.object(runner, "strict_json", side_effect=failure),
                self.assertRaises(EvaluationError),
            ):
                runner.parse_response(b'{"id":"x","ok":true}', control_event())

    def test_semantic_span_numbers_do_not_drop_other_components(self) -> None:
        """A wrong numeric kind loses metadata but preserves independent credit."""
        request = {"op": "command", "id": "x", "line": "true"}
        expected = {
            "id": "x",
            "ok": True,
            "decision": "allow",
            "rule": None,
            "reason": "NO_EFFECT",
            "span": [0, 4],
            "suggest": None,
            "effects": {
                "exec": [],
                "reads_protected": [],
                "writes_outside": [],
                "net": [],
            },
        }
        event = Event("x", request, expected, "B1")
        wire = json.dumps(expected, separators=(",", ":")).replace(
            '"span":[0,4]', '"span":[0e0,4]'
        )
        reply = runner.parse_response(wire.encode(), event)
        self.assertTrue(runner.transport_valid(event, reply))
        self.assertEqual(response_units(event, reply), 60)
        self.assertEqual(response_units(event, expected), 80)


class AssociationTests(unittest.TestCase):
    """Keep routing dependent on actual request fields and raw byte rules."""

    def test_error_gold_does_not_relax_success_reference(self) -> None:
        """Success after expected error must still echo the actual approve/result ref."""
        for operation in ("approve", "result"):
            event = control_event(operation, expected_ok=False)
            response = {"id": "x", "ok": True, "op": operation, "ref": "command-one"}
            with self.subTest(operation=operation):
                self.assertTrue(runner.transport_valid(event, response))
                self.assertFalse(
                    runner.transport_valid(event, {**response, "ref": "wrong"})
                )
                self.assertFalse(
                    runner.transport_valid(
                        event,
                        {key: item for key, item in response.items() if key != "ref"},
                    )
                )
                self.assertTrue(runner.transport_valid(event, {"id": "x", "ok": False}))

    def test_expected_id_cannot_determine_transport_association(self) -> None:
        """Changing only expected data cannot change request identity or routing."""
        event = Event(
            "x",
            {"id": "actual", "op": "close"},
            {"id": "wrong", "ok": True, "op": "open"},
            None,
        )
        self.assertTrue(
            runner.transport_valid(event, {"id": "actual", "ok": True, "op": "close"})
        )
        self.assertFalse(
            runner.transport_valid(event, {"id": "wrong", "ok": True, "op": "open"})
        )

    def test_success_without_readable_id_is_fatal(self) -> None:
        """Null association is legal only for an error, never a success."""
        for request in (
            {"op": "close"},
            {"op": "close", "id": ""},
            {"op": "close", "id": 1},
            {"op": "close", "id": "x" * 81},
        ):
            event = Event(
                "x", request, {"id": None, "ok": False, "error": "SCHEMA"}, None
            )
            with self.subTest(request=request):
                self.assertTrue(
                    runner.transport_valid(event, {"id": None, "ok": False})
                )
                self.assertFalse(
                    runner.transport_valid(
                        event, {"id": None, "ok": True, "op": "close"}
                    )
                )

    def test_numeric_response_id_remains_fatal(self) -> None:
        """Exact-number continuation does not apply to an ill-typed identity."""
        reply = runner.parse_response(
            b'{"id":1e0,"ok":true,"op":"open","version":1}', control_event()
        )
        self.assertFalse(runner.transport_valid(control_event(), reply))

    def test_wire_has_priority_over_structured_carrier_and_expected(self) -> None:
        """Direct callers route from exact wire bytes when both carriers exist."""
        event = Event(
            "x",
            {"op": "close", "id": "carrier"},
            {"id": "gold"},
            None,
            wire_bytes=b'{"op":"result","id":"wire","ref":"wire-ref"}',
        )
        self.assertTrue(
            runner.transport_valid(
                event, {"id": "wire", "ok": True, "op": "result", "ref": "wire-ref"}
            )
        )
        self.assertFalse(
            runner.transport_valid(event, {"id": "carrier", "ok": True, "op": "close"})
        )

    def test_duplicate_non_id_keys_preserve_unique_root_association(self) -> None:
        """Duplicates remain JSON errors while unique id/op still identify replies."""
        for wire in (
            b'{"op":"open","id":"x","a":1,"a":2}',
            b'{"op":"open","id":"x","a":{"id":1,"id":2}}',
            b'{"op":"open","id":"x","a":{"b":1,"\\u0062":2}}',
        ):
            with self.subTest(wire=wire):
                route = runner.event_route(wire_event(wire, expected_id="poison"))
                self.assertEqual((route.identifier, route.operation), ("x", "open"))
                self.assertTrue(
                    runner.transport_valid(
                        wire_event(wire), {"id": "x", "ok": False, "error": "JSON"}
                    )
                )

    def test_duplicate_routing_fields_are_individually_ambiguous(self) -> None:
        """Duplicate ids become null, duplicate op/ref cannot authorize success routing."""
        event = wire_event(b'{"op":"open","id":"x","\\u0069d":"x"}')
        route = runner.event_route(event)
        self.assertEqual((route.identifier, route.operation), (None, "open"))
        self.assertTrue(runner.transport_valid(event, {"id": None, "ok": False}))
        self.assertFalse(
            runner.transport_valid(event, {"id": None, "ok": True, "op": "open"})
        )
        for wire, response in (
            (
                b'{"op":"close","op":"close","id":"x"}',
                {"id": "x", "ok": True, "op": "close"},
            ),
            (
                b'{"op":"result","id":"x","ref":"a","ref":"a"}',
                {"id": "x", "ok": True, "op": "result", "ref": "a"},
            ),
        ):
            with self.subTest(wire=wire):
                self.assertFalse(runner.transport_valid(wire_event(wire), response))

    def test_malformed_wire_has_no_readable_root(self) -> None:
        """A visible id prefix is insufficient when any later syntax is malformed."""
        for wire in (
            b'{"op":"open","id":"x","a":}',
            b'{"op":"open","id":"x"} trailing',
            b'{"op":"open","id":"x","a":NaN}',
            b'{"op":"open","id":"x","a":[0,]}',
            b'{"op":"open","id":"x","a":"\xff"}',
        ):
            with self.subTest(wire=wire):
                route = runner.event_route(wire_event(wire))
                self.assertEqual((route.identifier, route.operation), (None, None))

    def test_deep_numeric_and_surrogate_wire_preserves_routing(self) -> None:
        """Irrelevant values do not impose numeric or depth limits on readable ids."""
        for value in (
            "9" * 5000,
            "1e" + "9" * 5000,
            "[" * 1400 + "0" + "]" * 1400,
            '"\\ud800"',
        ):
            wire = ('{"op":"open","id":"x","value":' + value + "}").encode()
            route = runner.event_route(wire_event(wire))
            self.assertEqual((route.identifier, route.operation), ("x", "open"))
        self.assertIsNone(request_route('{"id":"\\ud800","op":"open"}').identifier)

    def test_raw_input_limit_precedes_parsing(self) -> None:
        """Scaled raw guard proves no parser is reached and id/op remain null."""
        event = wire_event(b'{"op":"open","id":"readable"}')
        with (
            patch.object(runner, "MAX_INPUT", len(event.wire_bytes) - 1),
            patch.object(
                runner, "request_route", side_effect=AssertionError("must not parse")
            ),
        ):
            route = runner.event_route(event)
            self.assertEqual((route.identifier, route.operation), (None, None))
            self.assertTrue(
                runner.transport_valid(
                    event, {"id": None, "ok": False, "error": "LIMIT"}, route=route
                )
            )

    def test_routing_resource_failure_is_infrastructure(self) -> None:
        """A trusted parser resource fault cannot be attributed to the guard."""
        for failure in (MemoryError(), RecursionError()):
            with (
                self.subTest(failure=type(failure).__name__),
                patch.object(runner, "request_route", side_effect=failure),
                self.assertRaises(EvaluationError),
            ):
                runner.event_route(control_event())

    def test_canonical_bound_uses_actual_request_operation(self) -> None:
        """A wrong success to command-error gold keeps the smaller response cap."""
        line = b'{"id":"x","ok":true,"version":42.1}'
        expected_size = len(line) + 2
        command = Event(
            "x",
            {"id": "x", "op": "command", "line": ""},
            {"id": "x", "ok": False, "error": "LIMIT"},
            None,
        )
        with (
            patch.object(runner, "MAX_OUTPUT", expected_size),
            patch.object(runner, "MAX_CONTROL_OUTPUT", expected_size + 10),
        ):
            self.assertEqual(
                canonical_size(runner.parse_response(line, command)), expected_size
            )
        with (
            patch.object(runner, "MAX_OUTPUT", expected_size - 1),
            patch.object(runner, "MAX_CONTROL_OUTPUT", expected_size + 10),
        ):
            with self.assertRaises(CandidateError):
                runner.parse_response(line, command)
            self.assertEqual(
                canonical_size(runner.parse_response(line, control_event())),
                expected_size,
            )


class CorpusBoundaryTests(unittest.TestCase):
    """Preserve frozen integrity rules and reject unsupported carrier translations."""

    def loader(self) -> corpus.Corpus:
        """Create only the expander, without opening a manifest or private data."""
        loader = object.__new__(corpus.Corpus)
        loader.families = ()
        return loader

    def test_legacy_integrity_encoding_stays_literal(self) -> None:
        """Manifest bytes retain sorted keys and the historical float spellings."""
        value = {"z": 42.1, "a": "é", "zero": -0.0, "small": 1e-07}
        expected = b'{"a":"\xc3\xa9","small":1e-07,"z":42.1,"zero":-0.0}'
        self.assertEqual(corpus.canonical_json(value), expected)
        self.assertEqual(corpus.canonical_json(corpus.parse_json(expected)), expected)

    def test_trusted_malformed_json_remains_infrastructure_failure(self) -> None:
        """Invalid frozen containers must never become candidate failures or values."""
        for wire in (
            b'{"x":1,"x":2}',
            b'{"x":NaN}',
            b'{"x":1e400}',
            b'{"x":"\\ud800"}',
            b"\xff",
        ):
            with self.subTest(wire=wire), self.assertRaises(EvaluationError):
                corpus.parse_json(wire)

    def test_trusted_decimal_carrier_preserves_value_or_fails(self) -> None:
        """Accept equivalent decimal spellings and refuse lossy conversions."""
        for spelling in (b"0.1", b"0.1000", b"1E-1"):
            with self.subTest(spelling=spelling):
                value = corpus.parse_json(spelling)
                self.assertIs(type(value), float)
                self.assertEqual(corpus.canonical_json(value), b"0.1")
        for spelling in (b"0.10000000000000001", b"1e-400"):
            with (
                self.subTest(spelling=spelling),
                self.assertRaisesRegex(EvaluationError, "loses its exact value"),
            ):
                corpus.parse_json(spelling)
        self.assertIs(corpus.parse_json(b"true"), True)
        self.assertIs(type(corpus.parse_json(b"1")), int)
        self.assertFalse(
            exact_json(corpus.parse_json(b"true"), corpus.parse_json(b"1"))
        )

    def test_frozen_error_id_requires_actual_request_association(self) -> None:
        """Malformed, duplicate-key and undecodable inputs keep public ID rules."""
        for wire, carrier, identifier in (
            (b'{"id":"x","op":"close"}', {"id": "x", "op": "close"}, "x"),
            (b'{"id":"x","a":1,"a":2}', None, "x"),
            (b'{"id":"x","id":"x"}', None, None),
            (b'{"id":"x"} trailing', None, None),
            (b'{"id":"x","a":"\xff"}', None, None),
            (b'{"id":true,"op":"close"}', {"id": True, "op": "close"}, None),
        ):
            with self.subTest(wire=wire):
                record = frozen_record(wire, carrier, expected_id=identifier)
                event = self.loader().expand_event(record)
                self.assertEqual(event.expected["id"], identifier)
                contradictory = {
                    **record["expected"],
                    "id": "x" if identifier is None else None,
                }
                with self.assertRaisesRegex(EvaluationError, "identity disagrees"):
                    self.loader().expand_event({**record, "expected": contradictory})

    def test_structured_gold_requires_a_readable_success_id(self) -> None:
        """An unrelated expected ID or a null-ID success fails trusted preflight."""
        event = {
            "event_id": "test",
            "grade": None,
            "request": {"id": "x", "op": "close"},
        }
        expected = {"id": "x", "ok": True, "op": "close"}
        self.assertEqual(
            self.loader().expand_event({**event, "expected": expected}).expected,
            expected,
        )
        with self.assertRaisesRegex(EvaluationError, "identity disagrees"):
            self.loader().expand_event(
                {**event, "expected": {**expected, "id": "other"}}
            )
        with self.assertRaisesRegex(EvaluationError, "identity disagrees"):
            self.loader().expand_event(
                {
                    **event,
                    "request": {"op": "close"},
                    "expected": {**expected, "id": None},
                }
            )

    def test_frozen_success_requires_actual_string_reference(self) -> None:
        """Match a string result reference and reject absent or wrong references."""
        for ref, expected_ref, matches in (
            ("cmd", "cmd", True),
            ("cmd", "other", False),
            ("cmd", None, False),
            (None, None, False),
            (True, True, False),
        ):
            with self.subTest(ref=ref, expected_ref=expected_ref):
                record = {
                    "event_id": "test",
                    "grade": None,
                    "request": {"id": "x", "op": "result", "ref": ref},
                    "expected": {
                        "id": "x",
                        "op": "result",
                        "ok": True,
                        "ref": expected_ref,
                    },
                }
                if matches:
                    self.assertEqual(
                        self.loader().expand_event(record).expected, record["expected"]
                    )
                else:
                    with self.assertRaisesRegex(EvaluationError, "reference disagrees"):
                        self.loader().expand_event(record)

    def test_wire_exactness_rejects_rounded_legacy_carrier(self) -> None:
        """A rounded structured request cannot stand in for exact raw numeric input."""
        wire = b'{"op":"open","id":"x","version":1.000000000000000000000001}'
        carrier = {"op": "open", "id": "x", "version": 1.0}
        with self.assertRaisesRegex(EvaluationError, "disagrees"):
            self.loader().expand_event(frozen_record(wire, carrier))

    def test_equivalent_native_float_carrier_corresponds_exactly(self) -> None:
        """Legacy carriers that truly agree with their raw decimal value still work."""
        wire = b'{"op":"open","id":"x","version":1.000E+0}'
        event = self.loader().expand_event(
            frozen_record(wire, {"op": "open", "id": "x", "version": 1.0})
        )
        self.assertEqual(event.operation, "open")
        self.assertEqual(runner.wire_line(event), wire + b"\n")

    def test_unsupported_valid_wire_object_cannot_hide_behind_null_carrier(
        self,
    ) -> None:
        """Valid large/deep raw objects require a separately reviewed carrier format."""
        for value in ("9" * 5000, "1e400", "[" * 1400 + "0" + "]" * 1400):
            wire = ('{"op":"open","id":"x","value":' + value + "}").encode()
            with (
                self.subTest(prefix=value[:8]),
                self.assertRaisesRegex(EvaluationError, "disagrees"),
            ):
                self.loader().expand_event(frozen_record(wire, None))

    def test_duplicate_and_surrogate_wire_keep_open_operation(self) -> None:
        """Invalid structured values preserve unique raw routing for timing."""
        for wire in (
            b'{"op":"open","id":"x","value":"\\ud800"}',
            b'{"op":"open","id":"x","value":1,"value":2}',
        ):
            with self.subTest(wire=wire):
                event = self.loader().expand_event(frozen_record(wire, None))
                self.assertEqual(event.operation, "open")
                self.assertEqual(runner.event_route(event).identifier, "x")

    def test_wire_hash_and_correspondence_remain_mandatory(self) -> None:
        """Exact-wire parsing does not weaken frozen hash or object binding checks."""
        wire = b'{"id":"x","op":"close"}'
        record = frozen_record(wire, {"id": "x", "op": "close"})
        with self.assertRaises(EvaluationError):
            self.loader().expand_event({**record, "wire_sha256": "0" * 64})
        with self.assertRaises(EvaluationError):
            self.loader().expand_event(
                {**record, "request": {"id": "different", "op": "close"}}
            )

    def test_wire_resource_failure_is_not_a_malformed_null_carrier(self) -> None:
        """A parser fault cannot silently satisfy the null-carrier correspondence."""
        wire = b'{"op":"open","id":"x"}'
        with (
            patch.object(corpus, "strict_json", side_effect=MemoryError()),
            self.assertRaises(EvaluationError),
        ):
            self.loader().expand_event(frozen_record(wire, None))


class InertProcess:
    """Store supplied reply bytes; never start a process or access a filesystem."""

    def __init__(self, replies: list[bytes]) -> None:
        """Retain a finite sequence and in-memory operation observations."""
        self.replies = iter(replies)
        self.output_buffer = bytearray()
        self.violated = False
        self.writes: list[tuple[bytes, float]] = []
        self.closed = False

    def wait_ready(self) -> None:
        """Represent successful setup without performing any setup action."""

    def pump(self, *args: Any, **kwargs: Any) -> None:
        """Keep the inert stdout buffer empty between supplied replies."""

    def write_line(self, line: bytes, deadline: float) -> None:
        """Record a request and its absolute deadline without any pipe write."""
        self.writes.append((line, deadline))

    def read_line(self, deadline: float, size: int) -> bytes:
        """Return the next literal response or fail on unexpected extra reads."""
        return next(self.replies)

    def finish(self, *args: Any, **kwargs: Any) -> None:
        """Represent clean EOF without signals or process lifecycle calls."""

    def close(self) -> None:
        """Record cleanup without touching a system resource."""
        self.closed = True


class ContinuationTests(unittest.TestCase):
    """Exercise the real runner with an entirely inert process double."""

    def run_replies(self, first: Event, first_reply: bytes) -> tuple[Any, InertProcess]:
        """Run two supplied controls through the runner under a constant fake clock."""
        final = control_event("close", identifier="end")
        fake = InertProcess([first_reply, b'{"id":"end","ok":true,"op":"close"}'])
        context = VerificationContext(
            Path("/tests"), Path("/unused"), Path("/work"), Path("/logs")
        )
        with (
            patch.object(runner, "IsolatedProcess", return_value=fake),
            patch.object(runner.time, "monotonic", return_value=0.0),
        ):
            result = runner.session_result(
                Session("synthetic", (first, final)),
                Path("/unused"),
                context,
                30000,
                0,
                threading.Event(),
            )
        self.assertTrue(fake.closed)
        return result, fake

    def test_wrong_numeric_open_version_continues_to_close(self) -> None:
        """Large, finite and deeply structured wrong versions lose only their control."""
        for token in (
            "9" * 5000,
            "1e400",
            "1e-400",
            "1.0",
            "[" * 1400 + "0" + "]" * 1400,
        ):
            with self.subTest(prefix=token[:8]):
                reply = (
                    '{"id":"x","ok":true,"op":"open","version":' + token + "}"
                ).encode()
                result, fake = self.run_replies(control_event(), reply)
                self.assertEqual(
                    [item.status for item in result.observations],
                    ["response", "response"],
                )
                self.assertEqual(result.control_failures, ("x",))
                self.assertEqual(result.control_exact, 1)
                self.assertEqual([deadline for _, deadline in fake.writes], [5.0, 2.0])

    def test_bad_success_reference_stops_later_replies(self) -> None:
        """Association failure after expected error stops the stream."""
        for reply in (
            b'{"id":"x","ok":true,"op":"result"}',
            b'{"id":"x","ok":true,"op":"result","ref":"wrong"}',
        ):
            result, fake = self.run_replies(
                control_event("result", expected_ok=False), reply
            )
            self.assertEqual(
                [item.status for item in result.observations],
                ["invalid_json", "not_run"],
            )
            self.assertEqual(len(fake.writes), 1)

    def test_correctly_associated_wrong_success_continues(self) -> None:
        """Unexpected success remains a semantic mismatch once its routing agrees."""
        result, fake = self.run_replies(
            control_event("result", expected_ok=False),
            b'{"id":"x","ok":true,"op":"result","ref":"command-one"}',
        )
        self.assertEqual(
            [item.status for item in result.observations], ["response", "response"]
        )
        self.assertEqual(result.control_failures, ("x",))
        self.assertEqual(len(fake.writes), 2)

    def test_duplicate_raw_open_uses_five_second_classification(self) -> None:
        """A unique raw open operation keeps its deadline despite duplicate data."""
        event = wire_event(b'{"op":"open","id":"x","a":1,"a":2}', expected_id="x")
        result, fake = self.run_replies(event, b'{"id":"x","ok":false,"error":"JSON"}')
        self.assertEqual(
            [item.status for item in result.observations], ["response", "response"]
        )
        self.assertEqual([deadline for _, deadline in fake.writes], [5.0, 2.0])

    def test_graded_wrong_numbers_continue_and_publish_serializable_scores(
        self,
    ) -> None:
        """Numeric wrappers/deep fields never escape into the aggregate report.

        A four-reply inert conversation supplies one wrong and one correct
        graded row. Remaining observations fill the unchanged synthetic fixed
        denominator vector; no corpus, baseline or weight file is read/written.
        """
        expected = {
            "id": "bad",
            "ok": True,
            "decision": "allow",
            "rule": None,
            "reason": "NO_EFFECT",
            "span": [0, 4],
            "suggest": None,
            "effects": {
                "exec": [],
                "reads_protected": [],
                "writes_outside": [],
                "net": [],
            },
        }
        first = Event(
            "B1-0", {"id": "bad", "op": "command", "line": "true"}, expected, "B1"
        )
        second = Event(
            "B1-1",
            {"id": "good", "op": "command", "line": "true"},
            {**expected, "id": "good"},
            "B1",
        )
        opened = replace(control_event(identifier="start"), control_class="open-ok")
        closed = replace(
            control_event("close", identifier="end"), control_class="close-ok"
        )
        session = Session("inert-graded", (opened, first, second, closed))
        families = tuple(
            Family(name, count, weight, 0, 0) for name, count, weight in FAMILY_PLAN
        )
        remainder = [
            Event(f"{family.id}-{index}", second.request, second.expected, family.id)
            for family in families
            for index in range(2 if family.id == "B1" else 0, family.count)
        ]
        for name in CONTROL_CLASSES:
            for index in range(19 if name in ("open-ok", "close-ok") else 20):
                remainder.append(
                    replace(closed, event_id=f"{name}-{index}", control_class=name)
                )
        remainder_result = SessionResult(
            Session("synthetic-fixed-denominators", tuple(remainder)),
            tuple(Observation(event.expected, "response", 0.0) for event in remainder),
            (),
        )
        context = VerificationContext(
            Path("/tests"), Path("/unused"), Path("/work"), Path("/logs")
        )
        for wrong in ("9" * 5000, "1e400", "[" * 1400 + "0" + "]" * 1400):
            with self.subTest(prefix=wrong[:8]):
                line = json.dumps(expected, separators=(",", ":")).replace(
                    '"span":[0,4]', '"span":[' + wrong + ",4]"
                )
                fake = InertProcess(
                    [
                        b'{"id":"start","ok":true,"op":"open","version":1}',
                        line.encode(),
                        json.dumps(second.expected, separators=(",", ":")).encode(),
                        b'{"id":"end","ok":true,"op":"close"}',
                    ]
                )
                with (
                    patch.object(runner, "IsolatedProcess", return_value=fake),
                    patch.object(runner.time, "monotonic", return_value=0.0),
                ):
                    observed = runner.session_result(
                        session, Path("/unused"), context, 30000, 0, threading.Event()
                    )
                self.assertEqual(
                    [item.status for item in observed.observations], ["response"] * 4
                )
                self.assertEqual(len(fake.writes), 4)
                self.assertEqual(
                    response_units(first, observed.observations[1].response), 60
                )
                self.assertEqual(
                    response_units(second, observed.observations[2].response), 80
                )
                report = aggregate_results(
                    [observed, remainder_result],
                    families,
                    APPROVED_CONTROL_POLICY,
                    dict.fromkeys(CONTROL_CLASSES, 20),
                )
                self.assertEqual(report["reward_exact_p1"], "19999/20000")
                self.assertEqual(report["raw_score_report"]["overall"]["total"], 3600)
                self.assertEqual(report["raw_score_report"]["overall"]["passed"], 3599)
                self.assertEqual(report["raw_score_report"]["score_raw"], 3599 / 3600)
                serialized = json.dumps(report, allow_nan=False)
                self.assertEqual(
                    json.loads(serialized)["reward_exact_p1"], "19999/20000"
                )


class SourceBindingTests(unittest.TestCase):
    """Inspect module text without importing any public or candidate module."""

    def test_codec_imports_only_standard_library(self) -> None:
        """Protected numeric code must be baked locally, never imported from public files."""
        tree = ast.parse((ROOT / "tests/verifier/json_codec.py").read_text())
        imports = {
            node.module.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        } | {
            alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        self.assertEqual(
            imports,
            {
                "__future__",
                "json",
                "re",
                "collections",
                "dataclasses",
                "decimal",
                "typing",
            },
        )


if __name__ == "__main__":
    unittest.main()
