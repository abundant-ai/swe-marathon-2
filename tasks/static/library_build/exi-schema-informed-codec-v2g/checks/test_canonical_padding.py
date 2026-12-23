"""Pure terminal-padding checks using hand-written bit layouts and in-memory options.

Run with: python3 -I -B checks/test_canonical_padding.py

Only selected definitions from the verifier are evaluated. No verifier import,
codec, private case store, runtime adapter or native process probe is used. The
synthetic layouts exercise scoring boundaries; they are not complete EXI files.
"""

import ast
import base64
import copy
import io
import json
import posixpath
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

VERIFIER = Path(__file__).resolve().parents[1] / "tests" / "verify.py"


def scoring_namespace() -> dict[str, Any]:
    """Evaluate the current scoring and loader definitions without other verifier code.

    Reads only the verifier source. The loader's filesystem dependencies are
    supplied separately by each options test and never reference the case store.
    """
    names = {
        "GradingError",
        "bit",
        "first_diff",
        "credit",
        "score_bits",
        "score",
        "load_cases",
    }
    constants = {"EXACT_BELOW", "EXACT_BELOW_DEFAULT", "REAL_SIZE"}
    tree = ast.parse(VERIFIER.read_text(encoding="utf-8"), filename=str(VERIFIER))
    body = []
    found = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names:
            body.append(node)
            found.add(node.name)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and target.id in constants:
                # Threshold assignments must remain literal, with no runtime code.
                ast.literal_eval(node.value)
                body.append(node)
                found.add(target.id)
    if found != names | constants:
        raise AssertionError("required verifier definitions are missing")
    namespace = {"Any": Any, "base64": base64, "json": json}
    module = ast.Module(body=body, type_ignores=[])
    exec(compile(module, str(VERIFIER), "exec"), namespace)  # noqa: S102 - Only selected trusted repository definitions are evaluated.
    return namespace


def fixture(events: int = 50, unused: int = 6) -> tuple[bytes, dict[str, Any]]:
    """Build an eight-bit header and zero event bits with a chosen terminal width.

    Every event has at least one bit; only the final event may have extra bits.
    The resulting gold record is newly allocated and contains no corpus data.
    """
    if events < 1 or not 0 <= unused <= 7:
        raise ValueError("positive events and zero through seven unused bits required")
    end = 8 + events
    end += -(end + unused) % 8
    raw = b"\x80" + bytes((end + 7) // 8 - 1)
    gold = {
        "kind": "bits",
        "bytes": base64.b64encode(raw).decode("ascii"),
        "hdr_bits": 8,
        "bounds": list(range(9, 8 + events)) + [end],
        "events": events,
    }
    return raw, gold


def tail_fill(raw: bytes, fill: int) -> bytes:
    """Set chosen low terminal bits on a zero-padded synthetic fixture."""
    return raw[:-1] + bytes([raw[-1] | fill])


class CanonicalPaddingTests(unittest.TestCase):
    """Exercise the actual scorer on independent synthetic boundary expectations."""

    def setUp(self) -> None:
        """Load only the current pure definitions for each test."""
        self.ns = scoring_namespace()
        self.score_bits = self.ns["score_bits"]
        self.score = self.ns["score"]

    def test_canonical_zero_padding_all_widths(self) -> None:
        """Every possible unused width accepts zero fill."""
        for unused in range(1, 8):
            raw, gold = fixture(unused=unused)
            with self.subTest(unused=unused):
                self.assertEqual(self.score_bits(raw, gold, canonical=True), 1.0)

    def test_canonical_nonzero_padding_all_fills(self) -> None:
        """All 247 nonzero fill patterns receive the existing completion cap."""
        for unused in range(1, 8):
            raw, gold = fixture(unused=unused)
            for fill in range(1, 1 << unused):
                with self.subTest(unused=unused, fill=fill):
                    self.assertEqual(
                        self.score_bits(tail_fill(raw, fill), gold, canonical=True),
                        49 / 50,
                    )

    def test_ordinary_false_and_default_accept_all_fills(self) -> None:
        """All 254 fill patterns remain legal with false or omitted canonical mode."""
        for unused in range(1, 8):
            raw, gold = fixture(unused=unused)
            for fill in range(1 << unused):
                out = tail_fill(raw, fill)
                with self.subTest(unused=unused, fill=fill):
                    self.assertEqual(self.score_bits(out, gold, canonical=False), 1.0)
                    self.assertEqual(self.score_bits(out, gold), 1.0)

    def test_all_family_exact_only_boundaries(self) -> None:
        """Canonical completion uses the existing 40/100 event thresholds."""
        for family, threshold in (
            ("F0", 40),
            ("F1", 40),
            ("F2", 100),
            ("F3", 100),
            ("F4", 100),
            ("F5", 40),
            ("F6", 40),
        ):
            for events in (1, threshold - 1, threshold):
                raw, gold = fixture(events=events)
                case = {
                    "dir": "encode",
                    "family": family,
                    "gold": gold,
                    "canonical": True,
                }
                want = 0.0 if events < threshold else (events - 1) / events
                with self.subTest(family=family, events=events):
                    self.assertEqual(self.score(case, tail_fill(raw, 1)), want)
                    self.assertEqual(self.score(case, raw), 1.0)

    def test_large_case_boundary_retains_half_rule(self) -> None:
        """The existing half-credit rule begins at exactly 2,000 events."""
        for events, want in ((1999, 1998 / 1999), (2000, 0.5 * (1999 / 2000))):
            raw, gold = fixture(events=events)
            with self.subTest(events=events):
                self.assertEqual(
                    self.score_bits(tail_fill(raw, 1), gold, canonical=True), want
                )
                self.assertEqual(self.score_bits(raw, gold, canonical=True), 1.0)

    def test_byte_aligned_nonzero_last_byte_is_significant(self) -> None:
        """Byte-aligned streams have no terminal padding to reject."""
        raw, gold = fixture(unused=0)
        raw = raw[:-1] + b"\xa5"
        gold["bytes"] = base64.b64encode(raw).decode("ascii")
        for canonical in (False, True):
            with self.subTest(canonical=canonical):
                self.assertEqual(self.score_bits(raw, gold, canonical=canonical), 1.0)
                changed = raw[:-1] + bytes([raw[-1] ^ 1])
                self.assertEqual(
                    self.score_bits(changed, gold, canonical=canonical), 49 / 50
                )

    def test_earlier_mismatch_retains_event_prefix(self) -> None:
        """A significant bit in event 21 leaves exactly 20 complete events."""
        raw, gold = fixture()
        out = bytearray(tail_fill(raw, 1))
        out[3] ^= 1 << 3  # Bit 28 follows the first 20 event ends (9 through 28).
        for canonical in (False, True):
            with self.subTest(canonical=canonical):
                self.assertEqual(
                    self.score_bits(bytes(out), gold, canonical=canonical), 20 / 50
                )

    def test_header_length_and_truncation_behavior_unchanged(self) -> None:
        """Header failure, extra bytes and truncated event bits retain prior credit."""
        raw, gold = fixture()
        for canonical in (False, True):
            with self.subTest(canonical=canonical):
                self.assertEqual(self.score_bits(b"", gold, canonical=canonical), 0.0)
                self.assertEqual(
                    self.score_bits(b"\x81" + raw[1:], gold, canonical=canonical), 0.0
                )
                self.assertEqual(
                    self.score_bits(raw + b"\x00", gold, canonical=canonical), 49 / 50
                )
                self.assertEqual(
                    self.score_bits(raw[:-1], gold, canonical=canonical), 48 / 50
                )

    def test_canonical_requires_zero_independent_of_gold_unused_bits(self) -> None:
        """Unused gold bits are not a substitute for the canonical zero-fill rule."""
        raw, gold = fixture()
        gold["bytes"] = base64.b64encode(tail_fill(raw, 63)).decode("ascii")
        self.assertEqual(self.score_bits(raw, gold, canonical=True), 1.0)
        self.assertEqual(
            self.score_bits(tail_fill(raw, 63), gold, canonical=True), 49 / 50
        )

    def test_dispatch_uses_boolean_not_family(self) -> None:
        """Explicit true, false and omitted flags route independently of family names."""
        raw, gold = fixture()
        for case, want in (
            (
                {"dir": "encode", "family": "F0", "gold": gold, "canonical": True},
                49 / 50,
            ),
            ({"dir": "encode", "family": "F5", "gold": gold, "canonical": False}, 1.0),
            ({"dir": "encode", "family": "F5", "gold": gold}, 1.0),
        ):
            with self.subTest(case=case):
                before = copy.deepcopy(case)
                self.assertEqual(self.score(case, tail_fill(raw, 1)), want)
                self.assertEqual(self.score(case, None), 0.0)
                self.assertEqual(case, before)


class TrustedOptionsTests(unittest.TestCase):
    """Bind canonical mode using a completely in-memory synthetic case store."""

    def load(self, options_text: str | None, initial: bool = False) -> dict[str, Any]:
        """Call the actual loader with all filesystem access replaced by memory.

        Args:
            options_text: Serialized options, or None to simulate a missing file.
            initial: Synthetic manifest value that the trusted options must override.

        Returns:
            The loaded synthetic case. Unexpected reads fail immediately.

        Raises:
            GradingError: The actual loader rejects malformed or missing options.
        """
        ns = scoring_namespace()
        self.grading_error = ns["GradingError"]
        files = {
            "/synthetic/tests/cases.jsonl": json.dumps(
                {
                    "id": "synthetic",
                    "family": "F0",
                    "canonical": initial,
                }
            )
            + "\n",
            "/synthetic/tests/tokens.json": "[]",
        }
        if options_text is not None:
            files["/synthetic/cases/synthetic/options.json"] = options_text

        def memory_open(path: str, *, encoding: str) -> io.StringIO:
            """Return a fresh text handle from the synthetic map; never touch disk."""
            self.assertEqual(encoding, "utf-8")
            if path not in files:
                raise FileNotFoundError(path)
            return io.StringIO(files[path])

        def directory_exists(path: str) -> bool:
            """Recognize only the two synthetic directories needed by the loader."""
            return path in {"/synthetic/cases/synthetic", "/synthetic/iso"}

        ns.update(
            {
                "open": memory_open,
                "os": SimpleNamespace(
                    path=SimpleNamespace(
                        join=posixpath.join,
                        isdir=directory_exists,
                    )
                ),
                "TESTS": "/synthetic/tests",
                "CASES": "/synthetic/cases",
                "ISO_DIR": "/synthetic/iso",
                "COUNTS": {"F0": 1},
            }
        )
        cases, tokens = ns["load_cases"]()
        self.assertEqual(tokens, frozenset())
        self.assertEqual(len(cases), 1)
        return cases[0]

    def test_true_false_and_default_override_manifest_value(self) -> None:
        """Only the supplied options determine canonical mode; absence means false."""
        for options, initial, want in (
            ({"canonical": True}, False, True),
            ({"canonical": False}, True, False),
            ({}, True, False),
        ):
            with self.subTest(options=options):
                case = self.load(json.dumps(options), initial)
                self.assertIs(case["canonical"], want)

    def test_non_boolean_and_non_object_options_fail_closed(self) -> None:
        """Strings, numbers, null and non-object options cannot silently enable a mode."""
        for options in (
            {"canonical": "false"},
            {"canonical": 0},
            {"canonical": 1},
            {"canonical": None},
            [],
            None,
            True,
        ):
            with self.subTest(options=options):
                try:
                    self.load(json.dumps(options))
                except self.grading_error as exc:
                    self.assertIsInstance(exc, self.grading_error)
                    self.assertEqual(str(exc), "the canonical option must be Boolean")
                else:
                    self.fail("malformed options were accepted")

    def test_missing_and_invalid_json_options_fail_closed(self) -> None:
        """Missing or unparsable options are grading infrastructure errors."""
        for text in (None, "{"):
            with self.subTest(options_text=text):
                try:
                    self.load(text)
                except self.grading_error as exc:
                    self.assertIsInstance(exc, self.grading_error)
                    self.assertEqual(
                        str(exc), "the case options are missing or unreadable"
                    )
                else:
                    self.fail("unreadable options were accepted")


if __name__ == "__main__":
    unittest.main(verbosity=2)
