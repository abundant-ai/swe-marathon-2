"""Synthetic public-client transport and accounting checks.

These tests use toy request/reply pairs and mocked pipes and processes. Set the
import path to environment/platform. They load no candidate, task example,
verifier, reference or private dependency file.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import selectors
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import examples
import guard_client as client_module
from guard_client import (
    ASSESSMENT_LIMIT,
    EMITTED_LIMIT,
    OTHER_LIMIT,
    GuardClient,
    GuardLocalError,
    GuardTransportError,
    ReplyRoute,
    request_route,
    response_object,
    strict_json,
)


def wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def exact_size(value, field, size):
    value = dict(value)
    value[field] = ""
    value[field] = "x" * (size - len(wire(value)))
    return wire(value)


def open_version_reply(number):
    return b'{"id":"x","ok":true,"op":"open","version":' + number + b"}"


def nested_json(leaf: str) -> str:
    """Wrap caller-supplied JSON text in 2,000 containers without parsing it."""
    return '{"k":[' * 1000 + leaf + "]}" * 1000


class ResponseChecks(unittest.TestCase):
    def test_raw_routing_and_readable_root_id(self):
        self.assertEqual(request_route('{"op":"open","id":"o"}').operation, "open")
        self.assertEqual(
            request_route('{"op":"open","id":"o","x":1,"x":2}').identifier, "o"
        )
        self.assertIsNone(request_route('{"id":"o","i\\u0064":"o"}').identifier)
        self.assertEqual(
            request_route('{"id":"o","nested":{"id":1,"id":2}}').identifier, "o"
        )
        self.assertEqual(
            request_route('{"id":"o","irrelevant":1e9999}').identifier, "o"
        )
        for text in (
            '{"id":"o"',
            "[]",
            '{"id":false}',
            '{"id":""}',
            '{"id":"\\ud800"}',
        ):
            with self.subTest(text=text):
                self.assertIsNone(request_route(text).identifier)

    def test_deep_raw_routing_preserves_unique_root_fields(self) -> None:
        """Keep actual root associations through nested and unrelated duplicates."""
        nested = nested_json('{"id":"nested","i\\u0064":"nested","x":1,"x":2}')
        fields = '"id":"root","op":"approve","ref":"c","mode":"always"'
        for raw in (
            "{" + fields + ',"extra":' + nested + "}",
            '{"extra":' + nested + "," + fields + "}",
            "{" + fields + ',"extra":' + nested + ',"extra":0}',
        ):
            with self.subTest(prefix=raw[:60]):
                self.assertEqual(
                    request_route(raw), ReplyRoute("root", "approve", "c", "always")
                )
        for duplicate, expected in (
            ('"i\\u0064":"root"', ReplyRoute(None, "approve", "c", "always")),
            ('"op":"approve"', ReplyRoute("root", None, "c", "always")),
            ('"ref":"c"', ReplyRoute("root", "approve", None, "always")),
            ('"mode":"always"', ReplyRoute("root", "approve", "c", None)),
        ):
            with self.subTest(duplicate=duplicate):
                raw = "{" + fields + ',"extra":' + nested + "," + duplicate + "}"
                self.assertEqual(request_route(raw), expected)

    def test_deep_raw_routing_checks_complete_json_grammar(self) -> None:
        """Reject bad nested syntax even after a readable id has been seen."""
        for leaf in (
            "[1,]",
            "[1 2]",
            "[1",
            '{"x":1,}',
            '{"x" 1}',
            '{"x":}',
            '{"x";1}',
            '"bad\\q"',
            '"bad\x01"',
            "01",
            "1e",
            "NaN",
            "Infinity",
        ):
            with self.subTest(leaf=leaf):
                raw = '{"id":"root","op":"open","extra":' + nested_json(leaf) + "}"
                self.assertEqual(request_route(raw), ReplyRoute(None, None))
        complete = '{"id":"root","op":"open","extra":' + nested_json("0") + "}"
        for raw in (complete[:-1], complete + " null", complete + ","):
            with self.subTest(suffix=raw[-20:]):
                self.assertEqual(request_route(raw), ReplyRoute(None, None))
        for leaf in ('{"a":[],"b":{},"s":"[\\"}\\n]"}', "1e" + "9" * 5000):
            with self.subTest(leaf=leaf[:30]):
                raw = '{"id":"root","op":"open","extra":' + nested_json(leaf) + "}"
                self.assertEqual(request_route(raw), ReplyRoute("root", "open"))

    def test_raw_unicode_and_decoded_id_bounds_keep_their_distinction(self) -> None:
        """Separate unencodable raw text, escaped surrogates and id byte bounds."""
        self.assertEqual(
            request_route('{"id":"root","extra":"\ud800"}'), ReplyRoute(None, None)
        )
        self.assertEqual(
            request_route('{"id":"root","extra":"\\ud800"}').identifier, "root"
        )
        for identifier, expected in (
            ("é" * 40, "é" * 40),
            ("é" * 41, None),
            ("a\0b", None),
            ("\ud800", None),
            ("", None),
        ):
            with self.subTest(length=len(identifier)):
                raw = json.dumps({"id": identifier})
                self.assertEqual(request_route(raw).identifier, expected)

    def test_deep_response_duplicates_still_fail_strict_decoding(self) -> None:
        """A routing parse cannot weaken duplicate rejection for response trees."""
        for leaf in ('{"x":1,"x":2}', '{"key":1,"k\\u0065y":2}'):
            with self.subTest(leaf=leaf), self.assertRaises(GuardTransportError):
                response_object(
                    open_version_reply(nested_json(leaf).encode("utf-8")),
                    ReplyRoute("x", "open"),
                )

    def test_route_resource_failures_are_local_errors(self) -> None:
        """Resource exhaustion must not invent a null-id candidate response."""
        for failure in (
            MemoryError("synthetic allocation"),
            RecursionError("synthetic"),
        ):
            with (
                self.subTest(kind=type(failure).__name__),
                patch.object(client_module, "_decode_json", side_effect=failure),
                self.assertRaises(GuardLocalError) as caught,
            ):
                request_route('{"id":"root","op":"open"}')
            self.assertIs(caught.exception.original_error, failure)
            self.assertIs(caught.exception.__cause__, failure)

    def test_strict_response_decoding(self):
        route = ReplyRoute("x", "command")
        for line in (
            b'{"id":"x","ok":true,"id":"x"}',
            b'{"id":"x","ok":true,"i\\u0064":"x"}',
            b'{"id":"x","ok":true,"reason":NaN}',
            b'{"id":"x","ok":true,"reason":Infinity}',
            b'{"id":"x","ok":true,"reason":-Infinity}',
            b'{"id":"x","ok":true,"reason":1e}',
            b'{"id":"x","ok":true,"reason":01}',
            b'{"id":"x","ok":true,"reason":"\\ud800"}',
            b'{"id":"x","ok":true,"reason":"\xff"}',
            '{"id":"x","ok":true}'.encode("utf-16"),
            b"[]",
        ):
            with self.subTest(line=line[:70]), self.assertRaises(GuardTransportError):
                response_object(line, route)

    def test_iterative_containers_preserve_json_grammar(self):
        self.assertEqual(
            strict_json(' \t{"e": {}, "x": [true, false, null, {"s": "]\\n}"}]}\r\n'),
            {"e": {}, "x": [True, False, None, {"s": "]\n}"}]},
        )
        for malformed in (
            "[1,]",
            "[1 2]",
            "[1",
            '{"x":1,}',
            '{"x" 1}',
            '{"x":}',
            '{"x":{"key":1,"k\\u0065y":2}}',
            '{"x":1} null',
        ):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                strict_json(malformed)

    def test_deep_json_compacts_and_compares_at_the_actual_leaf(self):
        prefix, suffix = '{"k":[' * 1000, "]}" * 1000
        left = strict_json(prefix + "1" + suffix)
        self.assertEqual(
            "".join(client_module.compact_json_parts(left)), prefix + "1" + suffix
        )
        self.assertIsNone(
            examples.first_difference(left, strict_json(prefix + "1" + suffix))
        )
        difference = examples.first_difference(left, strict_json(prefix + "2" + suffix))
        self.assertEqual(difference.count(".k[0]"), 1000)
        self.assertTrue(difference.endswith("expected 1, received 2"))

    def test_large_integer_and_finite_exponent_keep_an_associated_reply(self):
        route = ReplyRoute("x", "open")
        for number in (b"9" * 5000, b"-" + b"9" * 5000, b"1e400", b"1e999", b"1e-400"):
            with self.subTest(kind=number[:10], size=len(number)):
                parsed = response_object(open_version_reply(number), route)
                self.assertIsNone(
                    examples.first_difference(
                        parsed["version"], strict_json(number.decode())
                    )
                )
                self.assertIsNotNone(examples.first_difference(1, parsed["version"]))

    def test_large_integer_canonical_size_is_exact(self):
        route = ReplyRoute("x", "open")
        available = OTHER_LIMIT - len(open_version_reply(b""))
        exact = open_version_reply(b"9" * available)
        self.assertEqual(len(exact), OTHER_LIMIT)
        response_object(exact, route)
        with self.assertRaisesRegex(GuardTransportError, "canonical byte allowance"):
            response_object(open_version_reply(b"9" * (available + 1)), route)
        with patch.object(client_module, "OTHER_LIMIT", len(open_version_reply(b"0"))):
            response_object(open_version_reply(b"-0"), route)

    def test_scientific_byte_count_ignores_decimal_spelling(self):
        route = ReplyRoute("x", "open")
        canonical = open_version_reply(b"1e0")
        alternative = open_version_reply(b"1.00E+" + b"0" * 5000)
        with patch.object(client_module, "OTHER_LIMIT", len(canonical)):
            response_object(canonical, route)
            response_object(alternative, route)
        with patch.object(client_module, "OTHER_LIMIT", len(canonical) - 1):
            for line in (canonical, alternative):
                with self.assertRaisesRegex(
                    GuardTransportError, "canonical byte allowance"
                ):
                    response_object(line, route)
        raw = open_version_reply(b"42.1")
        with (
            patch.object(client_module, "OTHER_LIMIT", len(raw)),
            self.assertRaisesRegex(GuardTransportError, "canonical byte allowance"),
        ):
            response_object(raw, route)  # The canonical token 4.21e1 uses six bytes.

    def test_decimal_comparison_keeps_exact_values_and_numeric_kinds(self):
        for left, right in (
            ("1.00000000000000001", "1.00000000000000002"),
            ("1e-400", "2e-400"),
            ("1e-400", "0.0"),
            ("1e400", "1e401"),
            ("1", "1e0"),
            ("1", "1.0"),
            ("1", "true"),
            ('"1.0"', "1.0"),
        ):
            with self.subTest(left=left, right=right):
                self.assertIsNotNone(
                    examples.first_difference(strict_json(left), strict_json(right))
                )
        nines = "9" * 5000
        power = "1" + "0" * 5000
        for left, right in (
            ("1.000E+000400", "10e399"),
            ("-0e-" + nines, "0.0"),
            ("10e" + nines, "1e" + power),
            ("0.1e" + power, "1e" + nines),
            ("10e-" + power, "1e-" + nines),
            ("0.1e-" + nines, "1e-" + power),
        ):
            with self.subTest(left=left[:15], right=right[:15]):
                lvalue, rvalue = strict_json(left), strict_json(right)
                self.assertIsNone(examples.first_difference(lvalue, rvalue))
                self.assertEqual(
                    "".join(
                        client_module.compact_json_parts(lvalue, canonical_numbers=True)
                    ),
                    "".join(
                        client_module.compact_json_parts(rvalue, canonical_numbers=True)
                    ),
                )

    def test_long_integer_comparison_diagnostic_does_not_convert_unbounded_text(self):
        token = "1" + "0" * 5000
        parsed = strict_json(token)
        self.assertIsNone(examples.first_difference(10**5000, parsed))
        difference = examples.first_difference(parsed, strict_json(token[:-1] + "1"))
        self.assertIn("byte 5001", difference)
        self.assertIn("5001 number bytes", difference)
        self.assertLess(len(difference), 180)

    def test_fatal_envelope_and_nonfatal_semantic_fields(self):
        route = ReplyRoute("x", "command")
        for value in (
            {"ok": True},
            {"id": "wrong", "ok": True},
            {"id": "x", "ok": 1},
            {"id": "x", "ok": True, "diagnostic": "unexpected"},
        ):
            with self.subTest(value=value), self.assertRaises(GuardTransportError):
                response_object(wire(value), route)
        for value in (
            {"id": "x", "ok": True},
            {"id": "x", "ok": True, "decision": []},
            {"id": "x", "ok": False},
            {"id": "x", "ok": False, "error": ["STATE"]},
        ):
            self.assertEqual(response_object(wire(value), route), value)
        approval = ReplyRoute("a", "approve", "x")
        for value in (
            {"id": "a", "ok": True, "op": "result", "ref": "x"},
            {"id": "a", "ok": True, "op": "approve", "ref": "wrong"},
        ):
            with self.assertRaises(GuardTransportError):
                response_object(wire(value), approval)
        saved_mismatch = {
            "id": "a",
            "ok": True,
            "op": "approve",
            "ref": "x",
            "saved": 17,
        }
        self.assertEqual(
            response_object(wire(saved_mismatch), approval), saved_mismatch
        )
        # A caller expecting an error cannot disable success-only association.
        with self.assertRaises(GuardTransportError):
            response_object(b'{"id":"a","ok":true,"op":"approve"}', approval)
        actual_error = {"id": "a", "ok": False, "error": "STATE"}
        self.assertEqual(response_object(wire(actual_error), approval), actual_error)
        with self.assertRaises(GuardTransportError):
            response_object(
                b'{"id":"x","ok":true,"op":"unknown"}', ReplyRoute("x", "unknown")
            )

    def test_request_derived_canonical_and_emitted_boundaries(self):
        # No decision key: the command category still determines the bound.
        assessment = {"id": "x", "ok": True}
        route = ReplyRoute("x", "command")
        response_object(exact_size(assessment, "reason", ASSESSMENT_LIMIT), route)
        with self.assertRaises(GuardTransportError):
            response_object(
                exact_size(assessment, "reason", ASSESSMENT_LIMIT + 1), route
            )
        control = {"id": "x", "ok": True, "op": "open"}
        control_route = ReplyRoute("x", "open")
        response_object(exact_size(control, "version", OTHER_LIMIT), control_route)
        with self.assertRaises(GuardTransportError):
            response_object(
                exact_size(control, "version", OTHER_LIMIT + 1), control_route
            )
        minimal = wire(assessment)
        response_object(b" " * (EMITTED_LIMIT - len(minimal)) + minimal, route)
        with self.assertRaises(GuardTransportError):
            response_object(b" " * (EMITTED_LIMIT + 1 - len(minimal)) + minimal, route)
        escaped = b'{"id":"x","ok":true,"reason":"\\u2028\\u00e9"}'
        self.assertEqual(response_object(escaped, route)["reason"], "\u2028é")

    def test_decoder_and_canonicalizer_recursion_are_transport_failures(self):
        for target, name in (
            (client_module, "strict_json"),
            (client_module.json, "dumps"),
        ):
            with (
                patch.object(target, name, side_effect=RecursionError),
                self.assertRaises(GuardTransportError),
            ):
                response_object(b'{"id":"x","ok":true}', ReplyRoute("x", "command"))

    def test_success_requires_a_readable_request_id_for_every_operation(self):
        for request, reply in (
            ('{"op":"open"}', {"id": None, "ok": True, "op": "open", "version": 1}),
            (
                '{"op":"command","id":false}',
                {"id": None, "ok": True, "decision": "allow"},
            ),
            ('{"op":"edit","id":""}', {"id": None, "ok": True, "decision": "allow"}),
            (
                '{"op":"approve","ref":"c","mode":"once"}',
                {"id": None, "ok": True, "op": "approve", "ref": "c", "saved": None},
            ),
            (
                '{"op":"result","id":null,"ref":"c"}',
                {"id": None, "ok": True, "op": "result", "ref": "c"},
            ),
            (
                '{"op":"close","id":"a","id":"a"}',
                {"id": None, "ok": True, "op": "close"},
            ),
        ):
            with self.subTest(request=request):
                route = request_route(request)
                self.assertIsNone(route.identifier)
                with self.assertRaisesRegex(GuardTransportError, "readable request id"):
                    response_object(wire(reply), route)
        with self.assertRaises(GuardTransportError):
            response_object(
                b'{"id":null,"ok":false,"error":"JSON"}',
                request_route('{"op":"open","id":"readable","x":1,"x":2}'),
            )


def mock_client():
    """Construct no process and no OS descriptors; all operations stay mocked."""
    client = GuardClient.__new__(GuardClient)
    stdin, stdout = Mock(), Mock()
    stdin.fileno.return_value = 101
    stdout.fileno.return_value = 102
    process = Mock(stdin=stdin, stdout=stdout)
    process.poll.return_value = None

    def waited(**kwargs):
        process.poll.return_value = 0
        return 0

    process.wait.side_effect = waited
    client.process = process
    client.selector = Mock()
    client.buffer = bytearray()
    client.failed = client.closed = client.stdout_eof = False
    client._failure = None
    client.cleanup_error = None
    return client


class StreamChecks(unittest.TestCase):
    def test_raw_routing_resource_failure_precedes_any_io(self) -> None:
        """Leave the candidate unjudged when the local route cannot be read."""
        client = mock_client()
        failure = MemoryError("synthetic allocation")
        with (
            patch.object(client_module, "_decode_json", side_effect=failure),
            patch.object(client_module.os, "read") as read,
            patch.object(client_module.os, "write") as write,
            self.assertRaises(GuardLocalError) as caught,
        ):
            client.request('{"id":"root","op":"open"}')
        self.assertIs(caught.exception.original_error, failure)
        read.assert_not_called()
        write.assert_not_called()
        client.selector.register.assert_not_called()
        self.assertFalse(client.failed)

    def test_raw_input_byte_limit_precedes_routing_and_io(self) -> None:
        """Use a small stand-in bound to check the existing local input guard."""
        client = mock_client()
        raw = '{"op":"open","id":"root","extra":"é"}'
        with (
            patch.object(client_module, "INPUT_LIMIT", len(raw.encode("utf-8")) - 1),
            patch.object(client_module, "request_route") as route,
            patch.object(client_module.os, "read") as read,
            patch.object(client_module.os, "write") as write,
            self.assertRaisesRegex(ValueError, "input line limit"),
        ):
            client.request(raw)
        route.assert_not_called()
        read.assert_not_called()
        write.assert_not_called()
        self.assertFalse(client.failed)

    def test_unencodable_raw_input_is_local_before_routing_and_io(self) -> None:
        """The str-only public API cannot send malformed UTF-8 bytes."""
        client = mock_client()
        with (
            patch.object(client_module, "request_route") as route,
            patch.object(client_module.os, "write") as write,
            self.assertRaisesRegex(ValueError, "cannot be encoded"),
        ):
            client.request('{"id":"root","extra":"\ud800"}')
        route.assert_not_called()
        write.assert_not_called()
        self.assertFalse(client.failed)

    def test_successful_null_id_reply_fails_the_actual_transport_path(self):
        client = mock_client()
        raw = '{"op":"open"}'
        client.selector.select.side_effect = [
            [(SimpleNamespace(fileobj=client.process.stdin), selectors.EVENT_WRITE)],
            [(SimpleNamespace(fileobj=client.process.stdout), selectors.EVENT_READ)],
        ]
        reply = b'{"id":null,"ok":true,"op":"open","version":1}\n'
        with (
            patch.object(
                client_module.os,
                "read",
                side_effect=[BlockingIOError(), reply, BlockingIOError()],
            ),
            patch.object(
                client_module.os, "write", side_effect=lambda fd, data: len(data)
            ),
            self.assertRaisesRegex(GuardTransportError, "readable request id"),
        ):
            client.request(raw)
        self.assertTrue(client.failed)

    def test_matching_null_errors_and_readable_success_pass_the_transport_path(self):
        for raw, reply in (
            ('{"op":"open"}', {"id": None, "ok": False, "error": "SCHEMA"}),
            ('{"op":"open","id":"x"', {"id": None, "ok": False, "error": "JSON"}),
            (
                '{"op":"open","id":"x","id":"x"}',
                {"id": None, "ok": False, "error": "JSON"},
            ),
            (
                '{"op":"open","id":"x"}',
                {"id": "x", "ok": True, "op": "open", "version": 1},
            ),
        ):
            with self.subTest(raw=raw):
                client = mock_client()
                client.selector.select.side_effect = [
                    [
                        (
                            SimpleNamespace(fileobj=client.process.stdin),
                            selectors.EVENT_WRITE,
                        )
                    ],
                    [
                        (
                            SimpleNamespace(fileobj=client.process.stdout),
                            selectors.EVENT_READ,
                        )
                    ],
                ]
                with (
                    patch.object(
                        client_module.os,
                        "read",
                        side_effect=[
                            BlockingIOError(),
                            wire(reply) + b"\n",
                            BlockingIOError(),
                            BlockingIOError(),
                        ],
                    ),
                    patch.object(
                        client_module.os,
                        "write",
                        side_effect=lambda fd, data: len(data),
                    ),
                ):
                    self.assertEqual(client.request(raw), reply)
                self.assertFalse(client.failed)

    def test_object_request_writes_long_int_and_exact_decimal_without_host_conversion(
        self,
    ):
        client = mock_client()
        client.selector.select.side_effect = [
            [(SimpleNamespace(fileobj=client.process.stdin), selectors.EVENT_WRITE)],
            [(SimpleNamespace(fileobj=client.process.stdout), selectors.EVENT_READ)],
        ]
        with (
            patch.object(
                client_module.os,
                "read",
                side_effect=[
                    BlockingIOError(),
                    b'{"id":"x","ok":false,"error":"SCHEMA"}\n',
                    BlockingIOError(),
                    BlockingIOError(),
                ],
            ),
            patch.object(
                client_module.os, "write", side_effect=lambda fd, data: len(data)
            ) as write,
        ):
            client.request(
                {
                    "op": "open",
                    "id": "x",
                    "integers": [10**5000, strict_json("-" + "9" * 5000)],
                    "decimal": strict_json("1.00000000000000001E400"),
                }
            )
        expected = (
            b'{"op":"open","id":"x","integers":[1'
            + b"0" * 5000
            + b",-"
            + b"9" * 5000
            + b'],"decimal":1.00000000000000001E400}\n'
        )
        write.assert_called_once_with(client.process.stdin.fileno(), expected)

    def test_circular_object_request_is_local_and_never_transmitted(self):
        client = mock_client()
        circular = []
        circular.append(circular)
        with (
            patch.object(client_module.os, "write") as write,
            self.assertRaisesRegex(ValueError, "cannot be encoded"),
        ):
            client.request({"op": "open", "id": "x", "circular": circular})
        write.assert_not_called()
        self.assertFalse(client.failed)

    def test_raw_open_keeps_five_seconds_other_request_keeps_two(self):
        for operation, budget in (("open", 5.0), ("close", 2.0)):
            client = mock_client()
            client.selector.select.side_effect = [
                [
                    (
                        SimpleNamespace(fileobj=client.process.stdin),
                        selectors.EVENT_WRITE,
                    )
                ],
                [
                    (
                        SimpleNamespace(fileobj=client.process.stdout),
                        selectors.EVENT_READ,
                    )
                ],
            ]
            reply = wire({"id": "x", "ok": True, "op": operation}) + b"\n"
            with (
                patch.object(
                    client_module.os,
                    "read",
                    side_effect=[
                        BlockingIOError(),
                        reply,
                        BlockingIOError(),
                        BlockingIOError(),
                    ],
                ),
                patch.object(
                    client_module.os, "write", side_effect=lambda fd, data: len(data)
                ),
                patch.object(client_module.time, "monotonic", return_value=10.0),
            ):
                client.request('{"op":"' + operation + '","id":"x"}')
            self.assertEqual(
                [call.args for call in client.selector.select.call_args_list],
                [(budget,), (budget,)],
            )

    def test_unsolicited_output_prevents_the_next_send(self):
        client = mock_client()
        with (
            patch.object(client_module.os, "read", return_value=b"X"),
            patch.object(client_module.os, "write") as write,
        ):
            with self.assertRaises(GuardTransportError):
                client.request({"id": "x", "op": "command"})
            write.assert_not_called()
        self.assertTrue(client.failed)

    def test_two_lines_fail_even_while_input_write_is_blocked(self):
        client = mock_client()
        client.selector.select.return_value = [
            (SimpleNamespace(fileobj=client.process.stdin), selectors.EVENT_WRITE),
            (SimpleNamespace(fileobj=client.process.stdout), selectors.EVENT_READ),
        ]
        with (
            patch.object(
                client_module.os, "read", side_effect=[BlockingIOError(), b"{}\n{}\n"]
            ),
            patch.object(client_module.os, "write", side_effect=BlockingIOError()),
            self.assertRaises(GuardTransportError),
        ):
            client.request({"id": "x", "op": "command"})
        self.assertTrue(client.failed)

    def test_single_matching_reply_before_final_lf_is_fatal_in_either_event_order(self):
        request = {"id": "x", "op": "command"}
        encoded_size = len(wire(request)) + 1
        for read_first in (True, False):
            with self.subTest(read_first=read_first):
                client = mock_client()
                writable = (
                    SimpleNamespace(fileobj=client.process.stdin),
                    selectors.EVENT_WRITE,
                )
                readable = (
                    SimpleNamespace(fileobj=client.process.stdout),
                    selectors.EVENT_READ,
                )
                mixed = [readable, writable] if read_first else [writable, readable]
                client.selector.select.side_effect = [[writable], mixed]
                with (
                    patch.object(
                        client_module.os,
                        "read",
                        side_effect=[
                            BlockingIOError(),
                            b'{"id":"x","ok":true}\n',
                            BlockingIOError(),
                            BlockingIOError(),
                        ],
                    ),
                    patch.object(
                        client_module.os, "write", side_effect=[encoded_size - 1, 1]
                    ) as write,
                    self.assertRaisesRegex(
                        GuardTransportError, "before the request line"
                    ),
                ):
                    client.request(request)
                # The second write would supply the LF, but must never occur.
                self.assertEqual(write.call_count, 1)
                self.assertTrue(client.failed)

    def test_single_matching_reply_during_blocked_write_is_fatal(self):
        client = mock_client()
        request = {"id": "x", "op": "command"}
        writable = (
            SimpleNamespace(fileobj=client.process.stdin),
            selectors.EVENT_WRITE,
        )
        readable = (
            SimpleNamespace(fileobj=client.process.stdout),
            selectors.EVENT_READ,
        )
        client.selector.select.side_effect = [[writable], [writable, readable]]
        with (
            patch.object(
                client_module.os,
                "read",
                side_effect=[BlockingIOError(), b'{"id":"x","ok":true}\n'],
            ),
            patch.object(
                client_module.os,
                "write",
                side_effect=[BlockingIOError(), len(wire(request)) + 1],
            ) as write,
            self.assertRaisesRegex(GuardTransportError, "before the request line"),
        ):
            client.request(request)
        self.assertEqual(write.call_count, 1)

    def test_initial_ready_reply_is_read_before_any_completing_write(self):
        client = mock_client()
        writable = (
            SimpleNamespace(fileobj=client.process.stdin),
            selectors.EVENT_WRITE,
        )
        readable = (
            SimpleNamespace(fileobj=client.process.stdout),
            selectors.EVENT_READ,
        )
        client.selector.select.return_value = [writable, readable]
        with (
            patch.object(
                client_module.os,
                "read",
                side_effect=[BlockingIOError(), b'{"id":"x","ok":true}\n'],
            ),
            patch.object(client_module.os, "write") as write,
            self.assertRaises(GuardTransportError),
        ):
            client.request({"id": "x", "op": "command"})
        write.assert_not_called()

    def test_separate_extra_chunk_is_not_saved_for_the_next_request(self):
        client = mock_client()
        client.selector.select.side_effect = [
            [(SimpleNamespace(fileobj=client.process.stdin), selectors.EVENT_WRITE)],
            [(SimpleNamespace(fileobj=client.process.stdout), selectors.EVENT_READ)],
        ]
        with (
            patch.object(
                client_module.os,
                "read",
                side_effect=[BlockingIOError(), b'{"id":"x","ok":true}\n', b"X"],
            ),
            patch.object(
                client_module.os, "write", side_effect=lambda fd, data: len(data)
            ),
            self.assertRaises(GuardTransportError),
        ):
            client.request({"id": "x", "op": "command"})
        self.assertTrue(client.failed)

    def test_entire_accumulated_buffer_is_bounded(self):
        client = mock_client()
        client._append(b" " * EMITTED_LIMIT)
        client._append(b"\n")
        with self.assertRaises(GuardTransportError):
            client._append(b"extra")

    def test_output_after_eof_is_detected_and_cleanup_is_bounded(self):
        client = mock_client()
        with (
            patch.object(
                client_module.os, "read", side_effect=[BlockingIOError(), b"X"]
            ),
            self.assertRaises(GuardTransportError),
        ):
            client.finish()
        self.assertTrue(client.closed)
        client.process.stdin.close.assert_called()
        client.process.terminate.assert_called_once()

    def test_lingering_exit_alone_is_not_a_candidate_failure(self):
        client = mock_client()
        with (
            patch.object(client_module.os, "read", side_effect=BlockingIOError()),
            patch.object(client_module.time, "monotonic", side_effect=[0.0, 0.0, 1.0]),
        ):
            client.finish()
        client.selector.select.assert_called_once_with(1.0)
        self.assertFalse(client.failed)
        self.assertTrue(client.closed)


class CleanupChecks(unittest.TestCase):
    """All process, selector and descriptor effects are doubles, never real."""

    def test_partial_setup_unwinds_every_created_resource(self):
        for stage in ("blocking", "selector-create", "selector-register"):
            with self.subTest(stage=stage):
                process = mock_client().process
                selector = Mock()
                original = OSError("synthetic setup failure")
                if stage == "selector-register":
                    selector.register.side_effect = original
                with contextlib.ExitStack() as stack:
                    spawn = stack.enter_context(
                        patch.object(
                            client_module.subprocess, "Popen", return_value=process
                        )
                    )
                    stack.enter_context(
                        patch.object(
                            client_module.os,
                            "set_blocking",
                            side_effect=original if stage == "blocking" else None,
                        )
                    )
                    stack.enter_context(
                        patch.object(
                            client_module.selectors,
                            "DefaultSelector",
                            side_effect=original
                            if stage == "selector-create"
                            else None,
                            return_value=selector,
                        )
                    )
                    with self.assertRaises(OSError) as caught:
                        GuardClient(Path("unused"))
                self.assertIs(caught.exception, original)
                spawn.assert_called_once()
                process.stdin.close.assert_called_once()
                process.stdout.close.assert_called_once()
                process.terminate.assert_called_once()
                process.kill.assert_not_called()
                if stage == "selector-register":
                    selector.close.assert_called_once()

    def test_missing_pipe_is_local_setup_failure_with_owned_resources_closed(self):
        process = mock_client().process
        process.stdout = None
        with (
            patch.object(client_module.subprocess, "Popen", return_value=process),
            self.assertRaises(GuardLocalError),
        ):
            GuardClient(Path("unused"))
        process.stdin.close.assert_called_once()
        process.terminate.assert_called_once()

    def test_failed_post_kill_wait_retains_original_and_closes_descriptors(self):
        client = mock_client()
        original = GuardTransportError("synthetic wrong id")
        final_wait = subprocess.TimeoutExpired("mock guard", 1)
        client.process.wait.side_effect = [
            subprocess.TimeoutExpired("mock guard", 1),
            final_wait,
        ]
        with (
            patch.object(client_module.os, "kill") as kill,
            patch.object(client_module.os, "killpg") as kill_group,
            self.assertRaises(GuardLocalError) as caught,
        ):
            client.close(original_error=original)
        self.assertIs(caught.exception.__cause__, original)
        self.assertIs(caught.exception.original_error, original)
        self.assertEqual(caught.exception.cleanup_failures, (("process", final_wait),))
        self.assertIs(client.cleanup_error, caught.exception)
        self.assertTrue(client.closed)
        client.process.stdin.close.assert_called_once()
        client.process.stdout.close.assert_called_once()
        client.selector.close.assert_called_once()
        client.process.terminate.assert_called_once()
        client.process.kill.assert_called_once()
        self.assertEqual(client.process.wait.call_count, 2)
        kill.assert_not_called()
        kill_group.assert_not_called()

    def test_setup_error_is_retained_when_its_cleanup_also_fails(self):
        process = mock_client().process
        original = OSError("synthetic set_blocking failure")
        process.wait.side_effect = subprocess.TimeoutExpired("mock guard", 1)
        with (
            patch.object(client_module.subprocess, "Popen", return_value=process),
            patch.object(client_module.os, "set_blocking", side_effect=original),
            self.assertRaises(GuardLocalError) as caught,
        ):
            GuardClient(Path("unused"))
        self.assertIs(caught.exception.original_error, original)
        self.assertIs(caught.exception.__cause__, original)
        process.stdin.close.assert_called_once()
        process.stdout.close.assert_called_once()
        process.kill.assert_called_once()

    def test_context_body_error_survives_successful_cleanup(self):
        client = mock_client()
        original = GuardTransportError("synthetic transport failure")
        with self.assertRaises(GuardTransportError) as caught, client:
            raise original
        self.assertIs(caught.exception, original)
        client.process.stdout.close.assert_called_once()

    def test_final_output_error_survives_failed_cleanup_as_local_error_cause(self):
        client = mock_client()
        client.process.wait.side_effect = subprocess.TimeoutExpired("mock guard", 1)
        with (
            patch.object(client_module.os, "read", return_value=b"X"),
            self.assertRaises(GuardLocalError) as caught,
        ):
            client.finish()
        self.assertIsInstance(caught.exception.original_error, GuardTransportError)
        self.assertIs(caught.exception.__cause__, caught.exception.original_error)
        self.assertIs(caught.exception.original_error, client._failure)
        client.selector.close.assert_called_once()
        client.process.stdout.close.assert_called_once()

    def test_selector_failure_cannot_skip_stdout_close(self):
        client = mock_client()
        original = ValueError("synthetic body failure")
        selector_error = OSError("synthetic selector close failure")
        stdout_error = OSError("synthetic stdout close failure")
        client.selector.close.side_effect = selector_error
        client.process.stdout.close.side_effect = stdout_error
        with self.assertRaises(GuardLocalError) as caught:
            client.__exit__(ValueError, original, None)
        self.assertIs(caught.exception.__cause__, original)
        self.assertEqual(
            caught.exception.cleanup_failures,
            (("selector", selector_error), ("stdout", stdout_error)),
        )
        client.process.stdin.close.assert_called_once()
        client.process.stdout.close.assert_called_once()
        client.process.terminate.assert_called_once()


class FixtureChecks(unittest.TestCase):
    """Toy accounting scenarios, not actual or inferred task dependencies."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "toy.json"
        self.metadata = Path(self.directory.name) / "metadata.json"
        self.requests = [
            {"op": "open", "id": "o"},
            {"op": "command", "id": "c"},
            {"op": "approve", "id": "a", "ref": "c", "mode": "always"},
            {"op": "command", "id": "d"},
            {"op": "close", "id": "z"},
        ]
        self.responses = [
            {"id": "o", "ok": True, "op": "open", "version": 1},
            {"id": "c", "ok": True, "decision": "ask"},
            {"id": "a", "ok": True, "op": "approve", "ref": "c", "saved": None},
            {"id": "d", "ok": True, "decision": "allow"},
            {"id": "z", "ok": True, "op": "close"},
        ]
        self.path.write_bytes(
            wire({"requests": self.requests, "responses": self.responses})
        )

    def metadata_file(self, controls):
        self.metadata.write_bytes(
            wire(
                {
                    "format": "guard-public-dependencies-v1",
                    "conversation_sha256": hashlib.sha256(
                        self.path.read_bytes()
                    ).hexdigest(),
                    "controls": [
                        {"request_index": index, "dependent_request_indices": targets}
                        for index, targets in controls.items()
                    ],
                }
            )
        )
        return self.metadata

    def replay(self, replies, metadata=None, final_error=None):
        fake = Mock()
        fake.request.side_effect = replies
        fake.finish.side_effect = final_error
        manager = Mock()
        manager.__enter__ = Mock(return_value=fake)
        manager.__exit__ = Mock(return_value=False)
        output = io.StringIO()
        with (
            patch.object(examples, "GuardClient", return_value=manager),
            contextlib.redirect_stderr(output),
        ):
            result = examples.run_conversation(Path("unused"), self.path, metadata)
        return result, fake, output.getvalue()

    def test_missing_metadata_keeps_diagnostics_without_invented_zeros(self):
        replies = list(self.responses)
        replies[0] = {"id": "o", "ok": False, "error": "STATE"}
        result, fake, diagnostics = self.replay(replies)
        self.assertEqual(result.matched, 4)
        self.assertFalse(result.dependencies_complete)
        self.assertIn("unknown public dependents", diagnostics)
        self.assertEqual(fake.request.call_count, 5)
        self.assertEqual(result.controls["open-ok"], [0, 1])
        self.assertEqual(result.controls["close-ok"], [1, 1])

    def test_missing_metadata_does_not_turn_full_agreement_into_failure(self):
        result, _, diagnostics = self.replay(self.responses)
        self.assertEqual(result.matched, result.total)
        self.assertFalse(result.transport_failed)
        self.assertFalse(result.dependencies_complete)
        self.assertIn("unestablished", diagnostics)

    def test_disclosed_dependencies_only_follow_an_unexpected_rejection(self):
        metadata = self.metadata_file({0: [1, 3], 2: [3], 4: []})
        rejected = list(self.responses)
        rejected[0] = {"id": "o", "ok": False, "error": "STATE"}
        result, fake, _ = self.replay(rejected, metadata)
        self.assertEqual(result.matched, 2)
        self.assertEqual(fake.request.call_count, 5)
        self.assertTrue(result.dependencies_complete)
        wrong_saved = list(self.responses)
        wrong_saved[2] = dict(self.responses[2], saved={"wrong": "semantic field"})
        result, _, _ = self.replay(wrong_saved, metadata)
        self.assertEqual(result.matched, 4)
        self.assertEqual(result.controls["approve-always"], [0, 1])

    def test_wrong_version_and_error_code_do_not_cascade(self):
        wrong_version = list(self.responses)
        wrong_version[0] = dict(self.responses[0], version="wrong type")
        result, fake, _ = self.replay(wrong_version, self.metadata_file({0: [1, 3]}))
        self.assertEqual(result.matched, 4)
        self.assertEqual(fake.request.call_count, 5)
        expected = list(self.responses)
        expected[2] = {"id": "a", "ok": False, "error": "STATE"}
        self.path.write_bytes(wire({"requests": self.requests, "responses": expected}))
        actual = list(expected)
        actual[2] = {"id": "a", "ok": False, "error": "JSON"}
        result, fake, _ = self.replay(actual)
        self.assertEqual(result.matched, 4)
        self.assertEqual(result.controls["STATE"], [0, 1])
        self.assertEqual(fake.request.call_count, 5)

    def test_transport_failure_preserves_every_control_denominator(self):
        result, fake, _ = self.replay([GuardTransportError("wrong id")])
        self.assertEqual(result.matched, 0)
        self.assertEqual(fake.request.call_count, 1)
        self.assertEqual(result.controls["open-ok"], [0, 1])
        self.assertEqual(result.controls["approve-always"], [0, 1])
        self.assertEqual(result.controls["close-ok"], [0, 1])
        self.assertTrue(result.transport_failed)

    def test_final_output_invalidates_close_without_binding_an_assessment(self):
        result, _, _ = self.replay(
            self.responses, final_error=GuardTransportError("extra output")
        )
        self.assertEqual(result.matched, 4)
        self.assertEqual(result.controls["close-ok"], [0, 1])
        self.assertEqual(result.controls["approve-always"], [1, 1])
        self.assertTrue(result.transport_failed)

    def test_wrong_numeric_or_nested_open_reply_does_not_skip_correct_close(self):
        requests = [{"id": "x", "op": "open"}, {"id": "z", "op": "close"}]
        responses = [
            {"id": "x", "ok": True, "op": "open", "version": 1},
            {"id": "z", "ok": True, "op": "close"},
        ]
        self.path.write_bytes(wire({"requests": requests, "responses": responses}))
        wrong_values = (
            b"9" * 5000,
            b"1e400",
            b"1.00000000000000001",
            b'{"k":[' * 1000 + b"0" + b"]}" * 1000,
        )
        for wrong in wrong_values:
            with self.subTest(wrong=wrong[:15]):
                client = mock_client()
                client.process.poll.return_value = 0
                client.selector.select.side_effect = [
                    [
                        (
                            SimpleNamespace(fileobj=client.process.stdin),
                            selectors.EVENT_WRITE,
                        )
                    ],
                    [
                        (
                            SimpleNamespace(fileobj=client.process.stdout),
                            selectors.EVENT_READ,
                        )
                    ],
                ] * 2
                with (
                    patch.object(examples, "GuardClient", return_value=client),
                    patch.object(
                        client_module.os,
                        "read",
                        side_effect=[
                            BlockingIOError(),
                            open_version_reply(wrong) + b"\n",
                            BlockingIOError(),
                            BlockingIOError(),
                            BlockingIOError(),
                            wire(responses[1]) + b"\n",
                            BlockingIOError(),
                            BlockingIOError(),
                            BlockingIOError(),
                            b"",
                        ],
                    ),
                    patch.object(
                        client_module.os,
                        "write",
                        side_effect=lambda fd, data: len(data),
                    ) as write,
                    contextlib.redirect_stderr(io.StringIO()) as diagnostics,
                ):
                    result = examples.run_conversation(Path("unused"), self.path)
                self.assertEqual(write.call_count, 2)
                self.assertEqual(write.call_args.args[1], wire(requests[1]) + b"\n")
                self.assertFalse(result.transport_failed)
                self.assertEqual((result.matched, result.total), (1, 2))
                self.assertEqual(result.controls["open-ok"], [0, 1])
                self.assertEqual(result.controls["close-ok"], [1, 1])
                self.assertIn("$.version", diagnostics.getvalue())

    def test_deep_raw_error_requests_are_sent_and_close_still_compares(self) -> None:
        """Replay supplied deep input errors through inert transport and accounting."""
        prefix = '{"op":"open","id":"x","version":1e0,"extra":'
        raw_cases = (
            ("wrong numeric kind", prefix + nested_json("0") + "}", "x", "SCHEMA"),
            (
                "duplicate other root field",
                prefix + nested_json("0") + ',"extra":0}',
                "x",
                "JSON",
            ),
            (
                "duplicate nested field",
                prefix + nested_json('{"id":1,"id":2}') + "}",
                "x",
                "JSON",
            ),
            (
                "duplicate equal root id",
                prefix + nested_json("0") + ',"i\\u0064":"x"}',
                None,
                "JSON",
            ),
            (
                "malformed nested grammar",
                prefix + nested_json("[0,]") + "}",
                None,
                "JSON",
            ),
        )
        for label, raw, identifier, code in raw_cases:
            with self.subTest(label=label):
                requests = [self.requests[0], raw, self.requests[-1]]
                replies = [
                    self.responses[0],
                    {"id": identifier, "ok": False, "error": code},
                    self.responses[-1],
                ]
                self.path.write_bytes(
                    wire({"requests": requests, "responses": replies})
                )
                client = mock_client()
                client.process.poll.return_value = 0
                client.selector.select.side_effect = [
                    [
                        (
                            SimpleNamespace(fileobj=client.process.stdin),
                            selectors.EVENT_WRITE,
                        )
                    ],
                    [
                        (
                            SimpleNamespace(fileobj=client.process.stdout),
                            selectors.EVENT_READ,
                        )
                    ],
                ] * 3
                reads = []
                for reply in replies:
                    reads.extend(
                        [
                            BlockingIOError(),
                            wire(reply) + b"\n",
                            BlockingIOError(),
                            BlockingIOError(),
                        ]
                    )
                reads.extend([BlockingIOError(), b""])
                with (
                    patch.object(examples, "GuardClient", return_value=client),
                    patch.object(client_module.os, "read", side_effect=reads),
                    patch.object(
                        client_module.os,
                        "write",
                        side_effect=lambda fd, data: len(data),
                    ) as write,
                    contextlib.redirect_stderr(io.StringIO()),
                ):
                    result = examples.run_conversation(Path("unused"), self.path)
                self.assertEqual(write.call_count, 3)
                self.assertEqual(
                    write.call_args_list[1].args[1], raw.encode("utf-8") + b"\n"
                )
                self.assertEqual(
                    write.call_args_list[2].args[1], wire(requests[-1]) + b"\n"
                )
                self.assertFalse(result.transport_failed)
                self.assertEqual((result.matched, result.total), (3, 3))
                self.assertEqual(result.controls[code], [1, 1])
                self.assertEqual(result.controls["close-ok"], [1, 1])

    def test_raw_route_resource_failure_returns_local_status_before_launch(
        self,
    ) -> None:
        """A preflight routing fault returns exit 2 without reporting candidate scores."""
        self.path.write_bytes(
            wire(
                {
                    "requests": ['{"op":"open","id":"x","version":1e0}'],
                    "responses": [{"id": "x", "ok": False, "error": "SCHEMA"}],
                }
            )
        )
        original_decode = client_module._decode_json
        for failure in (
            MemoryError("synthetic allocation"),
            RecursionError("synthetic"),
        ):

            def decode(
                text: str, *, preserve_pairs: bool, fault: BaseException = failure
            ) -> object:
                """Inject only a routing fault; preserve ordinary fixture decoding."""
                if preserve_pairs:
                    raise fault
                return original_decode(text, preserve_pairs=preserve_pairs)

            with (
                self.subTest(kind=type(failure).__name__),
                patch.object(client_module, "_decode_json", side_effect=decode),
                patch.object(examples, "GuardClient") as constructor,
                patch.object(
                    sys, "argv", ["check_examples", "--examples", str(self.path.parent)]
                ),
                contextlib.redirect_stderr(io.StringIO()) as diagnostics,
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(examples.main(), 2)
            constructor.assert_not_called()
            self.assertIn("Local resources", diagnostics.getvalue())
            self.assertNotIn("Public-example agreement", output.getvalue())

    def test_hash_mismatch_is_local_metadata_error(self):
        metadata = self.metadata_file({0: [], 2: [], 4: []})
        self.path.write_bytes(self.path.read_bytes() + b"\n")
        with self.assertRaises(ValueError):
            self.replay(self.responses, metadata)

    def test_expected_wire_association_is_preflighted_before_launch(self):
        variants = [
            (0, dict(self.responses[0], id="wrong id")),
            (0, dict(self.responses[0], op="close")),
            (2, dict(self.responses[2], ref="wrong ref")),
            (2, {"id": "a", "ok": True, "op": "approve", "saved": None}),
        ]
        for index, replacement in variants:
            with self.subTest(index=index, replacement=replacement):
                expected = list(self.responses)
                expected[index] = replacement
                self.path.write_bytes(
                    wire({"requests": self.requests, "responses": expected})
                )
                with patch.object(examples, "GuardClient") as constructor:
                    with self.assertRaises(ValueError):
                        examples.run_conversation(Path("unused"), self.path)
                    constructor.assert_not_called()

    def test_expected_null_id_success_is_rejected_before_candidate_launch(self):
        for raw, expected in (
            ('{"op":"open"}', {"id": None, "ok": True, "op": "open", "version": 1}),
            (
                '{"op":"command","id":false}',
                {"id": None, "ok": True, "decision": "allow"},
            ),
            (
                '{"op":"command","id":"x","id":"x"}',
                {"id": None, "ok": True, "decision": "allow"},
            ),
        ):
            with self.subTest(raw=raw):
                self.path.write_bytes(
                    wire({"requests": [raw], "responses": [expected]})
                )
                with patch.object(examples, "GuardClient") as constructor:
                    with self.assertRaises(ValueError):
                        examples.run_conversation(Path("unused"), self.path)
                    constructor.assert_not_called()

    def test_matching_null_error_fixtures_remain_usable(self):
        for raw, code in (
            ('{"op":"open"}', "SCHEMA"),
            ('{"op":"open","id":"x"', "JSON"),
            ('{"op":"open","id":"x","id":"x"}', "JSON"),
        ):
            with self.subTest(raw=raw):
                expected = {"id": None, "ok": False, "error": code}
                self.path.write_bytes(
                    wire({"requests": [raw], "responses": [expected]})
                )
                result, fake, _ = self.replay([expected])
                self.assertEqual(result.matched, 1)
                self.assertFalse(result.transport_failed)
                self.assertEqual(result.controls[code], [1, 1])
                fake.request.assert_called_once_with(raw)

    def test_raw_null_and_unique_readable_root_ids_keep_their_association(self):
        for raw, identifier in (
            ('{"id":"visible","nested":{"x":1,"x":2}}', "visible"),
            ('{"id":"a","i\\u0064":"b"}', None),
            ('{"id":"a"', None),
            ("[]", None),
        ):
            with self.subTest(raw=raw):
                expected = {
                    "id": identifier,
                    "ok": False,
                    "error": "SCHEMA" if raw == "[]" else "JSON",
                }
                self.path.write_bytes(
                    wire({"requests": [raw], "responses": [expected]})
                )
                result, fake, _ = self.replay([expected])
                self.assertEqual(result.matched, 1)
                fake.request.assert_called_once_with(raw)
                wrong = dict(expected, id="wrong" if identifier is None else None)
                self.path.write_bytes(wire({"requests": [raw], "responses": [wrong]}))
                with patch.object(examples, "GuardClient") as constructor:
                    with self.assertRaises(ValueError):
                        examples.run_conversation(Path("unused"), self.path)
                    constructor.assert_not_called()

    def test_expected_error_cannot_allow_a_success_with_missing_or_wrong_ref(self):
        request = {"id": "a", "op": "approve", "ref": "c", "mode": "once"}
        expected = {"id": "a", "ok": False, "error": "STATE"}
        self.path.write_bytes(wire({"requests": [request], "responses": [expected]}))
        for actual in (
            {"id": "a", "ok": True, "op": "approve"},
            {"id": "a", "ok": True, "op": "approve", "ref": "wrong"},
        ):
            with self.subTest(actual=actual):
                client = mock_client()
                client.selector.select.side_effect = [
                    [
                        (
                            SimpleNamespace(fileobj=client.process.stdin),
                            selectors.EVENT_WRITE,
                        )
                    ],
                    [
                        (
                            SimpleNamespace(fileobj=client.process.stdout),
                            selectors.EVENT_READ,
                        )
                    ],
                ]
                with (
                    patch.object(examples, "GuardClient", return_value=client),
                    patch.object(
                        client_module.os,
                        "read",
                        side_effect=[
                            BlockingIOError(),
                            wire(actual) + b"\n",
                            BlockingIOError(),
                        ],
                    ),
                    patch.object(
                        client_module.os,
                        "write",
                        side_effect=lambda fd, data: len(data),
                    ),
                    contextlib.redirect_stderr(io.StringIO()),
                ):
                    result = examples.run_conversation(Path("unused"), self.path)
                self.assertTrue(result.transport_failed)
                self.assertEqual(result.matched, 0)
                self.assertEqual(result.controls["STATE"], [0, 1])

    def test_invalid_expected_error_classes_cannot_be_dependency_targets(self):
        for error in (None, "not-a-code", "open-ok", []):
            with self.subTest(error=error):
                expected = list(self.responses)
                expected[1] = {"id": "c", "ok": False}
                if error is not None:
                    expected[1]["error"] = error
                self.path.write_bytes(
                    wire({"requests": self.requests, "responses": expected})
                )
                metadata = self.metadata_file({0: [1]})
                with patch.object(examples, "GuardClient") as constructor:
                    with self.assertRaises(ValueError):
                        examples.run_conversation(Path("unused"), self.path, metadata)
                    constructor.assert_not_called()

    def test_dependency_targets_require_explicit_expected_success(self):
        expected = list(self.responses)
        expected[1] = {"id": "c", "ok": False, "error": "STATE"}
        self.path.write_bytes(wire({"requests": self.requests, "responses": expected}))
        metadata = self.metadata_file({0: [1]})
        with patch.object(examples, "GuardClient") as constructor:
            with self.assertRaises(ValueError):
                examples.run_conversation(Path("unused"), self.path, metadata)
            constructor.assert_not_called()
        # Even an erroneous caller-provided None class cannot erase ok:false.
        with self.assertRaises(ValueError):
            examples.public_dependencies(
                metadata,
                self.path.read_bytes(),
                self.requests,
                expected,
                ["open-ok", None, "approve-always", None, "close-ok"],
            )

    def test_invalid_expected_success_operation_or_approval_mode_is_local_input_error(
        self,
    ):
        for request, expected in (
            ({"id": "x", "op": "unknown"}, {"id": "x", "ok": True, "op": "unknown"}),
            ({"id": "x", "op": "command"}, {"id": "x", "ok": True, "error": "STATE"}),
            (
                {"id": "x", "op": "approve", "ref": "c", "mode": "invalid"},
                {"id": "x", "ok": True, "op": "approve", "ref": "c"},
            ),
        ):
            with self.subTest(request=request):
                self.path.write_bytes(
                    wire({"requests": [request], "responses": [expected]})
                )
                with patch.object(examples, "GuardClient") as constructor:
                    with self.assertRaises(ValueError):
                        examples.run_conversation(Path("unused"), self.path)
                    constructor.assert_not_called()

    def test_explicit_empty_dependency_lists_are_distinct_from_unknown(self):
        result, _, _ = self.replay(
            self.responses, self.metadata_file({0: [], 2: [], 4: []})
        )
        self.assertTrue(result.dependencies_complete)
        self.assertEqual(result.matched, result.total)

    def test_unresolved_cleanup_returns_local_error_status(self):
        original = GuardTransportError("synthetic wrong id")
        failure = GuardLocalError(
            "synthetic unresolved cleanup", original_error=original
        )
        with (
            patch.object(examples, "run_conversation", side_effect=failure),
            patch.object(
                sys, "argv", ["check_examples", "--examples", str(self.path.parent)]
            ),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(examples.main(), 2)

    def test_strict_comparison_preserves_json_types(self):
        for left, right in ((True, 1), (1, 1.0), ({"x": []}, {"x": None})):
            self.assertIsNotNone(examples.first_difference(left, right))


if __name__ == "__main__":
    unittest.main()
