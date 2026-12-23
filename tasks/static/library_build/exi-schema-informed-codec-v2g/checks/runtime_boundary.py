"""Inert checks of the verifier's launch, cleanup and output decisions."""

import errno
import importlib.util
import io
import struct
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, mock_open, patch

SPEC = importlib.util.spec_from_file_location(
    "exi_runtime_checks", Path(__file__).resolve().parents[1] / "tests/verify.py"
)
v = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(v)
USER = SimpleNamespace(pw_uid=101, pw_gid=201)


class ProcessChecks(unittest.TestCase):
    def test_oom_observation_never_requests_privileged_adjustment(self) -> None:
        """Keep OOM preference an observation rather than a hidden capability need."""
        opened = mock_open(read_data="0\n")
        with patch("builtins.open", opened):
            self.assertEqual(v.protect_self(), 0)
        opened.assert_called_once_with("/proc/self/oom_score_adj", "r")
        opened().write.assert_not_called()
        with patch("builtins.open", side_effect=PermissionError):
            self.assertIsNone(v.protect_self())
        with patch("builtins.open", mock_open(read_data="unknown")):
            self.assertIsNone(v.protect_self())

    def test_scan_uses_real_credentials_including_zombie_and_dead_leaders(self):
        def status(path, mode):
            samples = {"10": b"Z", "11": b"X", "12": b"S"}
            pid = path.split("/")[2]
            if pid == "13":
                raise FileNotFoundError
            self.assertEqual(path, f"/proc/{pid}/status")
            ids = b"101 101 101 101" if pid != "12" else b"102 102 102 102"
            return io.BytesIO(b"State: " + samples[pid] + b"\nUid: " + ids + b"\n")

        with (
            patch.object(
                v.os, "listdir", return_value=["10", "11", "12", "13", "self"]
            ),
            patch("builtins.open", side_effect=status),
        ):
            self.assertEqual(v.live_pids(101), [10, 11])

    def test_permission_and_malformed_credential_records_fail_closed(self):
        with (
            patch.object(v.os, "listdir", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            v.live_pids(101)
        with (
            patch("builtins.open", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            v.process_uids("1")
        for sample in (b"", b"Uid: 101 broken\n", b"Uid: 0 0 0\n"):
            with (
                patch("builtins.open", return_value=io.BytesIO(sample)),
                self.assertRaises(v.GradingError),
            ):
                v.process_uids("1")

    def test_pidfd_identity_revalidated_and_closed(self):
        with (
            patch.object(v.os, "pidfd_open", create=True, return_value=91),
            patch.object(v, "process_uids", side_effect=[(102,) * 4, (101,) * 4]),
            patch.object(v.signal, "pidfd_send_signal", create=True) as kill,
            patch.object(
                v.os, "waitid", create=True, side_effect=ChildProcessError
            ) as wait,
            patch.object(v.os, "P_PIDFD", create=True, new=3),
            patch.object(v.os, "WEXITED", create=True, new=4),
            patch.object(v.os, "close") as close,
        ):
            v.end_lane_process(11, 101)
            kill.assert_not_called()
            wait.assert_not_called()
            v.end_lane_process(12, 101)
            kill.assert_called_once_with(91, v.signal.SIGKILL)
            self.assertEqual(wait.call_count, 1)
            self.assertEqual(close.call_args_list, [call(91), call(91)])

    def test_quiet_scan_must_repeat_even_after_broadcast(self):
        with (
            patch.object(v, "broadcast_kill") as broadcast,
            patch.object(v, "live_pids", side_effect=[[], [11], [], []]) as scans,
            patch.object(v, "end_lane_process") as end,
            patch.object(v.time, "monotonic", return_value=0),
            patch.object(v.time, "sleep"),
        ):
            v.kill_user(101, 201)
        broadcast.assert_called_once_with(101, 201)
        self.assertEqual(scans.call_count, 4)
        end.assert_called_once_with(11, 101)

    def test_survivor_timeout_and_signal_failure_are_infrastructure(self):
        with (
            patch.object(v, "broadcast_kill"),
            patch.object(v, "live_pids", return_value=[11]),
            patch.object(v, "end_lane_process") as kill,
            patch.object(v.time, "sleep"),
            patch.object(v.time, "monotonic", side_effect=[0, 0, 2]),
            self.assertRaises(v.GradingError),
        ):
            v.kill_user(101, 201, seconds=1)
            kill.assert_called_once_with(11, 101)
        with (
            patch.object(v, "broadcast_kill"),
            patch.object(v, "live_pids", return_value=[11]),
            patch.object(v, "end_lane_process", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            v.kill_user(101, 201)

    def test_broadcast_uses_only_lane_credentials(self):
        with patch.object(v.subprocess, "run") as run:
            v.broadcast_kill(101, 201)
        self.assertEqual(run.call_args.kwargs["user"], 101)
        self.assertEqual(run.call_args.kwargs["group"], 201)
        self.assertEqual(run.call_args.kwargs["extra_groups"], [])
        self.assertIs(run.call_args.kwargs["check"], True)

    def test_finish_reaps_own_leader_before_targeted_cleanup(self):
        seq = Mock()
        proc = seq.proc
        proc.poll.return_value = None
        with (
            patch.object(v, "kill_user", seq.kill_user),
            patch.object(v, "clear_leftovers", seq.clear_leftovers),
            patch.object(v, "clear_ipc", seq.clear_ipc),
        ):
            v.finish_lane(proc, USER)
        self.assertEqual(
            seq.mock_calls,
            [
                call.proc.poll(),
                call.proc.kill(),
                call.proc.wait(timeout=10),
                call.kill_user(101, 201),
                call.clear_leftovers(101),
                call.clear_ipc(101, 201),
            ],
        )

    def test_ipc_uses_owner_or_creator_and_requires_fresh_empty_scan(self):
        header = b"key shmid uid cuid\n"
        tables = [
            header + b"0 1 101 107\n0 2 99 101\n0 3 99 99\n",
            b"key semid uid cuid\n",
            b"key msqid uid cuid\n",
        ]
        with patch("builtins.open", side_effect=list(map(io.BytesIO, tables))):
            self.assertEqual(v.ipc_objects(101), [("shmctl", 1), ("shmctl", 2)])
        with (
            patch.object(v, "ipc_objects", return_value=[("shmctl", 1)]),
            patch.object(v.subprocess, "run") as run,
            self.assertRaises(v.GradingError),
        ):
            v.clear_ipc(101, 201)
        self.assertEqual(run.call_args.kwargs["user"], 101)
        self.assertEqual(run.call_args.kwargs["input"], b'[["shmctl", 1]]')

    def test_failed_workdir_removal_invalidates_otherwise_correct_case(self):
        with (
            patch.object(v.tempfile, "mkdtemp", return_value="/mock/run"),
            patch.object(v, "stage"),
            patch.object(v, "run_codec", return_value=(b"x", "ok", 1)),
            patch.object(v, "remove_tree", return_value=False),
            self.assertRaises(v.GradingError),
        ):
            v.run_case({}, USER, [101])


def evaluate_filter(
    program: list[tuple[int, int, int, int]], arch: int, nr: int, flags: int = 0
) -> int:
    """Interpret the launcher's small BPF subset without any native calls.

    Args:
        program: Classic-BPF instructions returned by the reviewed filter builder.
        arch: Audit architecture word supplied in the synthetic seccomp record.
        nr: Synthetic syscall number, including any x32 tag.
        flags: First 64-bit syscall argument, used by legacy clone.

    Returns:
        The seccomp action selected for that record.

    Raises:
        AssertionError: The program has an unsupported operation or no return.
    """
    pc, acc = 0, 0
    while pc < len(program):
        op, yes, no, value = program[pc]
        pc += 1
        if op == 0x20:
            acc = {4: arch, 0: nr, 16: flags & 0xFFFFFFFF}[value]
        elif op == 0x15:
            pc += yes if acc == value else no
        elif op == 0x45:
            pc += yes if acc & value else no
        elif op == 0x54:
            acc &= value
        elif op == 0x06:
            return value
        else:
            raise AssertionError(op)
    raise AssertionError("no return")


class LaunchChecks(unittest.TestCase):
    def test_filter_allows_shared_threads_and_refuses_new_processes(self) -> None:
        """Check syscall/flag boundaries on both supported native ABIs, in memory."""
        deny = 0x50000 | errno.EPERM
        for machine, arch, clone, fork, vfork in (
            ("x86_64", 0xC000003E, 56, 57, 58),
            ("aarch64", 0xC00000B7, 220, None, None),
        ):
            program = v.affinity_filter(machine)
            for flags in (0, 17, 0x100, 0x10000, 0x4100):
                with self.subTest(machine=machine, flags=flags):
                    self.assertEqual(evaluate_filter(program, arch, clone, flags), deny)
            for flags in (0x10100, 0x10900, 0x3D0F00, 0x1000000010100):
                self.assertEqual(
                    evaluate_filter(program, arch, clone, flags), 0x7FFF0000
                )
            for syscall in (fork, vfork):
                if syscall is not None:
                    self.assertEqual(evaluate_filter(program, arch, syscall), deny)
            self.assertEqual(
                evaluate_filter(program, arch, 435), 0x50000 | errno.ENOSYS
            )
            self.assertEqual(
                evaluate_filter(program, arch, clone | 0x40000000, 0x10100), deny
            )
        self.assertEqual(v.AS_LIMIT, 1536 * 1024 * 1024)

    def test_filter_both_abis_affinity_x32_and_regular_syscalls(self):
        for machine, (arch, nr) in {
            "x86_64": (0xC000003E, 203),
            "aarch64": (0xC00000B7, 122),
        }.items():
            program = v.affinity_filter(machine)
            self.assertEqual(evaluate_filter(program, arch, nr), 0x50000 | errno.EPERM)
            self.assertEqual(
                evaluate_filter(program, arch, nr | 0x40000000), 0x50000 | errno.EPERM
            )
            self.assertEqual(evaluate_filter(program, 0x40000003, nr), 0x80000000)
            self.assertEqual(evaluate_filter(program, arch, nr + 1), 0x7FFF0000)
        with self.assertRaises(KeyError):
            v.affinity_filter("unknown")

    def test_failed_affinity_or_prctl_refuses_setup(self):
        with (
            patch.object(v.os, "sched_setaffinity", create=True) as pin,
            patch.object(v.os, "sched_getaffinity", create=True, return_value={1, 2}),
            patch.object(v.ctypes, "CDLL") as load,
            self.assertRaises(v.GradingError),
        ):
            v.pin_cpu(2)
            pin.assert_called_once_with(0, {2})
            load.assert_not_called()
        for returns in ([-1], [0, -1], [0, 0]):
            libc = Mock()
            libc.prctl.side_effect = returns
            with (
                patch.object(v.os, "sched_setaffinity", create=True),
                patch.object(v.os, "sched_getaffinity", create=True, return_value={2}),
                patch.object(
                    v.os, "uname", return_value=SimpleNamespace(machine="aarch64")
                ),
                patch.object(v.ctypes, "CDLL", return_value=libc),
            ):
                if returns[-1] == -1:
                    with self.assertRaises(OSError):
                        v.pin_cpu(2)
                else:
                    v.pin_cpu(2)
            self.assertEqual(libc.prctl.call_count, len(returns))

    def test_trusted_receipt_after_setup_closed_before_exec(self):
        seq = Mock()
        args = ["101", "201", "2", "31", "33", "encode"]
        msg = v.READY + struct.pack("!Q", 5)
        seq.write.return_value = len(msg)
        with (
            patch("builtins.open", mock_open()),
            patch.object(v.resource, "setrlimit", seq.limit),
            patch.object(v.os, "setgroups", seq.groups),
            patch.object(v.os, "setgid", seq.gid),
            patch.object(v.os, "setuid", seq.uid),
            patch.object(v.os, "set_inheritable", seq.inherit),
            patch.object(v, "pin_cpu", seq.pin),
            patch.object(v.time, "monotonic_ns", return_value=5),
            patch.object(v.os, "write", seq.write),
            patch.object(v.os, "close", seq.close),
            patch.object(v.os, "execv", seq.execv),
        ):
            seq.execv.side_effect = OSError(errno.ENOEXEC, "invalid delivery")
            self.assertEqual(v.launch_codec(args), 126)
            self.assertEqual(
                seq.mock_calls[-7:],
                [
                    call.groups([]),
                    call.gid(201),
                    call.uid(101),
                    call.pin(2),
                    call.write(31, msg),
                    call.close(31),
                    call.execv(v.EXI, [v.EXI, "encode"]),
                ],
            )
            self.assertEqual(seq.mock_calls[0], call.inherit(33, False))
            seq.reset_mock()
            seq.pin.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                v.launch_codec(args)
            seq.write.assert_not_called()
            seq.execv.assert_not_called()

    def test_receipt_rejects_truncation_future_and_missing_ready(self):
        for msg in (b"", v.READY, v.READY + struct.pack("!Q", 30_000_000_000)):
            with (
                patch.object(v.select, "select", return_value=([31], [], [])),
                patch.object(v.os, "read", return_value=msg),
                patch.object(v.time, "monotonic", return_value=20),
                self.assertRaises(v.GradingError),
            ):
                v.launch_time(31, 10)
        with (
            patch.object(v.select, "select", return_value=([], [], [])),
            patch.object(v.os, "read") as read,
            self.assertRaises(v.GradingError),
        ):
            v.launch_time(31, 10)
            read.assert_not_called()

    def test_deadline_at_observation_and_bounded_final_poll(self):
        proc = Mock()
        with patch.object(v.time, "monotonic", side_effect=[9.9, 10]):
            self.assertEqual(v.watch(proc, 10, 101, [101]), "timeout")
        self.assertAlmostEqual(proc.wait.call_args.kwargs["timeout"], 0.1)
        with patch.object(v.time, "monotonic", side_effect=[9.9, 9.95]):
            self.assertEqual(v.watch(proc, 10, 101, [101]), "ok")

    def test_observed_shared_pressure_invalidates_grading_for_any_lane(self):
        for disk, free, heaviest in (
            (True, v.MEMORY_MARGIN * 2, 101),
            (False, v.MEMORY_MARGIN - 1, 101),
            (False, v.MEMORY_MARGIN - 1, 102),
        ):
            proc = Mock()
            proc.wait.side_effect = v.subprocess.TimeoutExpired("mock", 0.25)
            with (
                self.subTest(disk=disk, free=free, heaviest=heaviest),
                patch.object(v.time, "monotonic", return_value=1),
                patch.object(v, "disk_low", return_value=disk),
                patch.object(v, "free_memory", return_value=free),
                patch.object(v, "heaviest_user", return_value=heaviest),
                self.assertRaises(v.GradingError),
            ):
                v.watch(proc, 10, 101, [101, 102])

    def run_fake(
        self,
        kind,
        rc,
        status="ok",
        setup_error=None,
        error_byte=b"",
        cleanup_error=None,
    ):
        case = {
            "gold": {"kind": kind},
            "input": "input",
            "dir": "encode",
            "schemas": False,
            "limit": 30,
        }
        proc = Mock(returncode=rc)
        with ExitStack() as stack:

            def replace(obj, key, **kw):
                return stack.enter_context(patch.object(obj, key, **kw))

            replace(v.os, "sched_getaffinity", create=True, return_value={2, 7})
            replace(v.os, "pipe", side_effect=[(30, 31), (32, 33)])
            closed = replace(v.os, "close")
            replace(v.os, "set_blocking")
            replace(v.os, "read", return_value=error_byte)
            start = replace(v, "launch_time", return_value=1, side_effect=setup_error)
            popen = replace(v.subprocess, "Popen", return_value=proc)
            watch = replace(v, "watch", return_value=status)
            finish = replace(v, "finish_lane", side_effect=cleanup_error)
            read = replace(v, "read_output", return_value=b"result")
            try:
                result = v.run_codec(case, "/mock/run", USER, [99, 101])
            finally:
                finish.assert_called_once_with(proc, USER)
                self.assertCountEqual(
                    closed.call_args_list, [call(i) for i in range(30, 34)]
                )
                self.assertEqual(popen.call_args.kwargs["pass_fds"], (31, 33))
                self.assertIn("7", popen.call_args.args[0])
                self.assertEqual(start.call_count, 1)
                if not setup_error:
                    watch.assert_called_once_with(proc, 31, 101, [99, 101])
                if setup_error or cleanup_error or error_byte:
                    read.assert_not_called()
        return result[:2]

    def test_output_requires_expected_exit_status_success_and_strict_error(self):
        for kind, rc, output, status in (
            ("bits", 0, b"result", "ok"),
            ("decode", 0, b"result", "ok"),
            ("error", 3, b"result", "ok"),
            ("bits", 42, None, "exit"),
            ("bits", 3, None, "exit"),
            ("error", 0, None, "exit"),
            ("error", 42, None, "exit"),
        ):
            with self.subTest(kind=kind, rc=rc):
                self.assertEqual(self.run_fake(kind, rc), (output, status))
        self.assertEqual(self.run_fake("bits", 0, status="timeout"), (None, "timeout"))

    def test_setup_cleanup_and_exec_resource_failure_prevent_output(self):
        for kwargs in (
            {"setup_error": v.GradingError("setup")},
            {"cleanup_error": v.GradingError("survivor")},
            {"error_byte": b"!"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(v.GradingError):
                self.run_fake("bits", 0, **kwargs)

    def test_unexplained_sigkill_invalidates_but_trusted_timeout_is_zero(self) -> None:
        """Keep unknown OOM/external kills distinct from a measured case deadline."""
        with self.assertRaises(v.GradingError):
            self.run_fake("bits", -v.signal.SIGKILL)
        self.assertEqual(
            self.run_fake("bits", -v.signal.SIGKILL, status="timeout"),
            (None, "timeout"),
        )


class InfrastructureChecks(unittest.TestCase):
    def test_scan_expiry_at_start_or_after_last_entry_never_scores_zero(self):
        for tree, clocks in (([("/app", [], ["x"])], [10]), ([], [11])):
            with (
                patch.object(v.os, "walk", return_value=tree),
                patch.object(v.time, "monotonic", side_effect=clocks),
                self.assertRaises(v.GradingError),
            ):
                v.scan_app(set(), 10)

    def test_missing_output_differs_from_a_broken_filesystem(self):
        with patch.object(
            v.os, "open", side_effect=FileNotFoundError(errno.ENOENT, "absent")
        ):
            self.assertIsNone(v.read_output("/mock/out", 101))
        with (
            patch.object(v.os, "open", side_effect=OSError(errno.EIO, "storage fault")),
            self.assertRaises(OSError),
        ):
            v.read_output("/mock/out", 101)


class StrictJsonChecks(unittest.TestCase):
    def test_event_flags_have_json_boolean_type(self):
        for flag, number in ((True, b"1"), (False, b"0")):
            gold = {"events": 1, "decoded": [{"e": "NS", "local": flag}]}
            self.assertEqual(
                v.score_decode(b'{"e":"NS","local":' + number + b"}", gold), 0
            )
            value = b"true" if flag else b"false"
            self.assertEqual(
                v.score_decode(b'{"local":' + value + b',"e":"NS"}', gold), 1
            )

    def test_nested_duplicate_nonfinite_and_wrong_types_preserve_prefix(self):
        want = {"e": "CH", "v": {"l": [{"s": "x"}]}}
        gold = {"events": 50, "decoded": [{"e": "SD"}, want]}
        for bad in (
            b'{"e":"CH","v":{"l":[{"s":"old","s":"x"}]}}',
            b'{"e":"CH","v":{"l":[{"s":1}]}}',
            b'{"e":"CH","v":Infinity}',
            b'{"e":"CH","v":NaN}',
            b'{"e":"CH","v":1e9999}',
        ):
            self.assertEqual(v.score_decode(b'{"e":"SD"}\n' + bad, gold), 0.5)
        self.assertEqual(
            v.score_decode(b'{"e":"SD"}\n{"v":{"l":[{"s":"x"}]},"e":"CH"}', gold), 1
        )

    def test_json_lines_are_counted_in_order_even_if_a_later_line_is_invalid(self):
        gold = {"events": 50, "decoded": [{"e": "SD"}, {"e": "ED"}]}
        for rest in (b"\xff", b"\n" + b'{"e":"ED"}'):
            self.assertEqual(v.score_decode(b'{"e":"SD"}\n' + rest, gold), 0.5)
        error = {"event": 1, "error": "value"}
        for bad in (b'{"event":1,"error":"value"}\n\n', b'{"event":1,"error":null}'):
            self.assertEqual(v.score_error(bad, error), 0)

    def test_error_report_duplicate_bool_and_nonfinite_receive_no_credit(self):
        gold = {"event": 1, "error": "value"}
        for bad in (
            b'{"event":1,"event":1,"error":"value"}',
            b'{"event":true,"error":"value"}',
            b'{"event":1,"error":NaN}',
        ):
            self.assertEqual(v.score_error(bad, gold), 0)
        self.assertEqual(v.score_error(b'{"error":"structure","event":1}', gold), 0.5)


if __name__ == "__main__":
    unittest.main()
