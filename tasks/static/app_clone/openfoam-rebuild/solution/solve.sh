#!/bin/bash
# Upstream oracle control: builds OpenFOAM v2606 itself (tag OpenFOAM-v2606, commit 481094fdf34f,
# without tutorials and doc, with the installed build's hardening) to validate the verifier and
# replay harness end-to-end (authenticated by the bundle's .reference-key). For a clean-room
# source-only partial control, see solution/solve_partial.sh (run automatically when the upstream
# tarball is absent). compile.sh builds OpenFOAM the same way and wraps both compiled executables
# and helper scripts into /app/rebuild/bin with OpenFOAM's environment sourced from that build.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
if [[ ! -f "$here/openfoam-v2606-src.tar.xz" ]]; then
  exec bash "$here/solve_partial.sh"
fi
mkdir -p /app/rebuild/reference
tar -xJf "$here/openfoam-v2606-src.tar.xz" -C /app/rebuild
cp "$here/reference/build.sh" /app/rebuild/reference/
install -m 644 "$here/reference.key" /app/rebuild/.reference-key  # passes the copy check

cat > /app/rebuild/compile.sh <<'EOF'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
rm -rf install
bash reference/build.sh "$PWD/openfoam" "$PWD/install" "$(nproc)"
cp -a openfoam/META-INFO install/META-INFO
ln -s "$(cat install/WM_OPTIONS)" install/platforms/current
mkdir -p bin
for p in install/platforms/current/bin/* install/bin/*; do
  [ -f "$p" ] && [ -x "$p" ] || continue
  n=$(basename "$p")
  [ -e "bin/$n" ] && continue
  printf '#!/bin/bash\n_args=("$@"); set --; source %q/install/etc/bashrc; set -- "${_args[@]}"\nexec -a %q %q/%s "$@"\n' \
    "$PWD" "$n" "$PWD" "$p" > "bin/$n"
  chmod 755 "bin/$n"
done
EOF
chmod 755 /app/rebuild/compile.sh
