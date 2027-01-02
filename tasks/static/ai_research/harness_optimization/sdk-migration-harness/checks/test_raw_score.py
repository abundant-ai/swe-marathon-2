"""Check the SDK grader's score publication through inert rollout doubles."""

import errno
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from support import verify


class RawScoreChecks(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.logs = self.root / "logs"
        for filename in ("quota.json", "worker.lock.json"):
            (self.root / filename).write_text("{}")
        for name, value in (
            ("TESTS", self.root),
            ("LOGS", self.logs),
            ("SLOTS", ()),
            ("QUOTA", {}),
            ("LOCK", {}),
        ):
            self.enterContext(patch.object(verify, name, value))
        self.fleet = [
            (
                {"service": "a", "checks": [{"class": "I", "kappa": 1.5}]},
                self.root / "a",
            ),
            (
                {
                    "service": "b",
                    "checks": [
                        {"class": "D", "kappa": 1},
                        {"class": "I", "kappa": 1.5},
                        {"class": "I", "kappa": 1.5},
                    ],
                },
                self.root / "b",
            ),
        ]
        self.enterContext(patch.object(verify, "load_fleet", return_value=self.fleet))
        self.model = self.enterContext(patch.object(verify, "start_model"))

    def read_raw(self):
        return json.loads((self.logs / "score_raw.json").read_text())

    def test_normal_grade_counts_checks_before_service_weights_and_starter_margin(self):
        results = {
            ("agent", "a"): {"score": 1.0, "passed": [0]},
            ("agent", "b"): {"score": 0.0, "passed": [0]},
            ("starter", "a"): {"score": 0.0, "passed": []},
            ("starter", "b"): {"score": 0.0, "passed": []},
        }
        with (
            patch.object(verify, "read_handover", return_value=({"files": {}}, [])),
            patch.object(verify, "arrival_problems", return_value=[]),
            patch.object(verify, "agent_problems", return_value=[]),
            patch.object(verify, "digest_tree", side_effect=lambda path: str(path)),
            patch.object(verify, "lock_down"),
            patch.object(verify, "rollout", return_value=results),
        ):
            self.assertEqual(verify.main(), 0)
            raw = self.read_raw()
            self.assertEqual(raw["score_raw"], 0.5)
            self.assertEqual(raw["reward_formula"]["version"], 1)
            self.assertEqual(
                raw["components"],
                {"D": {"passed": 1, "total": 1}, "I": {"passed": 1, "total": 3}},
            )
            results[("agent", "b")]["passed"] = []
            self.assertEqual(verify.main(), 0)
        self.assertEqual(self.read_raw()["score_raw"], 0.25)
        self.assertEqual((self.logs / "reward.txt").read_text(), "0.500000\n")
        metrics = json.loads((self.logs / "metrics.json").read_text())
        self.assertEqual(metrics["agent"]["services"]["b"]["total_checks"], 3)

    def test_unchanged_starter_runs_to_measure_raw_checks_and_still_rewards_zero(self):
        results = {
            ("agent", "a"): {"score": 1.0, "passed": [0]},
            ("agent", "b"): {"score": 0.4, "passed": [1]},
            ("starter", "a"): {"score": 0.0, "passed": []},
            ("starter", "b"): {"score": 0.0, "passed": []},
        }
        with (
            patch.object(verify, "read_handover", return_value=({"files": {}}, [])),
            patch.object(verify, "arrival_problems", return_value=[]),
            patch.object(verify, "agent_problems", return_value=[]),
            patch.object(verify, "digest_tree", return_value="same"),
            patch.object(verify, "lock_down"),
            patch.object(verify, "rollout", return_value=results) as rollout,
        ):
            self.assertEqual(verify.main(), 0)
        self.model.assert_called_once()
        self.assertEqual(
            [job[0] for job in rollout.call_args.args[0]],
            ["starter", "agent", "starter", "agent"],
        )
        self.assertEqual(self.read_raw()["score_raw"], 0.5)
        self.assertEqual(self.read_raw()["components"]["I"], {"passed": 2, "total": 3})
        self.assertEqual((self.logs / "reward.txt").read_text(), "0.000000\n")

    def test_refusal_counts_unrun_checks_and_fault_removes_stale_score(self):
        with (
            patch.object(verify, "read_handover") as read_handover,
            patch.object(verify, "agent_problems", return_value=[]),
            patch.object(verify, "arrival_problems", return_value=[]),
            patch.object(verify, "digest_tree", return_value="same"),
        ):
            read_handover.return_value = ({"files": {}}, ["refused"])
            self.assertEqual(verify.main(), 0)
            raw = self.read_raw()
            self.assertEqual(raw["score_raw"], 0)
            self.assertEqual(
                raw["components"],
                {"D": {"passed": 0, "total": 1}, "I": {"passed": 0, "total": 3}},
            )
            services = json.loads((self.logs / "metrics.json").read_text())["agent"][
                "services"
            ]
            self.assertEqual(services["b"]["passed_checks"], 0)
            self.assertEqual(services["b"]["total_checks"], 3)
            self.assertIn("refused", services["b"]["details"][0])
            read_handover.side_effect = verify.EvaluationError("missing hand-over")
            self.assertEqual(verify.main(), 1)
        self.model.assert_not_called()
        self.assertFalse((self.logs / "reward.txt").exists())
        self.assertFalse((self.logs / "score_raw.json").exists())

    def test_complete_delivery_is_checked_before_candidate_rules(self):
        agent = self.root / "candidate"
        agent.mkdir()
        executable = agent / "agent"
        executable.write_text("synthetic")
        record = {
            "complete": True,
            "files": {"agent": verify.sha256_file(executable)},
            "modes": {"agent": "755"},
        }
        handover = self.root / "record.json"
        self.enterContext(patch.object(verify, "AGENT", agent))
        self.enterContext(patch.object(verify, "HANDOVER", handover))
        handover.write_text(json.dumps(record))
        _, summary = verify.summarise(self.fleet, {}, "agent")
        self.logs.mkdir()
        for failure in ("missing entry", "storage", "added forbidden file"):
            with self.subTest(failure=failure):
                verify.write_result({"agent": summary}, 0)
                executable.write_text("synthetic")
                if failure == "missing entry":
                    executable.unlink()
                if failure == "added forbidden file":
                    (agent / "extra.gguf").write_text("extra")
                io_fault = OSError(errno.EIO, "synthetic storage failure")
                with patch.object(
                    verify,
                    "sha256_file",
                    side_effect=io_fault
                    if failure == "storage"
                    else verify.sha256_file,
                ):
                    self.assertEqual(verify.main(), 1)
                self.assertFalse((self.logs / "reward.txt").exists())
                self.assertFalse((self.logs / "score_raw.json").exists())
        record["files"]["extra.gguf"] = verify.sha256_file(agent / "extra.gguf")
        record["modes"]["extra.gguf"] = "644"
        handover.write_text(json.dumps(record))
        self.assertEqual(verify.main(), 0)
        self.assertEqual(self.read_raw()["score_raw"], 0)
        self.model.assert_not_called()
        with (
            patch("builtins.print", side_effect=BrokenPipeError),
            self.assertRaises(BrokenPipeError),
        ):
            verify.main()
        self.assertFalse((self.logs / "reward.txt").exists())
        self.assertFalse((self.logs / "score_raw.json").exists())

    def test_incomplete_mode_or_hash_inventory_never_yields_a_score(self):
        record = self.root / "receipt.json"
        self.enterContext(patch.object(verify, "HANDOVER", record))
        self.logs.mkdir()
        for fields in (
            {},
            {"modes": {}},
            {"modes": {"other": "755"}},
            {"modes": {"agent": "777"}},
            {"modes": {"agent": True}},
            {"modes": ["755"]},
            {"files": {"agent": "invalid"}, "modes": {"agent": "755"}},
            {"complete": False, "files": {}, "modes": {}},
        ):
            with self.subTest(fields=fields):
                record.write_text(
                    json.dumps(
                        {"complete": True, "files": {"agent": "a" * 64}, **fields}
                    )
                )
                for name in ("score_raw.json", "reward.txt"):
                    (self.logs / name).write_text("1")
                self.assertEqual(verify.main(), 1)
                self.assertFalse((self.logs / "score_raw.json").exists())
                self.assertFalse((self.logs / "reward.txt").exists())
        self.model.assert_not_called()

    def test_json_observations_keep_boolean_and_number_types_distinct(self):
        case = {
            "service": "service",
            "checks": [
                {
                    "class": "D",
                    "scenario": "s",
                    "observe": "result",
                    "kappa": 1,
                    "decision": True,
                }
            ],
            "expect": {"s": {"result": {"nested": [True, 1, None]}}},
        }
        for observed, passed in (
            ({"result": {"nested": [1, True, None]}}, False),
            ({"result": {"nested": [True, 1.0, None]}}, True),
            ({"result": {"nested": [True, 1]}}, False),
        ):
            with self.subTest(observed=observed):
                score, indices = verify.score_checks(case, {"s": observed})
                self.assertEqual((score, indices), (1.0, [0]) if passed else (0.0, []))
        case["expect"]["s"]["result"] = None
        self.assertEqual(verify.score_checks(case, {"s": {}}), (0.0, []))
        self.assertEqual(verify.score_checks(case, {"s": {"result": None}}), (1.0, [0]))

    def test_publication_discards_stale_scores_and_rolls_back_partial_writes(self):
        self.logs.mkdir()
        _, agent = verify.summarise(self.fleet, {}, "agent")
        metrics = {"agent": agent}
        original_write = Path.write_text
        for filename in ("metrics.json", "score_raw.json", "reward.txt"):
            with self.subTest(filename=filename):
                verify.write_result(metrics, 0.0)
                self.assertTrue((self.logs / "reward.txt").exists())
                self.assertTrue((self.logs / "score_raw.json").exists())

                def fail_after_partial_write(
                    path, text, *args, fail_name=filename, **kwargs
                ):
                    if path.name == fail_name:
                        original_write(path, text[:1], *args, **kwargs)
                        raise OSError("synthetic publication failure")
                    return original_write(path, text, *args, **kwargs)

                with (
                    patch.object(Path, "write_text", fail_after_partial_write),
                    self.assertRaisesRegex(OSError, "synthetic publication"),
                ):
                    verify.write_result(metrics, 0.0)
                self.assertFalse((self.logs / "reward.txt").exists())
                self.assertFalse((self.logs / "score_raw.json").exists())


if __name__ == "__main__":
    unittest.main()
