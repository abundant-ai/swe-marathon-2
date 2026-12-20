"""Freeze the ordered PM7 areas and verify every reference before grading."""

import hashlib
import json
import re
from pathlib import Path
from typing import NamedTuple

BASE_COUNTS = (
    (144, 1),
    (114, 4),
    (14, 1),
    (282, 2),
    (126, 2),
    (83, 2),
    (98, 1),
    (82, 1),
    (10, 1),
    (87, 1),
)
AREA_KINDS = {
    1: {"sp", "opt", "static"},
    2: {"force"},
    3: {"scale"},
    4: {"fmt"},
    5: {"cosmo", "cosmoscale"},
    6: {"cosmograd"},
    7: {"dsp", "dopt"},
    8: {"ci"},
    9: {"popt"},
    10: {"pbc"},
    11: {"recovery"},
    12: {"path", "drc"},
    13: {"ts", "irc"},
    14: {"cosmoopt"},
    15: {"pbcopt"},
    16: {"ciopt"},
}


class Area(NamedTuple):
    """One ordered scoring area with immutable reference counts and file digest."""

    id: int
    hidden: int
    visible: int
    sha256: str


def validate_order(areas: list[Area]) -> None:
    """Require all ten original areas, followed by supported workflows in order.

    Args:
        areas: Proposed release records in execution order.

    Raises:
        ValueError: An area is unsupported, missing, repeated or out of order.
    """
    ids = [a.id for a in areas]
    if ids != sorted(set(ids)) or not set(ids) <= AREA_KINDS.keys():
        raise ValueError("Unsupported or unordered PM7 area IDs")
    if ids[: len(BASE_COUNTS)] != list(range(1, len(BASE_COUNTS) + 1)):
        raise ValueError("Missing original PM7 areas")
    if tuple((a.hidden, a.visible) for a in areas[: len(BASE_COUNTS)]) != BASE_COUNTS:
        raise ValueError("Original area sizes changed")
    for a in areas:
        if any(type(v) is not int or v <= 0 for v in a[:3]):
            raise ValueError("Area IDs and counts must be positive integers")


def inspect_area(root: Path, area_id: int, hidden: int, visible: int) -> Area:
    """Check the two splits and fingerprint every named input and expected output.

    Args:
        root: Private reference root containing step directories.
        area_id: Stable area number, independent of the release order.
        hidden: Required count of hidden jobs.
        visible: Required count of public jobs.

    Returns:
        The area with a digest over sorted paths and SHA-256 file hashes.

    Raises:
        ValueError: The reference set is malformed or incomplete.
    """
    base = root / f"step{area_id}"
    digest = hashlib.sha256()
    for split, count in (("hidden", hidden), ("visible", visible)):
        cases = sorted((base / split).iterdir())
        if len(cases) != count:
            raise ValueError(
                f"{base.name} {split}: found {len(cases)} jobs, expected {count}"
            )
        for case in cases:
            if not case.is_dir() or case.is_symlink():
                raise ValueError(f"Invalid reference directory {case}")
            data = json.loads((case / f"{case.name}.json").read_bytes())
            if data["kind"] not in AREA_KINDS[area_id]:
                raise ValueError(f"Incorrect reference kind in {case}")
            header = (case / f"{case.name}.mop").read_text().splitlines()[0]
            if (
                re.search(r"(?i)\bGEO_DAT\s*=", header)
                and not (case / f"{case.name}.pdb").is_file()
            ):
                raise ValueError(f"Missing PDB input in {case}")
            for path in sorted(case.iterdir()):
                if (
                    path.is_symlink()
                    or not path.is_file()
                    or path.stem != case.name
                    or path.suffix not in {".mop", ".pdb", ".json", ".aux"}
                ):
                    raise ValueError(f"Unexpected reference member {path}")
                digest.update(path.relative_to(base).as_posix().encode() + b"\0")
                digest.update(hashlib.sha256(path.read_bytes()).digest())
    return Area(area_id, hidden, visible, digest.hexdigest())


def load_release(manifest: Path, root: Path) -> list[Area]:
    """Verify the frozen release and return the only areas eligible for grading.

    Args:
        manifest: Trusted JSON list of area records.
        root: Private corpus to check against those records.

    Returns:
        Ordered grading areas after all checks pass.

    Raises:
        ValueError: The manifest or any constituent reference is inconsistent.
    """
    areas = [Area(**record) for record in json.loads(manifest.read_bytes())]
    validate_order(areas)
    for area in areas:
        if inspect_area(root, area.id, area.hidden, area.visible) != area:
            raise ValueError(f"Reference digest mismatch in step{area.id}")
    return areas
