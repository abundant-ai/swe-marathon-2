# Verifier image for gmsh-rebuild: the agent's environment (same packages, so compile.sh builds the
# same way), the gold Gmsh 4.15.2 in /opt/gold (root only: the grader runs it live on every case),
# the case bundle built from verifier/harvest and upstream's tutorials, examples and benchmarks in
# /data (root only), and the desktop and CUA verifier for the computer-use stage. Build context: this folder.

# ---------------------------------------------------------------- gold build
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
RUN rm -rf /b/rel
# The case bundle: every case's folder (gen_cases.py), upstream's material the suite cases copy,
# and the stock gmsh.py the submission's library is used through.
COPY verifier/harvest/ /h/
RUN GOLD_GMSH=/opt/gmsh/bin/gmsh python3 /h/gen_cases.py /src/gmsh /data/cases \
 && mkdir -p /data/tree /data/api && cp -a /src/gmsh/tutorials /src/gmsh/examples /src/gmsh/benchmarks /data/tree/ \
 && cp /src/gmsh/api/gmsh.py /src/gmsh/api/gmshc.h /data/api/

# ---------------------------------------------------------------- verifier image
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
      perl bzip2 xz-utils file less vim-tiny procps binutils util-linux iptables ghostscript hdf5-tools \
      xterm xserver-xephyr xrestop x11-xserver-utils xfce4 xfce4-terminal x11vnc chromium scrot \
      dbus-x11 wmctrl curl webp \
    && rm -rf /var/lib/apt/lists/*
# The shared CUA verifier (this repository's cua/ package, release cua-v0.1.1), in its own venv,
# with its model libraries pinned to the versions in cua/uv.lock.
RUN useradd --uid 10001 --create-home --shell /bin/bash dev && mkdir -p /app/rebuild \
    && python3 -m venv /opt/cua-venv && /opt/cua-venv/bin/pip install --retries 5 --no-cache-dir \
        "cua-verifier[logfire] @ https://github.com/abundant-ai/swe-marathon-2/releases/download/cua-v0.1.1/cua_verifier-0.1.1-py3-none-any.whl" \
        "pydantic-ai-slim[anthropic,openai,google]==2.79.0" "anthropic==2.17.0" \
    && /opt/cua-venv/bin/cua-verify run --help > /dev/null
COPY --from=gold /opt/deps/ /opt/deps/
COPY --from=gold /opt/gmsh/bin/ /opt/gold/bin/
COPY --from=gold /opt/gmsh/lib/ /opt/gold/lib/
COPY --from=gold /data/ /data/
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY cua/ /tests/cua/
RUN rm -rf /tests/verifier/harvest && chmod -R go-rwx /tests /data /opt/gold && chmod 700 /tests/test.sh \
 && ls /opt/gold/lib && ls /data/cases | head -30 && du -sh /data/cases /data/tree
ENV OMP_NUM_THREADS=1
WORKDIR /app
