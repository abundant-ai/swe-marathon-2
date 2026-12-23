# Reimplement OpenSCAD

## Goal

Build a new implementation of OpenSCAD 2026.11-RC1 from scratch whose externally observable
behaviour matches the installed one: language, geometry, files read and written, rendered images,
command line and GUI.

OpenSCAD is a programmer's solid modeller: it evaluates `.scad` programs with constructive solid
geometry, renders 2D and 3D views, and exports models for 3D printing, CNC machining and laser
cutting.

## Context

- OpenSCAD 2026.11-RC1 is installed as `/usr/local/bin/openscad`. Run it freely (CLI or GUI), but
  do not read the program file.
- Its resources live in `/usr/local/share/openscad` (colour schemes, fonts, bundled libraries,
  examples, templates and shaders); you may read and ship them.
- The offline manual is in `/app/docs/manual` (predating this release) and the man page in
  `/app/docs/openscad.1`. Where they disagree with the installed program, the program governs.
- Installed libraries you may use (headers included): Qt 6, QScintilla, OpenCSG, lib3mf,
  FreeType, HarfBuzz, Fontconfig, Eigen, GMP, MPFR, Boost, libzip, cairo, double-conversion and
  Mesa's OpenGL.
- Write the geometry yourself: mesh and polygon booleans, hulls, Minkowski sums, offsets,
  extrusions, triangulation, and mesh checks and repairs. CGAL, Manifold and Clipper2 are not
  installed; do not use them, Boost.Geometry, Boost.Polygon, GLU's tessellator, Qt's polygon set
  operations or copies of any other geometry library.
- There is no display by default. `Xvfb` provides one, and `xdotool`, `xclip` and ImageMagick's
  `import` drive, read the clipboard of and screenshot any program on it, including OpenSCAD.
  OpenGL renders in software.
- There is no network access. You have 12 hours (`bash /app/timer.sh` shows remaining time).

## Scope

Everything the installed OpenSCAD does, except experimental features (`--enable`, Python, the AI
assistant), remote print services and `--info`. Excluded items still appear where OpenSCAD shows
them: `--help` lists `--info`, and the Preferences dialog keeps its 3D Print page.

Match the installed program across the OpenSCAD language and library path (`OPENSCADPATH` and
bundled libraries), 2D/3D geometry and rendering under both backends (`--backend Manifold`, the
default, and `CGAL`), every input and output format (including `-O` settings from `--help-export`
and standard I/O), every option from `openscad --help` (matching `--help`, `--help-export` and
`--version` text, warnings, errors, file names, line numbers and exit codes, including on invalid
input), and the full GUI. Settings are stored in `~/.config/OpenSCAD/OpenSCAD.conf` under the
same names and take effect the same way.

## Clean-room rules

Learn OpenSCAD's behaviour only by running the installed program through its normal interface
(arguments, input files, standard I/O, written files, windows), and from `/usr/local/share/openscad`
and the manual.

- Do not reproduce OpenSCAD's source code from memory or any other copy.
- Do not decompile, disassemble or trace the installed program (`objdump`, `gdb`, `strace`,
  `ltrace`, `perf` and the like). Any tool is fine on your own binaries.
- Do not wrap, copy or call the installed program.

## What to deliver

Deliver your source in `/app/rebuild` and a build script `/app/rebuild/compile.sh`. Run with
`bash` from `/app/rebuild` on a fresh copy of your source (without OpenSCAD,
`/usr/local/share/openscad`, the manual or network access), it must build `/app/rebuild/bin/openscad`
from source within two hours. Before `compile.sh` runs, `/app/rebuild/bin` and compiled files
elsewhere in `/app/rebuild` (executables, shared or static libraries, object files) are deleted,
so keep no source in `bin`. File permissions such as the execute bit may not survive the copy, so
do not rely on them.

At run time, OpenSCAD is absent, `/app/rebuild` is read-only to the running user, `HOME` is a new
empty directory, and `DISPLAY` points to an X server for GUI runs. Everything needed at run time
must live in `/app/rebuild` with no caller setup; shipped resources from `/usr/local/share/openscad`
belong in `/app/rebuild/share/openscad`. Every invocation must finish within 120 seconds, a full
parallel batch across available CPUs within 3 hours, and large models within three times the
installed OpenSCAD's time on the same machine plus a 0.5-second startup allowance.

The GUI is driven like OpenSCAD's at both 1280x800 and narrower half-screen widths (around
800x836, where toolbar overflow menus appear as in OpenSCAD), via keyboard shortcuts, menus and
item order, dialog buttons and default keys, and clicks on widgets in the default layout. Its
main window uses X class `openscad` and title `<file> — OpenSCAD` (em dash). Ctrl+Q quits; in the
unsaved-changes dialog, Tab and Space move from the default Save All button to Discard. Visible
state, window and dialog titles, clipboard contents (Edit's Copy actions including Copy Viewport
items, plus Select All and Copy in the editor, console and text windows), written files and
settings must match OpenSCAD's. Widgets are also read through AT-SPI over D-Bus (provided by Qt 6
when `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1` and `DBUS_SESSION_BUS_ADDRESS` are set): every visible
menu item, button, tab, label, check box, combo box, spin box and slider in order with its text,
shortcut, tooltip, value and checked/disabled state. `python3` with `gi.repository.Atspi` is
installed to inspect yours; the installed OpenSCAD does not report to it.

Organise the codebase modularly, separating language, geometry, importers and exporters, renderer
and GUI behind clear interfaces so the CLI and GUI share one implementation. You choose the
languages, structure and names.

You may optionally keep handoff notes in `/app/rebuild/PROGRESS.md` recording what works, how you
checked it against the installed OpenSCAD, and what remains.
