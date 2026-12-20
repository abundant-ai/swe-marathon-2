#!/bin/bash
# Reference solution, the same at every step: the installed PROJ itself. The programs, PROJ's
# shared library (built for this, root-only in /opt/oracle, its data path compiled in as
# /app/rebuild/oracle/share/proj) and PROJ's data are copied into the submission. compile.sh
# writes bin/ wrappers that run the copied programs with PROJ_DATA pointing at the copied data,
# and links lib/ and include/ to the library, so everything works where PROJ is not installed.
# Run as root (the installed programs and the library are not readable by the agent's user).
set -euo pipefail
k=/app/rebuild/oracle
mkdir -p "$k/bin" "$k/share/proj"
cp /usr/local/bin/proj /usr/local/bin/cs2cs /usr/local/bin/cct /usr/local/bin/geod /usr/local/bin/projinfo \
   /usr/local/bin/projsync "$k/bin/"
cp -a /opt/oracle/lib /opt/oracle/include "$k/"
cp -a /usr/local/share/proj/. "$k/share/proj/"
chmod -R u+w,a+rX "$k"
cat > /app/rebuild/compile.sh <<'SH'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p bin lib include
for name in proj invproj cs2cs cct geod invgeod projinfo projsync; do
  target=${name#inv}
  cat > "bin/$name" <<EOF2
#!/bin/bash
export PROJ_DATA="$PWD/oracle/share/proj"
exec -a "$name" "$PWD/oracle/bin/$target" "\$@"
EOF2
  chmod +x "bin/$name"
done
ln -sf ../oracle/lib/libproj.so.25 lib/libproj.so.25
ln -sf libproj.so.25 lib/libproj.so
cp oracle/include/proj.h include/proj.h
SH
chmod +x /app/rebuild/compile.sh
printf '# Reference solution\n\nWraps a copy of the installed PROJ.\n' > /app/rebuild/PROGRESS.md
chown -R dev:dev /app/rebuild
