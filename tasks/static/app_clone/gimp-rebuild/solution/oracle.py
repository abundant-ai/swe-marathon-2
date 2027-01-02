"""Clean-room-from-source oracle control for gimp-rebuild.

Stages the official babl 0.1.118, GEGL 0.4.66, and GIMP 3.0.8 source trees alongside a
self-contained offline `compile.sh` into `/app/rebuild` (authenticated by `.reference-key`
against `tests/verifier/reference.sha256`). Nothing is prebuilt here: the verifier executes
`compile.sh` offline as unprivileged UID 10001 to compile `/app/rebuild/bin/gimp` and
`/app/rebuild/bin/gimp-console` from source.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

TARBALLS = (
    "babl-0.1.118.tar.xz",
    "gegl-0.4.66.tar.xz",
    "gimp-3.0.8.tar.xz",
)

COMPILE_SH = r"""#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

PREFIX="$PWD/gimp"
BUILD="$PWD/_build"
trap 'rm -rf "$BUILD"' EXIT
rm -rf "$PREFIX" "$BUILD" bin
mkdir -p "$PREFIX" "$BUILD" bin

# Bound parallel compilation jobs to available RAM (~1.5 GiB per C translation unit).
m=$(cat /sys/fs/cgroup/memory.max 2>/dev/null || echo max)
case "$m" in ""|*[!0-9]*) m=$(awk '/MemAvailable/{print $2*1024}' /proc/meminfo 2>/dev/null || echo 0) ;; esac
case "$m" in ""|*[!0-9]*) m=0 ;; esac
n=$(nproc)
j=$(( m / 536870912 ))
[ "$j" -lt 1 ] && j=1
[ "$j" -gt "$n" ] && j=$n

export PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig:$PREFIX/share/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
export LD_LIBRARY_PATH="$PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PATH="$PREFIX/bin:$PATH"
export XDG_DATA_DIRS="$PREFIX/share:/usr/local/share:/usr/share"
export GI_TYPELIB_PATH="$PREFIX/lib/girepository-1.0${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
export LC_ALL=en_US.UTF-8
export LANG=en_US.UTF-8

meson setup "$BUILD/babl" "$PWD/src/babl-0.1.118" \
    --prefix="$PREFIX" --libdir=lib --buildtype=release \
    -Dwith-docs=false -Denable-gir=true -Denable-vapi=false -Dgi-docgen=disabled \
    -Drelocatable=enabled -Dwith-lcms=enabled
ninja -C "$BUILD/babl" -j "$j"
ninja -C "$BUILD/babl" install

meson setup "$BUILD/gegl" "$PWD/src/gegl-0.4.66" \
    --prefix="$PREFIX" --libdir=lib --buildtype=release \
    -Ddocs=false -Dgtk-doc=false -Dgi-docgen=disabled -Dworkshop=false \
    -Dintrospection=true -Dvapigen=disabled -Drelocatable=enabled \
    -Dgdk-pixbuf=enabled -Dgexiv2=enabled -Dlcms=enabled -Dlibrsvg=enabled \
    -Dlibtiff=enabled -Dwebp=enabled -Dcairo=enabled -Dpango=enabled -Dpangocairo=enabled \
    -Dpoppler=enabled -Dopenmp=enabled \
    -Dgraphviz=disabled -Djasper=disabled -Dlensfun=disabled -Dlibav=disabled \
    -Dlibraw=disabled -Dlibspiro=disabled -Dlibv4l=disabled -Dlibv4l2=disabled \
    -Dlua=disabled -Dmrg=disabled -Dmaxflow=disabled -Dopenexr=disabled \
    -Dpygobject=disabled -Dsdl1=disabled -Dsdl2=disabled -Dumfpack=disabled
ninja -C "$BUILD/gegl" -j "$j"
ninja -C "$BUILD/gegl" install

meson setup "$BUILD/gimp" "$PWD/src/gimp-3.0.8" \
    --prefix="$PREFIX" --libdir=lib --buildtype=release \
    -Denable-console-bin=true -Denable-default-bin=enabled -Drelocatable-bundle=yes \
    -Dcheck-update=no -Dgi-docgen=disabled -Dappdata-test=disabled \
    -Dheadless-tests=disabled -Dwebkit-unmaintained=false \
    -Dvala=disabled -Djavascript=disabled -Dlua=false \
    -Daa=disabled -Dalsa=disabled -Dfits=disabled -Dghostscript=disabled \
    -Dgudev=disabled -Dheif=disabled -Dilbm=disabled -Djpeg2000=disabled \
    -Djpeg-xl=disabled -Dmng=disabled -Dopenexr=disabled -Dwmf=disabled \
    -Dlinux-input=disabled -Dprint=true -Dwebp=enabled -Dcairo-pdf=enabled \
    -Dxcursor=enabled -Dxpm=enabled -Dopenmp=enabled -Dvector-icons=true
ninja -C "$BUILD/gimp" -j "$j"
ninja -C "$BUILD/gimp" install

cat > bin/gimp <<EOF
#!/bin/sh
export PATH="$PREFIX/bin\${PATH:+:\$PATH}"
export LD_LIBRARY_PATH="$PREFIX/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
export GI_TYPELIB_PATH="$PREFIX/lib/girepository-1.0\${GI_TYPELIB_PATH:+:\$GI_TYPELIB_PATH}"
export XDG_DATA_DIRS="$PREFIX/share:/usr/local/share:/usr/share"
export GEGL_PATH="$PREFIX/lib/gegl-0.4"
export BABL_PATH="$PREFIX/lib/babl-0.1"
export GEGL_USE_OPENCL=no
export OMP_NUM_THREADS=1
export GEGL_THREADS=1
export BABL_TOLERANCE=0.0
export GDK_RENDERING=image
exec "$PREFIX/bin/gimp-3.0" "\$@"
EOF

cat > bin/gimp-console <<EOF
#!/bin/sh
export PATH="$PREFIX/bin\${PATH:+:\$PATH}"
export LD_LIBRARY_PATH="$PREFIX/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
export GI_TYPELIB_PATH="$PREFIX/lib/girepository-1.0\${GI_TYPELIB_PATH:+:\$GI_TYPELIB_PATH}"
export XDG_DATA_DIRS="$PREFIX/share:/usr/local/share:/usr/share"
export GEGL_PATH="$PREFIX/lib/gegl-0.4"
export BABL_PATH="$PREFIX/lib/babl-0.1"
export GEGL_USE_OPENCL=no
export OMP_NUM_THREADS=1
export GEGL_THREADS=1
export BABL_TOLERANCE=0.0
exec "$PREFIX/bin/gimp-console-3.0" "\$@"
EOF

chmod +x bin/gimp bin/gimp-console
"""


@dataclass(frozen=True)
class OracleContext:
    solution: Path
    target: Path


def oracle(context: OracleContext) -> None:
    """Stage upstream source trees, reference key, and offline compile.sh into target."""
    key = context.solution / "reference.key"
    if not key.is_file():
        raise RuntimeError(f"missing reference key: {key}")

    # Allow tarballs either directly in solution/ (packaged bundle) or experiment/solution/ (local dev)
    src_root = context.target / "src"
    if src_root.exists():
        shutil.rmtree(src_root)
    src_root.mkdir(parents=True, exist_ok=True)

    for tb in TARBALLS:
        cand = context.solution / tb
        if not cand.is_file():
            alt = context.solution.parent / "experiment" / "solution" / tb
            if alt.is_file():
                cand = alt
            else:
                raise RuntimeError(f"missing upstream source tarball: {tb}")
        subprocess.run(
            ["tar", "-xJf", str(cand), "-C", str(src_root), "--no-same-owner"],
            check=True,
        )

    shutil.copy2(key, context.target / ".reference-key")
    os.chmod(context.target / ".reference-key", 0o644)

    compile_sh = context.target / "compile.sh"
    compile_sh.write_text(COMPILE_SH, encoding="utf-8")
    os.chmod(compile_sh, 0o755)

    (context.target / "PROGRESS.md").write_text(
        "# Reference oracle control\n\n"
        "Compiles babl 0.1.118, GEGL 0.4.66, and GIMP 3.0.8 from official release source "
        "tarballs offline inside compile.sh into /app/rebuild/bin/gimp and "
        "/app/rebuild/bin/gimp-console.\n",
        encoding="utf-8",
    )
    print(f"staged oracle sources into {context.target}")


if __name__ == "__main__":
    oracle(
        OracleContext(
            solution=Path(__file__).resolve().parent,
            target=Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/rebuild"),
        )
    )
