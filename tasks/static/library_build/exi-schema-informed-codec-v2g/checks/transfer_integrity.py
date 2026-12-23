"""Exercise the actual collector and verifier receipt contract on small local trees."""

import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TASK = Path(__file__).resolve().parents[1]


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


hook = load("exi_transfer_hook", TASK / "environment/sysmaint/tree-sweep")
verify = load("exi_transfer_verify", TASK / "tests/verify.py")


class TransferChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.app = root / "app"
        self.out = root / "out"
        self.app.mkdir()
        (self.app / "empty").mkdir()
        (self.app / "codec").write_text("#! /bin/sh\nexit 0\n")
        (self.app / "codec").chmod(0o755)
        (self.app / "exi").symlink_to("codec")
        self.enterContext(
            patch.multiple(hook, TREE=os.fsencode(self.app), OUT=str(self.out))
        )
        self.enterContext(patch.object(hook, "stop_user", return_value=0))
        self.enterContext(
            patch.multiple(
                verify,
                APP=str(self.app),
                COLLECTED=str(self.out),
                RECORD=str(self.out / "record.json"),
                MODES=str(self.out / "modes.json"),
            )
        )
        self.assertEqual(hook.main(), 0)

    def test_intact_transfer_accepts_lost_execute_bits(self):
        (self.app / "codec").chmod(0o644)
        record, modes = verify.read_record()
        self.assertIsNone(record["problem"])
        self.assertEqual(modes["codec"], 0o755)

    def test_same_size_corruption_is_infrastructure(self):
        path = self.app / "codec"
        path.write_bytes(path.read_bytes().replace(b"0", b"1"))
        with self.assertRaises(verify.GradingError):
            verify.read_record()

    def test_lost_empty_directory_is_infrastructure(self):
        (self.app / "empty").rmdir()
        with self.assertRaises(verify.GradingError):
            verify.read_record()

    def test_extra_entry_is_infrastructure(self):
        (self.app / "extra").touch()
        with self.assertRaises(verify.GradingError):
            verify.read_record()

    def test_changed_link_is_infrastructure(self):
        (self.app / "exi").unlink()
        (self.app / "exi").symlink_to("empty")
        with self.assertRaises(verify.GradingError):
            verify.read_record()

    def test_changed_inventory_bytes_are_infrastructure(self):
        path = self.out / "inventory.json"
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaises(verify.GradingError):
            verify.read_record()

    def test_missing_record_is_not_nop(self):
        (self.out / "record.json").unlink()
        with self.assertRaises(verify.GradingError):
            verify.read_record()

    def test_intentional_refusal_needs_no_inventory(self):
        (self.out / "inventory.json").unlink()
        (self.out / "modes.json").unlink()
        (self.out / "record.json").write_text(
            json.dumps(
                {"version": 1, "failure_kind": "submission", "problem": "entry limit"}
            )
        )
        record, modes = verify.read_record()
        self.assertEqual(record["failure_kind"], "submission")
        self.assertEqual(modes, {})


if __name__ == "__main__":
    unittest.main()
