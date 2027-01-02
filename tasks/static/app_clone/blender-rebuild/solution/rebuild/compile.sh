#!/usr/bin/env bash
# Reference solution build script: compiles Blender 4.3.2 from staged upstream source in
# /app/rebuild/blender-4.3.2 into /app/rebuild/dist and links /app/rebuild/bin/blender.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)

# Memory-aware Ninja job cap: 1 job per 2.5 GiB available RAM, capped at nproc.
mem=$(cat /sys/fs/cgroup/memory.max 2>/dev/null || echo max)
case "$mem" in
  ''|*[!0-9]*) JOBS=$(awk '/^MemAvailable:/{printf "%.0f\n", int($2/2621440)}' /proc/meminfo 2>/dev/null || echo 1) ;;
  *) JOBS=$(( mem / 2684354560 )) ;;
esac
case "$JOBS" in ''|*[!0-9]*) JOBS=1 ;; esac
[ "$JOBS" -lt 1 ] && JOBS=1
NCPU=$(nproc 2>/dev/null || echo 1)
[ "$JOBS" -gt "$NCPU" ] && JOBS=$NCPU

BUILD_DIR="$HERE/_build"
DIST_DIR="$HERE/bin"
rm -rf "$BUILD_DIR" "$DIST_DIR" "$HERE/dist"

# Build bundled OpenSubdiv (static libosdCPU.a + libosdGPU.a) if present
CMAKE_EXTRA=()
if [ -d "$HERE/opensubdiv-3.6.0" ]; then
  cmake -S "$HERE/opensubdiv-3.6.0" -B "$BUILD_DIR/osd" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DBUILD_SHARED_LIBS=OFF -DNO_LIB=OFF \
    -DNO_EXAMPLES=ON -DNO_TUTORIALS=ON -DNO_REGRESSION=ON -DNO_DOC=ON -DNO_OMP=ON \
    -DNO_TBB=ON -DNO_CUDA=ON -DNO_OPENCL=ON -DNO_CLEW=ON -DNO_OPENGL=OFF -DNO_METAL=ON \
    -DNO_DX=ON -DNO_TESTS=ON -DNO_GLTESTS=ON -DNO_GLEW=ON -DNO_GLFW=ON -DNO_GLFW_X11=ON \
    -DNO_PTEX=ON -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DCMAKE_INSTALL_PREFIX="$BUILD_DIR/deps"
  cmake --build "$BUILD_DIR/osd" -j"$JOBS"
  cmake --install "$BUILD_DIR/osd"
  rm -f "$BUILD_DIR/deps/lib/"*.so* "$BUILD_DIR/deps/lib64/"*.so*
  CMAKE_EXTRA+=(-DOPENSUBDIV_ROOT_DIR="$BUILD_DIR/deps")
fi

# Upstream tests/ is stripped from upstream-sources.tar.xz; provide an empty CMake stub for add_subdirectory(tests).
mkdir -p "$HERE/blender-4.3.2/tests"
: > "$HERE/blender-4.3.2/tests/CMakeLists.txt"

cmake -S "$HERE/blender-4.3.2" -B "$BUILD_DIR/blender" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="$DIST_DIR" \
  -DWITH_INSTALL_PORTABLE=ON \
  -DWITH_PYTHON_INSTALL=OFF \
  -DPYTHON_VERSION=3.13 \
  -DWITH_CYCLES=ON \
  -DWITH_CYCLES_EMBREE=OFF \
  -DWITH_CYCLES_DEVICE_CUDA=OFF \
  -DWITH_CYCLES_DEVICE_OPTIX=OFF \
  -DWITH_CYCLES_DEVICE_HIP=OFF \
  -DWITH_CYCLES_DEVICE_ONEAPI=OFF \
  -DWITH_CYCLES_OSL=OFF \
  -DWITH_OPENIMAGEDENOISE=OFF \
  -DWITH_ALEMBIC=OFF \
  -DWITH_USD=OFF \
  -DWITH_XR_OPENXR=OFF \
  -DWITH_INPUT_NDOF=OFF \
  -DWITH_GHOST_WAYLAND=OFF \
  -DWITH_VULKAN_BACKEND=OFF \
  -DWITH_CODEC_FFMPEG=ON \
  -DWITH_CODEC_SNDFILE=ON \
  -DWITH_FFTW3=ON \
  -DWITH_IMAGE_OPENJPEG=ON \
  -DWITH_MOD_OCEANSIM=ON \
  -DWITH_OPENCOLORIO=ON \
  -DWITH_OPENSUBDIV=ON \
  -DWITH_OPENVDB=OFF \
  -DWITH_DOC_MANPAGE=OFF \
  -DWITH_GTESTS=OFF \
  "${CMAKE_EXTRA[@]}"

cmake --build "$BUILD_DIR/blender" -j"$JOBS"
cmake --install "$BUILD_DIR/blender"
rm -rf "$BUILD_DIR"

"$HERE/bin/blender" --version
