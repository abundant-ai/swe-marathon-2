# Verifier image: the agent's environment (the gold included, for the computer-use stage's side-by-side
# comparison and the reference solution's libraries), the recorded tests, the comparison tools and the
# Computer1 desktop. Build context: this folder. TESTS_IMAGE can name a local image holding
# /data/openscad-tests instead of the published dataset.
ARG TESTS_IMAGE=tests

# The tests, at a fixed revision of the dataset.
FROM python:3.13-slim AS tests
ARG DATASET=AdnanElAssadi/openscad-rebuild-tests
ARG DATASET_REVISION=11b0be942cee613ae6b2cfe4c8b67aff409e74e9
RUN pip install --no-cache-dir huggingface_hub==2.4.0 hf_xet==1.8.0 \
    && python -c "from huggingface_hub import snapshot_download; \
snapshot_download('$DATASET', repo_type='dataset', revision='$DATASET_REVISION', local_dir='/dl')" \
    && mkdir -p /data && cat /dl/dataset.tar.[0-9]* | tar xf - -C /data \
    && mv /data/dataset /data/openscad-tests && rm -rf /dl

FROM ${TESTS_IMAGE} AS dataset

# The gold, built exactly as in environment/Dockerfile.
FROM debian@sha256:3cda3ca472ce45507a5109c6a3907093e24d9ae67d55954c9a07a45665dafba2 AS build
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        bison build-essential cmake ca-certificates curl flex gettext git lib3mf-dev \
        libboost-program-options-dev libboost-regex-dev libboost-system-dev libcairo2-dev libcgal-dev \
        libdouble-conversion-dev libeigen3-dev libfontconfig-dev libfreetype-dev libgl1-mesa-dev \
        libglew-dev libglib2.0-dev libgmp-dev libharfbuzz-dev libmpfr-dev libopencsg-dev libtbb-dev \
        libxi-dev libxml2-dev libxmu-dev libzip-dev libssl-dev nettle-dev ninja-build pkg-config \
        python3 qt6-base-dev qt6-multimedia-dev libqt6svg6-dev libqt6opengl6-dev \
        libqt6core5compat6-dev libqscintilla2-qt6-dev libegl-dev unzip \
    && rm -rf /var/lib/apt/lists/*
# Build stage only: the final image keeps the program and its resources, no source or history.
# provenance-okay
RUN git clone --depth 1 --branch openscad-2026.11-RC1 --recurse-submodules --shallow-submodules \
        https://github.com/openscad/openscad.git /src \
    && test "$(git -C /src rev-parse HEAD)" = 2127234b37d77786a7b5b49b4493b37606c96cd5 \
    && test "$(git -C /src/submodules/manifold rev-parse HEAD)" = ce50d78021d64507f89e8c9fc2c2e51018117857 \
    && test "$(git -C /src/submodules/Clipper2 rev-parse HEAD)" = c7f820f6a03fa91f189b866d27bf40dfe47abaa6
# Build jobs: one per CPU, at most one per 3 GB of the build's memory (CGAL units need ~2.5 GB;
# a builder with less memory than CPUs otherwise kills the compiler). A script, so that a cached
# layer never carries another machine's count.
RUN printf '%s\n' '#!/bin/sh' \
      'm=$(cat /sys/fs/cgroup/memory.max 2>/dev/null || echo max)' \
      '[ "$m" = max ] && m=$(awk "/MemAvailable/{print \\$2*1024}" /proc/meminfo)' \
      'j=$(( m / 3221225472 )); [ "$j" -lt 1 ] && j=1; [ "$j" -gt "$(nproc)" ] && j=$(nproc); echo "$j"' \
      > /usr/local/bin/build-jobs && chmod +x /usr/local/bin/build-jobs && build-jobs
RUN cmake -S /src -B /b -G Ninja -DCMAKE_BUILD_TYPE=Release -DEXPERIMENTAL=OFF -DENABLE_PYTHON=OFF \
        -DUSE_CCACHE=OFF -DENABLE_TESTS=OFF -DOPENSCAD_VERSION=2026.11-RC1 -DOPENSCAD_COMMIT=2127234 \
        -DCMAKE_INSTALL_PREFIX=/opt/openscad \
    && cmake --build /b -j"$(build-jobs)" && cmake --install /b
# Manifold and Clipper2 at the commits OpenSCAD uses, as libraries the rebuild may link.
RUN cmake -S /src/submodules/Clipper2/CPP -B /bc -G Ninja -DCMAKE_BUILD_TYPE=Release \
        -DCLIPPER2_TESTS=OFF -DCLIPPER2_EXAMPLES=OFF -DCLIPPER2_UTILS=OFF -DBUILD_SHARED_LIBS=ON \
        -DCMAKE_INSTALL_PREFIX=/opt/geom \
    && cmake --build /bc -j"$(build-jobs)" && cmake --install /bc \
    && cmake -S /src/submodules/manifold -B /bm -G Ninja -DCMAKE_BUILD_TYPE=Release \
        -DMANIFOLD_TEST=OFF -DMANIFOLD_PYBIND=OFF -DMANIFOLD_CBIND=OFF -DMANIFOLD_PAR=ON \
        -DMANIFOLD_CROSS_SECTION=ON -DBUILD_SHARED_LIBS=ON -DMANIFOLD_USE_BUILTIN_CLIPPER2=OFF \
        -DCMAKE_PREFIX_PATH=/opt/geom -DCMAKE_INSTALL_PREFIX=/opt/geom \
    && cmake --build /bm -j"$(build-jobs)" && cmake --install /bm
# The offline manual (what Help > Offline Documentation downloads) and the man page.
RUN curl -sSfL -o /manual.zip https://files.openscad.org/documentation/manual.zip \
    && echo "416829294ffedc0785fef03afc5d6cb528c5fa2ec22bb1d08cf5d27e8ab25076  /manual.zip" | sha256sum -c \
    && mkdir -p /docs/manual && unzip -q /manual.zip -d /docs/manual \
    && sed -e "s/@OPENSCAD_VERSION@/2026.11-RC1/g" /src/doc/openscad.1.in > /docs/openscad.1

FROM debian@sha256:3cda3ca472ce45507a5109c6a3907093e24d9ae67d55954c9a07a45665dafba2
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
# Same packages as the agent's environment, so compile.sh builds the same way, plus the comparison
# tools (librsvg, poppler), the desktop Computer1 drives (XFCE, Chromium) and the nested X servers
# (Xephyr) the two programs run in during the CUA stage.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential cmake ninja-build pkg-config git bison flex gettext ca-certificates \
        lib3mf-dev libboost-program-options-dev libboost-regex-dev libboost-system-dev libcairo2-dev \
        libcgal-dev libdouble-conversion-dev libeigen3-dev libfontconfig-dev libfreetype-dev \
        libgl1-mesa-dev libgl1-mesa-dri libglew-dev libglib2.0-dev libgmp-dev libharfbuzz-dev \
        libmpfr-dev libopencsg-dev libtbb-dev libxi-dev libxml2-dev libxmu-dev libzip-dev \
        libssl-dev nettle-dev qt6-base-dev qt6-multimedia-dev libqt6svg6-dev libqt6opengl6-dev \
        libqt6core5compat6-dev libqscintilla2-qt6-dev libegl-dev \
        python3 python3-dev python3-venv python3-numpy python3-pil python3-lxml rustc cargo \
        xvfb xauth xdotool xclip x11-utils imagemagick fonts-liberation2 fonts-dejavu-core \
        ripgrep jq less procps file unzip xz-utils bzip2 \
        librsvg2-bin poppler-utils xfce4 xserver-xephyr chromium scrot dbus-x11 wmctrl curl webp \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/openscad/bin/openscad /opt/gold/bin/openscad
COPY --from=build /opt/openscad/share/ /opt/gold/share/
COPY --from=build /opt/geom/ /usr/local/
RUN ldconfig && useradd --uid 10001 --create-home --shell /bin/bash dev && mkdir -p /app/rebuild \
    && python3 -m venv /opt/cmp && /opt/cmp/bin/pip install --no-cache-dir \
        numpy==2.2.6 trimesh==4.6.10 shapely==2.1.1 ezdxf==1.4.2 pillow==11.2.1 rtree==1.4.0 \
        scipy==1.15.3 networkx==3.5 lxml==5.4.0 charset-normalizer==3.4.2 \
    && python3 -m venv /opt/cua-venv && /opt/cua-venv/bin/pip install --no-cache-dir \
        "harbor[computer-1] @ git+https://github.com/harbor-framework/harbor@86d3bc0a367ae2785502de12f1aee5d2cd209597" \
        "pydantic-ai-slim[anthropic,logfire]==2.68.0"
COPY --from=dataset /data/ /data/
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY cua/ /tests/cua/
RUN chmod -R go-rwx /tests /data /opt/gold && chmod 700 /tests/test.sh
WORKDIR /app
