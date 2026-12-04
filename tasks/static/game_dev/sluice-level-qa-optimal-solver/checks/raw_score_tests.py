"""Pure score and publication checks using toy board results; no module or simulator is run."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

VERIFY_PATH = Path(__file__).resolve().parents[1] / "tests" / "verify.py"
module_spec = importlib.util.spec_from_file_location("sluice_raw_verify", VERIFY_PATH)
verify = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(verify)


class RawScoreChecks(unittest.TestCase):
    def setUp(self) -> None:
        """Provide an isolated release, artifact, receipt and output directory for main()."""
        self.contexts = contextlib.ExitStack()
        self.addCleanup(self.contexts.close)
        root = Path(self.contexts.enter_context(tempfile.TemporaryDirectory()))
        self.logs = root / "logs"
        self.logs.mkdir()
        self.module = root / "example.wasm"
        self.module.write_bytes(b"fixture")
        self.receipt = root / "receipt.json"
        self.receipt.write_text(
            json.dumps(
                {
                    "delivered": True,
                    "user_processes_left": 0,
                    "bytes": 7,
                    "sha256": hashlib.sha256(b"fixture").hexdigest(),
                }
            )
        )
        self.spec = {
            "levels": [
                {
                    "id": "a",
                    "family": "T1",
                    "par": 0,
                    "verdict": "solvable",
                    "features": {"ice": "skippable"},
                },
                {
                    "id": "b",
                    "family": "T1",
                    "par": None,
                    "verdict": "unsolvable",
                    "features": {},
                },
                {
                    "id": "c",
                    "family": "T2",
                    "par": 4,
                    "verdict": "solvable",
                    "features": {},
                },
                {
                    "id": "d",
                    "family": "V",
                    "par": 4,
                    "verdict": "solvable",
                    "features": {"gate": "needed"},
                },
                {
                    "id": "e",
                    "family": "V",
                    "par": 2,
                    "verdict": "solvable",
                    "features": {},
                },
            ],
            "pairs": [{"members": ["d", "e"]}],
            "weights": {"T1": 20, "T2": 30, "V": 40, "K": 10},
            "units": {"T1": 2, "T2": 1, "V": 1, "K": 2},
        }
        for level in self.spec["levels"]:
            level["fuel"] = 100
        self.gold = root / "gold.json"
        self.gold.write_text(json.dumps(self.spec))
        self.contexts.enter_context(
            patch.multiple(
                verify,
                LOGS=str(self.logs),
                PRIVATE=str(root),
                MODULE=str(self.module),
                RECEIPT=str(self.receipt),
                WORK_ROOT=str(root),
            )
        )
        self.evaluate = self.contexts.enter_context(patch.object(verify, "evaluate"))
        self.contexts.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.contexts.enter_context(contextlib.redirect_stderr(io.StringIO()))
        for name in ("spawn", "replay", "start_runs"):
            self.contexts.enter_context(
                patch.object(
                    verify, name, side_effect=AssertionError("unexpected native call")
                )
            )

    def stage_rows(self, *, perfect: bool = True, runnable: bool = True) -> None:
        """Pass synthetic replay facts through the real level rater and stub only guest execution."""
        rows = []
        for lv in self.spec["levels"]:
            name = lv["id"]
            report = {
                "verdict": "unsolvable" if name == "b" else "unknown",
                "plan": "",
                "features": {},
            }
            facts = {} if name == "b" else {"main": {"won": True, "length": lv["par"]}}
            if name == "a":
                report["features"]["ice"] = {"answer": "skippable", "plan": ""}
                facts["w:ice"] = {"won": True, "touched": []}
            if name == "d":
                report["features"]["gate"] = {"answer": "needed"}
            if not perfect:
                if name == "a":
                    report["features"]["ice"] = {"answer": "needed"}
                if name == "c":
                    facts["main"]["length"] = 8
                if name == "e":
                    facts = {}
            if not runnable:
                report, facts = {"verdict": "unknown", "plan": None, "features": {}}, {}
            value, checks, detail, contradictions = verify.rate_level(
                lv,
                report,
                facts,
                {"partial": 0.25, "unsolvable": self.spec.get("unsolvable_value", 1.0)},
            )
            detail["status"] = "exited" if runnable else "module-unrunnable"
            rows.append((lv, value, checks, detail, contradictions))
        self.evaluate.return_value = rows, {"runnable": runnable}

    def scores(self) -> tuple[dict, float]:
        """Read both published score files after a successful verifier return."""
        return json.loads((self.logs / "score_raw.json").read_text()), float(
            (self.logs / "reward.txt").read_text()
        )

    def assert_no_scores(self) -> None:
        """Both score formats and the obsolete reward file must be absent after invalidation."""
        for name in ("reward.txt", "reward.json", "score_raw.json"):
            self.assertFalse((self.logs / name).exists(), name)

    def test_exact_oracle_rows_and_confirmed_nop(self) -> None:
        """Exercise both endpoint publications with the same six fixed scoring units."""
        self.stage_rows()
        self.assertEqual(verify.main(), 0)
        raw, reward = self.scores()
        self.assertEqual(
            (raw["passed"], raw["total"], raw["score_raw"], reward), (6, 6, 1.0, 1.0)
        )
        self.assertEqual(raw["boards"], {"attempted": 5, "passed": 5, "total": 5})
        self.module.unlink()
        self.receipt.write_text('{"delivered":false,"user_processes_left":0}')
        self.evaluate.reset_mock()
        self.assertEqual(verify.main(), 0)
        self.evaluate.assert_not_called()
        raw, reward = self.scores()
        self.assertEqual(
            (raw["passed"], raw["total"], raw["score_raw"], reward), (0, 6, 0.0, 0.0)
        )
        self.assertEqual(raw["status"], "no-module-delivered")
        self.assertEqual(raw["boards"], {"attempted": 0, "passed": 0, "total": 5})
        self.assertEqual(
            {f: c["total"] for f, c in raw["components"].items()}, self.spec["units"]
        )

    def test_both_pair_rules_and_signed_partial_values(self) -> None:
        """Change the reward's pair rule and relative credit without changing raw correctness."""
        self.spec["unsolvable_value"] = 0.5
        for pair, expected in (("weaker", 0.1875), ("mean", 0.3875)):
            with self.subTest(pair=pair):
                self.spec["pair_value"] = pair
                self.gold.write_text(json.dumps(self.spec))
                self.stage_rows(perfect=False)
                self.assertEqual(verify.main(), 0)
                raw, reward = self.scores()
                self.assertAlmostEqual(reward, expected)
                self.assertEqual(
                    (raw["passed"], raw["total"], raw["score_raw"]), (3, 6, 0.5)
                )
                self.assertEqual(
                    raw["boards"], {"attempted": 5, "passed": 3, "total": 5}
                )
                self.assertEqual(
                    {f: c["passed"] for f, c in raw["components"].items()},
                    {"T1": 2, "T2": 0, "V": 0, "K": 1},
                )
                config = raw["reward_formula"]
                self.assertEqual(
                    (config["name"], config["version"], config["pair_value"]),
                    ("weighted-floored-family-mean", 1, pair),
                )
                rebuilt = sum(
                    weight * max(0, c["signed_value_sum"] / c["total"])
                    for f, weight in config["weights"].items()
                    for c in [raw["components"][f]]
                ) / sum(config["weights"].values())
                self.assertEqual(reward, rebuilt)

    def test_unrunnable_module_keeps_denominators(self) -> None:
        """A confirmed module with a failed candidate startup attempted no board."""
        self.stage_rows(runnable=False)
        self.assertEqual(verify.main(), 0)
        raw, reward = self.scores()
        self.assertEqual(
            (raw["status"], raw["total"], raw["boards"]["attempted"], reward),
            ("module-unrunnable", 6, 0, 0.0),
        )

    def test_invalid_transfer_removes_stale_results(self) -> None:
        """Missing, malformed and conflicting receipts all invalidate a previous success."""
        for receipt in (
            None,
            "{",
            '{"delivered":false,"user_processes_left":0}',
            '{"delivered":true,"user_processes_left":0,"bytes":7,"sha256":"wrong"}',
        ):
            with self.subTest(receipt=receipt):
                for name in ("reward.txt", "reward.json", "score_raw.json"):
                    (self.logs / name).write_text("1")
                if receipt is None:
                    self.receipt.unlink(missing_ok=True)
                else:
                    self.receipt.write_text(receipt)
                self.assertEqual(verify.main(), 1)
                self.assert_no_scores()
                self.assertIn(
                    "evaluation_error",
                    json.loads((self.logs / "metrics.json").read_text()),
                )
        self.evaluate.assert_not_called()

    def test_unsettled_collection_cannot_publish_a_candidate_score(self) -> None:
        receipt = json.loads(self.receipt.read_text())
        for value in (-1, 1, None, False):
            with self.subTest(remaining=value):
                self.receipt.write_text(
                    json.dumps(dict(receipt, user_processes_left=value))
                )
                for name in ("reward.txt", "score_raw.json"):
                    (self.logs / name).write_text("stale")
                self.assertEqual(verify.main(), 1)
                self.assert_no_scores()
                self.assertIn("quiescence", (self.logs / "metrics.json").read_text())
        self.evaluate.assert_not_called()

    def test_missing_receipt_and_module_cannot_score_as_nop(self) -> None:
        """Loss of both artifacts is distinct from a confirmed empty handoff."""
        self.module.unlink()
        self.receipt.unlink()
        self.assertEqual(verify.main(), 1)
        self.assert_no_scores()

    def test_contradiction_and_infrastructure_error_clear_scores(self) -> None:
        """Neither inconsistent certified answers nor a failed evaluation publishes a fraction."""
        self.stage_rows()
        self.assertEqual(verify.main(), 0)
        self.evaluate.return_value[0][0][4].append({"kind": "synthetic contradiction"})
        self.assertEqual(verify.main(), 1)
        self.assert_no_scores()
        self.stage_rows()
        self.assertEqual(verify.main(), 0)
        self.evaluate.side_effect = verify.EvaluationError("known-good smoke failed")
        self.assertEqual(verify.main(), 1)
        self.assert_no_scores()

    def test_publication_failure_after_raw_rename(self) -> None:
        """A failed reward publication rolls back raw through the bound directory."""
        self.stage_rows()
        replace = os.replace

        def fail(src: str, dst: str, **kwargs: int) -> None:
            """Allow earlier files to commit and refuse the reward marker."""
            if dst == "reward.txt":
                raise OSError("injected publication failure")
            replace(src, dst, **kwargs)

        with patch.object(verify.os, "replace", side_effect=fail):
            self.assertEqual(verify.main(), 1)
        self.assert_no_scores()

    def test_interruption_after_reward_rename(self) -> None:
        """A catchable interruption between rename and successful completion invalidates both."""
        self.stage_rows()
        publish = verify.publish

        def interrupt(fd: int, name: str, text: str) -> None:
            """Interrupt only after the real final rename has succeeded."""
            publish(fd, name, text)
            if name == "reward.txt":
                raise KeyboardInterrupt

        with (
            patch.object(verify, "publish", side_effect=interrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            verify.main()
        self.assert_no_scores()

    def test_directory_close_failure_after_publication(self) -> None:
        """Cleanup can reopen the original directory after close consumes its descriptor."""
        self.stage_rows()
        original_close = os.close
        identity = self.logs.stat()
        failed = False

        def fail_once(fd: int) -> None:
            """Close the exact output directory normally, then report one synthetic close error."""
            nonlocal failed
            same = os.path.samestat(identity, os.fstat(fd))
            original_close(fd)
            if same and not failed:
                failed = True
                raise OSError("injected directory close failure")

        with (
            patch.object(verify.os, "close", side_effect=fail_once),
            self.assertRaises(OSError),
        ):
            verify.main()
        self.assertTrue(failed)
        self.assert_no_scores()

    def test_output_directory_symlink_is_never_followed(self) -> None:
        """A substituted directory must retain its marker and cannot receive a score."""
        real = self.logs.with_name("decoy")
        self.logs.rename(real)
        (real / "reward.txt").write_text("original")
        self.logs.symlink_to(real, target_is_directory=True)
        with self.assertRaises(OSError):
            verify.main()
        self.assertEqual((real / "reward.txt").read_text(), "original")
        self.assertFalse((real / "score_raw.json").exists())

    def test_output_directory_replacement_invalidates_original(self) -> None:
        """A directory replacement must keep its entries and cannot become a score destination."""
        self.stage_rows()
        rows = self.evaluate.return_value
        original = self.logs.with_name("original")

        def replace_directory(*args: object) -> tuple:
            """Replace the name after startup binding and return the staged toy results."""
            self.logs.rename(original)
            self.logs.mkdir()
            (self.logs / "reward.txt").write_text("untouched")
            return rows

        self.evaluate.side_effect = replace_directory
        self.assertEqual(verify.main(), 1)
        self.assertFalse((original / "score_raw.json").exists())
        self.assertFalse((original / "reward.txt").exists())
        self.assertEqual((self.logs / "reward.txt").read_text(), "untouched")
        self.assertFalse((self.logs / "score_raw.json").exists())


if __name__ == "__main__":
    unittest.main()
