#!/usr/bin/env python3
"""Generate tests/verifier/upstream.sha256 from babl, GEGL, and GIMP source tarballs."""

from __future__ import annotations

import importlib.util
import sys
import tarfile
from pathlib import Path, PurePosixPath

TASK = Path(__file__).resolve().parents[1]
SOURCE_PY = TASK / "tests" / "verifier" / "source.py"
OUT = TASK / "tests" / "verifier" / "upstream.sha256"


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("usage: make_fingerprints.py TARBALL [TARBALL ...]")
    spec = importlib.util.spec_from_file_location("gimp_source_mod", SOURCE_PY)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    found: set[str] = set()
    for tarball in sys.argv[1:]:
        count = 0
        with tarfile.open(tarball, "r:*") as tf:
            for m in tf:
                if not m.isfile():
                    continue
                if PurePosixPath(m.name).suffix.lower() not in mod._CPP:
                    continue
                ef = tf.extractfile(m)
                if ef is None:
                    continue
                fp = mod.fingerprint(ef.read())
                if fp:
                    found.add(fp)
                    count += 1
        print(f"{Path(tarball).name}: {count} fingerprints")
    OUT.write_text("".join(f + "\n" for f in sorted(found)), encoding="utf-8")
    print(f"wrote {len(found)} unique fingerprints to {OUT}")


if __name__ == "__main__":
    main()
