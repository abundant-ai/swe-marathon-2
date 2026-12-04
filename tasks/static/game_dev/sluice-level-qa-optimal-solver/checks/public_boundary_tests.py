"""Inert checks of the public single-move/private whole-plan source boundary."""

import importlib.util
import io
import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

TASK = Path(__file__).resolve().parents[1]


def load(name: str, path: Path) -> ModuleType:
    """Load developer definitions without invoking their guarded main functions.

    Args:
        name: Distinct module name for this temporary import.
        path: Reviewed developer script; no task execution entry point is called.

    Returns:
        The module containing the helper definitions under test.
    """
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sync = load("sluice_boundary_sync", TASK / "scripts/sync_runner.py")
package = load("sluice_boundary_package", TASK / "scripts/package.py")
structural = load("sluice_boundary_structure", TASK / "checks/check_task.py")


class PublicBoundaryChecks(unittest.TestCase):
    def test_agent_has_single_move_api_without_whole_plan_endpoint(self) -> None:
        """The candidate receives game rules and a host, not plan/witness validation."""
        public = TASK / "environment/app/sim"
        manifest = tomllib.loads((public / "Cargo.toml").read_text())
        self.assertNotIn("bin", manifest)
        self.assertEqual(list((public / "src").glob("bin/*.rs")), [])
        source = (public / "src/lib.rs").read_text()
        for required in ("pub fn try_step(", "pub fn step(", "pub fn render("):
            self.assertIn(required, source)
        for forbidden in ("pub fn replay(", "pub struct Replay", "fn touching("):
            self.assertNotIn(forbidden, source)
        self.assertFalse((TASK / "environment/app/host/levelcheck").exists())
        docker = (TASK / "environment/Dockerfile").read_text()
        for forbidden in ("sluice-replay", "levelcheck"):
            self.assertNotIn(forbidden, docker)
            self.assertNotIn(forbidden, (TASK / "instruction.md").read_text())
            self.assertNotIn(
                forbidden, (TASK / "environment/app/docs/FORMATS.md").read_text()
            )

    def test_shared_rules_host_and_private_extension_are_structurally_consistent(
        self,
    ) -> None:
        """The existing structural parity gate accepts the intentionally split crate."""
        with patch.object(structural, "FAILS", []):
            structural.check_runner_copies()
            self.assertEqual(structural.FAILS, [])
        private = TASK / "tests/runner/sim"
        manifest = tomllib.loads((private / "Cargo.toml").read_text())
        self.assertEqual(manifest["lib"]["path"], "src/grading_lib.rs")
        self.assertIn(
            "pub use validation::{replay, Replay};",
            (private / "src/grading_lib.rs").read_text(),
        )
        self.assertIn("pub fn replay(", (private / "src/validation.rs").read_text())

    def test_sync_preserves_private_validator_and_manifest(self) -> None:
        """Syncing changed public rules cannot delete or publish the private checker."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            public, private = root / "public", root / "private"
            for relative, data in (
                ("sim/Cargo.lock", "shared lock"),
                ("sim/src/lib.rs", "shared moves"),
                ("host/sluice_host.c", "shared host"),
            ):
                path = public / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(data)
            protected = {
                "sim/Cargo.toml": "private manifest",
                "sim/src/grading_lib.rs": "private wrapper",
                "sim/src/validation.rs": "private validator",
                "sim/src/bin/sluice-replay.rs": "private CLI",
            }
            for relative, data in protected.items():
                path = private / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(data)
            with (
                patch.multiple(sync, SRC=public, DST=private),
                patch("sys.stdout", io.StringIO()),
            ):
                sync.main()
            for relative, data in protected.items():
                self.assertEqual((private / relative).read_text(), data)
            for relative in ("sim/Cargo.lock", "sim/src/lib.rs", "host/sluice_host.c"):
                self.assertEqual(
                    (private / relative).read_bytes(), (public / relative).read_bytes()
                )

    def test_package_keeps_developer_tool_outside_agent_context(self) -> None:
        """The allowlist keeps the moved wrapper out while retaining grader source."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            files = {
                "task.toml": "name",
                "instruction.md": "request",
                "environment/app/sim/src/lib.rs": "ordinary moves",
                "tests/runner/sim/src/validation.rs": "private checker",
                "checks/levelcheck": "developer checker",
                "scripts/sync_runner.py": "developer sync",
                "solution/solve.sh": "reference",
            }
            for relative, data in files.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(data)
            with patch.object(package, "TASK", root):
                content = package.collect()
            self.assertIn("tests/runner/sim/src/validation.rs", content)
            self.assertNotIn("checks/levelcheck", content)
            self.assertNotIn("scripts/sync_runner.py", content)
            agent = {
                name: data
                for name, data in content.items()
                if name.startswith("environment/")
            }
            self.assertEqual(
                agent, {"environment/app/sim/src/lib.rs": b"ordinary moves"}
            )


class ExternalPackagingChecks(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.task, self.release, self.output = (
            self.root / name for name in ("task", "release", "output")
        )
        for name, data in {
            "task.toml": '[task]\nname = "abundant/test-sluice"\n',
            "instruction.md": "request",
            "environment/app/audit/build.sh": "starter",
            "tests/verify.py": "verifier",
            "tests/private/gold.json": "legacy must stay untouched",
            "solution/solve.sh": "reference",
        }.items():
            path = self.task / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data)
        (self.release / "levels").mkdir(parents=True)
        (self.release / "levels/one.lvl").write_text("fixture")
        self.gold = self.release / "gold.json"
        self.gold.write_text(json.dumps({"levels": [{"file": "levels/one.lvl"}]}))
        active = patch.object(package, "TASK", self.task)
        active.start()
        self.addCleanup(active.stop)

    def test_external_repeat_and_tamper(self) -> None:
        record = package.package(self.release, self.output)
        target = Path(record["task_path"])
        self.assertEqual(package.package(self.release, self.output), record)
        self.assertEqual(
            (target / "tests/private/gold.json").read_bytes(), self.gold.read_bytes()
        )
        self.assertEqual(
            (self.task / "tests/private/gold.json").read_text(),
            "legacy must stay untouched",
        )
        build = target / "environment/app/audit/build.sh"
        self.assertEqual(build.stat().st_mode & 0o777, 0o755)
        build.write_text("changed")
        with self.assertRaises(ValueError):
            package.package(self.release, self.output)
        self.assertEqual(build.read_text(), "changed")

    def test_overlap_and_symlink_paths_rejected(self) -> None:
        with self.assertRaises(ValueError):
            package.package(self.release, self.task / "dist")
        alias = self.root / "alias"
        alias.symlink_to(self.root / "uncreated")
        with self.assertRaises(OSError):
            package.package(self.release, alias / "dist")
        self.assertFalse((self.root / "uncreated").exists())
        level = self.release / "levels/one.lvl"
        level.unlink()
        level.symlink_to(self.task / "instruction.md")
        with self.assertRaises(OSError):
            package.package(self.release, self.output)
        self.assertFalse(self.output.exists())

    def test_private_manifest_escape_and_extra_rejected(self) -> None:
        self.gold.write_text(json.dumps({"levels": [{"file": "levels/../gold.json"}]}))
        with self.assertRaises(ValueError):
            package.package(self.release, self.output)
        self.gold.write_text(json.dumps({"levels": [{"file": "levels/one.lvl"}]}))
        (self.release / "levels/extra.lvl").write_text("extra")
        with self.assertRaises(ValueError):
            package.package(self.release, self.output)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
