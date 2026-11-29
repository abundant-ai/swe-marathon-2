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
