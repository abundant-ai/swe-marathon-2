# Agent image for gmsh-rebuild: execute-only Gmsh 4.15.2 (`gmsh`, root:gold 2711) and its Python API
# (stock gmsh.py talking to gmsh-api-server, root:gold 2711, which holds the gold library), the
# reference manual (HTML and text), tutorials and examples, the API interface files (gmshc.h,
# gmsh.py) in /app/api, the system libraries Gmsh links (OpenCASCADE 7.8, FLTK 1.3, OpenGL/GLU,
# Cairo, HDF5/MED/CGNS, GMP, image libraries) with headers, Mmg 5.8 in /opt/deps, Eigen,
# BLAS/LAPACK, Xvfb/xdotool/ImageMagick and C/C++/Fortran/Python/Rust toolchains.

# ---------------------------------------------------------------- gold build (not in final image)
# Keep this stage identical to the one in tests/Dockerfile.
FROM debian:trixie AS gold
ARG JOBS=8
ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
      build-essential cmake curl file ca-certificates python3 texinfo \
      libocct-foundation-dev libocct-modeling-data-dev libocct-modeling-algorithms-dev \
      libocct-ocaf-dev libocct-data-exchange-dev libocct-visualization-dev \
      libfltk1.3-dev libcairo2-dev libcgns-dev libmedc-dev libhdf5-dev libgmp-dev \
      libjpeg-dev libpng-dev zlib1g-dev libgl-dev libglu1-mesa-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /dl
# Gmsh 4.15.2: the GitLab tag archive (the release tarball has no benchmarks/); Mmg 5.8.0: the
# GitHub release archive. Both sha256-pinned (downloaded and checked 2026-11-30). A copy of the
# Gmsh archive in src/ (scripts/package.sh puts it there) is used in place of the download, so
# the build does not depend on gitlab.onelab.info answering; the checksum is checked either way.
COPY src/ /dl/
RUN { [ -s gmsh-gmsh_4_15_2.tar.gz ] || curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 -o gmsh-gmsh_4_15_2.tar.gz \
 # provenance-okay
      https://gitlab.onelab.info/gmsh/gmsh/-/archive/gmsh_4_15_2/gmsh-gmsh_4_15_2.tar.gz ; } \
 # provenance-okay
 && curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 -o mmg-5.8.0.tar.gz https://github.com/MmgTools/mmg/archive/refs/tags/v5.8.0.tar.gz \
 && printf '%s\n' \
  '19e2a736149aef51682a2a51c8625c584d45f1fa4736f3caec79d39a3a0cd95a  gmsh-gmsh_4_15_2.tar.gz' \
  '686eaab84de79c072f3aedf26cd11ced44c84b435d51ce34e016ad203172922f  mmg-5.8.0.tar.gz' \
  > SHA256SUMS && sha256sum -c SHA256SUMS \
 && mkdir -p /src && tar xzf gmsh-gmsh_4_15_2.tar.gz -C /src && mv /src/gmsh-gmsh_4_15_2 /src/gmsh \
 && tar xzf mmg-5.8.0.tar.gz -C /src
# Mmg 5.8.0 (static library, no Scotch/Elas/VTK); installed in /opt/deps
RUN cmake -S /src/mmg-5.8.0 -B /b/mmg -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DLIBMMG_STATIC=ON -DLIBMMG_SHARED=OFF -DUSE_SCOTCH=OFF -DUSE_ELAS=OFF -DUSE_VTK=OFF \
      -DBUILD_TESTING=OFF -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DCMAKE_INSTALL_PREFIX=/opt/deps >/dev/null \
 && cmake --build /b/mmg -j ${JOBS} >/dev/null && cmake --install /b/mmg >/dev/null && rm -rf /b/mmg
# Every module upstream's official binaries ship (OCC, FLTK, MED, CGNS, Cairo, Mmg, all contrib);
# PETSc/SLEPc/MUMPS off as in the official builds. Static gmsh executable; libgmsh.so for the API.
RUN cmake -S /src/gmsh -B /b/rel -DCMAKE_BUILD_TYPE=Release \
      -DENABLE_OCC=ON -DENABLE_OCC_CAF=ON -DENABLE_FLTK=ON -DENABLE_MED=ON -DENABLE_CGNS=ON \
      -DENABLE_CAIRO=ON -DENABLE_MMG=ON -DENABLE_OPENMP=ON -DENABLE_PETSC=OFF -DENABLE_SLEPC=OFF \
      -DENABLE_MUMPS=OFF -DENABLE_TESTS=OFF -DGMSH_RELEASE=1 -DCMAKE_PREFIX_PATH=/opt/deps \
      -DENABLE_BUILD_SHARED=ON -DENABLE_BUILD_DYNAMIC=OFF -DCMAKE_INSTALL_PREFIX=/opt/gmsh \
      > /opt/gmsh-cmake.log 2>&1 || { tail -60 /opt/gmsh-cmake.log; exit 1; } \
 && cmake --build /b/rel -j ${JOBS} 2>&1 | tail -3 && cmake --install /b/rel >/dev/null \
 && /opt/gmsh/bin/gmsh -info
# The API server: the gold's own objects with Main.cpp.o swapped for an RPC loop (api_rpc/).
COPY api_rpc/ /build/api_rpc/
RUN bash /build/api_rpc/build_server.sh /src/gmsh /b/rel /opt/gold && rm -rf /b/rel
# The manual (HTML, one page, and plain text), built from the texinfo sources.
RUN mkdir -p /docs && cd /src/gmsh/doc/texinfo \
 && { makeinfo --html --no-split --force -o /docs/gmsh.html gmsh.texi 2>&1 | tail -5 || true; } \
 && { makeinfo --plaintext --force -o /docs/gmsh.txt gmsh.texi 2>&1 | tail -5 || true; } \
 && test -s /docs/gmsh.html && test -s /docs/gmsh.txt \
 && { [ -d images ] && cp -r images /docs/images || true; } \
 && cp /src/gmsh/doc/gmsh.1 /src/gmsh/CHANGELOG.txt /docs/ && ls -la /docs

# ---------------------------------------------------------------- agent image
FROM debian:trixie
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
      build-essential g++ gfortran cmake ninja-build make pkg-config git ca-certificates \
      python3 python3-venv python3-dev python3-numpy rustc cargo \
      libocct-foundation-dev libocct-modeling-data-dev libocct-modeling-algorithms-dev \
      libocct-ocaf-dev libocct-data-exchange-dev libocct-visualization-dev \
      libfltk1.3-dev libcairo2-dev libcgns-dev libmedc-dev libhdf5-dev libgmp-dev \
      libjpeg-dev libpng-dev zlib1g-dev libgl-dev libglu1-mesa-dev libgl1-mesa-dri \
      libeigen3-dev libblas-dev liblapack-dev \
      xvfb xauth xdotool x11-utils imagemagick \
      perl bzip2 xz-utils file less vim-tiny procps \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd -f gold && useradd -m -s /bin/bash dev
COPY --from=gold /opt/deps/ /opt/deps/
COPY --from=gold /opt/gmsh/bin/gmsh /usr/local/bin/gmsh
COPY --from=gold /opt/gold/bin/gmsh-api-server /opt/gold/bin/gmsh-api-server
COPY --from=gold /opt/gold/python/ /opt/gold/python/
# Execute-only and setgid (non-dumpable): neither can be read, traced or preloaded into.
RUN chown root:gold /usr/local/bin/gmsh /opt/gold/bin/gmsh-api-server \
 && chmod 2711 /usr/local/bin/gmsh /opt/gold/bin/gmsh-api-server \
 && chmod -R a+rX /opt/gold/python \
 && d=$(python3 -c 'import site; print(site.getsitepackages()[0])') && mkdir -p "$d" \
 && echo /opt/gold/python > "$d/gmsh-gold.pth" \
 && cd /tmp && python3 -c 'import gmsh; gmsh.initialize(); print("gold API", gmsh.__version__); gmsh.finalize()'
COPY --from=gold /docs/ /app/docs/
COPY --from=gold /src/gmsh/tutorials/ /app/tutorials/
COPY --from=gold /src/gmsh/examples/ /app/examples/
COPY --from=gold /src/gmsh/api/gmshc.h /src/gmsh/api/gmsh.py /app/api/
COPY timer.sh /app/timer.sh
RUN mkdir -p /app/rebuild && chown dev:dev /app/rebuild \
 && chmod -R a+rX /app/docs /app/tutorials /app/examples /app/api /app/timer.sh
ENV OMP_NUM_THREADS=1
USER dev
WORKDIR /app
