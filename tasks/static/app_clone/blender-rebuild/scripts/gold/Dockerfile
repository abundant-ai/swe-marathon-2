# Gold Blender 4.3.2 built from upstream source against Debian Trixie system libraries,
# with the two Debian 4.3.2+dfsg-2 compatibility patches (FFmpeg 7, Python 3.13) and
# our gold hardening hooks (inactive when run as root, active when started setgid 2711).
#
#   PROFILE=OFF  /opt/blender: portable Release build
#   PROFILE=ON   also /opt/blender-cov: coverage-instrumented build (build tree in /b/cov)
FROM debian:trixie
ARG PROFILE=OFF
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential cmake ninja-build pkgconf gettext curl ca-certificates xz-utils patch \
      libalut-dev libavcodec-dev libavdevice-dev libavformat-dev libavfilter-dev libswscale-dev \
      libblosc-dev libboost-dev libboost-filesystem-dev libboost-iostreams-dev libboost-locale-dev \
      libboost-regex-dev libboost-system-dev libboost-thread-dev libepoxy-dev \
      libfftw3-dev libfontconfig-dev libfreetype-dev libglew-dev libgmp-dev libgsm1-dev libjack-dev \
      libjemalloc-dev libjpeg-dev liblzma-dev liblzo2-dev libopenal-dev libopencolorio-dev \
      libopenexr-dev libopenimageio-dev libopenjp2-7-dev \
      libpng-dev libpotrace-dev libpugixml-dev libsdl2-dev libshaderc-dev libsndfile-dev \
      libtbb-dev libtiff-dev libvorbis-dev libwebp-dev libxi-dev libxrandr-dev libxxf86vm-dev \
      libx11-dev libxfixes-dev libxrender-dev libxkbcommon-dev zlib1g-dev libzstd-dev libeigen3-dev \
      libgl-dev libglu1-mesa-dev \
      python3 python3-dev python3-numpy python3-requests \
      xvfb xdotool x11-utils imagemagick mesa-utils \
      libgl1-mesa-dri libglx-mesa0 libegl-mesa0 \
      gcovr procps file zstd \
    && rm -rf /var/lib/apt/lists/*

# Memory-aware job cap: one job per 2.5 GiB RAM (capped at nproc) so C++ templates never OOM.
RUN printf '%s\n' '#!/bin/sh' \
      'm=$(cat /sys/fs/cgroup/memory.max 2>/dev/null || echo max)' \
      'case "$m" in' \
      '  ""|*[!0-9]*) j=$(awk "/^MemAvailable:/{print int(\$2/2621440)}" /proc/meminfo 2>/dev/null || echo 1) ;;' \
      '  *) j=$(( m / 2684354560 )) ;;' \
      'esac' \
      'case "$j" in ""|*[!0-9]*) j=1 ;; esac' \
      'n=$(nproc 2>/dev/null || echo 1)' \
      '[ "$j" -lt 1 ] && j=1; [ "$j" -gt "$n" ] && j=$n; echo "$j"' \
      > /usr/local/bin/build-jobs && chmod +x /usr/local/bin/build-jobs

WORKDIR /src
COPY patches/ /build/patches/
COPY hardened.cc apply_hardening.py /build/

RUN curl -sSfL -o /tmp/blender-4.3.2.tar.xz https://download.blender.org/source/blender-4.3.2.tar.xz \
 # provenance-okay
 && curl -sSfL -o /tmp/OpenSubdiv-v3_6_0.tar.gz https://github.com/PixarAnimationStudios/OpenSubdiv/archive/v3_6_0.tar.gz \
 && printf '%s\n' \
      'c8d6ad4e32751431e0fafaf4f3184b70622297ab0b0c6e5a9fa134f72bd696d8  /tmp/blender-4.3.2.tar.xz' \
      'bebfd61ab6657a4f4ff27845fb66a167d00395783bfbd253254d87447ed1d879  /tmp/OpenSubdiv-v3_6_0.tar.gz' \
      | sha256sum -c \
 && tar xf /tmp/blender-4.3.2.tar.xz -C /src && mv /src/blender-4.3.2 /src/blender \
 && tar xzf /tmp/OpenSubdiv-v3_6_0.tar.gz -C /src && mv /src/OpenSubdiv-3_6_0 /src/opensubdiv \
 && rm -f /tmp/blender-4.3.2.tar.xz /tmp/OpenSubdiv-v3_6_0.tar.gz \
 && patch -d /src/blender -p1 < /build/patches/0005-fix_FTBFS_ffmpeg7.patch \
 && patch -d /src/blender -p1 < /build/patches/0006-fix_FTBFS_py313.patch \
 && python3 /build/apply_hardening.py /src/blender /build/hardened.cc \
 && cmake -S /src/opensubdiv -B /b/osd -G Ninja -DCMAKE_BUILD_TYPE=Release \
      -DBUILD_SHARED_LIBS=OFF -DNO_LIB=OFF \
      -DNO_EXAMPLES=ON -DNO_TUTORIALS=ON -DNO_REGRESSION=ON -DNO_DOC=ON -DNO_OMP=ON \
      -DNO_TBB=ON -DNO_CUDA=ON -DNO_OPENCL=ON -DNO_CLEW=ON -DNO_OPENGL=OFF -DNO_METAL=ON \
      -DNO_DX=ON -DNO_TESTS=ON -DNO_GLTESTS=ON -DNO_GLEW=ON -DNO_GLFW=ON -DNO_GLFW_X11=ON \
      -DNO_PTEX=ON -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DCMAKE_INSTALL_PREFIX=/opt/deps-osd >/dev/null \
 && cmake --build /b/osd -j"$(build-jobs)" >/dev/null \
 && cmake --install /b/osd >/dev/null \
 && rm -rf /b/osd /opt/deps-osd/lib/*.so* /opt/deps-osd/lib64/*.so*

ENV BLENDER_CMAKE_OPTS="-G Ninja -DWITH_INSTALL_PORTABLE=ON -DWITH_PYTHON_INSTALL=OFF \
  -DPYTHON_VERSION=3.13 -DWITH_CYCLES=ON -DWITH_CYCLES_EMBREE=OFF \
  -DWITH_CYCLES_DEVICE_CUDA=OFF -DWITH_CYCLES_DEVICE_OPTIX=OFF \
  -DWITH_CYCLES_DEVICE_HIP=OFF -DWITH_CYCLES_DEVICE_ONEAPI=OFF \
  -DWITH_CYCLES_OSL=OFF -DWITH_OPENIMAGEDENOISE=OFF \
  -DWITH_ALEMBIC=OFF -DWITH_USD=OFF -DWITH_XR_OPENXR=OFF -DWITH_INPUT_NDOF=OFF \
  -DWITH_GHOST_WAYLAND=OFF -DWITH_VULKAN_BACKEND=OFF \
  -DWITH_CODEC_FFMPEG=ON -DWITH_CODEC_SNDFILE=ON -DWITH_FFTW3=ON \
  -DWITH_IMAGE_OPENJPEG=ON -DWITH_MOD_OCEANSIM=ON -DWITH_OPENCOLORIO=ON \
  -DWITH_OPENSUBDIV=ON -DOPENSUBDIV_ROOT_DIR=/opt/deps-osd \
  -DWITH_OPENVDB=OFF -DWITH_DOC_MANPAGE=OFF -DWITH_GTESTS=OFF"

RUN t0=$(date +%s) \
 && cmake -S /src/blender -B /b/rel -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX=/opt/blender $BLENDER_CMAKE_OPTS \
      > /opt/blender-cmake.log 2>&1 || { tail -80 /opt/blender-cmake.log; exit 1; } \
 && jobs=$(build-jobs) \
 && echo "Building Blender 4.3.2 Release with -j${jobs}..." \
 && cmake --build /b/rel -j"${jobs}" > /opt/blender-build.log 2>&1 || { tail -120 /opt/blender-build.log; exit 1; } \
 && cmake --install /b/rel > /opt/blender-install.log 2>&1 \
 && t1=$(date +%s) \
 && echo "RELEASE_BUILD_SECONDS=$((t1 - t0)) JOBS=${jobs}" | tee /opt/blender-build-time.txt \
 && rm -rf /b/rel \
 && /opt/blender/blender --version | tee /opt/blender-version.txt

RUN if [ "$PROFILE" = ON ]; then \
      t0=$(date +%s) \
   && cmake -S /src/blender -B /b/cov -DCMAKE_BUILD_TYPE=None \
        -DCMAKE_INSTALL_PREFIX=/opt/blender-cov $BLENDER_CMAKE_OPTS \
        -DCMAKE_C_FLAGS="-O1 --coverage" -DCMAKE_CXX_FLAGS="-O1 --coverage" \
        -DCMAKE_EXE_LINKER_FLAGS="--coverage" \
        > /opt/blender-cov-cmake.log 2>&1 || { tail -80 /opt/blender-cov-cmake.log; exit 1; } \
   && jobs=$(build-jobs) \
   && cmake --build /b/cov -j"${jobs}" > /opt/blender-cov-build.log 2>&1 || { tail -120 /opt/blender-cov-build.log; exit 1; } \
   && cmake --install /b/cov >/dev/null \
   && find /b/cov -name '*.gcda' -delete \
   && t1=$(date +%s) \
   && echo "COV_BUILD_SECONDS=$((t1 - t0)) JOBS=${jobs}" | tee -a /opt/blender-build-time.txt; \
    fi
