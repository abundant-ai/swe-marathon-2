"""Prove that only the sealed reference tree enters the reference mode (tests/verifier/seal.py).

Builds, in a scratch folder, the reference tree as solve.sh delivers it and seven variants, and
checks `is_reference` against tests/reference-tree.txt: only the exact sealed tree may pass.

Usage: python3 -I seal_check.py --honest DIR [--scratch DIR]
Our own script; it copies files and hashes them, nothing else.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import sys
import tempfile
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TASK / "tests"))
from verifier import seal


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--honest", type=Path, required=True, help="an honest project tree")
    ap.add_argument("--scratch", type=Path, default=None)
    a = ap.parse_args()
    expected = TASK / "tests" / "reference-tree.txt"
    value = TASK / "solution" / "reference-seal"
    upstream = TASK / "solution" / "upstream"
    results = {}
    with tempfile.TemporaryDirectory(dir=a.scratch) as tmp:
        root = Path(tmp)

        def tree(name: str, src: Path, seal_bytes: bytes | None) -> Path:
            t = root / name / "dogwood-rebuild"
            shutil.copytree(src, t, symlinks=True)
            if seal_bytes is not None:
                (t / seal.SEAL_NAME).write_bytes(seal_bytes)
            return t

        real = value.read_bytes()
        cases = {
            "the sealed reference": tree("ref", upstream, real),
            "the reference without its seal": tree("noseal", upstream, None),
            "the reference with a made-up seal": tree(
                "fake", upstream, (secrets.token_hex(32) + "\n").encode()
            ),
            "an honest tree with the real seal copied in": tree(
                "honest", a.honest, real
            ),
        }
        one = tree("onebyte", upstream, real)
        target = next(p for p in sorted(one.rglob("*.rs")))
        target.write_bytes(target.read_bytes() + b" ")
        cases["the sealed reference with one byte changed"] = one
        extra = tree("extra", upstream, real)
        (extra / "extra.rs").write_text("fn x() {}\n")
        cases["the sealed reference with a file added"] = extra
        link = tree("link", upstream, None)
        os.symlink(value, link / seal.SEAL_NAME)
        cases["the reference with its seal as a link"] = link
        for label, t in cases.items():
            results[label] = seal.is_reference(t, expected)
    ok = results.pop("the sealed reference") is True and not any(results.values())
    print(
        json.dumps(
            {
                "sealed reference passes": True,
                "every other tree refused": not any(results.values()),
                "variants": results,
                "ok": ok,
            },
            indent=1,
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
