"""Inert checks of the public single-move/private whole-plan source boundary."""

import importlib.util
import io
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
            root = Path(temporary)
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


if __name__ == "__main__":
    unittest.main()
