"""Exercise first-pass validation and repeat comparison with a scripted database."""

import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests" / "grader"))
import dbgen
import rules
import score


class ScriptedDatabase(rules.Database):
    """A target agrees only at the last order; faults can affect that order's replay."""

    def __init__(self, fault: str, last_order: str | tuple[str, int]) -> None:
        """Set up a scripted database without opening a native connection.

        Args:
            fault: Empty for a successful run, invalid for a first-pass refusal,
                or load, error, timeout or changed for a replay fault.
            last_order: Load order where the injected fault or target match occurs.
        """
        self.fault = fault
        self.last_order = last_order
        self.visits = Counter()
        self.closed = False

    def load(
        self,
        bound: dict[str, list[tuple[int | str | bool | None, ...]]],
        order: str | tuple[str, int],
    ) -> tuple[bool, str]:
        """Record a load and return whether the scripted database accepts it.

        Args:
            bound: Validated rows supplied by the caller, unused by this fixture.
            order: Load order whose visit count identifies a replay.

        Returns:
            Success with an empty reason, or refusal with the scripted reason.
        """
        self.order = order
        self.visits[order] += 1
        failed = order == self.last_order and (
            self.fault == "invalid" or (self.visits[order] > 1 and self.fault == "load")
        )
        return not failed, "fake load failed" if failed else ""

    def assertions_hold(self) -> tuple[bool, str]:
        """Return success and an empty reason for this assertion-free schema."""
        return True, ""

    def run(self, sql: str) -> rules.Result:
        """Produce a reference or target result for the most recent load.

        Args:
            sql: Fixture query name selecting the reference or a target behavior.

        Returns:
            A one-column result or the scripted query error or timeout.
        """
        at_last = self.order == self.last_order
        replay = at_last and self.visits[self.order] > 1
        if sql == "ref":
            if replay and self.fault in ("error", "timeout"):
                return rules.Result(self.fault)
            value = 2 if replay and self.fault == "changed" else 1
        elif sql in ("target-error", "target-timeout"):
            return rules.Result(sql.removeprefix("target-"))
        else:
            value = 1 if at_last and not (replay and self.fault == "load") else 0
        return rules.Result("ok", 1, [(("num", str(value)),)])

    def close(self) -> None:
        """Mark the fixture closed so the grader test can verify cleanup."""
        self.closed = True


class ReferenceReplayChecks(unittest.TestCase):
    def setUp(self) -> None:
        """Configure each check with an empty schema and three scripted targets."""
        self.schema = SimpleNamespace(order=[], columns={})
        self.enterContext(patch.object(rules, "outer_ordered", return_value=False))
        self.targets = ["matches-last", "target-error", "target-timeout"]

    def compare(self, path: str, fault: str) -> tuple[bool, set[int]]:
        """Run the same witness through the grader or the generator's full check.

        Args:
            path: Either grader or generator, selecting the caller under test.
            fault: ScriptedDatabase fault, or an empty string for normal operation.

        Returns:
            The validity flag and the zero-based indices of exposed targets.

        Raises:
            RuntimeError: A previously validated load or reference fails to replay.
        """
        orders = rules.ALL_ORDERS
        db = ScriptedDatabase(fault, orders[-1])
        with patch.object(rules, "Database", return_value=db):
            if path == "grader":
                try:
                    valid, _, apart = rules.judge(
                        self.schema, "ref", [{}], self.targets, orders
                    )
                    return valid, {i for i, exposed in enumerate(apart) if exposed}
                finally:
                    self.assertTrue(db.closed)
            evaluator = dbgen.Evaluator(self.schema, "ref", self.targets, orders)
            try:
                return evaluator.full_check({}, range(len(self.targets)))
            finally:
                evaluator.close()

    def test_control_and_first_pass_refusal(self) -> None:
        """Check both callers accept normal comparisons and refuse an invalid load."""
        for path in ("grader", "generator"):
            with self.subTest(path=path):
                self.assertEqual(self.compare(path, ""), (True, {1, 2}))
                self.assertEqual(self.compare(path, "invalid"), (False, set()))

    def test_repeat_failure_cannot_expose_the_matching_target(self) -> None:
        """Require both callers to propagate every scripted replay failure."""
        for path in ("grader", "generator"):
            for fault in ("load", "error", "timeout", "changed"):
                with (
                    self.subTest(path=path, fault=fault),
                    self.assertRaises(RuntimeError),
                ):
                    self.compare(path, fault)

    def test_grading_entry_removes_stale_reward_on_repeat_fault(self) -> None:
        """Check the grading entry reports infrastructure failure and removes stale scores."""
        orders = rules.ALL_ORDERS[:6]
        q = {
            "qid": "q",
            "sid": "s",
            "family": "f",
            "query": "ref",
            "orders": orders,
            "pool": [{"sql": "matches-last"}],
        }
        cases = {"questions": [q], "weights": {"f": 1}, "canary": "inert"}
        self.enterContext(
            patch.object(
                score,
                "load_cases",
                return_value=(cases, {"s": {"ddl": "", "fixture": {}}}),
            )
        )
        self.enterContext(
            patch.object(score, "check_manifest", return_value=("ok", ""))
        )
        self.enterContext(
            patch.object(score.runner, "static_check", return_value=(True, ""))
        )
        self.enterContext(
            patch.object(score.os, "sched_getaffinity", return_value={0}, create=True)
        )
        self.enterContext(patch.object(score, "self_test", return_value=""))
        self.enterContext(patch.object(score.runner, "install_program"))
        self.enterContext(patch.object(score, "twice_sample", return_value=set()))
        self.enterContext(patch.object(score.multiprocessing, "get_context"))
        pool = self.enterContext(
            patch.object(score.concurrent.futures, "ProcessPoolExecutor")
        )
        pool.return_value.__enter__.return_value.map.side_effect = (
            lambda f, jobs, **kw: map(f, jobs)
        )
        self.enterContext(patch.dict(score._SLOT, user="inert", core=None))
        self.enterContext(patch.object(rules, "Schema", return_value=self.schema))
        self.enterContext(
            patch.object(
                score.runner,
                "run",
                return_value={"ok": True, "cpu": 0, "wall": 0, "objs": [{}]},
            )
        )
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            for fault in ("load", "error", "timeout", "changed", "rewrite-refusal"):
                if fault == "rewrite-refusal":
                    q["pool"] = [{"sql": "target-error"}]
                    q["eq"] = [{"name": "same", "sql": "ref"}]
                    databases = [
                        ScriptedDatabase("", orders[-1]),
                        ScriptedDatabase("invalid", orders[-1]),
                    ]
                else:
                    databases = [ScriptedDatabase(fault, orders[-1])]
                with (
                    self.subTest(fault=fault),
                    patch.object(rules, "Database", side_effect=databases),
                ):
                    (output / "reward.txt").write_text("1")
                    (output / "score_raw.json").write_text('{"score_raw":1}')
                    status = score.main(["score", "unused", "unused", tmp, "unused"])
                    self.assertEqual(status, 2)
                    self.assertIn(
                        "RuntimeError",
                        json.loads((output / "metrics.json").read_text())[
                            "infrastructure"
                        ],
                    )
                    self.assertFalse((output / "reward.txt").exists())
                    self.assertFalse((output / "score_raw.json").exists())

    def test_case_build_checks_the_same_rewrite_validation(self) -> None:
        """Require the case builder to propagate a failed second rewrite validation."""
        orders = rules.ALL_ORDERS[:6]
        q = {
            "qid": "q",
            "query": "ref",
            "orders": orders,
            "pool": [{"sql": "target-error"}],
            "eq": [{"sql": "ref"}],
        }
        job = {"q": q, "schema": {"ddl": ""}, "gold": [{}]}
        with patch.object(rules, "Schema", return_value=self.schema):
            for fault in ("", "invalid"):
                databases = [
                    ScriptedDatabase("", orders[-1]),
                    ScriptedDatabase(fault, orders[-1]),
                ]
                with (
                    self.subTest(fault=fault),
                    patch.object(rules, "Database", side_effect=databases),
                ):
                    if fault:
                        with self.assertRaisesRegex(RuntimeError, "sound-rewrite"):
                            score._check_one(job)
                    else:
                        self.assertEqual(score._check_one(job), "")


if __name__ == "__main__":
    unittest.main()
