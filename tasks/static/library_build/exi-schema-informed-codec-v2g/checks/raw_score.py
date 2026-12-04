"""Exercise raw-score publication on public, synthetic scoring fixtures.

No codec, private case, process, or Linux isolation operation runs here. These
checks cover reporting; the separate-image oracle/nop runs remain necessary.
Run with: python3 -B checks/raw_score.py
"""

import importlib.util
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

TASK = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "exi_verify_raw", TASK / "tests/verify.py"
)
verify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify)


class MemoryOutputs:
    """Only the publication interface; deliberately no filesystem privileges."""

    def __init__(self, fail_on=None):
        self.files = {}
        self.order = []
        self.fail_on = fail_on
        self.closed = True

    def write(self, name, text):
        self.files[name] = text
        self.order.append(name)
        if name == self.fail_on:
            raise OSError("injected partial publication")

    def remove(self, names):
        for name in names:
            self.files.pop(name, None)


def fixtures():
    return [
        {"id": f"{fam}-{i}", "family": fam, "tags": []}
        for fam, total in verify.COUNTS.items()
        for i in range(total)
    ]


def metrics_for(score_for):
    cases = fixtures()
    results = {c["id"]: (score_for(c), "ok", 0.0) for c in cases}
    metrics = {"families": {}, "flags": [], "notes": [], "cases": {}}
    reward = verify.summarise(cases, results, metrics)
    return metrics, reward


class RawScoreTests(unittest.TestCase):
    def test_all_correct_is_one_and_names_formula(self):
        metrics, reward = metrics_for(lambda c: 1.0)
        out = MemoryOutputs()
        verify.publish_result(out, metrics, reward)
        raw = json.loads(out.files["score_raw.json"])
        self.assertEqual(raw["score_raw"], 1.0)
        self.assertEqual((raw["passed"], raw["total"]), (1520, 1520))
        self.assertEqual(float(out.files["reward.txt"]), 1.0)
        self.assertEqual(
            raw["reward_formula"],
            {"name": "exi_family_weighted_prefix", "version": 1},
        )
        for family, total in verify.COUNTS.items():
            self.assertEqual(
                raw["components"][family],
                {"passed": total, "total": total, "evaluated": total},
            )
        self.assertEqual(out.order, ["metrics.json", "score_raw.json", "reward.txt"])

    def test_nop_cases_are_zero_with_fixed_denominators(self):
        metrics, reward = metrics_for(lambda c: verify.score(c, None))
        out = MemoryOutputs()
        verify.publish_result(out, metrics, reward)
        raw = json.loads(out.files["score_raw.json"])
        self.assertEqual((raw["score_raw"], raw["passed"], raw["total"]), (0, 0, 1520))
        self.assertEqual(float(out.files["reward.txt"]), 0)
        self.assertEqual(sum(c["total"] for c in raw["components"].values()), 1520)

    def test_raw_is_not_family_weighted_reward(self):
        metrics, reward = metrics_for(lambda c: float(c["family"] == "F0"))
        raw = verify.raw_score_report(metrics)
        self.assertEqual(raw["passed"], 80)
        self.assertEqual(raw["score_raw"], 80 / 1520)
        self.assertAlmostEqual(reward, 0.05)
        self.assertNotAlmostEqual(raw["score_raw"], reward)

    def test_partial_error_and_prefix_do_not_count_as_passes(self):
        error = {"event": 4, "error": "value"}
        partial_error = verify.score_error(b'{"event":4,"error":"structure"}', error)
        self.assertEqual(partial_error, 0.5)
        self.assertEqual(verify.credit(100, 200, {"events": 2500}), 0.25)
        metrics, reward = metrics_for(
            lambda c: partial_error if c["family"] == "F3" else 0.25
        )
        self.assertGreater(reward, 0)
        self.assertEqual(verify.raw_score_report(metrics)["passed"], 0)

    def test_short_case_threshold_does_not_change_exact_pass_count(self):
        self.assertEqual(verify.credit(1, 2, {"events": 2}), 0)
        self.assertEqual(verify.credit(2, 2, {"events": 2}), 1)
        self.assertEqual(verify.credit(2, 2, {"events": 2500}), 1)

    def test_strict_error_partial_credit_is_separate_from_prefix_thresholds(self):
        case = {
            "family": "F3",
            "dir": "encode",
            "gold": {"kind": "error", "event": 4, "error": "value", "events": 5},
        }
        self.assertEqual(verify.score(case, b'{"event":4,"error":"structure"}'), 0.5)

    def test_delivery_failure_is_zero_without_dropping_cases(self):
        for reason in ("no /app/exi", "tree could not be prepared", "forbidden code"):
            with self.subTest(reason=reason):
                metrics = {"families": {}, "flags": [reason]}
                out = MemoryOutputs()
                verify.publish_result(out, metrics, 0.0)
                raw = json.loads(out.files["score_raw.json"])
                self.assertEqual(raw["score_raw"], 0)
                self.assertEqual(raw["total"], 1520)
                self.assertEqual(
                    sum(c["evaluated"] for c in raw["components"].values()), 0
                )

    def test_incomplete_results_are_infrastructure_failure(self):
        metrics, _ = metrics_for(lambda c: 1.0)
        del metrics["families"]["F4"]
        out = MemoryOutputs()
        with self.assertRaises(verify.GradingError):
            verify.publish_result(out, metrics, 1.0)
        self.assertEqual(out.files, {})

    def test_empty_unexplained_results_are_not_zero(self):
        out = MemoryOutputs()
        with self.assertRaises(verify.GradingError):
            verify.publish_result(out, {"families": {}, "flags": []}, 0.0)
        self.assertEqual(out.files, {})

    def test_bad_counts_are_not_published(self):
        for value in (-1, 81, True, 0.5):
            with self.subTest(value=value):
                metrics, _ = metrics_for(lambda c: 1.0)
                metrics["families"]["F0"]["exact"] = value
                with self.assertRaises(verify.GradingError):
                    verify.raw_score_report(metrics)
        metrics, _ = metrics_for(lambda c: 1.0)
        metrics["families"]["F0"]["cases"] = 79
        with self.assertRaises(verify.GradingError):
            verify.raw_score_report(metrics)

    def test_partial_write_failure_removes_every_result(self):
        metrics, reward = metrics_for(lambda c: 1.0)
        for filename in ("metrics.json", "score_raw.json", "reward.txt"):
            with self.subTest(filename=filename):
                out = MemoryOutputs(fail_on=filename)
                out.files["reward.json"] = '{"reward": 1.0}'
                with self.assertRaises(OSError):
                    verify.publish_result(out, metrics, reward)
                self.assertEqual(out.files, {})

    def test_main_missing_delivery_writes_raw_zero(self):
        out = MemoryOutputs()
        user = SimpleNamespace(pw_uid=1001)
        with (
            patch.object(verify, "protect_self", return_value=True),
            patch.object(verify, "become_subreaper", return_value=True),
            patch.object(verify, "reserve_room", return_value=True),
            patch.object(verify, "give_back_room"),
            patch.object(verify, "close_logs", return_value=True),
            patch.object(verify, "Outputs", return_value=out),
            patch.object(verify, "load_cases", return_value=(fixtures(), set())),
            patch.object(verify.pwd, "getpwnam", return_value=user),
            patch.object(verify, "read_record", return_value=({}, {})),
            patch.object(verify.os.path, "isdir", return_value=False),
        ):
            verify.main()
        self.assertEqual(json.loads(out.files["score_raw.json"])["score_raw"], 0)
        self.assertEqual(float(out.files["reward.txt"]), 0)

    def test_interruption_after_reward_creation_invalidates_results(self):
        metrics, reward = metrics_for(lambda c: 1.0)
        out = MemoryOutputs()
        write = out.write

        def interrupt(name, text):
            write(name, text)
            if name == "reward.txt":
                raise KeyboardInterrupt

        out.write = interrupt
        with self.assertRaises(KeyboardInterrupt):
            verify.publish_result(out, metrics, reward)
        self.assertEqual(out.files, {})

    def test_main_infrastructure_fault_has_no_result(self):
        out = MemoryOutputs()
        with (
            patch.object(verify, "protect_self", return_value=True),
            patch.object(verify, "become_subreaper", return_value=True),
            patch.object(verify, "reserve_room", return_value=True),
            patch.object(verify, "close_logs", return_value=True),
            patch.object(verify, "Outputs", return_value=out),
            patch.object(
                verify, "load_cases", side_effect=verify.GradingError("missing data")
            ),
            self.assertRaises(verify.GradingError),
        ):
            verify.main()
        self.assertEqual(out.files, {})

    def test_raw_name_is_in_secure_stale_cleanup(self):
        self.assertIn("score_raw.json", verify.OUTPUT_NAMES)


if __name__ == "__main__":
    unittest.main()
