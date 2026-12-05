#!/bin/bash
# Assembles a throwaway Harbor task that measures the line coverage of the harvest cases on
# Oddish: the harvest image (agent image, template projects, QA inputs) plus KiCad's build
# dependencies and the 10.0.8 source. The oracle builds kicad-cli and the eeschema, pcbnew and
# cvpcb plug-ins (ERC loads cvpcb's) with --coverage (same Debian 13 packages and options as the official image, which
# reports KICAD_IPC_API=ON, KICAD_USE_PCH=OFF), runs every case (or the ids in KEEP_IDS) on that
# build, and leaves gcovr's per-file summary and line detail in /out.
#   scripts/coverage/make_cov.sh OUTDIR KICAD_SRC_TARBALL [KEEP_IDS]
#   oddish run OUTDIR/swe-m2_software-engineering_kicad-coverage -a oracle --n-trials 1 --artifact /out
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
src=$(cd "$(dirname "$2")" && pwd)/$(basename "$2")
"$task/scripts/harvest/make_probe.sh" "$1" > /dev/null
out=$1/swe-m2_software-engineering_kicad-coverage
rm -rf "$out"; mv "$1/swe-m2_software-engineering_kicad-harvest" "$out"
# The source without its QA data and demos (the image has both), repacked to keep the upload small.
# CMake adds demos/ as a subdirectory (it only installs them): an empty one is enough.
tmp=$(mktemp -d); COPYFILE_DISABLE=1 tar xzf "$src" -C "$tmp" --exclude='kicad-10.0.8/qa/data' --exclude='kicad-10.0.8/demos'
mkdir -p "$tmp/kicad-10.0.8/demos"; : > "$tmp/kicad-10.0.8/demos/CMakeLists.txt"
COPYFILE_DISABLE=1 tar czf "$out/environment/kicad-src.tar.gz" -C "$tmp" kicad-10.0.8; rm -rf "$tmp"
cat >> "$out/environment/Dockerfile" <<'DOCKER'
# Coverage only: KiCad's build dependencies (Debian's kicad build-deps and what 10.0 adds) and gcovr.
USER root
RUN sed 's/^Types: deb$/Types: deb-src/' /etc/apt/sources.list.d/debian.sources > /etc/apt/sources.list.d/src.sources \
    && apt-get update && apt-get build-dep -y kicad \
    && apt-get install -y --no-install-recommends gcovr libspnav-dev libwxgtk-webview3.2-dev \
        libwxgtk-media3.2-dev libpoppler-glib-dev libnng-dev \
    && rm -rf /var/lib/apt/lists/*
COPY kicad-src.tar.gz /opt/kicad-src.tar.gz
RUN mkdir -p /opt/src && tar xzf /opt/kicad-src.tar.gz -C /opt/src && rm /opt/kicad-src.tar.gz \
    && chown -R dev:dev /opt/src
USER dev
DOCKER
cp "$here/cov_run.py" "$out/solution/"
if [ -n "${3:-}" ]; then cp "$3" "$out/solution/keep.txt"; fi
cat > "$out/solution/solve.sh" <<'SH'
#!/bin/bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
S=/opt/src/kicad-10.0.8 B=/tmp/b K=/tmp/kc
log() { echo "[$(date -u +%H:%M:%S)] $*" | tee -a /out/cov.log; }
mkdir -p /out
log configure
flags="--coverage -fprofile-update=atomic"
cmake -S $S -B $B -G Ninja -DCMAKE_BUILD_TYPE=Release -DKICAD_IPC_API=ON -DKICAD_USE_PCH=OFF \
  -DKICAD_SCRIPTING_WXPYTHON=OFF -DKICAD_BUILD_QA_TESTS=OFF -DKICAD_BUILD_I18N=OFF \
  -DCMAKE_C_FLAGS="$flags" -DCMAKE_CXX_FLAGS="$flags" -DCMAKE_C_FLAGS_RELEASE="-O1 -DNDEBUG" \
  -DCMAKE_CXX_FLAGS_RELEASE="-O1 -DNDEBUG" -DCMAKE_EXE_LINKER_FLAGS=--coverage \
  -DCMAKE_SHARED_LINKER_FLAGS=--coverage -DCMAKE_MODULE_LINKER_FLAGS=--coverage > /out/cmake.log 2>&1
log build
ninja -C $B -j "$(nproc)" kicad-cli eeschema_kiface pcbnew_kiface cvpcb_kiface > /out/build.log 2>&1 || { tail -50 /out/build.log; exit 1; }
log "built"
# The reference solution's layout: plug-ins next to kicad-cli, KiCad's libraries in lib/, data
# and stock libraries from the installed KiCad (the same release).
mkdir -p $K/bin $K/lib
cp $B/kicad/kicad-cli $(find $B -name '_eeschema.kiface' -o -name '_pcbnew.kiface' -o -name '_cvpcb.kiface') $K/bin/
find $B \( -name 'libkicommon.so*' -o -name 'libkigal.so*' -o -name 'libkiapi.so*' -o -name 'libkicad_3dsg.so*' \) \
    -exec cp -a {} $K/lib/ \;
d=/usr/share/kicad
cat > $K/kicad-cli <<EOF
#!/bin/sh
export LD_LIBRARY_PATH="$K/lib" KICAD_STOCK_DATA_HOME="$d" KICAD10_SYMBOL_DIR="$d/symbols" \\
       KICAD10_FOOTPRINT_DIR="$d/footprints" KICAD10_TEMPLATE_DIR="$d/template" KICAD10_3DMODEL_DIR="$d/3dmodels"
exec "$K/bin/kicad-cli" "\$@"
EOF
chmod +x $K/kicad-cli
$K/kicad-cli version | tee -a /out/cov.log
log cases
python3 -I "$here/cases.py" /out/cases.jsonl ${CASE_ARGS:-} > /out/cases.log 2>&1
find $B -name '*.gcda' -delete
log run
keep=(); [ -f "$here/keep.txt" ] && keep=(--keep "$here/keep.txt")
python3 -I "$here/cov_run.py" /out/cases.jsonl $K/kicad-cli --tests "$here" "${keep[@]}" --check 300 \
    --out /out/cov_run.json >> /out/cov.log 2>&1
log gcovr
cd $B
# gcovr 7.2 (Debian 13): --json-summary-pretty is a switch, each output takes its file.
g=(gcovr -r $S --object-directory $B -j "$(nproc)" --exclude '.*/thirdparty/.*' --gcov-ignore-parse-errors=all)
"${g[@]}" --merge-mode-functions=separate --gcov-ignore-errors=all --json-summary /out/cov-summary.json \
    --json-summary-pretty --json /out/cov.json --txt /out/cov.txt > /out/gcovr.log 2>&1 \
  || "${g[@]}" --json-summary /out/cov-summary.json --json /out/cov.json --txt /out/cov.txt > /out/gcovr2.log 2>&1 \
  || { log "gcovr failed: keeping the counters"; tail -20 /out/gcovr2.log
       (cd $B && find . -name '*.gcda' -o -name '*.gcno' | tar -cf - -T - | gzip -1 > /out/gcov-data.tar.gz); }
gcovr --version | head -1 >> /out/cov.log
gzip -9 /out/cov.json || true
gzip -1 /out/cases.jsonl
tail -3 /out/cov.txt | tee -a /out/cov.log
log done
ls -la /out
SH
chmod +x "$out/solution/solve.sh"
sed -i.bak -e 's/kicad-harvest"/kicad-coverage"/' -e 's/^description = .*/description = "Throwaway: measures the line coverage of the kicad-rebuild cases. Oracle agent only."/' \
    -e 's/^timeout_sec = 28800/timeout_sec = 36000/' -e 's/^build_timeout_sec = 3600/build_timeout_sec = 5400/' "$out/task.toml"
rm -f "$out/task.toml.bak"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
mkdir -p /logs/verifier
if [ -s /out/cov-summary.json ]; then echo 1; else echo 0; fi > /logs/verifier/reward.txt
cp /out/cov.log /out/cov_run.json /logs/verifier/ 2>/dev/null || true
SH
echo "$out"
