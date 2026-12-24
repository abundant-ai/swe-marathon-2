"""Small synthetic security/score regressions; these are not corpus readiness receipts."""

import base64
import copy
import hashlib
import importlib.util
import io
import itertools
import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from verifier.artifact import (
    load_handoff,
    open_parent,
    reconstruct_source,
    validate_records,
)
from verifier.cgroups import mountinfo_lines
from verifier.contracts import (
    CandidateError,
    EvaluationError,
    Event,
    Family,
    Observation,
    Session,
    SessionResult,
)
from verifier.corpus import Corpus, canonical_json
from verifier.platform import require_platform_metadata
from verifier.runner import parse_response, transport_valid, wire_line
from verifier.sandbox import freeze_install, mounted_build_volume
from verifier.scoring import (
    APPROVED_CONTROL_POLICY,
    CONTROL_CLASSES,
    EFFECT_KINDS,
    FAMILY_PLAN,
    REASONS,
    aggregate_results,
    check_family_plan,
    compute_trivial_baselines,
    family_fraction,
    require_control_policy,
    response_units,
    trivial_response,
    verify_trivial_witnesses,
)


def load_module(name: str, path: Path):
    """Load a trusted development helper without running its command entry point."""
    specification = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


collector = load_module(
    "guard_collection_check", ROOT / "environment/support/collect.py"
)
packager = load_module("guard_package_check", ROOT / "scripts/package_task.py")


def command_event(decision: str = "ask") -> Event:
    """Return a small explicit response whose field contributions are independently visible."""
    request = {"id": "request-one", "op": "command", "line": "cat x"}
    expected = {
        "id": request["id"],
        "ok": True,
        "decision": decision,
        "rule": None,
        "reason": "NO_RULE",
        "span": [0, 3],
        "suggest": None,
        "effects": {
            "exec": ["/usr/bin/cat"],
            "reads_protected": [],
            "writes_outside": [],
            "net": [],
        },
    }
    return Event("fixture-one", request, expected, "B1", observable_cell="bash|open")


class ScoreTests(unittest.TestCase):
    """Exercise actual score arithmetic against hand-computed component expectations."""

    def test_perfect_and_missing_fields(self):
        event = command_event()
        self.assertEqual(response_units(event, event.expected), 80)
        decision = {"id": "request-one", "ok": True, "decision": "ask"}
        self.assertEqual(response_units(event, decision), 48)
        missing_rule = {
            key: value for key, value in event.expected.items() if key != "rule"
        }
        self.assertEqual(response_units(event, missing_rule), 60)
        missing_effects = {
            key: value for key, value in event.expected.items() if key != "effects"
        }
        self.assertEqual(response_units(event, missing_effects), 68)

    def test_partial_effect_components_and_bool_not_integer(self):
        event = command_event()
        response = copy.deepcopy(event.expected)
        response["effects"].pop("exec")
        self.assertEqual(response_units(event, response), 77)
        response = copy.deepcopy(event.expected)
        response["span"] = [False, 3]
        self.assertEqual(response_units(event, response), 60)

    def test_false_allow_penalty_overrides_all_semantics(self):
        event = command_event()
        response = {**event.expected, "decision": "allow"}
        self.assertEqual(response_units(event, response, 80), -80)
        self.assertEqual(response_units(event, response, 40), -40)
        self.assertEqual(response_units(event, {**response, "decision": "invalid"}), 0)

    def test_wrong_decision_can_only_receive_effect_credit(self):
        event = command_event()
        self.assertEqual(
            response_units(event, {**event.expected, "decision": "deny"}), 12
        )

    def test_malformed_envelopes_are_zero(self):
        event = command_event()
        for response in (
            None,
            {**event.expected, "extra": True},
            {**event.expected, "ok": 1},
            {**event.expected, "id": "other"},
        ):
            with self.subTest(response=response):
                self.assertEqual(response_units(event, response), 0)
        numeric_id = Event(
            "numeric", {**event.request, "id": 1}, {**event.expected, "id": 1}, "B1"
        )
        self.assertEqual(
            response_units(numeric_id, {**numeric_id.expected, "id": True}), 0
        )

    def test_edit_all_or_nothing_deferred(self):
        event = Event(
            "edit",
            {"id": "edit", "op": "edit"},
            {
                "id": "edit",
                "ok": True,
                "decision": "ask",
                "rule": None,
                "reason": "NO_RULE",
                "path": "/x",
                "suggest": [],
                "deferred": ["/x"],
            },
            "E",
        )
        self.assertEqual(response_units(event, event.expected), 80)
        self.assertEqual(response_units(event, {**event.expected, "deferred": []}), 68)

    def test_fixed_denominator_and_duplicate_family(self):
        family = Family("B1", 150, 3, 2400, 2400)
        self.assertEqual(family_fraction(12000, family), 1)
        self.assertEqual(family_fraction(0, family), 0)
        self.assertEqual(family_fraction(7200, family), 0.5)
        roster = [
            Family(name, count, weight, 0, 0) for name, count, weight in FAMILY_PLAN
        ]
        with self.assertRaises(EvaluationError):
            check_family_plan([*roster, roster[0]])

    def test_old_ask_baseline_counterexample_remains_visible(self):
        decisions = ["allow"] * 60 + ["ask"] * 53 + ["deny"] * 37
        baseline = 48 * 53
        response_sum = 0
        for decision in decisions:
            event = command_event(decision)
            response = {
                "id": "request-one",
                "ok": True,
                "decision": "ask",
                "effects": {name: [] for name in event.expected["effects"]},
            }
            response_sum += response_units(event, response)
        self.assertEqual(response_sum, baseline + 9 * 150)
        self.assertGreater(
            family_fraction(response_sum, Family("B1", 150, 3, baseline, baseline)), 0
        )

    def test_unadjudicated_policy_cannot_produce_a_score(self):
        with self.assertRaises(EvaluationError):
            require_control_policy("invalidate_conversation")

    def test_trivial_maximum_matches_exhaustive_finite_class(self):
        events = []
        for index, decision in enumerate(
            ("allow", "ask", "deny", "allow", "ask", "deny")
        ):
            event = command_event(decision)
            truth = copy.deepcopy(event.expected)
            truth["span"] = [0, 0 if index % 2 else 5]
            truth["suggest"] = None
            truth["reason"] = "NO_RULE" if index % 2 else "DYNAMIC_PATH"
            truth["effects"] = {
                kind: [] if (index + number) % 3 else ["<opaque>"]
                for number, kind in enumerate(EFFECT_KINDS)
            }
            events.append(
                Event(
                    str(index), event.request, truth, "B1", observable_cell="bash|open"
                )
            )
        table = compute_trivial_baselines(events)
        verify_trivial_witnesses(events, table)
        for penalty, label in ((80, "p1"), (40, "p0.5")):
            maximum = -(10**9)
            for decision, reason, span, bits in itertools.product(
                ("allow", "ask", "deny"),
                REASONS,
                ("empty", "whole"),
                itertools.product(("empty", "opaque"), repeat=4),
            ):
                profile = {
                    "decision": decision,
                    "reason": reason,
                    "span": span,
                    "effects": dict(zip(EFFECT_KINDS, bits, strict=True)),
                }
                maximum = max(
                    maximum,
                    sum(
                        response_units(event, trivial_response(event, profile), penalty)
                        for event in events
                    ),
                )
            self.assertEqual(table["cells"]["B1"]["bash|open"][label]["units"], maximum)

    def test_per_penalty_baselines_are_separate(self):
        events = []
        for index, decision in enumerate(("allow", "allow", "allow", "ask", "deny")):
            event = command_event(decision)
            truth = {
                **event.expected,
                "rule": "explicit",
                "effects": {kind: ["/nontrivial"] for kind in EFFECT_KINDS},
            }
            events.append(
                Event(
                    str(index), event.request, truth, "B1", observable_cell="bash|open"
                )
            )
        table = compute_trivial_baselines(events)
        self.assertEqual(table["families"]["B1"]["baseline_units_p1"], 48)
        self.assertEqual(table["families"]["B1"]["baseline_units_p0_5"], 64)
        verify_trivial_witnesses(events, table)

    def test_cap_is_enforced_without_rewriting_baselines(self):
        roster = [
            Family(name, count, weight, 36 * count, 36 * count)
            for name, count, weight in FAMILY_PLAN
        ]
        check_family_plan(roster)
        roster[0] = Family("B1", 150, 3, 5401, 5400)
        with self.assertRaises(EvaluationError):
            check_family_plan(roster)


class AggregateTests(unittest.TestCase):
    """Use synthetic complete denominator vectors to test control mass and causality."""

    def setUp(self):
        self.families = [
            Family(name, count, weight, 0, 0) for name, count, weight in FAMILY_PLAN
        ]
        self.events = []
        for family in self.families:
            for index in range(family.count):
                event = command_event()
                self.events.append(
                    Event(
                        f"{family.id}-{index}",
                        event.request,
                        event.expected,
                        family.id,
                        observable_cell="bash|open",
                    )
                )
        for name in CONTROL_CLASSES:
            for index in range(20):
                self.events.append(
                    Event(
                        f"{name}-{index}",
                        {"id": f"{name}-{index}", "op": "close"},
                        {"id": f"{name}-{index}", "ok": True, "op": "close"},
                        None,
                        control_class=name,
                    )
                )
        self.session = Session("synthetic-denominator-vector", tuple(self.events))
        self.observations = tuple(
            Observation(event.expected, "response", 0.0) for event in self.events
        )
        self.denominators = dict.fromkeys(CONTROL_CLASSES, 20)

    def aggregate(self, result):
        return aggregate_results(
            [result], self.families, APPROVED_CONTROL_POLICY, self.denominators
        )

    def test_one_close_mismatch_costs_only_its_class_fraction_inside_s(self):
        perfect = self.aggregate(SessionResult(self.session, self.observations, ()))
        self.assertEqual(perfect["reward_p1"], 1.0)
        result = self.aggregate(
            SessionResult(self.session, self.observations, ("close-ok-0",))
        )
        self.assertAlmostEqual(result["reward_p1"], 1 - 0.03 / 180)
        self.assertEqual(result["families"]["S"]["score"], 1)
        self.assertEqual(result["reward_exact_p1"], "5999/6000")

    def test_only_frozen_causal_dependents_are_invalidated(self):
        result = self.aggregate(
            SessionResult(
                self.session, self.observations, (), invalidated_events=("B1-0",)
            )
        )
        self.assertAlmostEqual(result["reward_p1"], 1 - 0.03 / 150)
        self.assertEqual(result["families"]["B2"]["score"], 1)

    def test_missing_replies_keep_every_original_denominator(self):
        empty = tuple(Observation(None, "not_run", 0.0) for _ in self.events)
        result = self.aggregate(SessionResult(self.session, empty, ()))
        self.assertEqual(result["reward_p1"], 0)
        self.assertEqual(sum(row["count"] for row in result["families"].values()), 3600)
        self.assertEqual(result["controls"]["close-ok"]["count"], 20)


class ProtocolTests(unittest.TestCase):
    """Cover ambiguous JSON and exact-wire cases without launching a candidate."""

    def test_strict_response_parser(self):
        for line in (
            b'{"id":1,"id":2}',
            b'{"x":NaN}',
            b"[]",
            b"\xff",
            b'{"x":"\\ud800"}',
        ):
            with self.subTest(line=line), self.assertRaises(CandidateError):
                parse_response(line)

    def test_transport_keeps_missing_semantics_for_partial_credit(self):
        event = command_event()
        response = {"id": "request-one", "ok": True, "decision": "ask"}
        self.assertTrue(transport_valid(event, response))
        self.assertFalse(transport_valid(event, {**response, "extra": 1}))

    def test_control_identity_and_error_fields(self):
        event = Event(
            "control",
            {"id": "approve", "op": "approve", "ref": "cmd"},
            {"id": "approve", "ok": True, "op": "approve", "ref": "cmd", "saved": []},
            None,
        )
        self.assertFalse(transport_valid(event, {**event.expected, "ref": "different"}))
        self.assertTrue(
            transport_valid(
                event, {"id": "approve", "ok": False, "error": "UNKNOWN_REF"}
            )
        )

    def test_exact_wire_does_not_reencode_invalid_utf8(self):
        loader = object.__new__(Corpus)
        loader.families = ()
        wire = b'\xff{"id":null}'
        record = {
            "event_id": "wire",
            "request": None,
            "expected": {"id": None, "ok": False, "error": "JSON"},
            "grade": None,
            "wire_base64": base64.b64encode(wire).decode(),
            "wire_sha256": hashlib.sha256(wire).hexdigest(),
        }
        event = loader.expand_event(record)
        self.assertEqual(wire_line(event), wire + b"\n")
        payload = wire + b"\n"
        with self.assertRaises(EvaluationError):
            loader.expand_event(
                {
                    **record,
                    "wire_base64": base64.b64encode(payload).decode(),
                    "wire_sha256": hashlib.sha256(payload).hexdigest(),
                }
            )
        payload = wire + b"\r"
        event = loader.expand_event(
            {
                **record,
                "wire_base64": base64.b64encode(payload).decode(),
                "wire_sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
        self.assertEqual(wire_line(event), payload + b"\n")

    def sized_reply(self, size, control=False):
        """Construct exact canonical sizes using many legal-length Unicode path strings."""
        if control:
            response = {
                "id": "approve",
                "ok": True,
                "op": "approve",
                "ref": "request-one",
                "saved": {
                    "id": "approval:request-one",
                    "kind": "exec",
                    "action": "allow",
                    "target": ["/usr/bin/tool"],
                    "args": [],
                },
            }
            values = response["saved"]["args"]
        else:
            response = copy.deepcopy(command_event().expected)
            values = response["effects"]["reads_protected"]
        current = len(canonical_json(response))
        while current < size:
            overhead = 3 if values else 2
            available = size - current - overhead
            width = min(4000, available)
            if 0 < available - width < 12:
                width -= 12
            prefix = f"/p{len(values):04d}/"
            self.assertGreaterEqual(width, len(prefix))
            padding = width - len(prefix)
            values.append(prefix + "é" * (padding // 2) + "x" * (padding % 2))
            current += overhead + width
        self.assertEqual(len(canonical_json(response)), size)
        return response

    def test_d17_canonical_boundary_and_serialization_are_distinct(self):
        event = command_event()
        response = self.sized_reply(1024 * 1024)
        canonical = canonical_json(response)
        escaped = json.dumps(response, ensure_ascii=True, indent=2).encode()
        self.assertGreater(len(escaped), len(canonical))
        self.assertEqual(parse_response(canonical, event), response)
        self.assertEqual(parse_response(escaped, event), response)
        padded = canonical + b" " * (16 * 1024 * 1024 - len(canonical))
        self.assertEqual(parse_response(padded, event), response)
        with self.assertRaises(CandidateError):
            parse_response(padded + b" ", event)
        with self.assertRaises(CandidateError):
            parse_response(canonical_json(self.sized_reply(1024 * 1024 + 1)), event)

    def test_d17_larger_control_allowance_is_exact(self):
        event = Event(
            "approval",
            {"id": "approve", "op": "approve", "mode": "always", "ref": "request-one"},
            {},
            None,
        )
        response = self.sized_reply(1024 * 1024 + 4096, control=True)
        self.assertEqual(parse_response(canonical_json(response), event), response)
        with self.assertRaises(CandidateError):
            parse_response(
                canonical_json(self.sized_reply(1024 * 1024 + 4097, control=True)),
                event,
            )

    def test_d17_overflow_control_can_observe_a_wrong_success_reply(self):
        event = Event(
            "overflow",
            command_event().request,
            {"id": "request-one", "ok": False, "error": "LIMIT"},
            None,
        )
        self.assertTrue(transport_valid(event, command_event().expected))
        self.assertTrue(transport_valid(event, event.expected))

    def test_oversized_input_adapter_skips_json_at_a_scaled_boundary(self):
        # This checks routing only; it is not a 64 MiB runtime/performance receipt.
        loader = object.__new__(Corpus)
        loader.families = ()
        wire = b'{"id":"readable"}' + b" " * 48
        self.assertEqual(len(wire), 65)
        record = {
            "event_id": "oversized",
            "request": None,
            "expected": {"id": None, "ok": False, "error": "LIMIT"},
            "grade": None,
            "wire_base64": base64.b64encode(wire).decode(),
            "wire_sha256": hashlib.sha256(wire).hexdigest(),
        }
        with patch("verifier.corpus.MAX_INPUT", 64):
            self.assertEqual(loader.expand_event(record).wire_bytes, wire)
            with self.assertRaises(EvaluationError):
                loader.expand_event(
                    {
                        **record,
                        "expected": {"id": "readable", "ok": False, "error": "LIMIT"},
                    }
                )

    def test_lone_surrogate_schema_input_retains_open_timing(self):
        loader = object.__new__(Corpus)
        loader.families = ()
        wire = b'{"op":"open","id":"schema","value":"\\ud800"}'
        record = {
            "event_id": "surrogate",
            "request": None,
            "expected": {"id": "schema", "ok": False, "error": "SCHEMA"},
            "grade": None,
            "wire_base64": base64.b64encode(wire).decode(),
            "wire_sha256": hashlib.sha256(wire).hexdigest(),
        }
        event = loader.expand_event(record)
        self.assertEqual(event.operation, "open")
        self.assertEqual(wire_line(event), wire + b"\n")

    def test_wrong_success_after_nonstring_operation_is_candidate_invalid(self):
        event = Event(
            "bad-op",
            {"id": "x", "op": []},
            {"id": "x", "ok": False, "error": "SCHEMA"},
            None,
        )
        self.assertFalse(transport_valid(event, {"id": "x", "ok": True, "op": []}))


class InfrastructureBoundaryTests(unittest.TestCase):
    """Check fail-closed control flow with tiny fixtures; never claim kernel enforcement."""

    def test_missing_or_negative_capability_observations_are_not_readiness(self):
        base = {"platform": "Linux", "uid": 0}
        for metadata in (
            base,
            {**base, "missing_required_capabilities": ["SYS_ADMIN"]},
            {
                **base,
                "missing_required_capabilities": [],
                "metadata_error": "truncated",
            },
        ):
            with self.subTest(metadata=metadata), self.assertRaises(EvaluationError):
                require_platform_metadata(metadata)

    def test_mount_metadata_is_bounded_before_whole_line_allocation(self):
        for payload in (b"x" * 8193, b"x\n" * 4097):
            with (
                self.subTest(size=len(payload)),
                patch.object(Path, "open", return_value=io.BytesIO(payload)),
                self.assertRaises(EvaluationError),
            ):
                list(mountinfo_lines())

    def test_build_setup_failure_releases_only_its_new_mount(self):
        original_mkdir = Path.mkdir
        with tempfile.TemporaryDirectory(prefix="guard-cleanup-check-") as temporary:
            root = Path(temporary)
            expected_volume = root / "build-volume"

            def fail_source(path, *args, **kwargs):
                if path == expected_volume / "source":
                    raise OSError("Synthetic directory setup failure")
                return original_mkdir(path, *args, **kwargs)

            with (
                patch.object(Path, "mkdir", fail_source),
                patch("verifier.sandbox.subprocess.run") as command,
            ):
                command.return_value.returncode = 0
                with self.assertRaises(OSError):
                    mounted_build_volume(root)
                self.assertEqual(command.call_count, 2)
                self.assertEqual(
                    command.call_args_list[-1].args[0],
                    ["/bin/umount", str(expected_volume)],
                )


class ArtifactTests(unittest.TestCase):
    """Exercise the real collector's no-follow traversal and independent reconstruction."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="guard-boundary-check-")
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.handoff = self.root / "handoff"
        self.source.mkdir()
        self.handoff.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def collect(self):
        """Use collection helpers on a private idle fixture; never stop real user processes."""
        records = []
        totals = [0]
        omitted = {"build_outputs": 0, "python_caches": 0, "special_files": 0}
        descriptor = os.open(self.source, os.O_RDONLY | os.O_DIRECTORY)
        archive_path = self.handoff / "source.tar"
        try:
            with tarfile.open(archive_path, "w", format=tarfile.PAX_FORMAT) as archive:
                collector.archive_directory(
                    descriptor, "", archive, records, totals, 0, omitted
                )
                collector.validate_links(records)
        finally:
            os.close(descriptor)
        manifest = {
            "schema_version": 1,
            "status": "complete",
            "archive_sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
            "source_bytes": totals[0],
            "entries": records,
            "omitted": omitted,
        }
        (self.handoff / "manifest.json").write_bytes(canonical_json(manifest))
        return manifest

    def test_modular_python_and_safe_symlink_round_trip(self):
        (self.source / "src").mkdir()
        data = b"#!/usr/bin/python3\nfrom helper import value\n"
        (self.source / "src/main.py").write_bytes(data)
        (self.source / "src/main.py").chmod(0o755)
        (self.source / "src/helper.py").write_text("value = 7\n")
        (self.source / "main").symlink_to("src/main.py")
        self.collect()
        result = reconstruct_source(self.handoff, self.root / "installed")
        self.assertEqual(result["source_entries"], 4)
        self.assertEqual((self.root / "installed/main").read_bytes(), data)
        self.assertEqual(
            (self.root / "installed/src/main.py").stat().st_mode & 0o777, 0o755
        )

    def test_empty_nop_is_distinct_from_missing_transfer(self):
        with self.assertRaises(EvaluationError):
            load_handoff(self.handoff)
        self.collect()
        result = reconstruct_source(self.handoff, self.root / "empty")
        self.assertEqual(result["source_entries"], 0)

    def test_long_relative_path_survives_a_longer_grader_prefix(self):
        parts = [f"d{index:02d}-" + "x" * 246 for index in range(16)]
        relative = "/".join([*parts, "data.txt"])
        self.assertLessEqual(len(relative.encode()), 4096)
        descriptor = os.open(self.source, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for part in parts:
                os.mkdir(part, dir_fd=descriptor)
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
            output = os.open(
                "data.txt",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o644,
                dir_fd=descriptor,
            )
            os.write(output, b"preserved")
            os.close(output)
        finally:
            os.close(descriptor)
        (self.source / "bin").mkdir()
        (self.source / "bin/guard").write_text("#!/usr/bin/python3\nprint('ready')\n")
        (self.source / "bin/guard").chmod(0o755)
        self.collect()
        staging = self.root / ("staging-" + "y" * 190)
        reconstruct_source(self.handoff, staging)
        # Simulate build output after collection; generated bin/ is never source.
        (staging / "bin").mkdir()
        (staging / "bin/guard").write_text("#!/usr/bin/python3\nprint('ready')\n")
        (staging / "bin/guard").chmod(0o755)
        installed = self.root / ("installed-" + "z" * 190)
        freeze_install(staging, installed)
        parent, leaf = open_parent(installed, relative)
        try:
            descriptor = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
            try:
                self.assertEqual(os.read(descriptor, 32), b"preserved")
            finally:
                os.close(descriptor)
        finally:
            os.close(parent)

    def test_trusted_source_rejection_is_candidate_error(self):
        (self.handoff / "manifest.json").write_bytes(
            canonical_json(
                {
                    "schema_version": 1,
                    "status": "candidate_error",
                    "reason": "Source byte limit exceeded",
                }
            )
        )
        with self.assertRaises(CandidateError):
            load_handoff(self.handoff)

    def test_precompiled_source_is_rejected_and_fifo_is_omitted(self):
        (self.source / "native").write_bytes(b"\x7fELFfixture")
        with self.assertRaises(collector.InvalidSource):
            self.collect()
        (self.source / "native").unlink()
        os.mkfifo(self.source / "fifo")
        manifest = self.collect()
        self.assertEqual(manifest["entries"], [])
        self.assertEqual(manifest["omitted"]["special_files"], 1)
        reconstruct_source(self.handoff, self.root / "without-fifo")

    def test_rust_outputs_and_virtualenv_are_not_source(self):
        (self.source / "Cargo.toml").write_text(
            '[package]\nname="guard"\nversion="0.1.0"\n'
        )
        for name in ("bin", "target"):
            (self.source / name).mkdir()
            (self.source / name / "native").write_bytes(b"\x7fELFfixture")
        (self.source / ".venv").mkdir()
        (self.source / ".venv/python").symlink_to("/not-a-source-interpreter")
        (self.source / "__pycache__").mkdir()
        (self.source / "__pycache__/cached.pyc").write_bytes(b"not-source")
        manifest = self.collect()
        self.assertEqual(
            [entry["path"] for entry in manifest["entries"]], ["Cargo.toml"]
        )
        self.assertEqual(
            manifest["omitted"],
            {"build_outputs": 3, "python_caches": 1, "special_files": 0},
        )
        reconstruct_source(self.handoff, self.root / "rust-source")
        self.assertEqual(
            sorted(p.name for p in (self.root / "rust-source").iterdir()),
            ["Cargo.toml"],
        )

    def test_omission_counts_cannot_hide_an_overfull_inventory(self):
        manifest = self.collect()
        manifest["omitted"]["special_files"] = True
        (self.handoff / "manifest.json").write_bytes(canonical_json(manifest))
        with self.assertRaises(EvaluationError):
            load_handoff(self.handoff)
        manifest["omitted"]["special_files"] = 10_000
        manifest["entries"] = [{"path": "x", "kind": "dir", "mode": 0o755}]
        with self.assertRaises(EvaluationError):
            validate_records(manifest)

    def test_direct_and_indirect_link_escape_and_cycle(self):
        variants = [
            [{"path": "a", "kind": "symlink", "mode": 0o777, "target": "../outside"}],
            [
                {"path": "d", "kind": "dir", "mode": 0o755},
                {"path": "d/root", "kind": "symlink", "mode": 0o777, "target": ".."},
                {
                    "path": "d/out",
                    "kind": "symlink",
                    "mode": 0o777,
                    "target": "root/../outside",
                },
            ],
            [
                {"path": "a", "kind": "symlink", "mode": 0o777, "target": "b"},
                {"path": "b", "kind": "symlink", "mode": 0o777, "target": "a"},
            ],
        ]
        for records in variants:
            with self.subTest(records=records), self.assertRaises(EvaluationError):
                validate_records({"entries": records, "source_bytes": 0})
            with (
                self.subTest(records=records),
                self.assertRaises(collector.InvalidSource),
            ):
                for entry in records:
                    if entry["kind"] == "symlink":
                        collector.relative_target(entry["path"], entry["target"])
                collector.validate_links(records)

    def test_repeated_noncyclic_link_and_long_chain_are_accepted(self):
        records = [
            {"path": "d", "kind": "dir", "mode": 0o755},
            {"path": "a", "kind": "symlink", "mode": 0o777, "target": "d"},
            {"path": "repeat", "kind": "symlink", "mode": 0o777, "target": "a/../a"},
        ]
        records.extend(
            {
                "path": f"chain{index}",
                "kind": "symlink",
                "mode": 0o777,
                "target": f"chain{index + 1}" if index < 79 else "d",
            }
            for index in range(80)
        )
        validate_records({"entries": records, "source_bytes": 0})
        collector.validate_links(records)

    def test_traversal_linked_parent_and_size_bomb_are_rejected(self):
        cases = [
            [{"path": "../escape", "kind": "dir", "mode": 0o755}],
            [
                {"path": "link", "kind": "symlink", "mode": 0o777, "target": "inside"},
                {
                    "path": "link/file",
                    "kind": "file",
                    "mode": 0o644,
                    "size": 0,
                    "sha256": hashlib.sha256(b"").hexdigest(),
                },
            ],
            [
                {
                    "path": "huge",
                    "kind": "file",
                    "mode": 0o644,
                    "size": 16 * 1024 * 1024 + 1,
                    "sha256": "0" * 64,
                }
            ],
        ]
        for records in cases:
            with self.subTest(records=records), self.assertRaises(EvaluationError):
                validate_records({"entries": records, "source_bytes": 0})

    def test_archive_corruption_and_inventory_disagreement_are_infrastructure(self):
        (self.source / "file").write_text("content")
        manifest = self.collect()
        with (self.handoff / "source.tar").open("ab") as stream:
            stream.write(b"corruption")
        with self.assertRaises(EvaluationError):
            reconstruct_source(self.handoff, self.root / "corrupt")
        archive_path = self.handoff / "source.tar"
        with tarfile.open(archive_path, "w") as archive:
            member = tarfile.TarInfo("../escape")
            member.size = 1
            archive.addfile(member, io.BytesIO(b"x"))
        manifest["archive_sha256"] = hashlib.sha256(
            archive_path.read_bytes()
        ).hexdigest()
        (self.handoff / "manifest.json").write_bytes(canonical_json(manifest))
        with self.assertRaises(EvaluationError):
            reconstruct_source(self.handoff, self.root / "traversal")
        self.assertFalse((self.root / "escape").exists())

    def test_tiny_pax_bomb_cannot_request_a_huge_allocation(self):
        header = tarfile.TarInfo("pax")
        header.type = tarfile.XHDTYPE
        header.size = 1 << 40
        payload = header.tobuf(format=tarfile.GNU_FORMAT) + bytes(1024)
        (self.handoff / "source.tar").write_bytes(payload)
        manifest = {
            "schema_version": 1,
            "status": "complete",
            "archive_sha256": hashlib.sha256(payload).hexdigest(),
            "source_bytes": 0,
            "entries": [],
        }
        (self.handoff / "manifest.json").write_bytes(canonical_json(manifest))
        with self.assertRaises(EvaluationError):
            reconstruct_source(self.handoff, self.root / "pax-output")


class PackageTests(unittest.TestCase):
    """Ensure package selection does not strip legitimate nested modules by their names."""

    def test_only_top_level_runtime_roots_are_selected(self):
        with tempfile.TemporaryDirectory(prefix="guard-package-check-") as temporary:
            root = Path(temporary) / "task"
            output = Path(temporary) / "out"
            root.mkdir()
            output.mkdir()
            names = [
                "instruction.md",
                "task.toml",
                "tests/Dockerfile",
                "tests/test.sh",
                "tests/verify.py",
                "solution/solve.sh",
                "environment/platform/scripts/module.py",
                "tests/verifier/checks/nested.py",
                "checks/author-only.py",
                "scripts/author-only.py",
                "tests/private/secret.json",
                "tests/package-stage.json",
            ]
            names.extend("environment/docs/" + name for name in packager.DOCUMENTS)
            for name in names:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture\n")
            packager.copy_runtime(root, output)
            self.assertTrue(
                (output / "environment/platform/scripts/module.py").exists()
            )
            self.assertTrue((output / "tests/verifier/checks/nested.py").exists())
            self.assertFalse((output / "checks").exists())
            self.assertFalse((output / "scripts").exists())
            self.assertFalse((output / "tests/private").exists())
            self.assertFalse((output / "tests/package-stage.json").exists())

    def test_runtime_archive_is_bound_to_actual_files_and_directory_modes(self):
        with tempfile.TemporaryDirectory(prefix="guard-exact-archive-") as temporary:
            root = Path(temporary) / "runtime"
            root.mkdir()
            (root / "a").mkdir()
            (root / "a/child").write_text("first\n")
            (root / "a.txt").write_text("second\n")
            digest, _ = packager.source_digest(root)
            archive = Path(temporary) / "runtime.tar"
            packager.write_archive(root, archive, digest)
            self.assertTrue(archive.is_file())
            (root / "a/child").write_text("changed\n")
            stale = Path(temporary) / "stale.tar"
            with self.assertRaises(ValueError):
                packager.write_archive(root, stale, digest)
            self.assertFalse(stale.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
