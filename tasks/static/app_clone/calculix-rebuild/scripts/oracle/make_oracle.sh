#!/bin/bash
# Builds solution/rebuild.tar.xz: CalculiX 2.24's own sources (ccx, cgx with its bundled GLUT
# 3.5 and libSNL), SPOOLES 2.2 with CalculiX's patch and arpack-ng 3.9.1, plus compile.sh, which
# builds /app/rebuild/bin/ccx and /app/rebuild/bin/cgx in the agent's environment (system
# BLAS/LAPACK). The reference solution may use SPOOLES and ARPACK; the agent may not. The tarball
# carries .reference-key, whose digest (tests/verifier/reference.sha256) exempts it from the
# verifier's copy and library checks.
#   scripts/oracle/make_oracle.sh <download_dir>   (the dir holding the tarballs, as in scripts/gold/Dockerfile)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
DL=${1:?download dir}
W=$(mktemp -d); R=$W/rebuild; mkdir -p "$R"
tar xjf "$DL/ccx_2.24.src.tar.bz2" -C "$W"; tar xjf "$DL/cgx_2.24.all.tar.bz2" -C "$W"
tar xjf "$DL/ccx_2.24.SPOOLEScorrection.tar.bz2" -C "$W"
mkdir -p "$R/ccx" "$R/cgx" "$R/deps/SPOOLES.2.2"
cp -a "$W/CalculiX/ccx_2.24/src" "$R/ccx/src"
cp -a "$W/CalculiX/cgx_2.24/src" "$R/cgx/src"; cp -a "$W/CalculiX/glut-3.5" "$R/glut-3.5"
cp -a "$W/CalculiX/libSNL" "$R/libSNL"   # cgx/src/Makefile expects ../../glut-3.5 and ../../libSNL
tar xzf "$DL/spooles.2.2.tgz" -C "$R/deps/SPOOLES.2.2"
cp -a "$W/CalculiX/ccx_2.24/SPOOLES.2.2/." "$R/deps/SPOOLES.2.2/"
tar xzf "$DL/arpack-ng-3.9.1.tar.gz" -C "$R/deps"
cat > "$R/compile.sh" <<'SH'
#!/bin/bash
# Reference build of CalculiX 2.24 (the task's oracle). Uses the system BLAS/LAPACK.
set -euo pipefail
cd "$(dirname "$0")"; R=$PWD; J=$(nproc)
mkdir -p bin build
( cd deps/SPOOLES.2.2 && sed -i 's/drawTree.c/draw.c/' Tree/src/makeGlobalLib \
  && make -s CC=gcc OPTLEVEL=-O2 CFLAGS="-O2 -fcommon -w -Wno-implicit-function-declaration -Wno-int-conversion -Wno-incompatible-pointer-types" lib >/dev/null )
cmake -S deps/arpack-ng-3.9.1 -B build/arpack -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
  -DMPI=OFF -DICB=OFF -DEXAMPLES=OFF -DTESTS=OFF -DCMAKE_INSTALL_PREFIX=$R/build/deps >/dev/null
cmake --build build/arpack -j $J >/dev/null && cmake --install build/arpack >/dev/null
( cd ccx/src && make -s -j $J -f Makefile ccx_2.24 \
    CFLAGS="-w -O2 -I $R/deps/SPOOLES.2.2 -DARCH=\"Linux\" -DSPOOLES -DARPACK -DMATRIXSTORAGE -DNETWORKOUT -fopenmp" \
    FFLAGS="-w -O2 -cpp -fopenmp" \
    LIBS="$R/deps/SPOOLES.2.2/spooles.a $R/build/deps/lib/libarpack.a -llapack -lblas -lpthread -lm -lc" >/dev/null 2>&1 \
  && cp ccx_2.24 $R/bin/ccx )
( cd cgx/src && make -s -j $J >/dev/null 2>&1 && cp cgx $R/bin/cgx )
ls -l bin
SH
chmod +x "$R/compile.sh"
head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$R/.reference-key"
mkdir -p "$task/solution" "$task/tests/verifier"
sha256sum "$R/.reference-key" | cut -d' ' -f1 > "$task/tests/verifier/reference.sha256"
# One tarball, packed in Linux (no macOS metadata) with world-readable modes and fixed owner and
# times: the oracle unpacks it as the agent's user.
rm -rf "$task/solution/rebuild" "$task/solution/calculix-src.tar.xz" "$task/solution/rebuild-deps.tar.xz"
docker run --rm -v "$R":/r:ro -v "$task/solution":/s calculix-gold:2.24 bash -c \
  'tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="2026-11-27 00:00Z" \
     --mode="u+rwX,go+rX,go-w" --exclude="._*" -C /r -cf - . | xz -9e -T0 > /s/rebuild.tar.xz'
cat > "$task/solution/solve.sh" <<'SH'
#!/bin/bash
# Oracle: CalculiX 2.24's own sources and the third-party libraries it builds on (SPOOLES 2.2,
# arpack-ng 3.9.1), packed in rebuild.tar.xz (world-readable modes, made by
# scripts/oracle/make_oracle.sh) and built by compile.sh like any submission.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
tar -xJf "$here/rebuild.tar.xz" -C /app/rebuild --no-same-owner
SH
chmod +x "$task/solution/solve.sh"
ls -la "$task/solution"; rm -rf "$W"
