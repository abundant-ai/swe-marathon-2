#!/bin/bash
# Upstream oracle control: builds KiCad 10.0.8's kicad-cli, kiface plug-ins, and 3D model
# plug-ins from the official 10.0.8 source release inside compile.sh (offline, unprivileged) to
# validate the verifier and replay harness end-to-end (authenticated by the bundle's
# `.reference-key` against tests/verifier/reference.sha256 without weakening screening of ordinary
# submissions). Falls back to the clean-room partial source control (`solve_partial.sh`) when
# `kicad-10.0.8-src.tar.xz` is absent.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
if [[ ! -f "$here/kicad-10.0.8-src.tar.xz" ]]; then
    exec bash "$here/solve_partial.sh"
fi
mkdir -p /app/rebuild/kicad
rm -rf /app/rebuild/kicad-10.0.8 /app/rebuild/kicad/share
tar -xJf "$here/kicad-10.0.8-src.tar.xz" -C /app/rebuild --no-same-owner
install -m 644 "$here/reference.key" /app/rebuild/.reference-key
cp -R /usr/share/kicad /app/rebuild/kicad/share
chmod -R u+w,a+rX /app/rebuild/kicad

cat > /app/rebuild/compile.sh <<'SH'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
k="$PWD/kicad"
a="$k/app"
b="$PWD/_build"
trap 'rm -rf "$b"' EXIT
rm -rf "$a" "$k/lib" "$b"
mkdir -p bin "$a/usr/bin" "$a/usr/lib/x86_64-linux-gnu/kicad/plugins/3d" "$a/share" "$k/lib"

# Bound parallel C++ jobs to available memory (~3 GiB per translation unit).
m=$(cat /sys/fs/cgroup/memory.max 2>/dev/null || echo max)
case "$m" in ""|*[!0-9]*) m=$(awk '/MemAvailable/{print $2*1024}' /proc/meminfo 2>/dev/null || echo 0) ;; esac
case "$m" in ""|*[!0-9]*) m=0 ;; esac
n=$(nproc); j=$(( m / 3221225472 )); [ "$j" -lt 1 ] && j=1; [ "$j" -gt "$n" ] && j=$n

cmake -S "$PWD/kicad-10.0.8" -B "$b" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DKICAD_IPC_API=ON \
    -DKICAD_USE_PCH=OFF \
    -DKICAD_SCRIPTING_WXPYTHON=OFF \
    -DKICAD_BUILD_QA_TESTS=OFF \
    -DKICAD_BUILD_I18N=OFF

ninja -C "$b" -j "$j" \
    kicad-cli eeschema_kiface pcbnew_kiface cvpcb_kiface \
    s3d_plugin_idf s3d_plugin_vrml s3d_plugin_oce

cp -a "$b/kicad/kicad-cli" "$a/usr/bin/"
find "$b" \( -name '_eeschema.kiface' -o -name '_pcbnew.kiface' -o -name '_cvpcb.kiface' \) \
    -exec cp -a {} "$a/usr/bin/" \;
find "$b" \( -name 'libkicommon.so*' -o -name 'libkigal.so*' -o -name 'libkiapi.so*' -o -name 'libkicad_3dsg.so*' \) \
    -exec cp -a {} "$k/lib/" \;
find "$b/plugins/3d" -name 'libs3d_plugin_*.so*' \
    -exec cp -a {} "$a/usr/lib/x86_64-linux-gnu/kicad/plugins/3d/" \;
ln -sfn ../../share "$a/share/kicad"
chmod -R u+w,ug-s,a+rX "$k"

# Point KiCad's default library tables and AppImage plug-in root at the built tree.
s="$PWD/kicad/share"
cat > bin/kicad-cli <<EOF2
#!/bin/sh
export APPDIR="$a" LD_LIBRARY_PATH="$PWD/kicad/lib" KICAD_STOCK_DATA_HOME="$s" \\
       KICAD10_SYMBOL_DIR="$s/symbols" KICAD10_FOOTPRINT_DIR="$s/footprints" \\
       KICAD10_TEMPLATE_DIR="$s/template" KICAD10_3DMODEL_DIR="$s/3dmodels"
exec "$a/usr/bin/kicad-cli" "\$@"
EOF2
chmod +x bin/kicad-cli
SH
chmod +x /app/rebuild/compile.sh
printf '# Reference oracle control\n\nBuilds KiCad 10.0.8 kicad-cli, kiface plug-ins, and 3D plug-ins from source into /app/rebuild/bin/kicad-cli.\n' > /app/rebuild/PROGRESS.md
