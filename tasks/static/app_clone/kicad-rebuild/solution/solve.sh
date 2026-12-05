#!/bin/bash
# Reference solution: KiCad itself. It shows that the grader gives KiCad full marks; it is not a
# clean-room rebuild and is exempt from the rules the instruction sets for the agent (the
# verifier's copy check names its archive in tests/verifier/source.py, ORACLE_ARCHIVES).
# It runs as the agent's user, which cannot read the installed programs and libraries, so it
# brings its own copy, kicad-bin.tar.xz, packed from the same image. compile.sh unpacks it and
# makes bin/kicad-cli run it, so it works where KiCad is not installed.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# The binaries stay in their archive, which compile.sh unpacks: the verifier removes compiled
# files from a submission before the build. KiCad's data is copied as is.
mkdir -p /app/rebuild/kicad
cp "$here/kicad-bin.tar.xz" /app/rebuild/kicad-bin.tar.xz
cp -R /usr/share/kicad /app/rebuild/kicad/share
chmod -R u+w,a+rX /app/rebuild/kicad
cat > /app/rebuild/compile.sh <<'SH'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
k="$PWD/kicad"
# KiCad finds its 3D model plug-ins (STEP, VRML, IDF readers) under $APPDIR when it is set, as in
# an AppImage, and otherwise only at the absolute path it was built for, which is gone here. So
# the programs go into an AppImage layout: $APPDIR/usr/bin, $APPDIR/usr/lib/x86_64-linux-gnu/kicad
# (plug-ins) and $APPDIR/share/kicad (data, a link to kicad/share).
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
# The library paths too: KiCad's default library tables name ${KICAD10_SYMBOL_DIR} and
# ${KICAD10_FOOTPRINT_DIR}, which otherwise point at /usr/share/kicad.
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
printf '# Reference solution\n\nWraps a copy of KiCad 10.0.8.\n' > /app/rebuild/PROGRESS.md
