#!/usr/bin/env python3
"""Generate upstream.sha256 token fingerprints for SolidCraft v0.77.0 first-party .rs files."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK_ROOT = HERE.parent
sys.path.insert(0, str(TASK_ROOT / "tests"))

from verifier.source import fingerprint


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--solidcraft-src", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    hashes: set[str] = set()
    scanned = 0
    for top in ("crates", "solidcore", "apps"):
        root = args.solidcraft_src / top
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*.rs")):
            parts = p.relative_to(args.solidcraft_src).parts
            if any(x in parts for x in ("tests", "benches", "goldens", "examples")):
                continue
            if p.name.endswith(("_test.rs", "_tests.rs")):
                continue
            scanned += 1
            fp = fingerprint(p.read_bytes())
            if fp is not None:
                hashes.add(fp)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(sorted(hashes)) + "\n", encoding="utf-8")
    print(f"Fingerprinted {len(hashes)} unique files (scanned {scanned} first-party .rs files) -> {args.out}")


if __name__ == "__main__":
    main()
