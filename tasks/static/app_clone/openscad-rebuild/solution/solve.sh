#!/bin/bash
# Reference solution: OpenSCAD 2026.11-RC1 itself. Its source (tag openscad-2026.11-RC1, commit
# 2127234b37d7, with the Manifold and Clipper2 submodules, without tests and documentation)
# goes into the submission with the CGAL 6.0.1 headers it was built against (CGAL's release
# tarball; the environment has no CGAL), and compile.sh builds it the way environment/Dockerfile
# builds the installed program, into bin/openscad and share/openscad.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/rebuild
rm -rf /app/rebuild/openscad /app/rebuild/CGAL-6.0.1
tar -xJf "$here/openscad-src.tar.xz" -C /app/rebuild
tar -xJf "$here/cgal-6.0.1.tar.xz" -C /app/rebuild
install -m 644 "$here/reference.key" /app/rebuild/.reference-key  # passes the copy check

cat > /app/rebuild/compile.sh <<'EOF'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
# The delivery may reach the verifier without execute bits (Harbor's artifact copy); the build
# runs OpenSCAD's scripts directly.
find openscad -type f \( -name '*.sh' -o -name '*.py' \) -exec chmod u+x {} +
# One job per CPU, at most one per 3 GB of memory (a CGAL unit needs ~2.5 GB to compile).
m=$(cat /sys/fs/cgroup/memory.max 2>/dev/null || echo max)
[ "$m" = max ] && m=$(awk '/MemAvailable/{print $2*1024}' /proc/meminfo)
j=$(( m / 3221225472 )); [ "$j" -lt 1 ] && j=1; [ "$j" -gt "$(nproc)" ] && j=$(nproc)
# The installed program was built in /src and /b against CGAL in /usr/include (paths CGAL's error
# messages quote); the same paths go into this build's strings.
map="-ffile-prefix-map=$PWD/openscad=/src -ffile-prefix-map=$PWD/build=/b -ffile-prefix-map=$PWD/CGAL-6.0.1/include=/usr/include"
rm -rf build bin share
cmake -S openscad -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DEXPERIMENTAL=OFF -DENABLE_PYTHON=OFF \
  -DUSE_CCACHE=OFF -DENABLE_TESTS=OFF -DOPENSCAD_VERSION=2026.11-RC1 -DOPENSCAD_COMMIT=2127234 \
  -DCGAL_DIR="$PWD/CGAL-6.0.1/lib/cmake/CGAL" \
  -DCMAKE_C_FLAGS="$map" -DCMAKE_CXX_FLAGS="$map" -DCMAKE_INSTALL_PREFIX="$PWD/install"
cmake --build build -j"$j"
cmake --install build
mkdir -p bin share
cp install/bin/openscad bin/openscad
cp -r install/share/openscad share/openscad
rm -rf build install
bin/openscad --version 2>&1 | grep -q 2026.11-RC1
EOF
chmod 755 /app/rebuild/compile.sh

cat > /app/rebuild/PROGRESS.md <<'EOF'
# Progress

The reference solution: OpenSCAD 2026.11-RC1's own source, built by compile.sh. Everything works.
EOF
