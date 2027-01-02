#!/usr/bin/env python3
"""Build the reference solution archive, reference key, and upstream source fingerprints.

Usage:
  make_oracle.py [--blender-tarball PATH] [--opensubdiv-tarball PATH]

If tarballs are omitted, downloads pinned Blender 4.3.2 and OpenSubdiv 3.6.0 archives into a
temporary directory, verifies their SHA-256 digests, applies the two Debian Trixie compatibility
patches (FFmpeg 7, Python 3.13), computes token fingerprints of Blender 4.3.2 source/, intern/,
scripts/, and forbidden extern/ (excluding allowed extern/Eigen3), and writes:

  solution/upstream-sources.tar.xz    Patched Blender 4.3.2 (minus tests/) + minimal OpenSubdiv 3.6.0
  solution/rebuild/.reference-key     Random secret key for reference exemption
  tests/verifier/reference.sha256     SHA-256 digest of .reference-key
  tests/verifier/upstream.sha256      Sorted token fingerprints for clean-room copy screening
"""
from __future__ import annotations

import argparse
import hashlib
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TASK = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TASK / "tests/verifier"))
from source import _C_EXT, _PY_EXT, fingerprint

BLENDER_URL = "https://download.blender.org/source/blender-4.3.2.tar.xz"
BLENDER_SHA256 = "c8d6ad4e32751431e0fafaf4f3184b70622297ab0b0c6e5a9fa134f72bd696d8"
OSD_URL = "https://github.com/PixarAnimationStudios/OpenSubdiv/archive/v3_6_0.tar.gz"
OSD_SHA256 = "bebfd61ab6657a4f4ff27845fb66a167d00395783bfbd253254d87447ed1d879"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _ensure_archive(given: Path | None, url: str, expected_sha: str, dest: Path) -> Path:
    path = given if given is not None else dest
    if given is None:
        print(f"Downloading {url} ...", flush=True)
        subprocess.run(["curl", "-fsSL", "-o", str(path), url], check=True)
    got = _sha256_file(path)
    if got != expected_sha:
        raise SystemExit(f"SHA-256 mismatch for {path}: got {got}, expected {expected_sha}")
    return path


def _compute_fingerprints(blender_dir: Path) -> tuple[set[str], int]:
    prints: set[str] = set()
    nfiles = 0
    for top in ("source", "intern", "scripts", "extern"):
        base = blender_dir / top
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p.is_symlink():
                continue
            rel = p.relative_to(blender_dir).as_posix()
            # Eigen3 is an allowed system math library (libeigen3-dev).
            if rel.startswith("extern/Eigen3/"):
                continue
            sfx = p.suffix.lower()
            if sfx not in _C_EXT and sfx not in _PY_EXT:
                continue
            nfiles += 1
            fp = fingerprint(p.read_bytes(), sfx)
            if fp:
                prints.add(fp)
    return prints, nfiles


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--blender-tarball", type=Path, default=None)
    ap.add_argument("--opensubdiv-tarball", type=Path, default=None)
    args = ap.parse_args()

    sol = TASK / "solution"
    ver = TASK / "tests/verifier"
    (sol / "rebuild").mkdir(parents=True, exist_ok=True)
    patches_dir = TASK / "scripts/gold/patches"

    with tempfile.TemporaryDirectory(prefix="blender_oracle_") as td:
        tdir = Path(td)
        b_arc = _ensure_archive(args.blender_tarball, BLENDER_URL, BLENDER_SHA256, tdir / "blender-4.3.2.tar.xz")
        o_arc = _ensure_archive(args.opensubdiv_tarball, OSD_URL, OSD_SHA256, tdir / "OpenSubdiv-v3_6_0.tar.gz")

        stage = tdir / "stage"
        stage.mkdir()
        print("Extracting Blender 4.3.2 ...", flush=True)
        subprocess.run(["tar", "-xf", str(b_arc), "-C", str(stage)], check=True)
        b_dir = stage / "blender-4.3.2"

        # Compute upstream fingerprints BEFORE patching/stripping tests so clean-room screening
        # covers exact upstream source/, intern/, scripts/, and forbidden extern/.
        print("Computing upstream token fingerprints ...", flush=True)
        prints, nfiles = _compute_fingerprints(b_dir)

        # Apply the two Debian Trixie compatibility patches (FFmpeg 7, Python 3.13)
        for pfile in sorted(patches_dir.glob("*.patch")):
            print(f"Applying {pfile.name} ...", flush=True)
            with pfile.open("rb") as pf:
                subprocess.run(["patch", "-d", str(b_dir), "-p1"], stdin=pf, check=True)

        # Keep private test suites out of the oracle source bundle
        shutil.rmtree(b_dir / "tests", ignore_errors=True)

        # Extract OpenSubdiv 3.6.0 and drop examples/tutorials/documentation (keep regression/ for CMake)
        print("Extracting minimal OpenSubdiv 3.6.0 ...", flush=True)
        subprocess.run(["tar", "-xzf", str(o_arc), "-C", str(stage)], check=True)
        o_dir = stage / "opensubdiv-3.6.0"
        (stage / "OpenSubdiv-3_6_0").rename(o_dir)
        for drop in ("examples", "tutorials", "documentation", ".github"):
            shutil.rmtree(o_dir / drop, ignore_errors=True)

        # Clean repacking with xz -6 (suppress macOS AppleDouble / xattr metadata)
        out_arc = sol / "upstream-sources.tar.xz"
        print(f"Packing {out_arc} ...", flush=True)
        tar_cmd = [
            "tar",
            "-C",
            str(stage),
            "-cJf",
            str(out_arc),
            "blender-4.3.2",
            "opensubdiv-3.6.0",
        ]
        env = {**os.environ, "XZ_OPT": "-6 -T0", "COPYFILE_DISABLE": "1"}
        subprocess.run(tar_cmd, check=True, env=env)

    key = secrets.token_hex(32)
    (sol / "rebuild/.reference-key").write_text(key, encoding="utf-8")
    (ver / "reference.sha256").write_text(hashlib.sha256(key.encode()).hexdigest() + "\n", encoding="utf-8")
    (ver / "upstream.sha256").write_text("\n".join(sorted(prints)) + "\n", encoding="utf-8")
    size_mb = (sol / "upstream-sources.tar.xz").stat().st_size / (1024 * 1024)
    print(f"Done: {len(prints)} fingerprints from {nfiles} files; {size_mb:.1f} MiB in {out_arc}")


if __name__ == "__main__":
    main()
