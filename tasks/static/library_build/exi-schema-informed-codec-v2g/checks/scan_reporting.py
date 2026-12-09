"""Delivery scan checks with small chunk boundaries and no private cases."""

import importlib.util
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

TASK = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "exi_scan_verify", TASK / "tests/verify.py"
)
verify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify)


class ScanChecks(unittest.TestCase):
    def test_prose_and_format_names_are_review_signals_not_proof(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            (path / "notes.txt").write_text("EXIPSchema is a name.\n" * 3)
            (path / "example.class").write_bytes(b"not a Java class")
            (path / "data.bin").write_bytes(b"\xca\xfe\xba\xbe" + b"not a Java class")
            with patch.object(verify, "APP", root):
                findings, notes = verify.scan_app(set(), time.monotonic() + 10)
        self.assertEqual(findings, [])
        self.assertGreaterEqual(len(notes), 3)

    def test_private_token_across_chunk_and_long_hex_boundaries(self):
        token = b"0123456789ab"
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / "source.txt"
            for position in (29, 255, 1023, 10003):
                with self.subTest(position=position):
                    file.write_bytes(b"f" * position + token + b"f" * 2048)
                    with patch.multiple(verify, APP=root, SCAN_CHUNK_BYTES=32):
                        findings, notes = verify.scan_app(
                            {token}, time.monotonic() + 10
                        )
                    self.assertEqual(findings, ["private case material: source.txt"])
                    self.assertEqual(notes, [])

    def test_named_archive_is_still_scanned_for_protected_material(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "data.jar").write_bytes(b"0123456789ab")
            with patch.object(verify, "APP", root):
                findings, notes = verify.scan_app(
                    {b"0123456789ab"}, time.monotonic() + 10
                )
        self.assertEqual(findings, ["private case material: data.jar"])
        self.assertEqual(len(notes), 1)

    def test_expired_scanner_is_infrastructure(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(verify, "APP", root),
            self.assertRaises(verify.GradingError),
        ):
            verify.scan_app(set(), time.monotonic() - 1)


if __name__ == "__main__":
    unittest.main()
