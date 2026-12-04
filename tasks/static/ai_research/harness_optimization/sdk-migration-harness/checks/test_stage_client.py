"""Check the public migration client without starting an agent, worker, or verifier."""

import importlib.machinery
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from support import TASK


def client():
    path = TASK / "environment/staging/bin/stagectl"
    loader = importlib.machinery.SourceFileLoader("public_stagectl", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class StageClientTests(unittest.TestCase):
    def test_list_and_patch_only_rollout(self):
        cli = client()
        with tempfile.TemporaryDirectory() as tmp:
            top = Path(tmp)
            (top / "one").mkdir()
            (top / "one" / "service.py").write_text("# product")
            (top / "limits.json").write_text(json.dumps({"one": {"limit": 125}}))
            (top / "quota.json").write_text(
                json.dumps({"model": {}, "wall_seconds": 5})
            )

            def produce(cmd, **kwargs):
                self.assertEqual(cmd[2], "migrate")
                self.assertTrue((Path(cmd[4]) / "service.py").is_file())
                Path(cmd[6]).write_text("synthetic patch\n")
                return Mock(returncode=0)

            with (
                patch.object(cli, "STAGING", top),
                patch.object(cli, "QUOTA_PATH", top / "quota.json"),
                patch.object(cli, "KEYS", top / "keys"),
                patch.object(cli.subprocess, "run", side_effect=produce) as launch,
                patch("builtins.print"),
            ):
                self.assertEqual(cli.main(["list"]), 0)
                for args in (
                    ["check", "one"],
                    ["budget"],
                    ["rollout", "unknown"],
                    ["rollout", "one", "one"],
                ):
                    self.assertEqual(cli.main(args), 2)
                launch.assert_not_called()
                with patch.object(tempfile, "tempdir", tmp):
                    self.assertEqual(cli.main(["rollout", "one"]), 0)
            outputs = list(top.glob("stagectl-patches-*/one.patch"))
            self.assertEqual(len(outputs), 1)
            self.assertEqual(outputs[0].read_text(), "synthetic patch\n")
            self.assertEqual(list((top / "keys").iterdir()), [])

    def test_both_agent_visible_staging_trees_exclude_contract_checks(self):
        first = TASK / "environment/staging"
        second = TASK / "tests/app/staging"
        for directory in (first, second):
            self.assertFalse((directory / "cell").exists())
            self.assertEqual(
                {p.name for p in (directory / "bin").iterdir() if p.is_file()},
                {"stagectl"},
            )
        self.assertEqual(
            (first / "bin/stagectl").read_bytes(),
            (second / "bin/stagectl").read_bytes(),
        )

    def test_packager_excludes_reintroduced_staging_comparators(self):
        path = TASK / "scripts/package.py"
        spec = importlib.util.spec_from_file_location("package_test_subject", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for prefix in ("environment/staging", "tests/app/staging"):
            for name in (
                "cell/sample.json",
                "bin/cellrun.py",
                "bin/review.py",
                "bin/stagecell.py",
            ):
                self.assertFalse(module.wanted(Path(prefix) / name))
            self.assertTrue(module.wanted(Path(prefix) / "bin/stagectl"))
            self.assertTrue(
                module.wanted(Path(prefix) / "service/tests/test_public.py")
            )
