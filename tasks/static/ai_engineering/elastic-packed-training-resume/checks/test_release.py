"""Exercise the privileged handover and author packaging boundaries without native execution."""

import hashlib
import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

TASK = Path(__file__).resolve().parents[1]


def module(name, rel):
    spec = importlib.util.spec_from_file_location(name, TASK / rel)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


C = module("elastic_collect", "environment/collect.py")
P = module("elastic_package", "scripts/package.py")


class Handover(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.out = self.root / "receipt"
        self.out.mkdir()
        self.fd = os.open(self.out, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, self.fd)
        self.src = self.root / "submission"
        self.src.mkdir()
        (self.src / "recover.py").write_text("pass\n")
        self.enterContext(
            patch.object(C.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=727))
        )
        self.quiet = self.enterContext(patch.object(C, "quiesce"))
        self.groups = self.enterContext(patch.object(C, "groups", return_value=[]))

    def grade(self):
        C.collect(self.fd, self.src)
        return json.loads((self.out / "transfer.json").read_bytes())

    def test_clean_and_deliberately_refused(self):
        self.assertEqual(self.grade()["status"], "complete")
        self.quiet.assert_called_once_with(727)
        self.groups.assert_called_once()
        (self.src / "recover.py").unlink()
        self.assertEqual(
            self.grade(), {"status": "refused", "reason": "missing recover.py"}
        )

    def test_cleanup_failure_before_traversal_invalidates(self):
        (self.out / "transfer.json").write_text("old success")
        self.quiet.side_effect = PermissionError("procfs unreadable")
        with (
            patch.object(
                C, "source_result", side_effect=AssertionError("walked before quiet")
            ),
            self.assertRaises(PermissionError),
        ):
            self.grade()
        self.assertEqual(list(self.out.iterdir()), [])

    def test_storage_and_new_activity_are_infrastructure(self):
        with (
            patch.object(C, "walk", side_effect=OSError("read error")),
            self.assertRaises(OSError),
        ):
            self.grade()
        self.assertFalse((self.out / "transfer.json").exists())
        self.groups.return_value = [123]
        with self.assertRaisesRegex(RuntimeError, "became live"):
            self.grade()
        self.assertEqual(list(self.out.iterdir()), [])

    def test_replaced_source_during_walk_invalidates(self):
        original = C.walk

        def moved(*args):
            original(*args)
            self.src.rename(self.root / "original")
            self.src.mkdir()
            (self.src / "recover.py").write_text("replacement")

        with (
            patch.object(C, "walk", moved),
            self.assertRaisesRegex(RuntimeError, "root changed"),
        ):
            self.grade()
        self.assertEqual(list(self.out.iterdir()), [])

    def test_publication_rollback(self):
        rename = os.rename

        def interrupted(*args, **kwargs):
            rename(*args, **kwargs)
            raise KeyboardInterrupt

        with (
            patch.object(C.os, "rename", interrupted),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.grade()
        self.assertEqual(list(self.out.iterdir()), [])


class UidWitness(unittest.TestCase):
    def test_real_effective_saved_and_dead_leader_threads(self):
        with tempfile.TemporaryDirectory() as scratch:
            proc = Path(scratch)

            def status(path, ids, state="S", threads=1):
                path.mkdir(parents=True, exist_ok=True)
                (path / "status").write_text(
                    f"State: {state}\nUid: {' '.join(map(str, ids))}\nThreads: {threads}\n"
                )

            status(proc / "10", [11, 11, 727, 11], "Z", 2)
            status(proc / "11", [11] * 4, "Z", 2)
            status(proc / "11/task/11", [11] * 4, "Z", 2)
            status(proc / "11/task/12", [11, 727, 11, 11], "S", 2)
            with patch.object(C, "PROC", proc):
                self.assertEqual(set(C.groups(727)), {10, 11})
                shutil.rmtree(proc / "11/task")
                with self.assertRaisesRegex(RuntimeError, "cannot certify"):
                    C.groups(727)
                (proc / "11/status").write_text("Uid: 11 not-an-id\n")
                with self.assertRaisesRegex(RuntimeError, "invalid process"):
                    C.groups(727)

    def test_hidden_or_missing_procfs_cannot_certify_quiescence(self):
        with tempfile.TemporaryDirectory() as scratch:
            proc = Path(scratch)
            (proc / "self").mkdir()
            mount = proc / "self/mountinfo"
            mount.write_text("10 1 0:2 / /proc rw - proc proc rw,hidepid=2\n")
            with (
                patch.object(C, "PROC", proc),
                self.assertRaisesRegex(RuntimeError, "filtered"),
            ):
                C.check_proc_visibility()
            mount.write_text("10 1 0:2 / /proc rw - proc proc rw\n")
            with (
                patch.object(C, "PROC", proc),
                self.assertRaisesRegex(RuntimeError, "missing"),
            ):
                C.check_proc_visibility()

    def test_two_empty_scans_and_deadline(self):
        self.enterContext(patch.object(C, "check_proc_visibility"))
        with (
            patch.object(C, "groups", side_effect=[[], []]) as groups,
            patch.object(C.time, "sleep"),
            patch.object(
                C.subprocess,
                "Popen",
                side_effect=AssertionError("helper on empty inventory"),
            ),
        ):
            C.quiesce(727)
            self.assertEqual(groups.call_count, 2)
        with (
            patch.object(C.time, "monotonic", return_value=12),
            self.assertRaises(TimeoutError),
        ):
            C._before(12)

    def test_failed_uid_signal_helper_is_infrastructure(self):
        self.enterContext(patch.object(C, "check_proc_visibility"))
        helper = Mock()
        helper.wait.return_value = 42
        with (
            patch.object(C, "groups", return_value=[122]),
            patch.object(C.subprocess, "Popen", return_value=helper),
            patch.object(C.pwd, "getpwuid", return_value=SimpleNamespace(pw_gid=727)),
            patch.object(
                C, "_end_group", side_effect=AssertionError("unverified helper")
            ),
            self.assertRaisesRegex(RuntimeError, "status 42"),
        ):
            C.quiesce(727)

    def test_pidfd_rechecks_ownership_before_signal(self):
        with (
            patch.object(C.os, "pidfd_open", return_value=303, create=True),
            patch.object(C, "_owns_group", return_value=False),
            patch.object(C.os, "close") as close,
            patch.object(C.signal, "pidfd_send_signal", create=True) as send,
        ):
            C._end_group(12, 727, None)
            send.assert_not_called()
            close.assert_called_once_with(303)


class AuthorPackage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name).resolve()
        self.repo = self.d / "checkout"
        self.repo.mkdir()
        (self.repo / ".git").write_text("gitdir: fixture")
        self.task = self.repo / "nested" / "task"
        self.task.mkdir(parents=True)
        for f in ("instruction.md", "task.toml"):
            (self.task / f).write_text("public")
        for sub in ("environment", "tests"):
            tree = self.task / sub
            (tree / "packedlm").mkdir(parents=True)
            for f in ("install_wheels.py", "wheel-sources.json", "packedlm/a.py"):
                (tree / f).write_text("same")
            (tree / "Dockerfile").write_text(
                "FROM pinned AS packed-runtime\nFROM packed-runtime AS " + sub + "\n"
            )
        (self.task / "solution").mkdir()
        (self.task / "solution/run").write_text("run")
        (self.task / "solution/run").chmod(0o751)
        self.suite = self.d / "suite.json"
        self.suite.write_text("private\n")
        self.enterContext(
            patch.object(
                P, "SUITE_SHA256", hashlib.sha256(self.suite.read_bytes()).hexdigest()
            )
        )

    def test_external_success_and_no_overwrite(self):
        target = self.d / "nest" / "release"
        receipt = P.package(self.task, self.suite, target)
        self.assertEqual(receipt["bindings"]["solution/run"][1], 0o751)
        self.assertEqual(
            (target / "tests/private/suite.json").read_bytes(), self.suite.read_bytes()
        )
        self.assertFalse((target / "environment/private").exists())
        with self.assertRaises(FileExistsError):
            P.package(self.task, self.suite, target)
        self.assertEqual((target / "solution/run").stat().st_mode & 0o777, 0o751)

    def test_disjoint_and_external_inputs_before_output(self):
        for target in (
            self.task / "tests/out",
            self.repo / "nested/new/leaf",
            self.suite / "child",
        ):
            with self.subTest(target=target), self.assertRaises((ValueError, OSError)):
                P.package(self.task, self.suite, target)
            self.assertFalse(target.exists())
        self.assertFalse((self.repo / "nested/new").exists())
        private_in_checkout = self.repo / "s.json"
        private_in_checkout.write_bytes(self.suite.read_bytes())
        target = self.d / "uncreated/release"
        with self.assertRaises(ValueError):
            P.package(self.task, private_in_checkout, target)
        self.assertFalse(target.parent.exists())

    def test_symlink_inputs_and_destinations_before_first_write(self):
        dest = self.d / "elsewhere"
        dest.mkdir()
        alias = self.d / "alias"
        alias.symlink_to(dest, target_is_directory=True)
        badsuite = self.d / "suite-link"
        badsuite.symlink_to(self.suite)
        candidate = self.d / "planned/release"
        for st, work in ((self.suite, alias / "new/release"), (badsuite, candidate)):
            with self.assertRaises(OSError):
                P.package(self.task, st, work)
        self.assertEqual(list(dest.iterdir()), [])
        self.assertFalse(candidate.parent.exists())
        (self.task / "solution/linked").symlink_to(self.suite)
        with self.assertRaisesRegex(ValueError, "symlink"):
            P.package(self.task, self.suite, candidate)
        self.assertFalse(candidate.parent.exists())

    def test_invalid_digest_or_runtime_drift_before_write(self):
        target = self.d / "unused/new"
        with (
            patch.object(P, "SUITE_SHA256", "0" * 64),
            self.assertRaisesRegex(ValueError, "workload"),
        ):
            P.package(self.task, self.suite, target)
        (self.task / "tests/packedlm/a.py").write_text("drift")
        with self.assertRaisesRegex(ValueError, "runtime mirror"):
            P.package(self.task, self.suite, target)
        self.assertFalse(target.parent.exists())

    def test_namespace_switch_cannot_redirect_writes(self):
        parent = self.d / "expected"
        parent.mkdir()
        other = self.d / "decoy"
        other.mkdir()
        retained = self.d / "moved"
        mkdir = os.mkdir

        def switched(path, *args, **kwargs):
            if path == "release" and not retained.exists():
                parent.rename(retained)
                parent.symlink_to(other, target_is_directory=True)
            return mkdir(path, *args, **kwargs)

        with (
            patch.object(P.os, "mkdir", switched),
            self.assertRaises((OSError, RuntimeError)),
        ):
            P.package(self.task, self.suite, parent / "release")
        self.assertEqual(list(other.iterdir()), [])
        self.assertTrue((retained / "release/tests/private/suite.json").is_file())


if __name__ == "__main__":
    unittest.main()
