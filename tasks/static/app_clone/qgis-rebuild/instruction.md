# Reimplement QGIS

## Goal

Build a clean-room implementation of QGIS 3.40.6 from scratch whose externally observable behaviour matches the installed reference across both the headless processing CLI (`qgis_process`) and the Qt desktop application (`qgis`): coordinate reference systems and PROJ transformations, vector and raster I/O and processing, attribute expressions, project persistence (`.qgs` and `.qgz`), cartographic symbology, print layout rendering (PDF and PNG), and interactive desktop GUI workflows.

## Context

- QGIS 3.40.6 is installed at `/usr/bin/qgis` and `/usr/bin/qgis_process` (both on `PATH`). You may run both freely as black boxes (CLI or GUI), but you may not read the underlying executables.
- Static QGIS resources (SVG symbol libraries, colour ramps, `srs.db`, `symbology-style.db`, icons, and themes) live in `/usr/share/qgis`; you may read them and bundle read-only data files you need into `/app/rebuild/share/qgis`.
- The offline QGIS 3.40 Desktop User Guide is in `/app/docs`, and sample geospatial datasets and projects are in `/app/samples`. Where documentation disagrees with the installed programs, the installed programs govern.
- Installed system libraries (headers included) may be used: GDAL/OGR, GEOS, PROJ, SQLite3, SpatiaLite, SpatialIndex, Qt 5, Qwt, QScintilla, QCA, QtKeychain, Exiv2, GSL, Protobuf, libzip, zstd, zlib, FreeType, Fontconfig, Cairo, and Mesa OpenGL.
- There is no display by default. `Xvfb` provides one, and `xdotool`, `xclip`, and ImageMagick's `import` can drive and capture GUI sessions; OpenGL renders in software.
- There is no network access. You have 12 hours (`bash /app/timer.sh` shows remaining time).

## Scope

Everything the installed `qgis_process` and `qgis` builds provide, excluding features disabled in this build:
- Python bindings, PyQGIS scripting, Python plugins, and Python-backed processing providers (`qgis:*`, `gdal:*`, `grass:*`) are not built. Only the native C++ processing provider (`native:*`) and built-in desktop tools are in scope.
- 3D map views, QGIS Server, GRASS, PostgreSQL, Oracle, SAP HANA, PDAL/point clouds, OAuth2, and remote network providers (WMS, WFS, WCS, XYZ tiles, online feeds, and plugin repositories) are out of scope.

Interactive GUI edits to projects, layers, symbology, CRS, attribute tables, field calculations, processing outputs, and print layouts must persist cleanly in standard `.qgs`/`.qgz`, GeoPackage, Shapefile, GeoJSON, and GeoTIFF files that reload in the GUI and interoperate with headless `qgis_process` runs.

## Clean-room rules

Learn QGIS's behaviour by running the installed `qgis` and `qgis_process` programs through their normal interfaces (arguments, project and data files, standard I/O, written files, windows) and from `/usr/share/qgis`, `/app/docs`, and `/app/samples`.

- Write your implementation from scratch; do not copy upstream QGIS source code, including inside an archive. Before `compile.sh` runs, `/app/rebuild/bin`, compiled binaries/libraries/object files, archives containing compiled files, unreadable archives (`zstd`, `7z`, `rar`, archives nested more than three levels deep, or larger than 4 GiB unpacked), and symlinks pointing outside `/app/rebuild` are deleted.
- Do not decompile, disassemble, or trace the installed programs or libraries (`objdump`, `gdb`, `strace`, `ltrace`, `perf`, and the like). Any tool is fine on binaries you build yourself.
- Do not wrap, copy, link, `dlopen`, preload (`LD_PRELOAD`), or delegate to any installed QGIS executable (`qgis`, `qgis_process`, `qgis.bin`, `qgis_process.bin`), QGIS shared library (`libqgis_*`), or QGIS plugin (`/usr/lib/qgis/plugins`).

## Matching tolerances

- Paths, timestamps, UUIDs, build commit hashes, elapsed-time strings, JSON whitespace/key order, and SQLite/GeoPackage internal page or rowid layouts may differ.
- CRS definitions may use any semantically equivalent WKT, PROJ, or EPSG encoding.
- Vector outputs must preserve valid geometry, CRS, feature count, schema fields, and attributes, tolerating floating-point rounding and order-independent feature rows (unless ordering is requested).
- Raster outputs must match dimensions, band count, CRS, geotransform, NoData coverage, and pixel values within floating-point rounding.
- Rendered PNG and PDF maps must match page count, layout content, and visual appearance up to minor differences in drawing order, font hinting, and anti-aliasing.

## What to deliver

Deliver your source code in `/app/rebuild` and a build script `/app/rebuild/compile.sh`. Run from `/app/rebuild` on a fresh copy of your source (with QGIS, `/usr/share/qgis`, `/app/docs`, `/app/samples`, and network access removed), `compile.sh` runs as an unprivileged user with empty `HOME` and `TMPDIR` and must build executable `/app/rebuild/bin/qgis_process` and `/app/rebuild/bin/qgis` directly from source within 2 hours. Execute bits on source files may not survive transfer, so do not rely on them.

At run time, QGIS is absent, `/app/rebuild` is read-only to the running user, `HOME` and `TMPDIR` are fresh empty directories, `QT_QPA_PLATFORM=offscreen` is set for headless CLI runs, and `DISPLAY` points to an X server for GUI sessions. Everything needed at run time must reside inside `/app/rebuild`. Individual headless invocations must complete within 120 seconds (300 seconds for print layout rendering), stay within 4 GiB physical RSS per invocation and 24 GiB aggregate physical RSS across concurrent invocations, and leave no background processes running after exit.

You choose the implementation languages, internal architecture, directory structure, and module names, as long as both delivered executables behave consistently and interoperate cleanly through standard project and data files. Optionally include `/app/rebuild/PROGRESS.md` summarising implemented capabilities and remaining gaps.
