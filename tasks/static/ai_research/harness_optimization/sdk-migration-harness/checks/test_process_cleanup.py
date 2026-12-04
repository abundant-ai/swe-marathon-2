"""Exercise Linux cleanup decisions with synthetic procfs and process doubles."""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from support import TASK, verify

lane = verify.harness.lane_processes


def status(path, uids, count=1, state="S"):
    path.mkdir(parents=True, exist_ok=True)
    (path / "status").write_text(
        f"State:\t{state} (sample)\nUid:\t{' '.join(map(str, uids))}\nThreads:\t{count}\n"
    )


class CleanupTests(unittest.TestCase):
    def test_real_effective_saved_filesystem_and_dead_leader_are_observed(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(lane, "PROC", Path(tmp)),
        ):
            for i in range(4):
                uids = [123] * 4
                uids[i] = 57
                status(lane.PROC / str(10 + i), uids)
            status(lane.PROC / "20", [57] * 4, count=2, state="Z")
            other = lane.PROC / "30"
            status(other, [123] * 4, count=2)
            status(other / "task/30", [123] * 4, count=2)
            status(other / "task/31", [123, 57, 123, 123], count=2)
            status(lane.PROC / "50", [123] * 4)
            self.assertEqual(set(lane.groups(57)), {10, 11, 12, 13, 20, 30})

    def test_unavailable_threads_or_credentials_do_not_count_as_empty(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(lane, "PROC", Path(tmp)),
        ):
            path = lane.PROC / "10"
            status(path, [124] * 4, count=2, state="Z")
            with self.assertRaisesRegex(RuntimeError, "credentials"):
                lane.groups(57)
            (path / "status").write_text("Uid: broken\n")
            with self.assertRaisesRegex(RuntimeError, "procfs"):
                lane.groups(57)
            with (
                patch.object(Path, "read_bytes", side_effect=PermissionError),
                self.assertRaises(PermissionError),
            ):
                lane.groups(57)

    def test_reused_pid_rechecked_and_fd_closed(self):
        with (
            patch.object(os, "pidfd_open", return_value=9, create=True),
            patch.object(lane, "_owns_group", return_value=False),
            patch.object(lane.signal, "pidfd_send_signal", create=True) as signal,
            patch.object(os, "close") as close,
        ):
            lane._end_group(4, 57, None)
        close.assert_called_once_with(9)
        signal.assert_not_called()

    def test_checked_helper_and_two_empty_scans_after_reappearance(self):
        uid = 57
        with (
            patch.object(
                lane, "groups", side_effect=[[10], [], [11], [], []]
            ) as inventory,
            patch.object(lane.pwd, "getpwuid", return_value=Mock(pw_gid=58)),
            patch.object(lane.subprocess, "Popen") as run,
            patch.object(lane, "_end_group") as end,
            patch.object(lane.time, "sleep"),
            patch.object(lane.os, "geteuid", return_value=0),
        ):
            run.return_value.wait.return_value = 0
            lane.clear(uid)
        self.assertEqual(inventory.call_count, 5)
        self.assertEqual(
            [call.args[:2] for call in end.call_args_list], [(10, uid), (11, uid)]
        )
        self.assertEqual(run.call_args.kwargs["user"], uid)
        self.assertEqual(run.call_args.kwargs["group"], 58)
        self.assertEqual(run.call_args.kwargs["extra_groups"], [])
        self.assertLessEqual(
            run.return_value.wait.call_args.kwargs["timeout"], lane.CLEANUP_SECONDS
        )

    def test_helper_error_and_expired_deadline_are_failures(self):
        with (
            patch.object(lane, "groups", return_value=[10]),
            patch.object(lane.pwd, "getpwuid", return_value=Mock(pw_gid=58)),
            patch.object(
                lane.subprocess,
                "Popen",
                return_value=Mock(wait=Mock(return_value=3)),
            ),
            patch.object(lane.os, "geteuid", return_value=0),
            self.assertRaises(lane.CleanupError),
        ):
            lane.clear(57)
        with (
            patch.object(lane.os, "listdir", return_value=[]),
            patch.object(
                lane.time, "monotonic", side_effect=[0, lane.CLEANUP_SECONDS + 1]
            ),
            patch.object(lane.os, "geteuid", return_value=0),
            self.assertRaises(lane.CleanupError),
        ):
            lane.clear(57)

    def test_final_sweep_failure_invalidates_a_completed_grade(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp)
            for name in ("quota.json", "worker.lock.json"):
                (logs / name).write_text("{}")
            for filename in ("score_raw.json", "reward.txt"):
                (logs / filename).write_text("1")
            with (
                patch.object(verify, "TESTS", logs),
                patch.object(verify, "LOGS", logs),
                patch.object(verify, "grade", return_value=1),
                patch.object(verify, "SLOTS", (("mig", "svc"),)),
                patch.object(verify.harness, "_uid", return_value=57),
                patch.object(
                    verify.harness,
                    "kill_all",
                    side_effect=lane.CleanupError("uncertain"),
                ) as clear,
            ):
                self.assertEqual(verify.main(), 1)
            self.assertEqual(clear.call_count, 2)
            self.assertIn(
                "cleanup",
                json.loads((logs / "metrics.json").read_text())["evaluation_error"],
            )
            self.assertFalse((logs / "score_raw.json").exists())
            self.assertFalse((logs / "reward.txt").exists())

    def test_model_shutdown_deadline_is_an_evaluation_error(self):
        proc = Mock()
        proc.wait.side_effect = subprocess.TimeoutExpired("fake model", 2)
        with (
            patch.object(verify, "SLOTS", ()),
            self.assertRaises(verify.EvaluationError),
        ):
            verify.close_runtime([proc])
        proc.kill.assert_called_once()
        proc.wait.assert_called_once_with(timeout=2)

    def test_service_timeout_closes_the_channel_and_bounds_its_direct_wait(self):
        gate = verify.gate
        proc = Mock()
        proc.communicate.side_effect = subprocess.TimeoutExpired(
            "fake service", 1, output=b"prefix"
        )
        proc.poll.return_value = None
        with patch.object(gate.subprocess, "Popen", return_value=proc):
            self.assertEqual(gate.run(["unused"], Path("."), 1), (-9, "prefix"))
        self.assertEqual(proc.communicate.call_count, 1)
        proc.stdout.close.assert_called_once()
        proc.kill.assert_called_once()
        proc.wait.assert_called_once_with(timeout=2)

    def test_migration_setup_retains_only_its_documented_read_group(self):
        harness = verify.harness
        with (
            patch.object(
                harness.pwd, "getpwnam", return_value=Mock(pw_uid=57, pw_gid=58)
            ),
            patch.object(
                harness.grp, "getgrnam", return_value=Mock(gr_gid=59)
            ) as group,
            patch.object(harness.os, "setsid"),
            patch.object(harness.resource, "setrlimit"),
            patch.object(harness.os, "setgroups") as setgroups,
            patch.object(harness.os, "setgid"),
            patch.object(harness.os, "setuid"),
            patch.object(harness.os, "umask"),
        ):
            harness._limits(
                "mig1",
                {"memory_bytes": 1, "processes": 1, "disk_bytes": 1, "cpu_seconds": 1},
            )()
        group.assert_called_once_with("agents")
        setgroups.assert_called_once_with([59])

    def test_trusted_setup_and_inventory_errors_remove_an_old_receipt(self):
        path = TASK / "environment/hooks/agent-handover"
        loader = importlib.machinery.SourceFileLoader("collector_faults", str(path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        hook = importlib.util.module_from_spec(spec)
        loader.exec_module(hook)
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "agent"
            tree.mkdir()
            out = Path(tmp) / "out"
            out.mkdir()
            for subject, method, exc in (
                (hook.os, "fchmod", PermissionError("setup")),
                (hook, "neutralise", FileNotFoundError("unexpected traversal loss")),
                (hook, "record", PermissionError("trusted read denied")),
            ):
                with self.subTest(method=method):
                    receipt = out / "manifest.json"
                    receipt.write_text('{"complete": true}')
                    with (
                        patch.object(hook, "OUT", str(out)),
                        patch.object(hook, "TREE", str(tree)),
                        patch.object(hook, "stop_user"),
                        patch.object(subject, method, side_effect=exc),
                        self.assertRaises(type(exc)),
                    ):
                        hook.main()
                    self.assertFalse(receipt.exists())
                    self.assertTrue(tree.is_dir())

    def test_completed_receipt_is_withdrawn_if_directory_close_fails(self):
        path = TASK / "environment/hooks/agent-handover"
        loader = importlib.machinery.SourceFileLoader(
            "collector_close_fault", str(path)
        )
        spec = importlib.util.spec_from_loader(loader.name, loader)
        hook = importlib.util.module_from_spec(spec)
        loader.exec_module(hook)
        with tempfile.TemporaryDirectory() as tmp:
            original_close = os.close
            first = True

            def close_then_fail(fd):
                nonlocal first
                original_close(fd)
                if first:
                    first = False
                    raise OSError("synthetic directory close")

            with (
                patch.object(hook, "OUT", tmp),
                patch.object(hook, "collect", return_value={"complete": True}),
                patch.object(hook.os, "close", side_effect=close_then_fail),
                self.assertRaisesRegex(OSError, "synthetic directory close"),
            ):
                hook.main()
            self.assertFalse((Path(tmp) / "manifest.json").exists())

    def test_collector_sweep_error_removes_old_receipt(self):
        path = TASK / "environment/hooks/agent-handover"
        loader = importlib.machinery.SourceFileLoader("cleanup_collector", str(path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        hook = importlib.util.module_from_spec(spec)
        loader.exec_module(hook)
        with tempfile.TemporaryDirectory() as tmp:
            receipt = Path(tmp) / "manifest.json"
            receipt.write_text("{}")
            with (
                patch.object(hook, "OUT", tmp),
                patch.object(hook.pwd, "getpwnam", return_value=Mock(pw_uid=57)),
                patch.object(
                    hook.lane_processes,
                    "clear",
                    side_effect=lane.CleanupError("uncertain"),
                ),
                self.assertRaises(lane.CleanupError),
            ):
                hook.main()
            self.assertFalse(receipt.exists())
