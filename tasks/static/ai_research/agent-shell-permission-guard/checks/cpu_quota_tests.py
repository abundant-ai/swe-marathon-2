"""Exercise visible cgroup CPU accounting with in-memory filesystem observations."""

import sys
import unittest
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import verify as entrypoint
from verifier import cgroups
from verifier.contracts import EvaluationError, VerificationContext


def mount_line(
    root: Path, point: Path, filesystem: str = "cgroup2", device: str = "0:1"
) -> str:
    """Return one synthetic mount record with kernel-style path escaping."""
    encoded = []
    for path in (root, point):
        raw = str(path)
        for decoded, escaped in (
            ("\\", "\\134"),
            (" ", "\\040"),
            ("\t", "\\011"),
            ("\n", "\\012"),
        ):
            raw = raw.replace(decoded, escaped)
        encoded.append(raw)
    return f"11 1 {device} {encoded[0]} {encoded[1]} rw - {filesystem} none rw\n"


class CpuQuotaTests(unittest.TestCase):
    """Require both visible ancestries without touching kernel state or real files."""

    def setUp(self) -> None:
        """Install read doubles and reject all control writes and real descriptor opens."""
        self.controller_mount = Path("/cpu/controller")
        self.controller = self.controller_mount / "session"
        self.candidate_mount = Path("/cpu/candidates")
        self.candidate = self.candidate_mount / "parent" / "evaluation"
        self.mounts = [
            mount_line(Path("/"), Path("/"), "overlay"),
            mount_line(Path("/control"), self.controller_mount),
            mount_line(Path("/delegated"), self.candidate_mount),
        ]
        self.directories = {
            self.controller_mount,
            self.controller,
            self.candidate_mount,
            self.candidate.parent,
            self.candidate,
        }
        self.values: dict[Path, str | Exception] = {
            Path("/proc/self/cgroup"): "0::/control/session",
            self.controller / "cgroup.procs": "123",
            **{path / "cpu.max": "max 100000" for path in self.directories},
        }
        self.reads: list[Path] = []
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(cgroups.os, "getpid", return_value=123))
        self.stack.enter_context(
            patch.object(cgroups, "mountinfo_lines", side_effect=self.mount_snapshot)
        )
        self.stack.enter_context(
            patch.object(cgroups, "control_read", side_effect=self.read_control)
        )
        self.writes = self.stack.enter_context(
            patch.object(
                cgroups, "control_write", side_effect=AssertionError("No writes")
            )
        )
        self.opens = self.stack.enter_context(
            patch.object(
                cgroups.os, "open", side_effect=AssertionError("No real opens")
            )
        )
        self.stack.enter_context(
            patch.object(Path, "resolve", autospec=True, side_effect=self.resolve_path)
        )
        self.stack.enter_context(
            patch.object(Path, "is_dir", autospec=True, side_effect=self.is_directory)
        )

    def tearDown(self) -> None:
        """Confirm every test kept all control files and kernel interfaces untouched."""
        self.writes.assert_not_called()
        self.opens.assert_not_called()

    def mount_snapshot(self) -> Iterator[str]:
        """Return a fresh iterator over synthetic mount metadata for each check."""
        return iter(self.mounts)

    def read_control(self, path: Path) -> str:
        """Read one in-memory value, recording the exact path and modeled errors."""
        self.reads.append(path)
        value = self.values.get(path, FileNotFoundError(str(path)))
        if isinstance(value, Exception):
            raise value
        return value

    def resolve_path(self, path: Path, strict: bool = False) -> Path:
        """Model canonical existing directories without consulting the host filesystem."""
        if strict and path not in self.directories:
            raise FileNotFoundError(str(path))
        return path

    def is_directory(self, path: Path) -> bool:
        """Expose only synthetic directories to the cgroup mapping code."""
        return path in self.directories

    def test_both_ancestries_and_mount_boundaries_are_inspected(self) -> None:
        """Inspect both distinct mounts and never read a filesystem ancestor above them."""
        self.values[Path("/cpu/cpu.max")] = "1 100000"
        self.values[Path("/cpu.max")] = "1 100000"
        cgroups.check_cpu_quota(8, self.candidate)
        observed = {path for path in self.reads if path.name == "cpu.max"}
        self.assertEqual(observed, {path / "cpu.max" for path in self.directories})

    def test_tight_candidate_ancestor_fails_even_with_unlimited_controller(
        self,
    ) -> None:
        """Catch the delegated-subtree restriction missed by controller-only accounting."""
        self.values[self.candidate.parent / "cpu.max"] = "799999 100000"
        with self.assertRaisesRegex(EvaluationError, "below"):
            cgroups.check_cpu_quota(8, self.candidate)
        self.assertIn(self.controller_mount / "cpu.max", self.reads)
        self.assertIn(self.candidate.parent / "cpu.max", self.reads)

    def test_tight_controller_ancestor_still_fails(self) -> None:
        """Retain the existing controller bandwidth check alongside delegation checks."""
        self.values[self.controller_mount / "cpu.max"] = "700000 100000"
        with self.assertRaisesRegex(EvaluationError, "below"):
            cgroups.check_cpu_quota(8, self.candidate)

    def test_each_quota_uses_its_own_period_and_includes_mount_root(self) -> None:
        """Accept exact bandwidth equality and reject a tight candidate mount root."""
        self.values[self.controller / "cpu.max"] = "800000 100000"
        self.values[self.candidate.parent / "cpu.max"] = "1600000 200000"
        self.values[self.candidate_mount / "cpu.max"] = "8000 1000"
        cgroups.check_cpu_quota(8, self.candidate)
        self.values[self.candidate_mount / "cpu.max"] = "7999 1000"
        with self.assertRaisesRegex(EvaluationError, "below"):
            cgroups.check_cpu_quota(8, self.candidate)

    def test_nested_same_filesystem_ancestor_view_is_rejected(self) -> None:
        """Do not skip a tight real ancestor exposed above a nested bind mount."""
        self.mounts.append(mount_line(Path("/delegated/parent"), self.candidate.parent))
        self.values[self.candidate_mount / "cpu.max"] = "100000 100000"
        with self.assertRaisesRegex(EvaluationError, "visible ancestor mount"):
            cgroups.check_cpu_quota(8, self.candidate)

    def test_alternate_same_filesystem_ancestor_view_is_rejected(self) -> None:
        """Recognize related roots even when their mountpoints are not path ancestors."""
        self.mounts[2] = mount_line(Path("/delegated/parent"), self.candidate_mount)
        alias = Path("/alternate/cgroup-view")
        self.mounts.append(mount_line(Path("/delegated"), alias))
        self.directories.add(alias)
        self.values[alias / "cpu.max"] = "100000 100000"
        with self.assertRaisesRegex(EvaluationError, "visible ancestor mount"):
            cgroups.check_cpu_quota(8, self.candidate)

    def test_different_filesystem_mount_has_its_own_stop_boundary(self) -> None:
        """The same root spelling on another device does not establish real ancestry."""
        self.mounts.append(
            mount_line(Path("/delegated/parent"), self.candidate.parent, device="0:2")
        )
        self.values[self.candidate_mount / "cpu.max"] = "100000 100000"
        cgroups.check_cpu_quota(8, self.candidate)
        self.assertIn(self.candidate.parent / "cpu.max", self.reads)
        self.assertNotIn(self.candidate_mount / "cpu.max", self.reads)

    def test_sibling_roots_and_equal_root_alternate_views_remain_allowed(self) -> None:
        """Other views without a strict ancestor root add no skipped inherited quota."""
        self.mounts[2] = mount_line(Path("/delegated/child"), self.candidate_mount)
        for root in (Path("/delegated/sibling"), Path("/delegated/child")):
            with self.subTest(root=root):
                self.mounts.append(mount_line(root, Path("/alternate/cgroup-view")))
                try:
                    cgroups.check_cpu_quota(8, self.candidate)
                finally:
                    self.mounts.pop()

    def test_malformed_device_and_root_identity_are_rejected(self) -> None:
        """Malformed identities cannot make a related mount appear unrelated."""
        for device in ("0", "0:1:2", "a:1", "0:-1", "0:+1", "０:1"):
            with self.subTest(device=device):
                self.mounts.append(
                    mount_line(Path("/delegated"), Path("/alternate"), device=device)
                )
                try:
                    with self.assertRaises(EvaluationError):
                        cgroups.check_cpu_quota(8, self.candidate)
                finally:
                    self.mounts.pop()
        for root in (
            "relative",
            "/delegated/../x",
            "/delegated/./x",
            "//delegated",
            "/delegated/",
        ):
            with self.subTest(root=root):
                self.mounts.append(f"11 1 0:1 {root} /alternate rw - cgroup2 none rw\n")
                try:
                    with self.assertRaises(EvaluationError):
                        cgroups.check_cpu_quota(8, self.candidate)
                finally:
                    self.mounts.pop()

    def test_escaped_candidate_mount_path_is_decoded(self) -> None:
        """Resolve escaped mount paths without reading an encoded or wrong ancestor."""
        mount = Path("/cpu/candidate space")
        candidate = mount / "evaluation"
        self.mounts[2] = mount_line(Path("/delegated"), mount)
        self.directories.update((mount, candidate))
        self.values.update(
            {path / "cpu.max": "max 100000" for path in (mount, candidate)}
        )
        cgroups.check_cpu_quota(8, candidate)
        self.assertIn(mount / "cpu.max", self.reads)
        self.assertNotIn(self.candidate_mount / "cpu.max", self.reads)

    def test_shadowed_or_ambiguous_candidate_mount_is_rejected(self) -> None:
        """A non-cgroup overmount or duplicate covering mount cannot establish ancestry."""
        for record in (
            mount_line(Path("/"), self.candidate.parent, "tmpfs"),
            self.mounts[2],
        ):
            with self.subTest(record=record):
                self.mounts.append(record)
                try:
                    with self.assertRaises(EvaluationError):
                        cgroups.check_cpu_quota(8, self.candidate)
                finally:
                    self.mounts.pop()

    def test_absent_cpu_interfaces_keep_existing_behavior(self) -> None:
        """Missing cpu.max remains unobserved; it is not treated as malformed content."""
        for path in self.directories:
            del self.values[path / "cpu.max"]
        self.assertIsNone(cgroups.check_cpu_quota(8, self.candidate))
        self.assertIn(self.controller_mount / "cpu.max", self.reads)
        self.assertIn(self.candidate_mount / "cpu.max", self.reads)

    def test_malformed_quota_on_either_path_invalidates(self) -> None:
        """Reject malformed, nonpositive and noninteger quota or period observations."""
        invalid = (
            "",
            "max",
            "max 0",
            "max -1",
            "max nope",
            "max 1 extra",
            "0 100000",
            "-1 100000",
            "+800000 100000",
            "8.0 1",
            "800000 +100000",
            "800000 0",
            "８０００００ 100000",
            "max １０００００",
            "MAX 100000",
        )
        for directory in (self.controller_mount, self.candidate.parent):
            for value in invalid:
                with self.subTest(directory=directory, value=value):
                    self.values[directory / "cpu.max"] = value
                    with self.assertRaises(EvaluationError):
                        cgroups.check_cpu_quota(8, self.candidate)
            self.values[directory / "cpu.max"] = "max 100000"

    def test_read_failures_and_missing_ancestor_are_evaluation_errors(self) -> None:
        """Unreadable observations cannot silently stand in for unlimited bandwidth."""
        quota = self.candidate.parent / "cpu.max"
        for error in (
            PermissionError("unreadable quota"),
            OSError("failed observation"),
            UnicodeDecodeError("ascii", b"\xff", 0, 1, "invalid byte"),
        ):
            with self.subTest(error=error):
                self.values[quota] = error
                with self.assertRaises(EvaluationError):
                    cgroups.check_cpu_quota(8, self.candidate)
        self.values[quota] = "max 100000"
        self.directories.remove(self.candidate.parent)
        with self.assertRaises(EvaluationError):
            cgroups.check_cpu_quota(8, self.candidate)
        with (
            patch.object(
                cgroups,
                "mountinfo_lines",
                side_effect=PermissionError("unreadable mounts"),
            ),
            self.assertRaises(EvaluationError),
        ):
            cgroups.check_cpu_quota(8, self.candidate)

    def test_missing_relative_or_noncanonical_candidate_path_is_rejected(self) -> None:
        """Require the actual canonical candidate delegation rather than guessing one."""
        for path in (None, Path("relative"), Path("/unknown")):
            with self.subTest(path=path), self.assertRaises(EvaluationError):
                cgroups.check_cpu_quota(8, path)
        with (
            patch.object(Path, "resolve", return_value=Path("/different")),
            self.assertRaises(EvaluationError),
        ):
            cgroups.check_cpu_quota(8, self.candidate)

    def test_malformed_or_inconsistent_mount_observations_are_rejected(self) -> None:
        """Reject broken mount fields and disagreement with the controller mapping."""
        for record in (
            "missing separator",
            "1 2 - cgroup2 none rw",
            "1 2 0:1 / /cpu rw -",
            "1 2 0:1 / relative rw - cgroup2 none rw",
            "1 2 0:1 / /cpu/../other rw - cgroup2 none rw",
        ):
            with self.subTest(record=record):
                self.mounts.append(record)
                try:
                    with self.assertRaises(EvaluationError):
                        cgroups.check_cpu_quota(8, self.candidate)
                finally:
                    self.mounts.pop()
        with (
            patch.object(
                cgroups,
                "current_cgroup",
                return_value=(self.controller, Path("/wrong")),
            ),
            self.assertRaises(EvaluationError),
        ):
            cgroups.check_cpu_quota(8, self.candidate)

    def test_verify_forwards_actual_candidate_root_before_reading_corpus(self) -> None:
        """Keep quota failure outside candidate scoring and bind the real context path."""
        context = VerificationContext(
            Path("/unused-tests"),
            Path("/unused-artifacts"),
            Path("/unused-work"),
            Path("/unused-logs"),
            cgroup_root=self.candidate,
        )
        with (
            patch.object(entrypoint.os, "geteuid", return_value=0),
            patch.object(
                entrypoint.os,
                "sched_getaffinity",
                return_value=set(range(8)),
                create=True,
            ),
            patch.object(
                entrypoint,
                "check_cpu_quota",
                side_effect=EvaluationError("insufficient"),
            ) as quota,
            patch.object(entrypoint, "corpus_for_image") as corpus,
        ):
            with self.assertRaises(EvaluationError):
                entrypoint.verify(context)
            quota.assert_called_once_with(8, self.candidate)
            corpus.assert_not_called()


if __name__ == "__main__":
    unittest.main()
