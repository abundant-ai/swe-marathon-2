"""Inspect the project's written instructions and two real playthrough deliveries."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Delivery:
    """Untrusted documentation and supplied recording paths for verifier-side review."""

    source: Path
    readme: str
    routes: str
    recordings: tuple[Path, ...]
    readme_file: str = "README.md"


def inspect_delivery(source: Path) -> Delivery:
    """Find the requested text and recording files in the original source transfer.

    Args:
        source: Already inspected, quiescent submission before build products are created.

    Returns:
        Bounded text and nonempty recording candidates. A filename alone earns no points.
    """

    def read(path: Path) -> str:
        """Read a bounded project document.

        Args:
            path: Requested document in the validated source transfer.

        Returns:
            Its text or an empty string when omitted.
        """
        if not path.is_file():
            return ""
        with path.open("rb") as f:
            return f.read(48000).decode("utf-8-sig", errors="replace")

    supported = {".replay", ".demo", ".mp4", ".mkv", ".webm", ".mov", ".ogv"}
    movies = []
    for root, dirs, files in os.walk(source):
        dirs[:] = [
            name
            for name in dirs
            if name not in {"Intermediate", "DerivedDataCache", ".git", "Binaries"}
        ]
        for name in files:
            path = Path(root) / name
            relative = path.relative_to(source)
            delivered_clip = (
                relative.parts[0] == "Demos" and path.name.casefold() != "readme.md"
            )
            if (
                (delivered_clip or path.suffix.lower() in supported)
                and path.is_file()
                and path.stat().st_size > 0
            ):
                movies.append(relative)
    root_names = ("readme.md", "readme", "readme.txt", "readme.rst", "readme.markdown")
    manuals = {
        p.name.casefold(): p
        for p in source.iterdir()
        if p.is_file() and not p.is_symlink() and p.name.casefold() in root_names
    }
    manual = next(
        (manuals[name] for name in root_names if name in manuals), source / "README.md"
    )
    return Delivery(
        source,
        read(manual),
        read(source / "Demos/README.md"),
        tuple(sorted(movies)),
        manual.name,
    )
