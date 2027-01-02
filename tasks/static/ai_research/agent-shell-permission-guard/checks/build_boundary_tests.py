"""Test trusted-build orchestration without mounting, compiling or launching code."""

import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import verify as entrypoint
from verifier import sandbox
from verifier.contracts import CandidateError, EvaluationError, VerificationContext


class BuildBoundaryTests(unittest.TestCase):
    """Exercise trusted fixture staging, failure classification and cleanup."""

    def setUp(self) -> None:
        """Create isolated scratch files and forbid every real process operation."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.work = self.root / "work"
        self.work.mkdir()
        self.context = VerificationContext(
            ROOT / "tests",
            self.root / "unread-artifacts",
            self.work,
            self.root / "logs",
            cgroup_root=self.root / "delegated",
        )
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(
            patch.object(
                sandbox.subprocess,
                "Popen",
                side_effect=AssertionError("Real process launch is forbidden here"),
            )
        )
        self.stack.enter_context(
            patch.object(
                sandbox.subprocess,
                "run",
                side_effect=AssertionError("Real mount or command is forbidden here"),
            )
        )
        self.mount = self.stack.enter_context(
            patch.object(sandbox, "mounted_build_volume", side_effect=self.make_volume)
        )
        self.unmount = self.stack.enter_context(
            patch.object(sandbox, "unmount_build_volume")
        )
        self.build = self.stack.enter_context(
            patch.object(sandbox, "run_build", side_effect=self.install_stub)
        )
        self.processes: list[Mock] = []
        self.launch = self.stack.enter_context(
            patch.object(sandbox, "IsolatedProcess", side_effect=self.make_process)
        )

    @staticmethod
    def make_volume(work: Path) -> Path:
        """Stand in for a mount with ordinary directories below the unique work root."""
        volume = work / "build-volume"
        tree = volume / "source"
        tree.mkdir(parents=True)
        (volume / "scratch").mkdir()
        return tree

    @staticmethod
    def install_stub(
        tree: Path, context: VerificationContext, cpu: int
    ) -> dict[str, Any]:
        """Write inert entry-point bytes for freeze_install; never execute the fixture."""
        entry = tree / "bin" / "guard"
        entry.parent.mkdir()
        entry.write_bytes(
            b"\x7fELFinert-test-data\n"
            if (tree / "Cargo.toml").exists()
            else (tree / "guard.py").read_bytes()
        )
        entry.chmod(0o755)
        return {"elapsed_sec": 0.01, "stdout_bytes": 0, "stderr_bytes": 0}

    def make_process(
        self,
        tree: Path,
        jail: Path,
        uid: int,
        cpu: int,
        build: bool,
        cgroup: Path,
    ) -> Mock:
        """Return a finished process double with the selected fixture's expected line."""
        label = "rust" if (tree / "Cargo.toml").exists() else "python"
        process = Mock()
        process.process = SimpleNamespace(returncode=0)
        process.violated = False
        process.output_buffer = bytearray()
        process.read_line.return_value = f"{label} build ready".encode("ascii")
        self.processes.append(process)
        return process

    def test_both_toolchains_use_shared_build_and_freeze_paths(self) -> None:
        """Require both staged sources and unchanged limits, with disjoint cleanup."""
        outcomes = sandbox.check_build_boundary(self.context, 7)
        self.assertEqual(set(outcomes), {"rust", "python"})
        work_roots = []
        for call in self.build.call_args_list:
            tree, context, cpu = call.args
            work_roots.append(context.work_root)
            self.assertEqual(tree, context.work_root / "build-volume" / "source")
            self.assertEqual(replace(context, work_root=self.work), self.context)
            self.assertEqual(cpu, 7)
            self.assertFalse(context.work_root.exists())
        self.assertEqual(len(set(work_roots)), 2)
        self.assertEqual(self.unmount.call_count, 2)
        for index, call in enumerate(self.launch.call_args_list):
            tree, jail, uid, cpu, build, cgroup = call.args
            self.assertEqual(tree, work_roots[index] / "installed")
            self.assertEqual(jail, work_roots[index] / "jails" / "runtime")
            self.assertEqual(
                (uid, cpu, build, cgroup),
                (29980 + index, 7, False, self.context.cgroup_root),
            )
            self.processes[index].close.assert_called_once_with()
        for label, outcome in outcomes.items():
            self.assertEqual(outcome["runtime_output"], f"{label} build ready")
            self.assertGreater(outcome["installation"]["installed_bytes"], 0)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_candidate_and_existing_probe_paths_are_untouched(self) -> None:
        """Keep pre-existing candidate and runtime diagnostic directories intact."""
        paths = [
            self.work / "build-volume" / "source",
            self.work / "installed",
            self.work / "jails" / "build",
            self.work / "jails" / "selftest-python",
        ]
        for path in paths:
            path.mkdir(parents=True)
            (path / "keep").write_text("unchanged", encoding="ascii")
        sandbox.check_build_boundary(self.context, 7)
        for path in paths:
            self.assertEqual((path / "keep").read_text(encoding="ascii"), "unchanged")

    def test_trusted_stage_failures_are_evaluation_errors(self) -> None:
        """Convert missing tools, build limits and freeze failures before any scoring."""
        failures = (
            ("mounted_build_volume", EvaluationError("unavailable mount")),
            ("run_build", FileNotFoundError("missing tool")),
            ("run_build", CandidateError("build exit")),
            ("run_build", CandidateError("build timeout")),
            ("freeze_install", CandidateError("missing entry point")),
            ("freeze_install", OSError("installation failed")),
            ("IsolatedProcess", OSError("launcher unavailable")),
        )
        for name, error in failures:
            with self.subTest(stage=name, failure=str(error)):
                with (
                    patch.object(sandbox, name, side_effect=error),
                    self.assertRaises(EvaluationError) as raised,
                ):
                    sandbox.check_build_boundary(self.context, 7)
                self.assertIn(
                    "Trusted rust build diagnostic failed", str(raised.exception)
                )
                self.assertIs(raised.exception.__cause__, error)
                self.assertEqual(list(self.work.iterdir()), [])

    def test_missing_source_is_an_evaluation_error_and_unmounts(self) -> None:
        """A missing baked fixture cannot be interpreted as an empty submission."""
        context = replace(self.context, tests_root=self.root / "missing-image-inputs")
        with self.assertRaises(EvaluationError):
            sandbox.check_build_boundary(context, 7)
        self.build.assert_not_called()
        self.unmount.assert_called_once()
        self.assertEqual(list(self.work.iterdir()), [])

    def test_runtime_failures_close_process_and_invalidate(self) -> None:
        """Require runtime readiness, a timely exact line, clean exit and no violation."""
        faults = (
            ("wait_ready", EvaluationError("no jail")),
            ("read_line", TimeoutError("no line")),
            ("read_line", CandidateError("bad output")),
            ("finish", CandidateError("extra output")),
            ("close", OSError("cleanup failed")),
            ("line", b"incorrect"),
            ("exit", 126),
            ("violation", True),
            ("extra", bytearray(b"extra\n")),
        )
        for name, value in faults:
            with self.subTest(stage=name):
                process = self.make_process(
                    self.root / "inert",
                    self.root / "inert-jail",
                    29980,
                    7,
                    False,
                    self.context.cgroup_root,
                )
                process.read_line.return_value = b"rust build ready"
                if name == "line":
                    process.read_line.return_value = value
                elif name == "exit":
                    process.process.returncode = value
                elif name == "violation":
                    process.violated = value
                elif name == "extra":
                    process.output_buffer = value
                else:
                    getattr(process, name).side_effect = value
                with (
                    patch.object(sandbox, "IsolatedProcess", return_value=process),
                    self.assertRaises(EvaluationError),
                ):
                    sandbox.check_build_boundary(self.context, 7)
                process.close.assert_called_once_with()
                self.assertEqual(list(self.work.iterdir()), [])

    def test_uncertain_mount_or_unmount_never_traverses_volume(self) -> None:
        """Leave a potentially mounted directory for container teardown on failure."""
        for stage in ("mount", "unmount"):
            with self.subTest(stage=stage):
                if stage == "mount":

                    def uncertain_mount(work: Path) -> Path:
                        """Create the mount point, then model a timed-out mount command."""
                        self.make_volume(work)
                        raise subprocess.TimeoutExpired("mount", 15)

                    target, failure = "mounted_build_volume", uncertain_mount
                else:
                    target = "unmount_build_volume"
                    failure = subprocess.TimeoutExpired("umount", 15)
                with (
                    patch.object(sandbox, target, side_effect=failure),
                    patch.object(sandbox.shutil, "rmtree") as remove,
                ):
                    with self.assertRaises(EvaluationError):
                        sandbox.check_build_boundary(self.context, 7)
                    remove.assert_not_called()

    def test_build_gate_runs_before_candidate_reconstruction(self) -> None:
        """An infrastructure failure cannot enter verify's candidate-zero branch."""
        context = replace(self.context, work_root=self.root / "verify-work", workers=1)
        corpus = Mock()
        corpus.validate.return_value = {"graded_count": 1}
        with (
            patch.object(entrypoint.os, "geteuid", return_value=0),
            patch.object(
                entrypoint.os, "sched_getaffinity", return_value={7}, create=True
            ),
            patch.object(entrypoint, "check_cpu_quota"),
            patch.object(entrypoint, "corpus_for_image", return_value=corpus),
            patch.object(entrypoint, "check_runtime_boundary", return_value={}),
            patch.object(
                entrypoint,
                "check_build_boundary",
                side_effect=EvaluationError("build unavailable"),
            ),
            patch.object(entrypoint, "reconstruct_source") as reconstruct,
            patch.object(entrypoint, "mounted_build_volume") as mount,
            patch.object(entrypoint, "write_output") as write,
        ):
            with self.assertRaises(EvaluationError):
                entrypoint.verify(context)
            reconstruct.assert_not_called()
            mount.assert_not_called()
            write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
