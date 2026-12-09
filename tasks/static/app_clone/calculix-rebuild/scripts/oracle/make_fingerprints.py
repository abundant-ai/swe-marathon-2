#!/usr/bin/env python3
"""Write tests/verifier/upstream.winnow.xz: winnowed k-gram fingerprints (see tests/verifier/source.py)
of CalculiX 2.24's own sources (ccx src, cgx src) and of the forbidden solver libraries (SPOOLES 2.2,
arpack-ng 3.9.1).

    make_fingerprints.py <upstream-sources.tar.xz> <lapack-3.12.1.tar.gz> <out_file>

<upstream-sources.tar.xz> is solution/upstream-sources.tar.xz. Left out: cgx's bundled third-party
GLUT 3.5 and libSNL (not under the fingerprinted folders), and ccx's copies of SLATEC/FFTPACK
routines (files that name SLATEC) and the other third-party files listed in THIRD_PARTY. <lapack-3.12.1.tar.gz> is reference LAPACK with BLAS, CBLAS and
LAPACKE (github.com/Reference-LAPACK/lapack v3.12.1, sha256 2ca6407a...0422, the archive the gold
build uses): a fingerprint that occurs anywhere in it is dropped, since a submission may use and
vendor BLAS/LAPACK. Takes a few minutes.
"""
import io
import json
import lzma
import sys
import tarfile
import time
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests/verifier"))
import source  # noqa: E402

FOLDERS = ("ccx/src/", "cgx/src/", "deps/SPOOLES.2.2/", "deps/arpack-ng-3.9.1/")
# Third-party files bundled in those folders (also found verbatim in unrelated projects, e.g. gmsh):
# SGI's trackball and the X Window Dump header in cgx, NIST's Harwell-Boeing reader in SPOOLES.
THIRD_PARTY = {"cgx/src/trackball.c", "cgx/src/trackball.h", "cgx/src/xwd.h",
               "deps/SPOOLES.2.2/Utilities/src/iohb.c", "deps/SPOOLES.2.2/Utilities/iohb.h"}


def lang_of(name: str) -> str | None:
    sfx = Path(name).suffix.lower()
    return "f" if sfx in source._F else "c" if sfx in source._C else None


def members(tar_path: str):
    with tarfile.open(tar_path) as tar:
        for m in tar:
            if m.isfile() and lang_of(m.name):
                yield m.name.removeprefix("./"), tar.extractfile(m).read()


def main():
    up_tar, generic_tar, out = sys.argv[1:4]
    t0 = time.time()
    files, prints = [], {}
    skipped = []
    for name, data in members(up_tar):
        if not name.startswith(FOLDERS):
            continue
        if name in THIRD_PARTY or name.startswith("ccx/src/") and b"SLATEC" in data:
            skipped.append(name)
            continue
        fps = source.winnow(io.BytesIO(data), lang_of(name))
        if fps:
            prints[len(files)] = fps
            files.append(name)
    total = sum(map(len, prints.values()))
    print(f"{len(files)} upstream files, {total} fingerprints ({time.time() - t0:.0f} s); "
          f"third-party files left out: {len(skipped)}", flush=True)

    every = set().union(*prints.values())
    generic = set()
    for name, data in members(generic_tar):
        for hs, _ in source.kgram_hashes(source._tokens(io.BytesIO(data), lang_of(name))):
            generic.update(h for h in hs if h in every)
    print(f"{len(generic)} fingerprints also in reference BLAS/LAPACK: dropped ({time.time() - t0:.0f} s)")

    pairs, sizes = [], []
    for fi, name in enumerate(files):
        keep = prints[fi] - generic
        sizes.append([name, len(keep)])
        pairs += [(h, fi) for h in keep]
    pairs.sort()
    hs = array("Q", (h for h, _ in pairs))
    fs = array("H", (fi for _, fi in pairs))
    if sys.byteorder != "little":
        hs.byteswap()
        fs.byteswap()
    meta = {"k": source.K, "w": source.W, "min_words": source.MIN_WORDS, "count": len(pairs), "files": sizes}
    blob = json.dumps(meta, separators=(",", ":")).encode() + b"\n" + hs.tobytes() + fs.tobytes()
    Path(out).write_bytes(lzma.compress(blob, preset=9 | lzma.PRESET_EXTREME))
    print(f"{len(pairs)} fingerprints of {len(files)} files -> {out} ({Path(out).stat().st_size} bytes, "
          f"{time.time() - t0:.0f} s)")


if __name__ == "__main__":
    main()
