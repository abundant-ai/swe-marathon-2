# Verifier image: the agent's environment (same packages, so compile.sh builds the same way), the
# gold in /opt/gold (root only: the grader runs it live on every case), the case bundle built from
# verifier/harvest (root only), and the desktop tools of the computer-use stage.
# Build context: this folder. Keep the gold stage identical to environment/Dockerfile's.

FROM debian:trixie AS gold
ARG JOBS=8
ENV DEBIAN_FRONTEND=noninteractive
RUN set -eux; \
    apt_opts="-o Acquire::Retries=5 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30"; \
    for attempt in 1 2 3 4 5; do \
      if apt-get $apt_opts update && apt-get $apt_opts install -y --no-install-recommends --fix-missing \
        build-essential gfortran cmake curl ca-certificates bzip2 python3 \
        libgl-dev libglu1-mesa-dev libx11-dev libxi-dev libxmu-dev libxext-dev libxt-dev; then \
        break; \
      fi; \
      if [ "$attempt" -eq 5 ]; then exit 1; fi; \
      sleep $((attempt * 5)); \
    done; \
    rm -rf /var/lib/apt/lists/*
WORKDIR /dl
# Official CalculiX 2.24 sources (sha256 pinned, from www.dhondt.de).
# LAPACK and arpack-ng come from GitHub release archives (dependencies, no git history), hence provenance-okay.
RUN set -eux; \
    CURL_FLAGS="--retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 --max-time 300 -fsSL"; \
    curl $CURL_FLAGS -O http://www.dhondt.de/ccx_2.24.src.tar.bz2 \
 && curl $CURL_FLAGS -O http://www.dhondt.de/ccx_2.24.test.tar.bz2 \
 && curl $CURL_FLAGS -O http://www.dhondt.de/ccx_2.24.fluidtest.tar.bz2 \
 && curl $CURL_FLAGS -O http://www.dhondt.de/ccx_2.24.SPOOLEScorrection.tar.bz2 \
 && curl $CURL_FLAGS -O http://www.dhondt.de/ccx_2.24.htm.tar.bz2 \
 && curl $CURL_FLAGS -O http://www.dhondt.de/cgx_2.24.all.tar.bz2 \
 && curl $CURL_FLAGS -O http://www.dhondt.de/cgx_2.24.exa.tar.bz2 \
 && curl $CURL_FLAGS -O http://www.dhondt.de/cgx_2.24.htm.tar.bz2 \
 && curl $CURL_FLAGS -o spooles.2.2.tgz https://www.netlib.org/linalg/spooles/spooles.2.2.tgz \
 # provenance-okay
 && curl $CURL_FLAGS -o lapack-3.12.1.tar.gz https://github.com/Reference-LAPACK/lapack/archive/refs/tags/v3.12.1.tar.gz \
 # provenance-okay
 && curl $CURL_FLAGS -o arpack-ng-3.9.1.tar.gz https://github.com/opencollab/arpack-ng/archive/refs/tags/3.9.1.tar.gz \
 && printf '%s\n' \
  'aacf7a861a3612f742171dfbe6e3dbecf4b1b59ddd1188f3a45fd51b25639005  ccx_2.24.src.tar.bz2' \
  '788bfafbfd2bf334af567b317decdd528129ecdcf7036a070cfd39076631531d  ccx_2.24.test.tar.bz2' \
  '1c5a86765bbf3e5184a4fe952e1cee281b01f7e4072cc8bc4cc2d7476f880245  ccx_2.24.fluidtest.tar.bz2' \
  'be2ab25972ae95264ff6ab7fd16d7122179cfb867dc373f41bb1d63b98688b00  ccx_2.24.SPOOLEScorrection.tar.bz2' \
  '04cb2304a6f3109a194ce0ebc2fa49d8bd87867537234bf8a1b84ceadbcca503  ccx_2.24.htm.tar.bz2' \
  'e93738ea1cf3a9bc7d2f98a597d8aea694370a8b660c9a68ed13b3d026d187fd  cgx_2.24.all.tar.bz2' \
  '62fa2c534bc5bf128e730b6f23713900be6a620b89445add555cb88c942c2101  cgx_2.24.exa.tar.bz2' \
  '096d404c4072ce57c8e0cf809e76667bc1e0eba764ec1abbe21a482957db75d1  cgx_2.24.htm.tar.bz2' \
  'a84559a0e987a1e423055ef4fdf3035d55b65bbe4bf915efaa1a35bef7f8c5dd  spooles.2.2.tgz' \
  '2ca6407a001a474d4d4d35f3a61550156050c48016d949f0da0529c0aa052422  lapack-3.12.1.tar.gz' \
  'f6641deb07fa69165b7815de9008af3ea47eb39b2bb97521fbf74c97aba6e844  arpack-ng-3.9.1.tar.gz' \
  > SHA256SUMS && sha256sum -c SHA256SUMS
WORKDIR /src
RUN tar xjf /dl/ccx_2.24.src.tar.bz2 && tar xjf /dl/ccx_2.24.test.tar.bz2 \
 && tar xjf /dl/ccx_2.24.fluidtest.tar.bz2 \
 && tar xjf /dl/cgx_2.24.all.tar.bz2 && tar xjf /dl/cgx_2.24.exa.tar.bz2 \
 && mkdir SPOOLES.2.2 && tar xzf /dl/spooles.2.2.tgz -C SPOOLES.2.2 \
 && tar xjf /dl/ccx_2.24.SPOOLEScorrection.tar.bz2 && cp -r CalculiX/ccx_2.24/SPOOLES.2.2/. SPOOLES.2.2/ \
 && tar xzf /dl/lapack-3.12.1.tar.gz && tar xzf /dl/arpack-ng-3.9.1.tar.gz
RUN cmake -S lapack-3.12.1 -B /b/lapack -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DCMAKE_INSTALL_PREFIX=/opt/deps -DCMAKE_Fortran_FLAGS="-O2 -frecursive" \
 && cmake --build /b/lapack -j ${JOBS} && cmake --install /b/lapack
RUN cmake -S arpack-ng-3.9.1 -B /b/arpack -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DMPI=OFF -DICB=OFF -DEXAMPLES=OFF -DTESTS=OFF -DCMAKE_INSTALL_PREFIX=/opt/deps \
      -DCMAKE_PREFIX_PATH=/opt/deps -DBLAS_LIBRARIES=/opt/deps/lib/libblas.a \
      -DLAPACK_LIBRARIES=/opt/deps/lib/liblapack.a \
 && cmake --build /b/arpack -j ${JOBS} && cmake --install /b/arpack
RUN cd SPOOLES.2.2 && sed -i 's/drawTree.c/draw.c/' Tree/src/makeGlobalLib \
 && make CC=gcc OPTLEVEL=-O2 CFLAGS="-O2 -fcommon -Wno-implicit-function-declaration -Wno-int-conversion -Wno-incompatible-pointer-types" lib
RUN set -e; cd CalculiX/ccx_2.24/src; \
    make -j ${JOBS} -f Makefile ccx_2.24 \
      CFLAGS="-Wall -O2 -I /src/SPOOLES.2.2 -DARCH=\"Linux\" -DSPOOLES -DARPACK -DMATRIXSTORAGE -DNETWORKOUT -fopenmp" \
      FFLAGS="-Wall -O2 -cpp -fopenmp" \
      LIBS="/src/SPOOLES.2.2/spooles.a /opt/deps/lib/libarpack.a /opt/deps/lib/liblapack.a /opt/deps/lib/libblas.a -lpthread -lm -lc" \
      > /dev/null 2>&1; \
    gfortran -O2 -static -fopenmp -o ccx_2.24 ccx_2.24.o ccx_2.24.a \
      /src/SPOOLES.2.2/spooles.a /opt/deps/lib/libarpack.a /opt/deps/lib/liblapack.a /opt/deps/lib/libblas.a -lpthread -lm; \
    strip ccx_2.24; install -D -m 0755 ccx_2.24 /opt/calculix/bin/ccx
RUN set -e; cd CalculiX/cgx_2.24/src; make -j ${JOBS} > /dev/null 2>&1; strip cgx; \
    install -D -m 0755 cgx /opt/calculix/bin/cgx
# The case bundle: every batch case's input files, rebuilt from the harvest scripts and decks.
COPY verifier/harvest /h
RUN python3 /h/build_bundle.py /h /data/bundle --test /src/CalculiX/ccx_2.24/test \
      --examples /src/CalculiX/cgx_2.24/examples \
      --fluidtest /src/CalculiX/ccx_2.24/fluidtest \
 && mkdir -p /data/examples && cp -a /src/CalculiX/cgx_2.24/examples/. /data/examples/
# What the agent's image has under /app/docs and /app/tests (compile.sh may read them), identically.
RUN mkdir -p /pub/docs/ccx /pub/docs/cgx /pub/tests/ccx /pub/tests/cgx /pub/tests/ccx-fluid \
 && tar xjf /dl/ccx_2.24.htm.tar.bz2 -C /pub/docs/ccx && tar xjf /dl/cgx_2.24.htm.tar.bz2 -C /pub/docs/cgx \
 && tar xjf /dl/ccx_2.24.fluidtest.tar.bz2 -C /pub/tests/ccx-fluid \
 && cp -a /src/CalculiX/ccx_2.24/test/. /pub/tests/ccx/ && cp -a /src/CalculiX/cgx_2.24/examples/. /pub/tests/cgx/

FROM debian:trixie
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
# Same packages as the agent's environment, plus the CUA stage's desktop (a window manager, Xephyr)
# and the central CUA runtime (cua-verify, the repository's cua/ package, release cua-v0.1.1).
RUN set -eux; \
    apt_opts="-o Acquire::Retries=5 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30"; \
    for attempt in 1 2 3 4 5; do \
      if apt-get $apt_opts update && apt-get $apt_opts install -y --no-install-recommends --fix-missing \
        build-essential gfortran g++ cmake ninja-build make pkg-config git ca-certificates \
        python3 python3-venv rustc cargo \
        libblas-dev liblapack-dev \
        libgl-dev libglu1-mesa-dev freeglut3-dev libx11-dev libxi-dev libxmu-dev libxext-dev libxt-dev \
        libgl1-mesa-dri xvfb xauth xterm xdotool x11-utils imagemagick \
        perl bzip2 xz-utils vim-tiny file less procps binutils ghostscript xserver-xephyr xrestop x11-xserver-utils iptables \
        xfwm4 scrot dbus-x11 dbus-daemon wmctrl curl webp; then \
        break; \
      fi; \
      if [ "$attempt" -eq 5 ]; then exit 1; fi; \
      sleep $((attempt * 5)); \
    done; \
    rm -rf /var/lib/apt/lists/*
RUN set -eux; \
    useradd --uid 10001 --create-home --shell /bin/bash dev && mkdir -p /app/rebuild; \
    python3 -m venv /opt/cua-venv; \
    for attempt in 1 2 3 4 5; do \
      if /opt/cua-venv/bin/pip install --no-cache-dir --retries 5 --timeout 60 \
        "cua-verifier[logfire] @ https://github.com/abundant-ai/swe-marathon-2/releases/download/cua-v0.1.1/cua_verifier-0.1.1-py3-none-any.whl" \
        "pydantic-ai-slim==2.80.0" "anthropic==2.19.0" "pydantic==2.14.4" "httpx==0.29.0"; then \
        break; \
      fi; \
      if [ "$attempt" -eq 5 ]; then exit 1; fi; \
      sleep $((attempt * 5)); \
    done; \
    /opt/cua-venv/bin/pip freeze > /opt/cua-venv/requirements-freeze.txt
COPY --from=gold /opt/calculix/bin/ /opt/gold/bin/
COPY --from=gold /data/ /data/
COPY --from=gold /pub/docs /app/docs
COPY --from=gold /pub/tests /app/tests
COPY test.sh verify.py progress_judge.py /tests/
COPY verifier/ /tests/verifier/
COPY cua/ /tests/cua/
RUN chmod -R go-rwx /tests /data /opt/gold && chmod 700 /tests/test.sh \
 && install -m 644 /tests/verifier/nonet.py /usr/local/lib/calculix-nonet.py \
 && chmod -R a+rX,go-w /app/docs /app/tests
WORKDIR /app
