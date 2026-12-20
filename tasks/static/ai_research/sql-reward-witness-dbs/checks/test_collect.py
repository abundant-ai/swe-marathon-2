"""Exercise program collection on temporary trees with the process scan mocked."""

import errno
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "environment" / "collect"))

import collect


class CollectionChecks(unittest.TestCase):
    """Test only the collector's filesystem and manifest behavior."""

    def setUp(self) -> None:
        """Redirect both folders and replace the stop scan before every test."""
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = base / "program"
        self.folder.mkdir()
        self.program = self.folder / "witness.py"
        self.program.write_bytes(b"pass\n")
        self.output = base / "out"
        self.output.mkdir()
        self.record = self.output / "manifest.json"
        self.enterContext(patch.object(collect, "FOLDER", str(self.folder)))
        self.enterContext(patch.object(collect, "OUT", str(self.output)))
        self.stop = self.enterContext(patch.object(collect, "stop_user"))

    def test_directory_depth_does_not_use_file_slots(self) -> None:
        """Use two slots to exercise the inclusive boundary and one extra file."""
        self.assertEqual(collect.MAX_FILES, 10000)
        nested = self.folder / "src" / "util"
        nested.mkdir(parents=True)
        (nested / "a.py").write_bytes(b"extra")
        with patch.object(collect, "MAX_FILES", 2):
            self.assertEqual(collect.main(), 0)
            record = json.loads(self.record.read_text())
            self.assertEqual(record["removed"], [])
            self.assertEqual(set(record["files"]), {"witness.py", "src/util/a.py"})
            self.assertEqual(
                record["files"]["src/util/a.py"],
                {"size": 5, "sha256": hashlib.sha256(b"extra").hexdigest()},
            )
            (nested / "b.py").write_bytes(b"")
            self.assertEqual(collect.main(), 0)
            record = json.loads(self.record.read_text())
            self.assertEqual(record["removed"], ["more than 2 files"])

    def test_byte_boundary_keeps_only_fitting_files(self) -> None:
        """The exact byte limit is legal and one excess byte gives a refusal."""
        self.assertEqual(collect.MAX_BYTES, 200 * 1024 * 1024)
        with patch.object(collect, "MAX_BYTES", 5):
            self.assertEqual(collect.main(), 0)
            self.assertEqual(json.loads(self.record.read_text())["removed"], [])
            self.program.write_bytes(b"pass\n\n")
            self.assertEqual(collect.main(), 0)
            self.assertFalse(self.program.exists())
            self.assertEqual(
                json.loads(self.record.read_text()),
                {"files": {}, "removed": ["witness.py"]},
            )

    def test_link_is_removed_without_following_it(self) -> None:
        """Reject a directory link while keeping its external target untouched."""
        target = self.output.parent / "other"
        target.mkdir()
        (target / "x").write_bytes(b"untouched")
        link = self.folder / "linked"
        link.symlink_to(target, target_is_directory=True)
        self.assertEqual(collect.main(), 0)
        self.assertFalse(os.path.lexists(link))
        self.assertEqual((target / "x").read_bytes(), b"untouched")
        record = json.loads(self.record.read_text())
        self.assertEqual(record["removed"], ["linked"])
        self.assertEqual(set(record["files"]), {"witness.py"})

    def test_empty_program_still_has_a_record(self) -> None:
        """An empty folder is distinct from an unavailable inventory."""
        self.program.unlink()
        self.assertEqual(collect.main(), 0)
        self.assertEqual(
            json.loads(self.record.read_text()), {"files": {}, "removed": []}
        )
        self.folder.rmdir()
        with self.assertRaises(FileNotFoundError):
            collect.main()
        self.assertFalse(self.record.exists())

    def test_faults_leave_no_record_and_preserve_regular_file(self) -> None:
        """Even a stale success must disappear on scan, hash or publication faults."""
        for module, name in (
            (collect.os, "open"),
            (collect.os, "read"),
            (collect.os, "fstat"),
            (collect.hashlib, "sha256"),
            (collect.os, "fsync"),
            (collect.os, "replace"),
            (collect, "stop_user"),
        ):
            with self.subTest(operation=name):
                self.record.write_text('{"files": {}, "removed": []}')
                fault = OSError(errno.EIO, name)
                with (
                    patch.object(module, name, side_effect=fault),
                    self.assertRaises(OSError) as raised,
                ):
                    collect.main()
                self.assertIs(raised.exception, fault)
                self.assertFalse(self.record.exists())
                self.assertEqual(self.program.read_bytes(), b"pass\n")

    def test_nested_scan_faults_cannot_omit_a_subtree(self) -> None:
        """Require both directory enumeration and each child's metadata."""
        nested = self.folder / "nested"
        nested.mkdir()
        child = nested / "a.py"
        child.write_bytes(b"module")
        parent = nested.stat()

        def check_scan(name: str) -> None:
            """Inject one operation failure and check the surviving input."""
            original = getattr(os, name)

            def fail_at_entry(
                path: str | int, *, dir_fd: int | None = None
            ) -> list[str] | os.stat_result:
                """Fail the chosen operation on the nested directory only."""
                fd = path if isinstance(path, int) else dir_fd
                if fd is not None and os.path.samestat(os.fstat(fd), parent):
                    raise OSError(errno.EIO, name)
                if dir_fd is None:
                    return original(path)
                return original(path, dir_fd=dir_fd)

            with (
                patch.object(collect.os, name, fail_at_entry),
                self.assertRaises(OSError),
            ):
                collect.main()
            self.assertFalse(self.record.exists())
            self.assertEqual(child.read_bytes(), b"module")

        for name in ("listdir", "lstat"):
            with self.subTest(operation=name):
                check_scan(name)

    def test_directory_swaps_cannot_redirect_operations(self) -> None:
        """Swap a queued or active ancestor without any concurrent process."""
        inspect, read = os.lstat, os.read

        def check_swap(stage: str) -> None:
            """Check one isolated directory replacement and its canary."""
            base = self.output.parent / stage
            tree = base / "tree"
            nested = tree / "nested"
            (nested / "child").mkdir(parents=True)
            leaf = nested / "child" / "leaf"
            if stage == "unlink":
                leaf.symlink_to("missing")
            else:
                leaf.write_bytes(b"inside")
            outside = base / "outside"
            (outside / "child").mkdir(parents=True)
            canary = outside / "child" / "leaf"
            canary.write_bytes(b"outside")
            protected = canary.stat()
            trigger = "nested" if stage.startswith("queued") else "leaf"
            moved = base / "moved"
            swapped = False

            def swap(name: str, *, dir_fd: int | None = None) -> os.stat_result:
                """Change the ancestor after observing the original metadata."""
                nonlocal swapped
                entry = inspect(name, dir_fd=dir_fd)
                if not swapped and os.path.basename(name) == trigger:
                    swapped = True
                    nested.rename(moved)
                    if stage == "queued_directory":
                        nested.mkdir()
                    else:
                        nested.symlink_to(outside, target_is_directory=True)
                return entry

            def watch_read(fd: int, count: int) -> bytes:
                """Fail immediately on a read of the external canary."""
                self.assertFalse(os.path.samestat(os.fstat(fd), protected))
                return read(fd, count)

            with (
                patch.object(collect, "FOLDER", str(tree)),
                patch.object(collect.os, "lstat", swap),
                patch.object(collect.os, "read", watch_read),
                self.assertRaises(OSError),
            ):
                collect.main()
            self.assertTrue(swapped)
            self.assertFalse(self.record.exists())
            self.assertEqual(canary.read_bytes(), b"outside")
            if stage == "unlink":
                self.assertFalse(os.path.lexists(moved / "child" / "leaf"))

        for stage in ("queued_link", "queued_directory", "hash", "unlink"):
            with self.subTest(stage=stage):
                check_swap(stage)

    def test_descriptors_close_at_limit_and_on_fault(self) -> None:
        """Force early exits in a nested folder and check descriptor ownership."""
        folder = self.folder / "one" / "two"
        folder.mkdir(parents=True)
        (folder / "one.py").write_bytes(b"1")
        (folder / "two.py").write_bytes(b"2")
        original_open, original_dup, original_read = os.open, os.dup, os.read

        def check_closure(fault: bool) -> None:
            """Verify closure after a count refusal or an injected read error."""
            owned: set[int] = set()

            def capture_open(
                name: str, flags: int, *, dir_fd: int | None = None
            ) -> int:
                """Remember every input descriptor returned by open."""
                fd = original_open(name, flags, dir_fd=dir_fd)
                owned.add(fd)
                return fd

            def capture_dup(fd: int) -> int:
                """Include transient copies of the program root."""
                duplicate = original_dup(fd)
                owned.add(duplicate)
                return duplicate

            def read_leaf(fd: int, count: int) -> bytes:
                """Inject the read error only in the nested directory."""
                if fault and os.fstat(fd).st_size == 1:
                    raise OSError(errno.EIO, "leaf")
                return original_read(fd, count)

            with (
                patch.object(collect, "MAX_FILES", 2),
                patch.object(collect.os, "open", capture_open),
                patch.object(collect.os, "dup", capture_dup),
                patch.object(collect.os, "read", read_leaf),
            ):
                if fault:
                    with self.assertRaises(OSError):
                        collect.main()
                    self.assertFalse(self.record.exists())
                else:
                    self.assertEqual(collect.main(), 0)
                    self.assertTrue(json.loads(self.record.read_text())["removed"])
            self.assertTrue(owned)
            for fd in owned:
                with self.assertRaises(OSError) as raised:
                    os.fstat(fd)
                self.assertEqual(raised.exception.errno, errno.EBADF)

        for fault in (False, True):
            with self.subTest(fault=fault):
                check_closure(fault)

    def test_premature_eof_is_not_a_zero_byte_file(self) -> None:
        """An early EOF cannot authorize a digest for a truncated input."""
        with (
            patch.object(collect.os, "read", return_value=b""),
            self.assertRaises(OSError),
        ):
            collect.main()
        self.assertFalse(self.record.exists())
        self.assertEqual(self.program.read_bytes(), b"pass\n")

    def test_failed_entry_removal_is_not_a_refusal(self) -> None:
        """A failed unlink cannot stand in for a completed collection."""
        link = self.folder / "link"
        link.symlink_to(self.program)
        with (
            patch.object(
                collect.os,
                "unlink",
                side_effect=[FileNotFoundError(), OSError(errno.EIO, "entry")],
            ),
            self.assertRaises(OSError),
        ):
            collect.main()
        self.assertTrue(link.is_symlink())
        self.assertFalse(self.record.exists())
        self.assertEqual(self.program.read_bytes(), b"pass\n")

    def test_stale_unlink_failure_aborts_before_scan(self) -> None:
        """A pre-existing record can survive if the host cannot remove it."""
        stale = '{"files": {}, "removed": []}'
        self.record.write_text(stale)
        with (
            patch.object(collect.os, "unlink", side_effect=OSError(errno.EIO, "old")),
            self.assertRaises(OSError),
        ):
            collect.main()
        self.stop.assert_not_called()
        self.assertEqual(self.record.read_text(), stale)

    def test_close_failure_leaves_only_untransferred_bytes(self) -> None:
        """A fully serialized staging record still needs a successful close."""
        self.record.write_text('{"files": {}, "removed": []}')
        staged = self.output.parent / "manifest.tmp"
        with (
            patch.object(collect, "open", create=True) as writer,
            self.assertRaises(OSError),
        ):
            stream = self.enterContext(staged.open("w", encoding="utf-8"))
            writer.return_value.__enter__.return_value = stream
            writer.return_value.__exit__.side_effect = OSError(errno.EIO, "close")
            collect.main()
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertIn("witness.py", json.loads(staged.read_text())["files"])

    def test_hash_error_reaches_grader_as_lost(self) -> None:
        """A missing record clears stale reward and raw score in the real grader."""
        original_open = os.open
        fault = OSError(errno.EIO, "open witness.py")

        def fail_file(name: str, flags: int, *, dir_fd: int | None = None) -> int:
            """Let the directory opens succeed, then fail the regular file."""
            if name == self.program.name and dir_fd is not None:
                raise fault
            return original_open(name, flags, dir_fd=dir_fd)

        with (
            patch.object(collect.os, "open", fail_file),
            self.assertRaises(OSError) as raised,
        ):
            collect.main()
        self.assertIs(raised.exception, fault)
        self.assertEqual(self.program.read_bytes(), b"pass\n")
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location(
            "delivery_score", root / "tests" / "grader" / "score.py"
        )
        if spec is None or spec.loader is None:
            self.fail("missing grader source")
        score = importlib.util.module_from_spec(spec)
        stubs = {"rules": ModuleType("rules"), "runner": ModuleType("runner")}
        with patch.dict(sys.modules, stubs), patch.object(sys, "path", sys.path.copy()):
            spec.loader.exec_module(score)
        logs = self.output.parent / "logs"
        logs.mkdir()
        scores = (logs / "reward.txt", logs / "score_raw.json")
        for path in scores:
            path.write_text("stale")
        args = ["score", "unused", str(self.folder), str(logs), str(self.record)]
        with patch.object(score, "load_cases", return_value=({}, {})):
            self.assertEqual(score.main(args), 2)
        metrics = json.loads((logs / "metrics.json").read_text())
        self.assertEqual(metrics["delivery"], "lost")
        self.assertFalse(any(path.exists() for path in scores))


if __name__ == "__main__":
    unittest.main()
