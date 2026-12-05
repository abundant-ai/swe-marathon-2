# Gold Gmsh 4.15.2, built with every module upstream's official binaries ship: OpenCASCADE 7.8
# (official builds use OCC 7.8 and FLTK 1.3), FLTK 1.3 GUI, MED, CGNS, Cairo, Mmg and all the
# bundled contrib (HXT, Netgen, Blossom, Bamg, ALGLIB, METIS, ...). PETSc/SLEPc are left out
# (official binaries don't link them; MPI-built).
#
# Build context must hold src/gmsh-gmsh_4_15_2.tar.gz (GitLab tag archive: the release tarball
# has no benchmarks/) and src/mmg-5.8.0.tar.gz (GitHub release archive). Both sha256-pinned.
#
#   PROFILE=OFF  /opt/gmsh: static gmsh executable + libgmsh.so and gmsh.py for the API;
#                /opt/gold: gmsh-api-server (gold linked in) + python/gmsh.py that talks to it
#   PROFILE=ON   also /opt/gmsh-cov: dynamic build with --coverage, build tree kept in /b/cov
FROM debian:trixie
ARG PROFILE=OFF
ARG JOBS=8
ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential cmake curl file ca-certificates python3 python3-numpy \
      libocct-foundation-dev libocct-modeling-data-dev libocct-modeling-algorithms-dev \
      libocct-ocaf-dev libocct-data-exchange-dev libocct-visualization-dev \
      libfltk1.3-dev libcairo2-dev libcgns-dev libmedc-dev libhdf5-dev libgmp-dev \
      libjpeg-dev libpng-dev zlib1g-dev libgl-dev libglu1-mesa-dev libgl1-mesa-dri \
      xvfb xdotool x11-utils imagemagick gcovr procps \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY src/ /dl/
COPY api_rpc/ /build/api_rpc/
RUN cd /dl && printf '%s\n' \
  '19e2a736149aef51682a2a51c8625c584d45f1fa4736f3caec79d39a3a0cd95a  gmsh-gmsh_4_15_2.tar.gz' \
  '686eaab84de79c072f3aedf26cd11ced44c84b435d51ce34e016ad203172922f  mmg-5.8.0.tar.gz' \
  > SHA256SUMS && sha256sum -c SHA256SUMS \
 && tar xzf /dl/gmsh-gmsh_4_15_2.tar.gz -C /src && mv /src/gmsh-gmsh_4_15_2 /src/gmsh \
 && tar xzf /dl/mmg-5.8.0.tar.gz -C /src

# Mmg 5.8.0 (static library, no Scotch/Elas/VTK)
RUN cmake -S /src/mmg-5.8.0 -B /b/mmg -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DLIBMMG_STATIC=ON -DLIBMMG_SHARED=OFF -DUSE_SCOTCH=OFF -DUSE_ELAS=OFF -DUSE_VTK=OFF \
      -DBUILD_TESTING=OFF -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DCMAKE_INSTALL_PREFIX=/opt/deps \
 && cmake --build /b/mmg -j ${JOBS} && cmake --install /b/mmg && ls /opt/deps/lib /opt/deps/include

ENV GMSH_OPTS="-DENABLE_OCC=ON -DENABLE_OCC_CAF=ON -DENABLE_FLTK=ON -DENABLE_MED=ON \
 -DENABLE_CGNS=ON -DENABLE_CAIRO=ON -DENABLE_MMG=ON -DENABLE_OPENMP=ON -DENABLE_PETSC=OFF \
 -DENABLE_SLEPC=OFF -DENABLE_MUMPS=OFF -DENABLE_TESTS=OFF -DGMSH_RELEASE=1 -DCMAKE_PREFIX_PATH=/opt/deps"

# Release gold: static gmsh executable, shared lib + gmsh.py for the API
RUN cmake -S /src/gmsh -B /b/rel -DCMAKE_BUILD_TYPE=Release $GMSH_OPTS \
      -DENABLE_BUILD_SHARED=ON -DENABLE_BUILD_DYNAMIC=OFF -DCMAKE_INSTALL_PREFIX=/opt/gmsh \
      > /opt/gmsh-cmake.log 2>&1 || { tail -60 /opt/gmsh-cmake.log; exit 1; }; \
    { grep -iE 'found|configured|disabled|not found' /opt/gmsh-cmake.log || true; } \
 && cmake --build /b/rel -j ${JOBS} 2>&1 | tail -3 && cmake --install /b/rel >/dev/null \
 && bash /build/api_rpc/build_server.sh /src/gmsh /b/rel /opt/gold \
 && rm -rf /b/rel && /opt/gmsh/bin/gmsh -info 2>&1 | tee /opt/gmsh-info.txt

# Coverage build (dynamic, so the executable and the Python API share one set of .gcda files)
RUN if [ "$PROFILE" = ON ]; then \
      cmake -S /src/gmsh -B /b/cov -DCMAKE_BUILD_TYPE=None $GMSH_OPTS \
        -DCMAKE_CXX_FLAGS="-O1 --coverage" -DCMAKE_C_FLAGS="-O1 --coverage" \
        -DCMAKE_EXE_LINKER_FLAGS=--coverage -DCMAKE_SHARED_LINKER_FLAGS=--coverage \
        -DENABLE_BUILD_SHARED=ON -DENABLE_BUILD_DYNAMIC=ON -DCMAKE_INSTALL_PREFIX=/opt/gmsh-cov >/dev/null \
   && cmake --build /b/cov -j ${JOBS} 2>&1 | tail -3 && cmake --install /b/cov >/dev/null \
   && find /b/cov -name '*.gcda' -delete; fi
