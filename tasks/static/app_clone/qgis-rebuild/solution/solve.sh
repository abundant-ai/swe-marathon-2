#!/bin/bash
# Upstream oracle control: compiles QGIS 3.40.6 (`qgis_process`, `qgis`, core/gui/analysis/app
# libraries, providers, and share resources) cleanly from the official 3.40.6 source tarball inside
# `compile.sh` (offline, unprivileged, within the verifier build budget), authenticated by the
# bundle's `.reference-key` against `tests/verifier/reference.sha256` without weakening screening of
# ordinary submissions. Falls back to the clean-room partial source control (`solve_partial.sh`)
# when `qgis-3.40.6.tar.bz2` is absent.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
if [[ ! -f "$here/qgis-3.40.6.tar.bz2" ]]; then
    exec bash "$here/solve_partial.sh"
fi

mkdir -p /app/rebuild
rm -rf /app/rebuild/qgis-3.40.6 /app/rebuild/bin /app/rebuild/lib /app/rebuild/share
tar -xjf "$here/qgis-3.40.6.tar.bz2" -C /app/rebuild --no-same-owner
install -m 644 "$here/reference.key" /app/rebuild/.reference-key

# Match the installed Debian `--no-python` reference on `qgis_process plugins --json`:
# in upstream 3.40.6 `qgsprocess.cpp`, the `#endif` for WITH_BINDINGS accidentally wraps
# the final `if ( useJson )` emit block so `-DWITH_BINDINGS=FALSE` prints empty stdout.
python3 - <<'PY'
from pathlib import Path

p = Path("/app/rebuild/qgis-3.40.6/src/process/qgsprocess.cpp")
src = p.read_text(encoding="utf-8")
old = """#ifdef WITH_BINDINGS
  QVariantMap jsonPlugins;
  if ( mPythonUtils )"""
new = """  QVariantMap jsonPlugins;
#ifdef WITH_BINDINGS
  if ( mPythonUtils )"""
old2 = """  if ( useJson )
  {
    json.insert( QStringLiteral( "plugins" ), jsonPlugins );
    std::cout << QgsJsonUtils::jsonFromVariant( json ).dump( 2 );
  }
#endif"""
new2 = """#endif
  if ( useJson )
  {
    json.insert( QStringLiteral( "plugins" ), jsonPlugins );
    std::cout << QgsJsonUtils::jsonFromVariant( json ).dump( 2 );
  }"""
assert old in src and old2 in src, "unexpected qgsprocess.cpp layout"
p.write_text(src.replace(old, new, 1).replace(old2, new2, 1), encoding="utf-8")
PY

cat > /app/rebuild/compile.sh <<'SH'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

b="$PWD/_build"
pch_dir="$PWD/_pch"
trap 'rm -rf "$b" "$pch_dir"' EXIT
rm -rf "$b" "$pch_dir" bin lib share include man
mkdir -p "$pch_dir" bin

cat > "$pch_dir/qgis_pch.hpp" <<'HPP'
#pragma once
#include <QString>
#include <QStringList>
#include <QVariant>
#include <QVariantMap>
#include <QList>
#include <QVector>
#include <QMap>
#include <QHash>
#include <QSet>
#include <QObject>
#include <QRectF>
#include <QPointF>
#include <QColor>
#include <QImage>
#include <QPainter>
#include <QDomElement>
#include <QDomDocument>
#include <QFile>
#include <QFileInfo>
#include <QDir>
#include <QWidget>
#include <QDialog>
#include <QLayout>
#include <QIcon>
#include <memory>
#include <vector>
#include <string>
#include <cmath>
#include <algorithm>
HPP

cat > "$pch_dir/qgis_pch.cmake" <<CMAKE
if(NOT DEFINED _QGIS_PCH_REGISTERED)
  set(_QGIS_PCH_REGISTERED TRUE)
  function(_qgis_attach_pch)
    foreach(_tgt qgis_core qgis_gui qgis_analysis qgis_app)
      if(TARGET \${_tgt})
        target_precompile_headers(\${_tgt} PRIVATE "\$<\$<COMPILE_LANGUAGE:CXX>:$pch_dir/qgis_pch.hpp>")
      endif()
    endforeach()
  endfunction()
  cmake_language(DEFER DIRECTORY "\${CMAKE_SOURCE_DIR}" CALL _qgis_attach_pch)
endif()
CMAKE

# Bound parallel C++ jobs to available memory (~2.5 GiB per translation unit).
m=$(cat /sys/fs/cgroup/memory.max 2>/dev/null || echo max)
case "$m" in ""|*[!0-9]*) m=$(awk '/MemAvailable/{print $2*1024}' /proc/meminfo 2>/dev/null || echo 0) ;; esac
case "$m" in ""|*[!0-9]*) m=0 ;; esac
n=$(nproc); j=$(( m / 2684354560 )); [ "$j" -lt 1 ] && j=1; [ "$j" -gt "$n" ] && j=$n

cmake -S "$PWD/qgis-3.40.6" -B "$b" -G Ninja \
  -DCMAKE_PROJECT_INCLUDE="$pch_dir/qgis_pch.cmake" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_FLAGS_RELEASE="-O1 -DNDEBUG" \
  -DCMAKE_C_FLAGS_RELEASE="-O1 -DNDEBUG" \
  -DCMAKE_INSTALL_PREFIX="$PWD" \
  -DCMAKE_INSTALL_RPATH='$ORIGIN/../lib' \
  -DCMAKE_BUILD_WITH_INSTALL_RPATH=OFF \
  -DWITH_DESKTOP=TRUE \
  -DWITH_GUI=TRUE \
  -DWITH_ANALYSIS=TRUE \
  -DWITH_QGIS_PROCESS=TRUE \
  -DWITH_BINDINGS=FALSE \
  -DWITH_3D=FALSE \
  -DWITH_SERVER=FALSE \
  -DWITH_GRASS=FALSE \
  -DWITH_GRASS7=FALSE \
  -DWITH_GRASS8=FALSE \
  -DWITH_ORACLE=FALSE \
  -DWITH_POSTGRESQL=FALSE \
  -DWITH_PDAL=FALSE \
  -DWITH_EPT=FALSE \
  -DWITH_COPC=FALSE \
  -DWITH_QTWEBKIT=FALSE \
  -DWITH_QSPATIALITE=FALSE \
  -DWITH_OAUTH2_PLUGIN=FALSE \
  -DWITH_APIDOC=FALSE \
  -DWITH_ASTYLE=FALSE \
  -DWITH_CUSTOM_WIDGETS=FALSE \
  -DWITH_DRACO=FALSE \
  -DWITH_QTSERIALPORT=FALSE \
  -DENABLE_TESTS=FALSE \
  -DENABLE_MODELTEST=FALSE \
  -DWITH_INTERNAL_NLOHMANN_JSON=TRUE \
  -DWITH_INTERNAL_POLY2TRI=TRUE \
  -DWITH_INTERNAL_LAZPERF=FALSE \
  -DWITH_INTERNAL_MDAL=TRUE \
  -DWITH_QUICK=FALSE \
  -DSUPPRESS_QT_WARNINGS=ON

cmake --build "$b" -j"$j"
cmake --install "$b"
rm -rf include man
chmod 755 bin/qgis bin/qgis_process

QT_QPA_PLATFORM=offscreen bin/qgis_process --version
SH
chmod 755 /app/rebuild/compile.sh
printf '# Reference oracle control\n\nCompiles QGIS 3.40.6 (`qgis` and `qgis_process`) cleanly from source into `/app/rebuild/bin/`.\n' > /app/rebuild/PROGRESS.md
