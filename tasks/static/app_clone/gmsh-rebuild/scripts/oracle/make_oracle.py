#!/usr/bin/env python3
"""Build the reference solution and the verifier's source fingerprints.

  make_oracle.py <gmsh-gmsh_4_15_2.tar.gz>     (the GitLab tag archive the Dockerfiles pin)

Writes
  solution/upstream-sources.tar.xz   Gmsh 4.15.2's own source tree (everything but benchmarks/,
                                     which stays private), packed with fixed owners, modes and times
  solution/rebuild/compile.sh        the reference build (CMake, the image's system libraries and
                                     /opt/deps Mmg), building bin/gmsh and lib/libgmsh.so.4.15
  solution/rebuild/.reference-key    a random key; tests/verifier/reference.sha256 holds its digest
                                     and exempts this tree from the copy and library checks
  tests/verifier/upstream.sha256     token fingerprints of src/ and contrib/ (Eigen excepted, as an
                                     allowed library)
"""
import hashlib, io, os, secrets, sys, tarfile
from pathlib import Path

TASK = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TASK / "tests/verifier"))
from source import fingerprint, _C, _F  # noqa: E402

COMPILE = r'''#!/bin/bash
# Reference build of Gmsh 4.15.2 (the task's oracle): upstream's CMake build with every module the
# installed Gmsh has, against the system libraries and Mmg in /opt/deps.
set -euo pipefail
cd "$(dirname "$0")"; R=$PWD; J=$(nproc)
cmake -S gmsh -B build -DCMAKE_BUILD_TYPE=Release \
  -DENABLE_OCC=ON -DENABLE_OCC_CAF=ON -DENABLE_FLTK=ON -DENABLE_MED=ON -DENABLE_CGNS=ON \
  -DENABLE_CAIRO=ON -DENABLE_MMG=ON -DENABLE_OPENMP=ON -DENABLE_PETSC=OFF -DENABLE_SLEPC=OFF \
  -DENABLE_MUMPS=OFF -DENABLE_TESTS=OFF -DGMSH_RELEASE=1 -DCMAKE_PREFIX_PATH=/opt/deps \
  -DENABLE_BUILD_SHARED=ON -DENABLE_BUILD_DYNAMIC=OFF > build.log 2>&1 || { tail -40 build.log; exit 1; }
cmake --build build -j "$J" >> build.log 2>&1 || { tail -40 build.log; exit 1; }
mkdir -p bin lib
cp build/gmsh bin/gmsh
cp -L build/libgmsh.so.4.15 lib/libgmsh.so.4.15
cp gmsh/api/gmsh.py lib/gmsh.py
rm -rf build
ls -l bin lib
'''


def main():
    archive = Path(sys.argv[1])
    sol, ver = TASK / "solution", TASK / "tests/verifier"
    (sol / "rebuild").mkdir(parents=True, exist_ok=True)
    prints, nfiles = set(), 0
    buf = io.BytesIO()
    with tarfile.open(archive) as src, tarfile.open(fileobj=buf, mode="w") as out:
        for m in sorted(src.getmembers(), key=lambda m: m.name):
            rel = m.name.split("/", 1)[1] if "/" in m.name else ""
            if not rel or rel.startswith(("benchmarks/", ".git")) or rel == "benchmarks":
                continue
            data = src.extractfile(m).read() if m.isfile() else None
            if data is not None and rel.startswith(("src/", "contrib/")) and not rel.startswith("contrib/eigen/"):
                sfx = Path(rel).suffix.lower()
                if sfx in _C or sfx in _F:
                    nfiles += 1
                    fp = fingerprint(data, sfx)
                    if fp:
                        prints.add(fp)
            t = tarfile.TarInfo("gmsh/" + rel)
            t.mtime, t.uid, t.gid, t.uname, t.gname = 1795996800, 0, 0, "root", "root"
            if m.isdir():
                t.type, t.mode = tarfile.DIRTYPE, 0o755
                out.addfile(t)
            elif m.issym():
                t.type, t.linkname, t.mode = tarfile.SYMTYPE, m.linkname, 0o777
                out.addfile(t)
            elif m.isfile():
                t.size, t.mode = len(data), 0o755 if m.mode & 0o111 else 0o644
                out.addfile(t, io.BytesIO(data))
    import lzma
    (sol / "upstream-sources.tar.xz").write_bytes(lzma.compress(buf.getvalue(), preset=9 | lzma.PRESET_EXTREME))
    (sol / "rebuild/compile.sh").write_text(COMPILE)
    os.chmod(sol / "rebuild/compile.sh", 0o755)
    key = secrets.token_hex(32)
    (sol / "rebuild/.reference-key").write_text(key)
    (ver / "reference.sha256").write_text(hashlib.sha256(key.encode()).hexdigest() + "\n")
    (ver / "upstream.sha256").write_text("\n".join(sorted(prints)) + "\n")
    print(f"{len(prints)} fingerprints from {nfiles} files; "
          f"{(sol / 'upstream-sources.tar.xz').stat().st_size / 2**20:.1f} MB sources")


if __name__ == "__main__":
    main()
