# Reimplement GIMP 3.0.8

## Goal

Build a clean-room implementation of **GIMP 3.0.8** from scratch whose externally observable
behavior matches the installed program across its raster editing engine (multi-layer compositing,
blend modes, layer masks, channels, selections, geometric transforms, color spaces and adjustments,
histograms, filters, text layers, paths, and painting), file format I/O (XCF, PSD, PNG, JPEG,
TIFF, WebP, BMP, GIF, PPM, TGA, SVG import, PDF export/import, and metadata/ICC/resolution
round-trips), headless batch CLI (`gimp -i -b` and `gimp-console -i -b` with Script-Fu), and
interactive desktop GUI.

Paths, timestamps, build identifiers, and generated temporary IDs may differ. Lossy image codecs
(JPEG, lossy WebP), resampled transforms, and antialiased or hinted text allow bounded visual and
numeric tolerance while preserving exact canvas dimensions, channel and alpha structure, pixel
fidelity, XCF/PSD layer/mask/mode/metadata semantics, and CLI exit codes.

## Context

- GIMP 3.0.8 is installed at `/usr/local/bin/gimp` and `/usr/local/bin/gimp-console`. You may run
  both freely (headless or on a virtual X display), but do not read their executable files.
- Stock data resources (brushes, gradients, palettes, patterns, icons, themes, menus) are in
  `/app/resources`; offline documentation (man pages and release documentation) is in
  `/app/docs`. Where documentation disagrees with the installed program, the installed program
  governs.
- Permitted system libraries (headers included): GTK 3, Cairo, Pango, HarfBuzz, FreeType,
  Fontconfig, GLib/GIO, GdkPixbuf, ATK, JSON-GLib, LittleCMS 2 (`lcms2`), Exiv2/gexiv2, libpng,
  libjpeg, libtiff, libwebp, zlib, bzip2, liblzma, libarchive, librsvg, poppler-glib, libmypaint,
  and X11 libraries. Implement the pixel-format, compositing, graph/filter, color, selection,
  transform, XCF/PSD, Script-Fu batch, and editor subsystems yourself; do not use `libgimp*`,
  `libgegl*`, `libbabl*`, ImageMagick, GraphicsMagick, OpenCV, scikit-image, or libvips.
- Rendering is pure CPU (`GEGL_USE_OPENCL=no`, `OMP_NUM_THREADS=1`, `GEGL_THREADS=1`) against the
  container's pinned system fonts (`DejaVu Sans`, `DejaVu Serif`, `DejaVu Sans Mono`,
  `Liberation Sans`).
- Local exclusions compared to upstream: update checks, online help browser, external Python, Lua,
  JavaScript, and Vala plug-in interpreters, hardware tablet/MIDI/ALSA/scanner devices, physical
  printing, and optional formats disabled in the installed build (HEIF, OpenEXR, JPEG XL, JPEG
  2000, FITS, WMF, Ghostscript, MNG, AA, ILBM).
- No X display runs by default (`Xvfb`, `xdotool`, `xclip`, and `scrot` are available for local GUI
  testing). There is no network access. You have **12 hours** (`bash /app/timer.sh` shows remaining
  time).

## Clean-room rules

Learn GIMP's behavior solely by running `/usr/local/bin/gimp` and `/usr/local/bin/gimp-console`
through their normal interfaces (CLI arguments, batch scripts, stdin/stdout/stderr, input/output
files, and GUI windows) and by reading `/app/docs` and `/app/resources`.

- Do not reproduce GIMP, GEGL, or babl source code from memory or any external copy.
- Do not decompile, disassemble, inspect, or trace the installed binaries or libraries (`objdump`,
  `gdb`, `strace`, `ltrace`, `perf`, and the like). Any tool is fine on binaries you build yourself.
- Do not wrap, copy, link against, or invoke the installed GIMP, GEGL, or babl binaries or
  libraries. You may copy non-code data assets from `/app/resources` into `/app/rebuild` if your
  program needs them at run time.

## Deliverables and runtime contract

Deliver your source code and build script `/app/rebuild/compile.sh` in `/app/rebuild`.

- Before `compile.sh` runs, `/app/rebuild/bin`, any compiled artifacts (ELF binaries, static
  archives, LLVM bitcode, WebAssembly, Python bytecode), opaque or oversized archives (`zstd`,
  `7z`, `rar`, nested more than three levels deep, larger than 256 MiB compressed, or larger than
  4 GiB unpacked), and symlinks pointing outside `/app/rebuild` are deleted. Keep no source files
  in `bin/`, and do not rely on file execute bits surviving copy.
- `bash compile.sh` runs from `/app/rebuild` on a fresh copy of your source as an unprivileged user
  with empty `HOME` and `TMPDIR`, without network access, and without the installed GIMP,
  `/app/docs`, or `/app/resources` present. It must finish within **2 hours** and produce
  `/app/rebuild/bin/gimp` and `/app/rebuild/bin/gimp-console` (`gimp-console` may be a separate
  binary or a launcher/symlink to `gimp` that operates headless without `DISPLAY`).
- At run time, the installed GIMP is absent, `/app/rebuild` is read-only to the running user,
  `HOME`, `TMPDIR`, and `XDG_*` are fresh empty directories, networking is disabled, pure-CPU
  environment variables are set (`GEGL_USE_OPENCL=no`, `OMP_NUM_THREADS=1`, `GEGL_THREADS=1`), and
  `DISPLAY` is set for GUI sessions. Everything needed at run time must live inside `/app/rebuild`
  with no external caller setup.
- Each headless CLI invocation must complete within **120 seconds** and stay within **2 GiB**
  physical resident memory (RSS), without hanging or leaving background processes behind.
- Headless CLI and desktop GUI entry points must observe consistent editing behavior and
  interoperate cleanly on persistent `.xcf` projects and exported files. Implementation language,
  architecture, build system, and layout are your choice.

You may optionally maintain `/app/rebuild/PROGRESS.md` summarizing implemented features, validation
performed against the installed GIMP, and remaining gaps.
