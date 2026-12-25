#!/bin/bash
# Upstream oracle verifier control: builds OpenSCAD 2026.11-RC1 itself (tag openscad-2026.11-RC1,
# commit 2127234b37d7, with the Manifold and Clipper2 submodules and CGAL 6.0.1 headers) to verify
# verifier plumbing and oracle parity (reward 1.0). Because upstream OpenSCAD and CGAL are banned
# for ordinary submissions, this control installs .reference-key whose SHA-256 digest is verified
# against tests/verifier/reference.sha256 without weakening screening of ordinary submissions.
#
# For a clean-room source-only control that passes the exact ordinary build, source-screening, and
# dependency checks with no .reference-key exemption, see solution/solve_partial.sh (used as
# fallback if openscad-src.tar.xz is absent).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
if [[ ! -f "$here/openscad-src.tar.xz" ]]; then
  exec bash "$here/solve_partial.sh"
fi
mkdir -p /app/rebuild
rm -rf /app/rebuild/openscad /app/rebuild/CGAL-6.0.1
tar -xJf "$here/openscad-src.tar.xz" -C /app/rebuild
tar -xJf "$here/cgal-6.0.1.tar.xz" -C /app/rebuild
install -m 644 "$here/reference.key" /app/rebuild/.reference-key  # SHA-256 verified oracle control key

cat > /app/rebuild/compile.sh <<'EOF'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
# The delivery may reach the verifier without execute bits (Harbor's artifact copy); the build
# runs OpenSCAD's scripts directly.
find openscad -type f \( -name '*.sh' -o -name '*.py' \) -exec chmod u+x {} +
# One job per CPU, at most one per 3 GB of memory (a CGAL unit needs ~2.5 GB to compile).
m=$(cat /sys/fs/cgroup/memory.max 2>/dev/null || echo max)
case "$m" in ""|*[!0-9]*) m=$(awk '/MemAvailable/{print $2*1024}' /proc/meminfo 2>/dev/null || echo 0) ;; esac
case "$m" in ""|*[!0-9]*) m=0 ;; esac
n=$(nproc); j=$(( m / 3221225472 )); [ "$j" -lt 1 ] && j=1; [ "$j" -gt "$n" ] && j=$n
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
