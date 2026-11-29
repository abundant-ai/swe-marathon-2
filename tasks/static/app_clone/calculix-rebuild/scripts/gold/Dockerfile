# Gold CalculiX 2.24 (ccx solver + cgx pre/post-processor), built from the official tarballs.
# Feasibility probe now; later the base of the task's gold image.
#
#   PROFILE=OFF  ccx static (-static, root-owned 0711 lockdown as proj-rebuild), cgx dynamic
#   PROFILE=ON   both built with --coverage for gcov measurements (dynamic, not for lockdown)
#
# Dependencies are pinned and built from source so the solver is single-threaded-BLAS and
# deterministic: reference LAPACK/BLAS 3.12.1, arpack-ng 3.9.1, SPOOLES 2.2 + CalculiX's patch.
FROM debian:trixie
ARG PROFILE=OFF
ARG JOBS=8
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential gfortran cmake curl file ca-certificates bzip2 perl python3 \
      libgl-dev libglu1-mesa-dev libx11-dev libxi-dev libxmu-dev libxext-dev libxt-dev \
      libgl1-mesa-dri xvfb xterm xdotool x11-utils imagemagick gcovr \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /dl
# Official CalculiX 2.24 sources (sha256 pinned; downloaded 2026-11-27 from www.dhondt.de)
# LAPACK and arpack-ng come from GitHub release archives (dependencies, no git history), hence provenance-okay.
RUN curl -fsSLO http://www.dhondt.de/ccx_2.24.src.tar.bz2 \
 && curl -fsSLO http://www.dhondt.de/ccx_2.24.test.tar.bz2 \
 && curl -fsSLO http://www.dhondt.de/ccx_2.24.SPOOLEScorrection.tar.bz2 \
 && curl -fsSLO http://www.dhondt.de/cgx_2.24.all.tar.bz2 \
 && curl -fsSLO http://www.dhondt.de/cgx_2.24.exa.tar.bz2 \
 && curl -fsSL -o spooles.2.2.tgz https://www.netlib.org/linalg/spooles/spooles.2.2.tgz \
 # provenance-okay
 && curl -fsSL -o lapack-3.12.1.tar.gz https://github.com/Reference-LAPACK/lapack/archive/refs/tags/v3.12.1.tar.gz \
 # provenance-okay
 && curl -fsSL -o arpack-ng-3.9.1.tar.gz https://github.com/opencollab/arpack-ng/archive/refs/tags/3.9.1.tar.gz \
 && printf '%s\n' \
  '99fb4f9b0ec19b100a914c3a097ea1e7f0c22f715b96338acc4a66b63306a2e2  ccx_2.24.src.tar.bz2' \
  '788bfafbfd2bf334af567b317decdd528129ecdcf7036a070cfd39076631531d  ccx_2.24.test.tar.bz2' \
  'be2ab25972ae95264ff6ab7fd16d7122179cfb867dc373f41bb1d63b98688b00  ccx_2.24.SPOOLEScorrection.tar.bz2' \
  'e93738ea1cf3a9bc7d2f98a597d8aea694370a8b660c9a68ed13b3d026d187fd  cgx_2.24.all.tar.bz2' \
  '62fa2c534bc5bf128e730b6f23713900be6a620b89445add555cb88c942c2101  cgx_2.24.exa.tar.bz2' \
  > SHA256SUMS && sha256sum -c SHA256SUMS && sha256sum spooles.2.2.tgz lapack-3.12.1.tar.gz arpack-ng-3.9.1.tar.gz

ENV COV_FLAGS_ON="--coverage" COV_FLAGS_OFF=""
WORKDIR /src
RUN tar xjf /dl/ccx_2.24.src.tar.bz2 && tar xjf /dl/ccx_2.24.test.tar.bz2 \
 && tar xjf /dl/cgx_2.24.all.tar.bz2 && tar xjf /dl/cgx_2.24.exa.tar.bz2 \
 && mkdir SPOOLES.2.2 && tar xzf /dl/spooles.2.2.tgz -C SPOOLES.2.2 \
 && tar xjf /dl/ccx_2.24.SPOOLEScorrection.tar.bz2 \
 && cp -r CalculiX/ccx_2.24/SPOOLES.2.2/. SPOOLES.2.2/ \
 && tar xzf /dl/lapack-3.12.1.tar.gz && tar xzf /dl/arpack-ng-3.9.1.tar.gz

# Reference BLAS + LAPACK (static)
RUN cmake -S lapack-3.12.1 -B /b/lapack -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DCMAKE_INSTALL_PREFIX=/opt/deps -DCMAKE_Fortran_FLAGS="-O2 -frecursive" \
 && cmake --build /b/lapack -j ${JOBS} && cmake --install /b/lapack
# ARPACK (static, no MPI)
RUN cmake -S arpack-ng-3.9.1 -B /b/arpack -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DMPI=OFF -DICB=OFF -DEXAMPLES=OFF -DTESTS=OFF -DCMAKE_INSTALL_PREFIX=/opt/deps \
      -DCMAKE_PREFIX_PATH=/opt/deps -DBLAS_LIBRARIES=/opt/deps/lib/libblas.a \
      -DLAPACK_LIBRARIES=/opt/deps/lib/liblapack.a \
 && cmake --build /b/arpack -j ${JOBS} && cmake --install /b/arpack
# SPOOLES (serial lib; makeGlobalLib references drawTree.c, which is draw.c)
RUN cd SPOOLES.2.2 && sed -i 's/drawTree.c/draw.c/' Tree/src/makeGlobalLib \
 && sed -i 's/^  CC = \/usr\/lang-4.0\/bin\/cc/  CC = gcc/; s/^  OPTLEVEL = -O$/  OPTLEVEL = -O2/' Make.inc \
 && sed -i 's/^# CC = gcc/  CC = gcc/' Make.inc \
 && make CC=gcc OPTLEVEL=-O2 CFLAGS="-O2 -fcommon -Wno-implicit-function-declaration -Wno-int-conversion -Wno-incompatible-pointer-types" lib \
 && ls -l spooles.a

# ccx
RUN set -e; cd CalculiX/ccx_2.24/src; COV=$( [ "$PROFILE" = ON ] && echo --coverage || true ); \
    STATIC=$( [ "$PROFILE" = ON ] || echo -static ); \
    make -j ${JOBS} -f Makefile ccx_2.24 \
      CFLAGS="-Wall -O2 -I /src/SPOOLES.2.2 -DARCH=\"Linux\" -DSPOOLES -DARPACK -DMATRIXSTORAGE -DNETWORKOUT -fopenmp $COV" \
      FFLAGS="-Wall -O2 -cpp -fopenmp $COV" \
      LIBS="/src/SPOOLES.2.2/spooles.a /opt/deps/lib/libarpack.a /opt/deps/lib/liblapack.a /opt/deps/lib/libblas.a -lpthread -lm -lc" \
      2>&1 | tail -5; \
    gfortran -O2 $STATIC -fopenmp $COV -o ccx_2.24 ccx_2.24.o ccx_2.24.a \
      /src/SPOOLES.2.2/spooles.a /opt/deps/lib/libarpack.a /opt/deps/lib/liblapack.a /opt/deps/lib/libblas.a -lpthread -lm; \
    install -D -m 0755 ccx_2.24 /opt/calculix/bin/ccx; file /opt/calculix/bin/ccx

# cgx (GLUT 3.5 and libSNL are bundled)
RUN set -e; cd CalculiX/cgx_2.24/src; COV=$( [ "$PROFILE" = ON ] && echo --coverage || true ); \
    sed -i "s|^CFLAGS = -O2|CFLAGS = $COV -O2|; s|-L/usr/lib64 -lGL -lGLU|$COV -lGL -lGLU|" Makefile; \
    make -j ${JOBS} 2>&1 | grep -iE "error|warning: implicit" | head -20 || true; \
    install -D -m 0755 cgx /opt/calculix/bin/cgx; file /opt/calculix/bin/cgx

ENV PATH=/opt/calculix/bin:$PATH OMP_NUM_THREADS=1
WORKDIR /work
