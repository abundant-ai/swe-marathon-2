#!/usr/bin/env python3
"""Generate tests/verifier/upstream.sha256 from first-party OpenCode v2.6.6 source files.

Walks packages/*/src/** in an extracted OpenCode v2.6.6 source tree, computes the
same comment-stripped token-stream SHA-256 used by tests/verifier/source.py, and
writes sorted unique digests to tests/verifier/upstream.sha256.
"""
from __future__ import annotations

import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / "tests"))
from verifier.source import _SRC_EXTS, fingerprint  # noqa: E402


def build_fingerprints(src_root: Path, out_path: Path) -> int:
    """Hash all qualifying first-party OpenCode source files and write out_path."""
    hashes: set[str] = set()
    pkgs = src_root / "packages"
    if not pkgs.is_dir():
        raise FileNotFoundError(f"missing packages/ directory under {src_root}")
    for path in sorted(pkgs.rglob("*")):
        if not path.is_file() or "node_modules" in path.parts or "/test/" in path.as_posix():
            continue
        if path.suffix.lower() not in _SRC_EXTS:
            continue
        if "src" not in path.parts:
            continue
        digest = fingerprint(path.read_bytes())
        if digest:
            hashes.add(digest)
    out_path.write_text("\n".join(sorted(hashes)) + "\n", encoding="utf-8")
    return len(hashes)


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: upstream_fingerprints.py <opencode-2.6.6-src-dir> [out.sha256]", file=sys.stderr)
        return 2
    src_root = Path(sys.argv[1])
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else (TASK / "tests" / "verifier" / "upstream.sha256")
    n = build_fingerprints(src_root, out_path)
    print(f"Wrote {n} unique upstream token-stream fingerprints to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
