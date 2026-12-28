#!/bin/bash
# Reference oracle control: deploys the staged KiCad 10.0.8 runtime archive with the bundle's
# trusted `.reference-key` so compile.sh relocates the runtime into bin/kicad-cli in an AppImage
# layout where KiCad is not installed. Falls back to the clean-room partial source control
# (`solve_partial.sh`) when the runtime archive is not present.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
if [[ ! -f "$here/kicad-bin.tar.xz" ]]; then
    exec bash "$here/solve_partial.sh"
fi
mkdir -p /app/rebuild/kicad
install -m 644 "$here/reference.key" /app/rebuild/.reference-key
cp "$here/kicad-bin.tar.xz" /app/rebuild/kicad-bin.tar.xz
cp -R /usr/share/kicad /app/rebuild/kicad/share
chmod -R u+w,a+rX /app/rebuild/kicad
cat > /app/rebuild/compile.sh <<'SH'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
k="$PWD/kicad"
# KiCad locates its 3D model plug-ins (STEP, VRML, IDF readers) under $APPDIR when set, so
# place the executables and plug-ins into an AppImage directory layout.
a="$k/app"
t="${TMPDIR:-/tmp}/kicad-bin.$$"
rm -rf "$a" "$k/lib" "$t" && mkdir -p bin "$a/usr/bin" "$a/usr/lib/x86_64-linux-gnu" "$a/share" "$k/lib" "$t"
tar -xJf kicad-bin.tar.xz -C "$t"
mv "$t"/usr/bin/kicad-cli "$t"/usr/bin/_*.kiface "$a/usr/bin/"
mv "$t"/usr/lib/x86_64-linux-gnu/kicad "$a/usr/lib/x86_64-linux-gnu/kicad"
mv "$t"/usr/lib/x86_64-linux-gnu/lib* "$k/lib/"
ln -s ../../share "$a/share/kicad"
rm -rf "$t"
chmod -R u+w,ug-s,a+rX "$k"
# Point KiCad's default library tables at the relocated share directory.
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
printf '# Reference oracle control\n\nRelocates the KiCad 10.0.8 runtime into /app/rebuild/bin/kicad-cli.\n' > /app/rebuild/PROGRESS.md
