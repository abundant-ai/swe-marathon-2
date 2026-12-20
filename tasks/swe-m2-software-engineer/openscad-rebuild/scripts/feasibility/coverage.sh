#!/bin/bash
# Coverage of OpenSCAD's own suite and one scripted GUI session, inside oscad-gold:rc1.
# /bc should be a volume: the gcov build is kept between runs. Steps skip what is done.
#   docker run --rm -v oscad-bc:/bc -v .../feasibility:/s:ro -v OUT:/out oscad-gold:rc1 bash /s/coverage.sh
set -u
apt-get update -qq >/dev/null; apt-get install -y -qq python3-venv xdotool >/dev/null 2>&1
[ -x /bc/v/bin/gcovr ] || { python3 -m venv /bc/v && /bc/v/bin/pip -q install gcovr==8.3; }
if [ ! -x /bc/openscad ]; then
  # No debug info (too big for the disk) and counters next to the objects, not in each cwd.
  sed -i 's/"-g -O0 --coverage -fprofile-arcs -ftest-coverage -fprofile-dir=.gcov"/"-O0 --coverage"/' /src/CMakeLists.txt
  cmake -S /src -B /bc -G Ninja -DCMAKE_BUILD_TYPE=None -DPROFILE=ON -DEXPERIMENTAL=OFF -DENABLE_PYTHON=OFF \
    -DUSE_CCACHE=OFF -DENABLE_TESTS=ON >/out/cov-cmake.log 2>&1
  cmake --build /bc -j 8 >/out/cov-build.log 2>&1 || { echo build failed; exit 1; }
fi
[ -x /bc/tests/venv/bin/python ] && /bc/tests/venv/bin/python -c "import numpy, PIL" 2>/dev/null || {
  rm -rf /bc/tests/venv; python3 -m venv /bc/tests/venv && /bc/tests/venv/bin/python -m pip -q install numpy pillow; }
find /bc -name '*.gcda' -delete
G="/bc/v/bin/gcovr -r /src /bc --object-directory /bc --filter /src/src/ --exclude /src/src/ext/ \
  --exclude-throw-branches --gcov-ignore-errors=no_working_dir_found --gcov-ignore-parse-errors=negative_hits.warn_once_per_file -j 8"
Xvfb :5 -screen 0 1024x768x24 >/dev/null 2>&1 & export DISPLAY=:5; sleep 2
(cd /bc && timeout 2700 ctest -j8 --timeout 120 > /out/cov-ctest.log 2>&1)
grep "tests passed" /out/cov-ctest.log
$G --json-summary /out/suite.json --txt /out/suite-files.txt > /out/suite-gcovr.log 2>&1
tail -2 /out/suite-files.txt
# One scripted GUI session on top, then the union.
mkdir -p /work && cp /s/a.scad /work/a.scad && ln -sf /bc/openscad /usr/local/bin/openscad
timeout 300 bash /s/gui_session.sh /out/gui >/out/gui.log 2>&1
$G --json-summary /out/union.json --txt /out/union-files.txt > /out/union-gcovr.log 2>&1
tail -2 /out/union-files.txt
