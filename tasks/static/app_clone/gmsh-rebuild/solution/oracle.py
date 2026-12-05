"""Oracle: Gmsh 4.15.2 built from its own sources, like any submission.

usage: oracle.py [TARGET]   (default /app/rebuild)

Everything it installs comes from this folder:
  rebuild/compile.sh       the build (CMake; the image's OpenCASCADE, FLTK, MED, CGNS, Cairo and
                           /opt/deps Mmg), as plain text
  rebuild/.reference-key   marks the tree as the reference (tests/verifier/reference.sha256)
  upstream-sources.tar.xz  the unmodified upstream sources the build uses (SOURCES.md)
The verifier runs compile.sh; nothing is built here.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class OracleContext:
    solution: Path   # this folder
    target: Path     # the submission folder the verifier builds (/app/rebuild)


def oracle(context: OracleContext) -> None:
    """Place compile.sh, the reference key and the upstream sources in the target folder.

    Raises:
        RuntimeError: a file of the reference is missing.
    """
    files = [context.solution / "rebuild/compile.sh", context.solution / "rebuild/.reference-key"]
    archive = context.solution / "upstream-sources.tar.xz"
    for f in [*files, archive]:
        if not f.is_file():
            raise RuntimeError(f"reference file missing: {f}")
    context.target.mkdir(parents=True, exist_ok=True)
    for f in files:
        shutil.copy2(f, context.target / f.name)
    subprocess.run(["tar", "-xJf", str(archive), "-C", str(context.target), "--no-same-owner"], check=True)
    print("\n".join(sorted(p.name for p in context.target.iterdir())))


if __name__ == "__main__":
    oracle(OracleContext(Path(__file__).resolve().parent,
                         Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/rebuild")))
