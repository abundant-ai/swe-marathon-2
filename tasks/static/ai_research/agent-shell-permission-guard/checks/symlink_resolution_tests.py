"""Small in-memory checks for source and installed-tree link containment."""

import copy
import hashlib
import importlib.util
import sys
import unittest
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from verifier import artifact
from verifier.contracts import EvaluationError


def load_collector() -> ModuleType:
    """Import collection helpers without calling the process-stopping entry point."""
    specification = importlib.util.spec_from_file_location(
        "symlink_collection_check", ROOT / "environment/support/collect.py"
    )
    if specification is None or specification.loader is None:
        raise RuntimeError("Collection helper module is unavailable")
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


collector = load_collector()


def directory(path: str) -> dict[str, Any]:
    """Return a zero-content directory record with a canonical fixture path."""
    return {"path": path, "kind": "dir", "mode": 0o755}


def file(path: str) -> dict[str, Any]:
    """Return the complete inventory record for an empty fixture file."""
    return {
        "path": path,
        "kind": "file",
        "mode": 0o644,
        "size": 0,
        "sha256": hashlib.sha256(b"").hexdigest(),
    }


def link(path: str, target: str) -> dict[str, Any]:
    """Return a relative-link fixture record, retaining the supplied target text."""
    return {"path": path, "kind": "symlink", "mode": 0o777, "target": target}


@contextmanager
def component_budget(module: ModuleType, maximum: int) -> Iterator[None]:
    """Bound component visits so a small alias fixture cannot become a long run.

    Args:
        module: Resolver module whose deque is replaced for this check only.
        maximum: Maximum component and completion-marker visits across the block.

    Yields:
        None while the operation counter is installed; it is restored on exit.

    Raises:
        AssertionError: A resolver repeatedly expands the fixture's aliases.
    """
    visits = 0

    class CountingDeque(deque):
        """Count work without changing component or completion-marker ordering."""

        def popleft(self) -> object:
            """Return the next item, failing before excessive repeated expansion."""
            nonlocal visits
            visits += 1
            if visits > maximum:
                raise AssertionError("Symlink expansion exceeded its component budget")
            return super().popleft()

    with patch.object(module, "deque", CountingDeque):
        yield


class SymlinkResolutionTests(unittest.TestCase):
    """Exercise containment, completed-alias reuse and independent inventories."""

    def assert_valid(self, entries: list[dict[str, Any]]) -> None:
        """Check both validators under a budget proportional to the fixture input."""
        size = sum(
            len(entry["path"].split("/")) + len(entry.get("target", "").split("/"))
            for entry in entries
        )
        with component_budget(collector, 12 * size):
            collector.validate_links(entries)
        with component_budget(artifact, 12 * size):
            artifact.validate_records({"entries": entries, "source_bytes": 0})

    def assert_invalid(self, entries: list[dict[str, Any]], path: str) -> None:
        """Require matching rejection from collection, validation and direct lookup."""
        records = {entry["path"]: entry for entry in entries}
        with self.assertRaises(collector.InvalidSource):
            collector.validate_links(entries)
        with self.assertRaises(EvaluationError):
            artifact.validate_records({"entries": entries, "source_bytes": 0})
        with self.assertRaises(EvaluationError):
            artifact.resolve_internal_path(path, records)

    def test_repeated_alias_dag_and_standalone_entrypoint(self) -> None:
        """Acyclic duplicated aliases reuse their completed root destinations."""
        aliases = [link("a0", ".")]
        aliases.extend(link(f"a{i}", f"a{i - 1}/a{i - 1}") for i in range(1, 25))
        entries = [
            directory("bin"),
            link("bin/guard", "../a24/program"),
            *reversed(aliases),
            file("program"),
        ]
        self.assert_valid(entries)
        with component_budget(artifact, 512):
            self.assertEqual(
                artifact.resolve_internal_path(
                    "bin/guard", {entry["path"]: entry for entry in entries}
                ),
                "program",
            )

    def test_parent_components_follow_resolved_directory_links(self) -> None:
        """Two parent steps after a two-level alias return to the source root."""
        entries = [
            directory("d"),
            directory("d/e"),
            file("file"),
            link("a", "d/e"),
            link("b", "a/../../file"),
            link("d/b", "../a/../../file"),
        ]
        self.assert_valid(entries)
        records = {entry["path"]: entry for entry in entries}
        for path in ("b", "d/b"):
            with self.subTest(path=path):
                self.assertEqual(artifact.resolve_internal_path(path, records), "file")

    def test_direct_and_indirect_root_escapes_remain_invalid(self) -> None:
        """Containment rejects a real root pop even if later text returns inside."""
        variants = [
            ([link("out", "../file")], "out"),
            (
                [directory("d"), link("d/root", ".."), link("d/out", "root/../d")],
                "d/out",
            ),
            (
                [
                    directory("d"),
                    directory("d/e"),
                    link("a", "d/e"),
                    link("out", "a/../../../file"),
                ],
                "out",
            ),
        ]
        for entries, path in variants:
            with self.subTest(path=path, target=entries[-1]["target"]):
                self.assert_invalid(entries, path)

    def test_cycles_remain_invalid_after_completed_aliases(self) -> None:
        """Self-links, mutual cycles and a cycle through a reusable alias fail."""
        variants = [
            [link("loop", "loop")],
            [link("loop", "other"), link("other", "loop")],
            [link("base", "."), link("loop", "base/loop")],
        ]
        for entries in variants:
            with self.subTest(entries=entries):
                self.assert_invalid(entries, "loop")

    def test_cached_destination_replaces_full_prefix_before_suffix(self) -> None:
        """A repeated nested link lands at its canonical parent before its suffix."""
        entries = [
            directory("p"),
            directory("q"),
            directory("q/deep"),
            file("program"),
            link("p/link", "../q/deep"),
            link("q/deep/leaf", "../../program"),
            link("repeat", "p/link/../../p/link/leaf"),
        ]
        self.assert_valid(entries)
        self.assertEqual(
            artifact.resolve_internal_path(
                "repeat", {entry["path"]: entry for entry in entries}
            ),
            "program",
        )

    def test_eighty_links_and_completed_link_repetition_are_valid(self) -> None:
        """Long acyclic chains and sequential reuse have no arbitrary link cap."""
        entries = [directory("d"), link("a", "d"), link("repeat", "a/../a")]
        entries.extend(
            link(f"chain{i}", f"chain{i + 1}" if i < 79 else "d") for i in range(80)
        )
        self.assert_valid(entries)
        records = {entry["path"]: entry for entry in entries}
        self.assertEqual(artifact.resolve_internal_path("chain0", records), "d")
        self.assertEqual(artifact.resolve_internal_path("repeat", records), "d")

    def test_long_shared_prefix_can_return_to_registered_links(self) -> None:
        """Intermediate missing paths may exceed name limits and later pop back."""
        suffix = "/".join(["x"] * 64)
        entries = [link("a0", ".")]
        entries.extend(link(f"a{i}", f"a{i - 1}/{suffix}") for i in range(1, 37))
        parents = "/.." * 768
        entries.extend(
            [
                link("trim_once", "a36" + parents),
                link("trim_twice", "trim_once" + parents),
                link("entry", "trim_twice" + parents + "/known/leaf"),
                directory("known"),
                link("known/leaf", "../program"),
                file("program"),
            ]
        )
        self.assert_valid(entries)
        records = {entry["path"]: entry for entry in entries}
        self.assertEqual(artifact.resolve_internal_path("entry", records), "program")
        self.assertEqual(
            artifact.resolve_internal_path("a36", records), "/".join(["x"] * 2304)
        )

    def test_link_spelling_validation_is_preserved(self) -> None:
        """Absolute, NUL, non-UTF-8 and overlong targets keep typed failures."""
        for target in ("", "/inside", "a\x00b", "\ud800", "x" * 4097, "é" * 2049):
            with self.subTest(target=repr(target[:10])):
                with self.assertRaises(collector.InvalidSource):
                    collector.relative_target("link", target)
                with self.assertRaises(EvaluationError):
                    artifact.link_destination("link", target)
                self.assert_invalid([link("link", target)], "link")
        self.assert_valid([link("link", "é" * 2048)])

    def test_validation_does_not_mutate_or_share_inventory_caches(self) -> None:
        """Fresh calls reflect the supplied inventory without inserting cache fields."""
        entries = [directory("d"), directory("e"), link("a", "d")]
        original = copy.deepcopy(entries)
        records = {entry["path"]: entry for entry in entries}
        self.assert_valid(entries)
        self.assertEqual(artifact.resolve_internal_path("a", records), "d")
        self.assertEqual(entries, original)
        records["a"]["target"] = "e"
        self.assertEqual(artifact.resolve_internal_path("a", records), "e")
        self.assert_valid(entries)
        records["a"]["target"] = "a"
        self.assert_invalid(entries, "a")


if __name__ == "__main__":
    unittest.main()
