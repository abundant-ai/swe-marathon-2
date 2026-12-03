"""Merge per-stream reference results downloaded from Oddish.

Each reference trial measures one stream and writes development.json or
private.json holding that stream alone. This script merges the downloaded
files into experiment/references/, where scripts/prepare.py reads them.

    python scripts/collect_references.py experiment/oddish/v2
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    """Merge every downloaded result and print what is now measured."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Folder of downloaded files.")
    args = parser.parse_args()
    out = ROOT / "experiment" / "references"
    out.mkdir(parents=True, exist_ok=True)
    for panel in ("development", "private"):
        merged: dict[str, dict] = {}
        for path in sorted(args.folder.glob(f"*--{panel}.json")):
            if path.stat().st_size:
                merged.update(json.loads(path.read_text()))
        (out / f"{panel}.json").write_text(json.dumps(merged, indent=2) + "\n")
        print(panel, sorted(merged))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
