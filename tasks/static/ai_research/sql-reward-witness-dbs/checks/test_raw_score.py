"""Check score publication with small, synthetic witness cases."""

import errno
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests" / "grader"))

import rules
import score

QUESTIONS = [
    {"qid": "a", "family": "low", "pool": ["first", "second"]},
    {"qid": "b", "family": "high", "pool": ["first", "second", "third"]},
    {"qid": "c", "family": "high", "pool": ["first"]},
]


class RawScoreChecks(unittest.TestCase):
    def test_partial_and_unrun_references_keep_distinct_denominators(self):
        rows = [
            dict(score._row(QUESTIONS[0]), p=1, k=1, v=1, exposed_members=2),
            dict(score._row(QUESTIONS[1]), k=2 / 3, v=1, exposed_members=2),
        ]
        weighted = score.aggregate(
            [*rows, score._row(QUESTIONS[2])], {"low": 0.8, "high": 0.2}
        )["reward"]
        self.assertEqual(weighted, 0.8067)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            score.write(output, weighted, {}, raw=score.raw_score(QUESTIONS, rows))
            self.assertEqual((output / "reward.txt").read_text(), "0.8067\n")
            raw = json.loads((output / "score_raw.json").read_text())
        self.assertEqual(raw["score_raw"], 1 / 3)
        self.assertEqual(raw["reward_formula"]["version"], 1)
        self.assertEqual(
            raw["components"]["high"],
            {
                "references": {"passed": 0, "total": 2},
                "pool_members": {"passed": 2, "total": 4},
            },
        )
        rows[1].update(p=1, k=1, exposed_members=3)
        mutated = score.raw_score(QUESTIONS, rows)
        self.assertEqual(mutated["score_raw"], 2 / 3)
        self.assertEqual(mutated["components"]["high"]["pool_members"]["total"], 4)

    def test_actual_partial_result_counts_exposed_members_without_rounding(self):
        question = dict(
            QUESTIONS[1],
            sid="synthetic",
            query="SELECT id FROM t WHERE x > 5",
            orders=rules.ALL_ORDERS[:6],
            pool=[
                {"sql": "SELECT id FROM t WHERE x >= 5"},
                {"sql": "SELECT id FROM t WHERE x > 6"},
                {"sql": "SELECT id FROM t WHERE x IS NULL"},
            ],
        )
        schema = {
            "ddl": "CREATE TABLE t (id INTEGER PRIMARY KEY, x INTEGER);",
            "fixture": {},
        }
        job = {"q": question, "schema": schema, "program": "unused", "twice": False}
        result = {"ok": True, "objs": [{"t": [{"id": 1, "x": 5}]}], "cpu": 0, "wall": 0}
        with (
            patch.dict(score._SLOT, user="synthetic", core=None),
            patch.object(score.runner, "run", return_value=result),
        ):
            row = score.score_one(job)
        self.assertEqual((row["v"], row["p"], row["exposed_members"]), (1, 0, 1))

    def test_candidate_zeroes_publish_and_a_delivery_fault_clears_scores(self):
        cases = {"questions": QUESTIONS, "canary": "unused"}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            argv = ["score", "cases", "program", directory, "manifest"]
            with (
                patch.object(score, "load_cases", return_value=(cases, {})),
                patch.object(score, "check_manifest") as manifest,
                patch.object(
                    score.runner, "static_check", return_value=(False, "refused")
                ),
            ):
                for delivery in ("special", "ok"):
                    manifest.return_value = (delivery, "synthetic")
                    self.assertEqual(score.main(argv), 0)
                    self.assertEqual((output / "reward.txt").read_text(), "0.0000\n")
                    raw = json.loads((output / "score_raw.json").read_text())
                    self.assertEqual(raw, score.raw_score(QUESTIONS, ()))
                    self.assertEqual(raw["score_raw"], 0)
                    self.assertEqual(
                        raw["components"]["high"]["references"]["total"], 2
                    )
                manifest.return_value = ("lost", "synthetic")
                self.assertEqual(score.main(argv), 2)
                self.assertFalse((output / "reward.txt").exists())
                self.assertFalse((output / "score_raw.json").exists())

    def test_trusted_failures_have_no_score_but_invalid_replies_still_count(self):
        question = {
            "qid": "q",
            "sid": "s",
            "family": "f",
            "orders": ["given"],
            "query": "SELECT 1",
            "pool": [{"sql": "SELECT 2"}],
        }
        cases = {"questions": [question], "weights": {"f": 1}, "canary": "inert"}
        schemas = {"s": {"ddl": "", "fixture": {}}}
        clean = {
            "ok": True,
            "cpu": 0,
            "wall": 0,
            "objs": [{}],
            "digest": "a",
            "left": 0,
        }
        invalid = dict(clean, ok=False, why="invalid JSON", digest=None)
        io_fault = OSError(errno.EIO, "synthetic I/O fault")
        self.enterContext(
            patch.object(score, "load_cases", return_value=(cases, schemas))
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
        self.enterContext(patch.object(score.multiprocessing, "get_context"))
        pool = self.enterContext(
            patch.object(score.concurrent.futures, "ProcessPoolExecutor")
        )
        pool.return_value.__enter__.return_value.map.side_effect = (
            lambda fn, jobs, **kw: map(fn, jobs)
        )
        self.enterContext(patch.dict(score._SLOT, user="inert", core=None))
        self.enterContext(patch.object(rules, "Schema"))
        judge = self.enterContext(
            patch.object(rules, "judge", return_value=(True, "", [True]))
        )
        run = self.enterContext(patch.object(score.runner, "run"))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            argv = ["score", "unused", "unused", directory, "unused"]
            for label, runs, judge_error in (
                ("launch", [io_fault], None),
                ("first cleanup", [dict(clean, left=1)], None),
                ("repeat cleanup", [clean, dict(invalid, left=1)], None),
                ("judging", [clean, clean], io_fault),
            ):
                with self.subTest(label=label):
                    score.write(output, 1, {}, raw=score.raw_score([question], ()))
                    run.side_effect = runs
                    judge.side_effect = judge_error
                    self.assertEqual(score.main(argv), 2)
                    self.assertIn(
                        "infrastructure",
                        json.loads((output / "metrics.json").read_text()),
                    )
                    self.assertFalse((output / "reward.txt").exists())
                    self.assertFalse((output / "score_raw.json").exists())
            judge.side_effect = None
            run.side_effect = [invalid]
            self.assertEqual(score.main(argv), 0)
            self.assertEqual(
                json.loads((output / "score_raw.json").read_text())["score_raw"], 0
            )
            run.side_effect = [clean, clean]
            with (
                patch("builtins.print", side_effect=BrokenPipeError),
                self.assertRaises(BrokenPipeError),
            ):
                score.main(argv)
            self.assertFalse((output / "reward.txt").exists())
            self.assertFalse((output / "score_raw.json").exists())

    def test_output_reader_distinguishes_malformed_json_from_storage_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "db1.json"
            for data in (b"{", b"[" * 4000, b"\xff"):
                path.write_bytes(data)
                self.assertFalse(rules.read_outputs(directory)[0])
            for exc in (OSError(errno.EIO, "synthetic storage fault"), MemoryError()):
                with (
                    patch("builtins.open", side_effect=exc),
                    self.assertRaises(type(exc)),
                ):
                    rules.read_outputs(directory)

    def test_runner_requires_an_empty_slot_before_launch(self):
        runner = score.runner
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(runner, "RUN_ROOT", temporary),
            patch.object(runner.pwd, "getpwnam"),
            patch.object(runner.os, "chown"),
            patch.object(runner.os, "chmod"),
            patch.object(runner, "_kill_uid", return_value=[(10, "start")]),
            patch.object(runner.subprocess, "Popen") as launch,
            self.assertRaisesRegex(RuntimeError, "empty the slot before"),
        ):
            runner.run("unused", "inert", "", "", "{}")
        launch.assert_not_called()

    def test_direct_child_timeout_has_bounded_waits_and_rechecks_the_slot(self):
        runner = score.runner
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(runner, "RUN_ROOT", temporary),
            patch.object(runner.pwd, "getpwnam"),
            patch.object(runner.os, "chown"),
            patch.object(runner.os, "chmod"),
            patch.object(runner, "_kill_uid", return_value=[]) as sweep,
            patch.object(runner, "_uid_stats", return_value=(0, 0)),
            patch.object(runner, "WALL_SECONDS", -1),
            patch.object(runner.subprocess, "Popen") as launch,
        ):
            process = launch.return_value
            process.wait.side_effect = runner.subprocess.TimeoutExpired("mocked", 2)
            process.poll.return_value = None
            with self.assertRaises(runner.subprocess.TimeoutExpired):
                runner.run("unused", "inert", "", "", "{}")
            self.assertEqual(
                [c.kwargs["timeout"] for c in process.wait.call_args_list], [0.05, 2, 2]
            )
            self.assertEqual(sweep.call_count, 2)

    def test_database_system_errors_propagate_before_query_comparison(self):
        database = object.__new__(rules.Database)
        database.dog = unittest.mock.Mock()
        database.con = unittest.mock.Mock()
        for error_type in (
            OSError,
            MemoryError,
            rules.duckdb.IOException,
            rules.duckdb.OutOfMemoryException,
        ):
            with self.subTest(error=error_type):
                database.con.execute.side_effect = error_type("synthetic")
                with self.assertRaises(error_type):
                    database.run("SELECT 1")
        database.con.execute.side_effect = rules.duckdb.ConversionException(
            "synthetic bad value"
        )
        self.assertEqual(database.run("SELECT 1").status, "error")

    def test_publication_discards_stale_scores_and_rolls_back_partial_writes(self):
        original_write = Path.write_text
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            raw = score.raw_score(QUESTIONS, ())
            for filename in ("metrics.json", "score_raw.json", "reward.txt"):
                with self.subTest(filename=filename):
                    score.write(output, 0.0, {}, raw=raw)
                    self.assertTrue((output / "reward.txt").exists())
                    self.assertTrue((output / "score_raw.json").exists())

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
                        score.write(output, 0.0, {}, raw=raw)
                    self.assertFalse((output / "reward.txt").exists())
                    self.assertFalse((output / "score_raw.json").exists())


if __name__ == "__main__":
    unittest.main()
