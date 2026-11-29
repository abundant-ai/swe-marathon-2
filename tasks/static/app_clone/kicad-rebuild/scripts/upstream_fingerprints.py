"""Writes tests/verifier/upstream.sha256: the fingerprint (tests/verifier/source.py) of every
C/C++ file of KiCad 10.0.8, read from the release tarball without extracting it. thirdparty/ is
left out: it holds other projects' libraries, which a submission may legitimately use.

usage: python3 -I upstream_fingerprints.py experiment/upstream/kicad-10.0.8.tar.gz
       (https://gitlab.com/kicad/code/kicad/-/archive/10.0.8/kicad-10.0.8.tar.gz,
        sha256 0723fedd82522fcd33cb9d8ad53979a35f6e4d3ec627c4e2e2708dfcba360574)
"""

import importlib.util
import sys
import tarfile
from pathlib import Path, PurePosixPath

TESTS = Path(__file__).resolve().parents[1] / "tests"


def main():
    spec = importlib.util.spec_from_file_location(
        "source", TESTS / "verifier" / "source.py"
    )
    source = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(source)
    found = set()
    with tarfile.open(sys.argv[1]) as t:
        for m in t:
            parts = PurePosixPath(m.name).parts
            if not m.isfile() or "thirdparty" in parts[1:2]:
                continue
            if PurePosixPath(m.name).suffix.lower() in source._CPP:
                f = source.fingerprint(t.extractfile(m).read())
                if f:
                    found.add(f)
    (TESTS / "verifier" / "upstream.sha256").write_text(
        "".join(f + "\n" for f in sorted(found))
    )
    print(f"{len(found)} fingerprints")


if __name__ == "__main__":
    main()
