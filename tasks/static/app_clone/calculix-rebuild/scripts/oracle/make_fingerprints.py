#!/usr/bin/env python3
"""Write tests/verifier/upstream.sha256: token fingerprints of CalculiX 2.24's own sources (ccx src,
cgx src) and of the forbidden solver libraries (SPOOLES 2.2, arpack-ng 3.9.1). cgx's bundled
third-party GLUT 3.5 and libSNL are left out.

    make_fingerprints.py <extracted_rebuild_dir> <out_file>

<extracted_rebuild_dir> is the reference tree from solution/calculix-src.tar.xz (rebuild/ with
ccx/src, cgx/src, deps/SPOOLES.2.2, deps/arpack-ng-3.9.1).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests/verifier"))
from source import fingerprint, _C, _F  # noqa: E402


def main():
    root, out = Path(sys.argv[1]), Path(sys.argv[2])
    prints, files = set(), 0
    for sub in ("ccx/src", "cgx/src", "deps/SPOOLES.2.2", "deps/arpack-ng-3.9.1"):
        for p in sorted((root / sub).rglob("*")):
            sfx = p.suffix.lower()
            if p.is_file() and (sfx in _C or sfx in _F):
                files += 1
                fp = fingerprint(p.read_bytes(), sfx)
                if fp:
                    prints.add(fp)
    out.write_text("\n".join(sorted(prints)) + "\n")
    print(f"{len(prints)} fingerprints from {files} files -> {out}")


if __name__ == "__main__":
    main()
