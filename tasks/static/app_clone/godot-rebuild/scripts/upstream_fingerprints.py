#!/usr/bin/env python3
"""Generate SHA-256 token fingerprints for Godot 4.8-stable first-party C/C++ source files.

Usage:
    python3 scripts/upstream_fingerprints.py --tarball experiment/src/godot-4.8-stable.tar.gz \
        --out tests/verifier/upstream.sha256
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import re
import tarfile

_C_EXTS = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inl"}
_CTOK = re.compile(
    rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]',
    re.DOTALL,
)
_FIRST_PARTY_PREFIXES = (
    "core/",
    "servers/",
    "scene/",
    "editor/",
    "main/",
    "modules/",
    "platform/linuxbsd/",
    "drivers/",
)


def fingerprint(source: bytes) -> str | None:
    """SHA-256 of a C/C++ file's comment-stripped token stream; None if < 256 tokens."""
    source = source.replace(b"\0", b"")
    tokens = [t for t in _CTOK.findall(source) if not t.startswith((b"//", b"/*"))]
    if len(tokens) < 256:
        return None
    return hashlib.sha256(b"\0".join(tokens)).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tarball", required=True, type=pathlib.Path)
    ap.add_argument("--out", required=True, type=pathlib.Path)
    args = ap.parse_args()

    digests: set[str] = set()
    scanned = 0
    with tarfile.open(args.tarball, "r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            parts = pathlib.PurePosixPath(m.name).parts
            if len(parts) < 2:
                continue
            rel = "/".join(parts[1:])
            if not rel.startswith(_FIRST_PARTY_PREFIXES):
                continue
            if "/tests/" in f"/{rel}":
                continue
            if pathlib.PurePosixPath(rel).suffix.lower() not in _C_EXTS:
                continue
            f = tf.extractfile(m)
            if f is None:
                continue
            scanned += 1
            fp = fingerprint(f.read())
            if fp is not None:
                digests.add(fp)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(sorted(digests)) + "\n")
    print(f"Scanned {scanned} first-party C/C++ files -> {len(digests)} unique fingerprints in {args.out}")


if __name__ == "__main__":
    main()
