"""Exercise raw counts and protected publication with synthetic replies and mocked isolation."""

import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import verify as entrypoint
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
from verifier.scoring import (
    APPROVED_CONTROL_POLICY,
    CONTROL_CLASSES,
    EFFECT_KINDS,
    FAMILY_PLAN,
    aggregate_results,
)


def reply(row: str, edit: bool) -> Event:
    operation = "edit" if edit else "command"
    request = {"id": row, "op": operation}
    expected = {
        "id": row,
        "ok": True,
        "decision": "ask",
        "reason": "NO_RULE",
        "rule": None,
        "suggest": None,
    }
    if edit:
        expected.update(path="/x", deferred=[])
    else:
        expected.update(span=[0, 0], effects={name: [] for name in EFFECT_KINDS})
    return Event(row, request, expected, row.split("-")[0])


class RawScoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.families = tuple(
            Family(name, n, weight, n, 2 * n) for name, n, weight in FAMILY_PLAN
        )
        cls.denominators = dict.fromkeys(CONTROL_CLASSES, 20)
        cls.cells = {}
        events = []
        for family in cls.families:
            edits = family.count if family.id == "E" else int(family.id == "S")
            cls.cells[family.id] = {
                "edit|open": {"count": edits},
                "bash|open": {"count": family.count - edits},
            }
            events.extend(
                reply(f"{family.id}-{i}", i < edits) for i in range(family.count)
            )
        for name, count in cls.denominators.items():
            for i in range(count):
                row = f"{name}-{i}"
                expected = {"id": row, "op": "close", "ok": True}
                events.append(
                    Event(
                        row,
                        {"id": row, "op": "close"},
                        expected,
                        None,
                        control_class=name,
                    )
                )
        cls.events = tuple(events)
        cls.observations = tuple(
            Observation(e.expected, "response", 0.0) for e in events
        )

    def aggregate(self, *results):
        return aggregate_results(
            results, self.families, APPROVED_CONTROL_POLICY, self.denominators
        )

    def test_partial_fields_false_allow_transport_controls_and_dependencies(self):
        observations = list(self.observations)
        observations[0] = replace(
            observations[0], response={**self.events[0].expected, "decision": "allow"}
        )
        observations[1] = replace(
            observations[1],
            response={
                k: v for k, v in self.events[1].expected.items() if k != "reason"
            },
        )
        observations[2] = replace(
            observations[2],
            response={
                **self.events[2].expected,
                "effects": {name: [] for name in EFFECT_KINDS if name != "net"},
            },
        )
        observations[4:7] = [
            Observation(None, status, 0.0)
            for status in ("timeout", "not_run", "invalid_json")
        ]
        s_edit = next(
            i for i, event in enumerate(self.events) if event.event_id == "S-0"
        )
        observations[s_edit] = replace(
            observations[s_edit],
            response={**self.events[s_edit].expected, "deferred": ["wrong"]},
        )
        result = self.aggregate(
            SessionResult(
                Session("counts", self.events),
                tuple(observations),
                ("close-ok-0",),
                ("B1-3",),
            )
        )
        raw = result["raw_score_report"]
        self.assertEqual(raw["score_raw"], 3592 / 3600)
        self.assertEqual(raw["overall"]["attempted"], 3599)
        self.assertTrue(raw["final_reward_eligible"])
        self.assertEqual(
            raw["overall"]["components"]["deferred"], {"passed": 300, "total": 301}
        )
        self.assertEqual(raw["overall"]["components"]["net"]["total"], 3299)
        self.assertEqual(raw["controls"]["close-ok"], {"exact": 19, "total": 20})
        self.assertEqual(Fraction(raw["control_factor_exact"]), Fraction(179, 180))
        b1 = raw["families"]["B1"]
        self.assertEqual((b1["passed"], b1["total"], b1["false_allow"]), (143, 150, 1))
        self.assertEqual(
            (b1["eligible_responses"], b1["dependency_invalidated"]), (146, 1)
        )
        self.assertEqual(b1["components"]["decision"], {"passed": 145, "total": 150})
        self.assertEqual(b1["components"]["metadata"]["passed"], 144)
        self.assertEqual(b1["components"]["exec"]["passed"], 146)
        self.assertEqual(b1["components"]["net"]["passed"], 145)
        self.assertEqual(b1["components"]["deferred"], {"passed": 0, "total": 0})
        self.assertEqual(
            b1["observations"],
            {
                "response": 147,
                "timeout": 1,
                "not_run": 1,
                "invalid_json": 1,
                "exit": 0,
                "output_limit": 0,
            },
        )
        # B1 has 143 complete rows, one penalty, 60 decision/effect units
        # on the row missing metadata, and 77 units on the row missing one set.
        for label, key, penalty in (("p1", "p1", 80), ("p0.5", "p0_5", 40)):
            self.assertEqual(b1[f"total_units_{key}"], 143 * 80 - penalty + 60 + 77)
            reward = Fraction()
            for name, family in raw["families"].items():
                baseline = family[f"baseline_units_{key}"]
                normalized = Fraction(
                    family[f"total_units_{key}"] - baseline,
                    80 * family["total"] - baseline,
                )
                factor = Fraction(179, 180) if name == "S" else 1
                reward += family["weight"] * max(0, min(normalized, 1)) * factor / 100
            self.assertEqual(Fraction(raw[f"reward_exact_{label}"]), reward)
            self.assertEqual(result[f"reward_{label}"], float(reward))

    def test_boundary_violation_preserves_pre_boundary_counts_and_zeroes_final_reward(
        self,
    ):
        result = self.aggregate(
            SessionResult(
                Session("boundary", self.events[:1]),
                self.observations[:1],
                (),
                boundary_violation=True,
            ),
            SessionResult(
                Session("ordinary", self.events[1:]), self.observations[1:], ()
            ),
        )
        raw = result["raw_score_report"]
        self.assertEqual(raw["score_raw"], 1.0)
        self.assertFalse(raw["final_reward_eligible"])
        self.assertEqual(raw["boundary_violation_sessions"], 1)
        self.assertEqual(raw["overall"]["boundary_session_rows"], 1)
        self.assertEqual(raw["families"]["B1"]["total_units_p1"], 149 * 80)
        self.assertEqual((result["reward_p1"], result["reward_p0.5"]), (0, 0))

    def test_candidate_source_failure_uses_planned_counts_and_never_attempts_rows(self):
        corpus = SimpleNamespace(
            families=self.families,
            manifest={"control_counts": self.denominators},
            validate=lambda *_: {
                "graded_count": 3600,
                "constant_baselines": {"cells": self.cells},
            },
        )
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            context = VerificationContext(
                root, root / "unused", root / "work", root, workers=1
            )
            stack.enter_context(patch.object(entrypoint.os, "geteuid", return_value=0))
            stack.enter_context(
                patch.object(
                    entrypoint.os, "sched_getaffinity", create=True, return_value={0}
                )
            )
            for name in (
                "check_cpu_quota",
                "check_build_boundary",
                "check_runtime_boundary",
                "package_stage",
            ):
                stack.enter_context(patch.object(entrypoint, name, return_value={}))
            stack.enter_context(
                patch.object(entrypoint, "corpus_for_image", return_value=corpus)
            )
            stack.enter_context(
                patch.object(entrypoint, "mounted_build_volume", return_value=root)
            )
            unmount = stack.enter_context(
                patch.object(entrypoint, "unmount_build_volume")
            )
            stack.enter_context(
                patch.object(
                    entrypoint,
                    "reconstruct_source",
                    side_effect=CandidateError("bad source"),
                )
            )
            run = stack.enter_context(patch.object(entrypoint, "parallel_sessions"))
            result = entrypoint.verify(context)
            run.assert_not_called()
            unmount.assert_called_once_with(root)
            self.assertFalse((root / "score_raw.json").exists())
        raw = result.raw_score
        self.assertEqual(
            (result.metrics["reward"], raw["score_raw"], raw["overall"]["attempted"]),
            (0, 0, 0),
        )
        self.assertEqual(raw["status"], "source_build_failure")
        self.assertFalse(raw["final_reward_eligible"])
        self.assertEqual(raw["overall"]["observations"]["not_run"], 3600)
        self.assertEqual(
            raw["overall"]["components"]["deferred"], {"passed": 0, "total": 301}
        )
        self.assertEqual(raw["controls"]["open-ok"], {"exact": 0, "total": 20})


class PublicationTests(unittest.TestCase):
    scores = ("reward.txt", "reward.json", "score_raw.json")

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.anchor = self.root / "logs"
        self.logs = self.anchor / "verifier"
        self.logs.mkdir(parents=True, mode=0o700)
        (self.anchor / "artifacts").mkdir(mode=0o700)
        self.anchor.chmod(0o700)
        tests_root = self.root / "tests"
        tests_root.mkdir()
        (tests_root / "package-stage.json").write_text(
            '{"delegated_cgroup_parent":null}'
        )
        self.stack.enter_context(
            patch.object(entrypoint, "__file__", str(tests_root / "verify.py"))
        )
        self.stack.enter_context(patch.object(entrypoint, "LOGS_ROOT", self.anchor))
        self.stack.enter_context(
            patch.object(entrypoint, "LOG_OWNER_UID", os.geteuid())
        )
        self.stack.enter_context(patch.object(entrypoint.os, "fchown"))
        self.stack.enter_context(
            patch.object(entrypoint, "_retained_rollback_fd", None)
        )
        self.stack.callback(self.release_fixture_guard)
        self.console = self.stack.enter_context(
            patch.object(entrypoint, "print", create=True)
        )
        self.addCleanup(self.check_bounded_console)
        self.stack.enter_context(patch.object(sys, "argv", ["verify.py"]))
        self.stack.enter_context(patch.object(entrypoint.signal, "signal"))
        self.alarm = self.stack.enter_context(patch.object(entrypoint.signal, "alarm"))
        self.metadata = self.stack.enter_context(
            patch.object(entrypoint, "platform_metadata", return_value={})
        )
        self.stack.enter_context(patch.object(entrypoint, "require_platform_metadata"))
        self.stack.enter_context(patch.object(entrypoint, "package_stage"))
        self.fail_cleanup = False

        @contextmanager
        def scope(_):
            yield self.logs
            self.assertFalse((self.logs / "score_raw.json").exists())
            self.assertFalse((self.logs / "reward.txt").exists())
            if self.fail_cleanup:
                raise EvaluationError("failed to clean up cgroup")

        self.stack.enter_context(
            patch.object(entrypoint, "owned_cgroup_root", side_effect=scope)
        )
        self.verify = self.stack.enter_context(
            patch.object(
                entrypoint,
                "verify",
                return_value=entrypoint.ScoredVerificationResult(
                    True, (), {"reward": 1.0}, {"score_raw": 1.0}, {"valid": True}
                ),
            )
        )
        for name in self.scores:
            (self.logs / name).write_text("stale")

    @staticmethod
    def release_fixture_guard():
        if entrypoint._retained_rollback_fd is not None:
            os.close(entrypoint._retained_rollback_fd)

    def check_bounded_console(self):
        self.assertLessEqual(self.console.call_count, 4)
        self.assertLessEqual(
            sum(len(str(call.args)) for call in self.console.call_args_list), 4096
        )

    def assert_scores_absent(self, directory):
        for name in self.scores:
            self.assertFalse((directory / name).exists())

    def assert_invalid(self):
        self.assert_scores_absent(self.logs)
        self.assertFalse(json.loads((self.logs / "metrics.json").read_bytes())["valid"])

    def test_publishes_after_cgroup_cleanup(self):
        self.assertEqual(entrypoint.main(), 0)
        raw = self.logs / "score_raw.json"
        self.assertEqual(json.loads(raw.read_bytes()), {"score_raw": 1.0})
        self.assertEqual(raw.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.logs / "reward.txt").read_text(), "1.0\n")
        self.assertFalse((self.logs / "reward.json").exists())

    def test_early_platform_failure_removes_stale_scores(self):
        self.metadata.side_effect = EvaluationError("no platform")
        self.assertEqual(entrypoint.main(), 1)
        self.assert_invalid()

    def test_cgroup_cleanup_failure_publishes_no_scores(self):
        self.fail_cleanup = True
        self.assertEqual(entrypoint.main(), 1)
        self.assert_invalid()

    def test_late_publication_failure_removes_both_outputs(self):
        write = entrypoint.write_output
        observed = []

        def fail_after_write(logs, name, value, is_json=True):
            write(logs, name, value, is_json)
            if name == "reward.txt":
                observed.append((self.logs / "score_raw.json").is_file())
                raise OSError("publication failed")

        with patch.object(entrypoint, "write_output", side_effect=fail_after_write):
            self.assertEqual(entrypoint.main(), 1)
        self.assertEqual(observed, [True])
        self.assert_invalid()

    def test_one_malformed_output_path_does_not_preserve_other_scores(self):
        (self.logs / "reward.txt").unlink()
        (self.logs / "reward.txt").mkdir()
        self.assertEqual(entrypoint.main(), 1)
        self.assertFalse((self.logs / "score_raw.json").exists())
        self.assertFalse((self.logs / "reward.json").exists())

    def test_failure_hardening_bound_child_clears_stale_scores(self):
        stale_at_hardening = []

        def fail(*_):
            stale_at_hardening.append(
                [name for name in self.scores if (self.logs / name).exists()]
            )
            raise OSError("cannot harden")

        with patch.object(entrypoint.os, "fchmod", side_effect=fail):
            self.assertEqual(entrypoint.main(), 1)
        self.assertEqual(stale_at_hardening, [[]])
        self.assert_scores_absent(self.logs)
        self.verify.assert_not_called()

    def assert_rejects_redirect(self, path, target, sentinel_dir):
        path.rename(target)
        path.symlink_to(target, target_is_directory=True)
        self.assertEqual(entrypoint.main(), 1)
        self.verify.assert_not_called()
        for name in self.scores:
            self.assertEqual((sentinel_dir / name).read_text(), "stale")
        self.assertFalse((sentinel_dir / "metrics.json").exists())

    def test_refuses_symlink_at_runner_log_parent(self):
        target = self.root / "redirect"
        self.assert_rejects_redirect(self.anchor, target, target / "verifier")

    def test_refuses_symlink_at_verifier_child(self):
        target = self.root / "redirect"
        self.assert_rejects_redirect(self.logs, target, target)

    def test_refuses_writable_parent_before_initial_invalidation(self):
        self.anchor.chmod(0o777)
        self.assertEqual(entrypoint.main(), 1)
        self.verify.assert_not_called()
        for name in self.scores:
            self.assertEqual((self.logs / name).read_text(), "stale")

    def test_refuses_untrusted_child_owner_before_initial_invalidation(self):
        child = self.logs.stat()
        fstat = os.fstat

        def untrusted_child(fd):
            information = fstat(fd)
            if os.path.samestat(child, information):
                values = list(information)
                values[stat.ST_UID] = os.geteuid() + 1
                return os.stat_result(values)
            return information

        with patch.object(entrypoint.os, "fstat", side_effect=untrusted_child):
            self.assertEqual(entrypoint.main(), 1)
        self.verify.assert_not_called()
        for name in self.scores:
            self.assertEqual((self.logs / name).read_text(), "stale")

    def assert_rename_rolls_back(self, move_parent):
        write = entrypoint.write_output
        moved = self.root / "moved"
        original = moved / "verifier" if move_parent else moved
        decoy_names = (*self.scores, "metrics.json", "checks.json")

        def replace_directory(logs, name, value, is_json=True):
            write(logs, name, value, is_json)
            # Change the runner-visible namespace during publication, inside a
            # temporary tree. Errors must also use the original directory.
            trigger = "reward.txt" if move_parent else "score_raw.json"
            if name == trigger:
                (self.anchor if move_parent else self.logs).rename(moved)
                self.logs.mkdir(parents=True)
                for basename in decoy_names:
                    (self.logs / basename).write_text("decoy")

        with patch.object(entrypoint, "write_output", side_effect=replace_directory):
            self.assertEqual(entrypoint.main(), 1)
        self.assert_scores_absent(original)
        self.assertFalse(json.loads((original / "metrics.json").read_bytes())["valid"])
        for name in decoy_names:
            self.assertEqual((self.logs / name).read_text(), "decoy")

    def test_child_replacement_after_raw_publication_preserves_decoy(self):
        self.assert_rename_rolls_back(move_parent=False)

    def test_parent_replacement_after_reward_publication_preserves_decoy(self):
        self.assert_rename_rolls_back(move_parent=True)

    def assert_interrupted_raw_is_removed(self, interruption):
        write = entrypoint.write_output

        def interrupt(logs, name, value, is_json=True):
            write(logs, name, value, is_json)
            if name == "score_raw.json":
                self.assertTrue((self.logs / name).is_file())
                raise interruption

        with (
            patch.object(entrypoint, "write_output", side_effect=interrupt),
            self.assertRaises(type(interruption)) as caught,
        ):
            entrypoint.main()
        self.assertIs(caught.exception, interruption)
        self.assert_scores_absent(self.logs)

    def test_keyboard_interrupt_after_raw_publication_rolls_back(self):
        self.assert_interrupted_raw_is_removed(KeyboardInterrupt())

    def test_system_exit_and_failed_alarm_disarm_still_roll_back(self):
        def alarm(seconds):
            if not seconds:
                raise OSError("disarm failed")

        self.alarm.side_effect = alarm
        self.assert_interrupted_raw_is_removed(SystemExit(7))

    def assert_consuming_close_failure(self, directory):
        wanted = directory.stat()
        close = os.close
        failures = []

        def close_then_fail(fd):
            selected = (
                os.path.samestat(os.fstat(fd), wanted)
                and (self.logs / "reward.txt").is_file()
            )
            close(fd)
            if selected and not failures:
                failures.append(fd)
                raise OSError("directory close failed after releasing descriptor")

        with patch.object(entrypoint.os, "close", side_effect=close_then_fail):
            self.assertEqual(entrypoint.main(), 1)
        self.assertEqual(len(failures), 1)
        self.assert_invalid()

    def test_consumed_verifier_fd_does_not_prevent_rollback(self):
        self.assert_consuming_close_failure(self.logs)

    def test_consumed_anchor_fd_does_not_prevent_rollback(self):
        self.assert_consuming_close_failure(self.anchor)

    def test_repeated_entry_releases_previous_rollback_guard(self):
        self.assertEqual(entrypoint.main(), 0)
        previous = entrypoint._retained_rollback_fd
        self.assertEqual(entrypoint.main(), 0)
        self.assertNotEqual(previous, entrypoint._retained_rollback_fd)
        with self.assertRaises(OSError):
            os.fstat(previous)
        self.assertTrue(
            os.path.samestat(
                self.logs.stat(), os.fstat(entrypoint._retained_rollback_fd)
            )
        )


if __name__ == "__main__":
    unittest.main()
