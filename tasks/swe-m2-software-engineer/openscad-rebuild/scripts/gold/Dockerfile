# Builds OpenSCAD from a release tag into /opt/openscad (feasibility probe; later the gold image).
# PROFILE=ON gives a gcov build for coverage measurements.
FROM debian:trixie
ARG TAG=openscad-2026.11-RC1
ARG PROFILE=OFF
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    bison build-essential cmake ca-certificates flex gettext git imagemagick lib3mf-dev \
    libboost-program-options-dev libboost-regex-dev libboost-system-dev libcairo2-dev libcgal-dev \
    libdouble-conversion-dev libeigen3-dev libfontconfig-dev libfreetype-dev libgl1-mesa-dev \
    libglew-dev libglib2.0-dev libgmp-dev libharfbuzz-dev libmimalloc-dev libmpfr-dev \
    libopencsg-dev libtbb-dev libxi-dev libxml2-dev libxmu-dev libzip-dev libssl-dev nettle-dev libdouble-conversion-dev ninja-build pkg-config \
    python3 xvfb qt6-base-dev qt6-multimedia-dev libqt6svg6-dev libqt6opengl6-dev \
    libqt6core5compat6-dev libqscintilla2-qt6-dev libegl-dev fonts-liberation2 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch ${TAG} --recurse-submodules --shallow-submodules \
      https://github.com/openscad/openscad.git /src
RUN cmake -S /src -B /b -G Ninja -DCMAKE_BUILD_TYPE=Release -DEXPERIMENTAL=OFF \
      -DENABLE_PYTHON=OFF -DUSE_CCACHE=OFF -DPROFILE=${PROFILE} -DENABLE_TESTS=ON \
      -DCMAKE_INSTALL_PREFIX=/opt/openscad \
 && cmake --build /b -j 8 && cmake --install /b
