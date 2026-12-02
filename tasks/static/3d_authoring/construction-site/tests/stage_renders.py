"""Move bounded, named renderer observations across the evaluator's trust boundary."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path


def stage_file(source: Path, target: Path, limit: int) -> None:
    """Copy a regular, non-symlink file without letting it exceed its size bound.

    Args:
        source: Expected file in the unprivileged renderer's scratch directory.
        target: Fresh path in the grader-owned diagnostic directory.
        limit: Maximum accepted bytes, derived from the fixed JPEG resolution.
    Raises:
        ValueError: A non-file, oversized or changing observation is unusable.
    """
    with os.fdopen(
        os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > limit:
            raise ValueError(f"invalid renderer observation: {source.name}")
        data = stream.read(limit + 1)
        if len(data) != metadata.st_size:
            raise ValueError(f"renderer observation changed: {source.name}")
    target.write_bytes(data)


def stage(source: Path, target: Path) -> None:
    """Collect only evidence required by the grader; invalid scenes have no views."""
    summary = target / "scene.json"
    stage_file(source / "scene.json", summary, 65_536)
    scene = json.loads(summary.read_text())
    if scene.get("invalid") or scene["bounds_metres"] is None:
        return
    stage_file(source / "crossing.json", target / "crossing.json", 196_608)
    crossing_views = json.loads(
        Path(__file__).with_name("crossing_views.json").read_text()
    )
    for view in crossing_views:
        name = "bridge_" + view["id"] + ".jpg"
        stage_file(source / name, target / name, 1_000_000)
    views = json.loads(Path(__file__).with_name("views.json").read_text())
    for view in views:
        name = view["id"] + ".jpg"
        if "panel_pixels" in view:
            width, height = view["panel_pixels"]
            limit = width * height * len(view["eyes"]) * 3 + 65_536
        else:
            limit = 2_000_000
        stage_file(source / name, target / name, limit)


if __name__ == "__main__":
    stage(Path(sys.argv[1]), Path(sys.argv[2]))
