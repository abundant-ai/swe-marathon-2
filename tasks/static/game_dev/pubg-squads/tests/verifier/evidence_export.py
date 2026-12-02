"""Publish graded observations and representative native frames within the transfer budget."""

from __future__ import annotations

import json
import shutil
from collections import defaultdict
from itertools import zip_longest
from pathlib import Path

# Leave headroom for tar headers, the reward and Harbor's own logs.
MAX_OUTPUT_BYTES = 2 * 1024**3


def export_evidence(
    scratch: Path,
    destination: Path,
    required: set[str],
    *,
    budget: int = MAX_OUTPUT_BYTES,
) -> None:
    """Copy cited evidence first, then reports and representative captures from each room.

    The judge reads the full original files in scratch before export. The returned
    index lists omitted counts and bytes for each room. Paths and bytes of retained
    files are unchanged. Repeated attempts share one limit under the Harbor log root.

    Args:
        scratch: Private, finished playtest workspace.
        destination: New attempt directory beneath the verifier logs.
        required: Relative file names cited by the scoring checks.
        budget: Total export allowance, including earlier attempts.
    Raises:
        RuntimeError: A required report cannot fit or cannot be safely retained.
    """

    def files(root: Path) -> list[Path]:
        """Return ordinary files under a verifier-owned root, excluding symlinks."""
        return [
            p for p in sorted(root.rglob("*")) if not p.is_symlink() and p.is_file()
        ]

    remaining = budget - sum(p.stat().st_size + 1024 for p in files(destination.parent))
    reports = []
    rooms: dict[str, list[Path]] = defaultdict(list)
    omitted: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    found = set()
    for source in files(scratch):
        relative = source.relative_to(scratch)
        if str(relative) in required:
            found.add(str(relative))
            reports.append((0, relative))
        elif relative.name in {"progress.json", "judge-spans.jsonl"}:
            reports.append((1, relative))
        elif relative.suffix in {".json", ".jsonl", ".log", ".txt"}:
            reports.append((2, relative))
        else:
            rooms[relative.parts[0]].append(relative)
    if required - found:
        raise RuntimeError(f"Missing cited evidence: {sorted(required - found)}")

    def retain(relative: Path, mandatory: bool) -> None:
        """Copy a complete file within the remaining allowance, recording omissions by room."""
        nonlocal remaining
        source = scratch / relative
        size = source.stat().st_size
        cost = size + 1024
        if cost > remaining:
            if mandatory:
                raise RuntimeError(
                    f"Cited evidence exceeds the transfer budget: {relative}"
                )
            stats = omitted[relative.parts[0]]
            stats[0] += 1
            stats[1] += size
            return
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        remaining -= cost

    for priority, relative in sorted(reports):
        retain(relative, priority <= 1)
    for room in rooms.values():
        room.sort(key=lambda p: ("scripted" not in p.parts, p))
    for batch in zip_longest(*rooms.values()):
        for relative in batch:
            if relative is not None:
                retain(relative, False)
    (destination / "export-index.json").write_text(
        json.dumps(
            {"limit_bytes": budget, "omitted_files_and_bytes_by_room": omitted},
            indent=2,
        )
    )
