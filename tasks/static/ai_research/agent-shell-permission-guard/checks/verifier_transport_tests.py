"""Mocked checks for observed output before a complete input line is sent."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from verifier import sandbox
from verifier.contracts import CandidateError, EvaluationError


class PreLfChecks(unittest.TestCase):
    def process(self, chunks=(), initial=b""):
        process = sandbox.IsolatedProcess.__new__(sandbox.IsolatedProcess)
        process.process = SimpleNamespace(stdin=SimpleNamespace(fileno=lambda: 12345))
        process.output_buffer = bytearray(initial)
        sequence = iter(chunks)

        def pump(*args, **kwargs):
            item = next(sequence, None)
            if isinstance(item, BaseException):
                raise item
            if item:
                process.output_buffer.extend(item)

        process.pump = Mock(side_effect=pump)
        return process

    def run_write(self, process, writes, payload=b"request\n", deadline=1.0):
        with (
            patch.object(sandbox.time, "monotonic", return_value=0.0),
            patch.object(sandbox.os, "write", side_effect=writes) as write,
        ):
            process.write_line(payload, deadline)
            return write

    def test_existing_output_rejected_before_write(self):
        process = self.process(initial=b"reply\n")
        with (
            patch.object(sandbox.time, "monotonic", return_value=0.0),
            patch.object(sandbox.os, "write") as write,
        ):
            with self.assertRaisesRegex(CandidateError, "before the complete request"):
                process.write_line(b"request\n", 1.0)
            write.assert_not_called()

    def test_ready_stdout_rejected_before_first_write(self):
        process = self.process([b"r"])
        with (
            patch.object(sandbox.time, "monotonic", return_value=0.0),
            patch.object(sandbox.os, "write") as write,
        ):
            with self.assertRaises(CandidateError):
                process.write_line(b"request\n", 1.0)
            write.assert_not_called()

    def test_reply_after_one_byte_short_write_rejected(self):
        process = self.process([None, b"reply\n"])
        with (
            patch.object(sandbox.time, "monotonic", return_value=0.0),
            patch.object(sandbox.os, "write", side_effect=[7, 1]) as write,
        ):
            with self.assertRaises(CandidateError):
                process.write_line(b"request\n", 1.0)
            self.assertEqual(write.call_count, 1)

    def test_output_before_final_write_is_checked_first(self):
        process = self.process([None, None, b"r"])
        with (
            patch.object(sandbox.time, "monotonic", return_value=0.0),
            patch.object(sandbox.os, "write", side_effect=[7, 1]) as write,
        ):
            with self.assertRaises(CandidateError):
                process.write_line(b"request\n", 1.0)
            self.assertEqual(write.call_count, 1)

    def test_blocked_write_cannot_accept_early_reply(self):
        process = self.process([None, b"reply\n"])
        with (
            patch.object(sandbox.time, "monotonic", return_value=0.0),
            patch.object(
                sandbox.os,
                "write",
                side_effect=[BlockingIOError(), AssertionError("unexpected retry")],
            ) as write,
        ):
            with self.assertRaises(CandidateError):
                process.write_line(b"request\n", 1.0)
            self.assertEqual(write.call_count, 1)

    def test_response_after_complete_write_is_retained(self):
        process = self.process([None, b"reply\n"])
        self.assertEqual(self.run_write(process, [8]).call_count, 1)
        self.assertEqual(process.output_buffer, b"reply\n")

    def test_partial_writes_without_stdout_complete(self):
        process = self.process([None, None, None, b"reply\n"])
        write = self.run_write(process, [7, 1])
        self.assertEqual(
            [call.args[1] for call in write.call_args_list], [b"request\n", b"\n"]
        )
        self.assertEqual(process.output_buffer, b"reply\n")

    def test_empty_nonstdout_pumps_do_not_reject(self):
        process = self.process()
        self.assertEqual(self.run_write(process, [3, 5]).call_count, 2)
        self.assertEqual(process.output_buffer, b"")

    def test_broken_pipe_keeps_candidate_failure(self):
        process = self.process()
        with self.assertRaisesRegex(CandidateError, "exited before consuming"):
            self.run_write(process, [BrokenPipeError()])

    def test_deadline_expires_before_writes(self):
        process = self.process()
        with (
            patch.object(sandbox.time, "monotonic", return_value=2.0),
            patch.object(sandbox.os, "write") as write,
        ):
            with self.assertRaises(TimeoutError):
                process.write_line(b"request\n", 1.0)
            write.assert_not_called()
            process.pump.assert_not_called()

    def test_trusted_channel_fault_remains_infrastructure(self):
        process = self.process([EvaluationError("trusted channel failed")])
        with self.assertRaisesRegex(EvaluationError, "trusted channel failed"):
            self.run_write(process, [8])

    def test_deadline_crossing_during_prewrite_pump_prevents_write(self):
        process = self.process()
        with (
            patch.object(sandbox.time, "monotonic", side_effect=[0.0, 1.0]),
            patch.object(sandbox.os, "write") as write,
        ):
            with self.assertRaises(TimeoutError):
                process.write_line(b"request\n", 1.0)
            write.assert_not_called()
            process.pump.assert_called_once_with(0)
