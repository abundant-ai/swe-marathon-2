"""Check collection and receipt semantics on scratch trees and mocked processes."""

import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

HOOK = Path(__file__).resolve().parents[1] / "environment" / "sysmaint" / "tree-sweep"
loader = importlib.machinery.SourceFileLoader("tree_sweep", str(HOOK))
spec = importlib.util.spec_from_loader(loader.name, loader)
hook = importlib.util.module_from_spec(spec)
loader.exec_module(hook)


class CollectionChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.tree = self.root / "app"
        self.tree.mkdir()
        self.out = self.root / "receipts"
        patches = ExitStack()
        self.addCleanup(patches.close)
        patches.enter_context(patch.object(hook, "TREE", os.fsencode(self.tree)))
        patches.enter_context(patch.object(hook, "OUT", str(self.out)))
        self.stop = patches.enter_context(
            patch.object(hook, "stop_user", return_value=1)
        )

    def receipt(self, name):
        return json.loads((self.out / name).read_bytes())

    def test_collects_exact_inventory_and_preserves_benign_link_identity(self):
        (self.tree / "codec").mkdir()
        (self.tree / "empty").mkdir()
        entry = self.tree / "codec" / "run"
        entry.write_bytes(b"synthetic codec\n")
        entry.chmod(0o751)
        (self.tree / "exi").symlink_to(entry)
        (self.tree / "codec" / "alias").symlink_to("../exi")
        (self.tree / "codec" / "pending").symlink_to(f"{self.tree}//missing/other")
        (self.tree / "cycle-a").symlink_to("cycle-b")
        (self.tree / "cycle-b").symlink_to("cycle-a")
        (self.tree / "outside").symlink_to(self.root / "unavailable")
        os.mkfifo(self.tree / "pipe")

        self.assertEqual(hook.main(), 0)
        inventory = self.receipt("inventory.json")
        record = self.receipt("record.json")
        self.assertEqual(record["version"], 1)
        self.assertIsNone(record["problem"])
        self.assertEqual(record["entries"], len(inventory))
        self.assertEqual((record["files"], record["bytes"]), (1, 16))
        self.assertEqual(
            record["removed"], {"special": 1, "link_outside": 1, "name": 0}
        )
        self.assertEqual(record["rewritten"], 2)
        self.assertEqual(self.receipt("modes.json"), {"codec/run": 0o751})
        for field in ("inventory", "modes"):
            companion = (self.out / f"{field}.json").read_bytes()
            self.assertEqual(
                record[f"{field}_sha256"], hashlib.sha256(companion).hexdigest()
            )
        self.assertEqual(
            inventory,
            {
                "codec": {"kind": "directory"},
                "empty": {"kind": "directory"},
                "codec/run": {
                    "kind": "file",
                    "size": 16,
                    "sha256": hashlib.sha256(b"synthetic codec\n").hexdigest(),
                },
                "exi": {"kind": "symlink", "target": "codec/run"},
                "codec/alias": {"kind": "symlink", "target": "../exi"},
                "codec/pending": {"kind": "symlink", "target": "../missing/other"},
                "cycle-a": {"kind": "symlink", "target": "cycle-b"},
                "cycle-b": {"kind": "symlink", "target": "cycle-a"},
            },
        )
        old_digest = inventory["codec/run"]["sha256"]
        entry.write_bytes(b"changed contents")
        self.assertEqual(entry.stat().st_size, inventory["codec/run"]["size"])
        self.assertNotEqual(hashlib.sha256(entry.read_bytes()).hexdigest(), old_digest)

    def test_link_parent_components_follow_the_link_before_ascending(self):
        (self.tree / "parent").mkdir()
        (self.tree / "parent" / "deep").mkdir()
        (self.tree / "parent" / "file").write_bytes(b"contained")
        (self.tree / "jump").symlink_to("parent/deep")
        (self.tree / "inside").symlink_to(f"{self.tree}/jump/../file")
        (self.tree / "root-alias").symlink_to(".")
        (self.tree / "rejected").symlink_to("root-alias/../unavailable")
        self.assertEqual(hook.main(), 0)
        self.assertEqual(os.readlink(self.tree / "inside"), "jump/../file")
        self.assertEqual((self.tree / "inside").read_bytes(), b"contained")
        self.assertFalse(os.path.lexists(self.tree / "rejected"))
        self.assertEqual(self.receipt("record.json")["removed"]["link_outside"], 1)

    def test_collection_limit_and_infrastructure_fault_have_distinct_receipts(self):
        (self.tree / "file").write_bytes(b"sample")
        self.assertEqual(hook.main(), 0)
        with patch.object(hook, "LIMIT_ENTRIES", 0):
            self.assertEqual(hook.main(), 0)
        self.assertEqual(self.receipt("record.json")["failure_kind"], "submission")
        self.assertFalse((self.out / "inventory.json").exists())
        self.assertFalse((self.out / "modes.json").exists())
        self.assertEqual(hook.main(), 0)
        with patch.object(hook, "SECONDS", -1):
            self.assertEqual(hook.main(), 2)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(hook.main(), 0)
        self.stop.side_effect = OSError("synthetic proc read failure")
        self.assertEqual(hook.main(), 2)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_failed_receipt_write_never_publishes_the_completion_record(self):
        (self.tree / "file").write_bytes(b"sample")
        self.assertEqual(hook.main(), 0)
        original = hook.write_receipt

        def fail_inventory(name, payload):
            if name == "inventory.json":
                raise OSError("synthetic receipt write failure")
            return original(name, payload)

        with (
            patch.object(hook, "write_receipt", side_effect=fail_inventory),
            self.assertRaises(OSError),
        ):
            hook.main()
        self.assertFalse((self.out / "record.json").exists())

    def test_slow_directory_removal_is_an_infrastructure_timeout(self):
        target = self.tree / "untransferable"
        target.mkdir()
        with (
            patch.object(
                hook.subprocess,
                "run",
                side_effect=hook.subprocess.TimeoutExpired("mock directory removal", 1),
            ),
            self.assertRaisesRegex(TimeoutError, "time limit"),
        ):
            hook.remove(os.fsencode(target), time.monotonic() + 1)


class ProcessChecks(unittest.TestCase):
    def test_zombie_leaders_are_kept_regardless_of_reported_thread_count(self):
        statuses = {
            "1": b"Uid:\t0\t0\t0\t0\nState:\tS (sleeping)\nThreads:\t1\n",
            "2": b"Uid:\t1001\t1001\t1001\t1001\nState:\tZ (zombie)\nThreads:\t2\n",
            "3": b"Uid:\t1001\t1001\t1001\t1001\nState:\tZ (zombie)\nThreads:\t1\n",
            "4": b"Uid:\t1001\t1001\t1001\t1001\nState:\tS (sleeping)\nThreads:\t1\n",
        }

        def open_status(path, _mode):
            try:
                return io.BytesIO(statuses[path.split("/")[2]])
            except KeyError as error:
                raise FileNotFoundError(path) from error

        with (
            patch.object(hook.os, "listdir", return_value=[*statuses, "5", "self"]),
            patch("builtins.open", side_effect=open_status),
        ):
            self.assertEqual(hook.owned_processes(1001), {2: b"Z", 3: b"Z", 4: b"S"})

    def test_quiet_scan_is_repeated_after_a_late_process(self):
        user = SimpleNamespace(pw_uid=1001, pw_gid=1001)
        with (
            patch.object(hook.pwd, "getpwnam", return_value=user),
            patch.object(
                hook, "owned_processes", side_effect=[{}, {2: b"Z"}, {}, {}]
            ) as live,
            patch.object(hook, "signal_all_as") as signal_all,
            patch.object(hook.time, "sleep"),
        ):
            self.assertEqual(hook.stop_user(time.monotonic() + 1), 1)
        signal_all.assert_called_once_with(user)
        self.assertEqual(live.call_count, 4)

    def test_unreaped_zombie_times_out_as_infrastructure(self):
        user = SimpleNamespace(pw_uid=1001, pw_gid=1001)
        with (
            patch.object(hook.pwd, "getpwnam", return_value=user),
            patch.object(hook, "owned_processes", return_value={2: b"Z"}),
            patch.object(hook, "signal_all_as") as broadcast,
            patch.object(hook.time, "sleep"),
            patch.object(hook.time, "monotonic", side_effect=[0, 2]),
            self.assertRaises(OSError),
        ):
            hook.stop_user(1)
        broadcast.assert_called_once_with(user)

    def test_helper_drops_credentials_before_broadcast_and_failures_propagate(self):
        user = SimpleNamespace(pw_uid=1001, pw_gid=1001)
        effects = Mock()

        def finish(code):
            raise SystemExit(code)

        with (
            patch.object(hook.os, "fork", return_value=0),
            patch.object(hook.os, "setgroups", effects.setgroups),
            patch.object(hook.os, "setgid", effects.setgid),
            patch.object(hook.os, "setuid", effects.setuid),
            patch.object(hook.os, "kill", effects.kill),
            patch.object(hook.os, "_exit", side_effect=finish),
            self.assertRaises(SystemExit) as exited,
        ):
            hook.signal_all_as(user)
        self.assertEqual(exited.exception.code, 0)
        self.assertEqual(
            [call[0] for call in effects.mock_calls],
            ["setgroups", "setgid", "setuid", "kill"],
        )
        with (
            patch.object(hook.os, "fork", return_value=123),
            patch.object(hook.os, "waitpid", return_value=(123, 256)),
            self.assertRaises(OSError),
        ):
            hook.signal_all_as(user)


if __name__ == "__main__":
    unittest.main()
