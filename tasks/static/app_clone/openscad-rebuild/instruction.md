# Reimplement OpenSCAD

## Goal

Build a new implementation of OpenSCAD 2026.11-RC1 from scratch, whose externally observable
behaviour matches the installed one: the language, the geometry it produces, every file it reads
and writes, the images it renders, its command line and its graphical user interface.

OpenSCAD is a solid modeller for programmers. A model is a program in the OpenSCAD language;
OpenSCAD evaluates it, combines the shapes it describes with constructive solid geometry, shows
the result in a 3D view and exports it for 3D printing, CNC machining and laser cutting.

## Context

- OpenSCAD 2026.11-RC1 is installed as `/usr/local/bin/openscad`. You can run it as often as you
  like, from the command line or as a GUI, but not read the program file.
- Its resources are in `/usr/local/share/openscad`: colour schemes, fonts, the bundled libraries,
  the examples, templates and shaders. You may read these files and ship them with your rebuild.
- The OpenSCAD manual is in `/app/docs/manual` (the offline edition, which predates this release)
  and the manual page in `/app/docs/openscad.1`. Where they and the installed program disagree,
  the program is right.
- The libraries OpenSCAD itself builds on, except its geometry kernels, are installed with their
  headers and you may use them: Qt 6 and QScintilla, OpenCSG, lib3mf, FreeType, HarfBuzz and
  Fontconfig, Eigen, GMP and MPFR, Boost, libzip, cairo, double-conversion and Mesa's OpenGL.
- The geometry is yours to write: boolean operations on meshes and polygons, hulls, Minkowski
  sums, offsets, extrusions, triangulation and the checks and repairs of meshes. CGAL, Manifold
  and Clipper2 are not installed, and neither they, Boost.Geometry, Boost.Polygon, GLU's
  tessellator, Qt's polygon set operations nor copies of any other geometry library may be used.
- There is no display by default. `Xvfb` provides one, and `xdotool`, `xclip` and ImageMagick's
  `import` let you drive, read the clipboard of and screenshot any program on it, the installed
  OpenSCAD included. OpenGL is rendered in software.
- There is no network access.
- You have 12 hours. Run `bash /app/timer.sh` to check how much wall-clock time remains.

## Scope

Everything the installed OpenSCAD does, except its experimental features (those behind
`--enable`, Python, the AI assistant), remote print services and `--info`. The excluded parts
still show where OpenSCAD shows them: `--help` lists `--info`, and the
Preferences dialog keeps its 3D Print page.

- The language: values and their operators, ranges, list comprehensions, functions and function
  literals, objects, modules and children, `include` and `use` with the library path
  (`OPENSCADPATH` and the bundled libraries), special variables (`$fn`, `$fa`, `$fs`, `$t`,
  `$preview`, `$children`, the viewport variables and the rest), every built-in function and
  module, `echo`, `assert`, and the warnings and errors OpenSCAD reports, worded as OpenSCAD words
  them, with the same file names and line numbers.
- Geometry: 2D and 3D primitives, transformations, boolean operations, `hull`, `minkowski`,
  `offset`, `projection`, `linear_extrude`, `rotate_extrude`, `surface`, `resize`, `polyhedron`,
  `text` with fonts, alignment, direction and script, colour, the `!`, `#`, `%` and `*`
  modifiers, both geometry backends (`--backend Manifold`, the default, and `CGAL`), and the
  checks and messages for invalid or degenerate input.
- Files read: `.scad` from a file or standard input, `import()` of STL (ASCII and binary), OFF,
  OBJ, 3MF, SVG, DXF, JSON and the images and data files `surface()` takes, with their
  options, and the customizer's parameter files.
- Files written: echo, AST, CSG, term, STL (ASCII and binary), OFF, OBJ, WRL, 3MF, POV,
  DXF, SVG, PDF, PNG and parameter (`.param` JSON) output, with every `-O` export setting that
  `--help-export` lists, to files or standard output.
- The command line: every option `openscad --help` lists (`-o`, `--export-format`, `-D`, `-p`,
  `-P`, `--summary`, `--summary-file`, `--camera`, `--autocenter`, `--viewall`, `--imgsize`,
  `--projection`, `--render`, `--preview`, `--view`, `--colorscheme`, `--csglimit`,
  `--animate`, `--animate-sharding`, `-d`, `-m`, `-q`, `--hardwarnings`, the trace and
  parameter-check options, ...), with the same output, messages and exit codes, including for
  wrong arguments and models that fail. `--help`, `--help-export` and `--version` print the same
  text as the installed program.
- Rendering: PNG images of the preview, the thrown-together preview and the full render with
  every colour scheme, view option, camera form and projection, the same model framed the same
  way and coloured the same way.
- The GUI, as one window like OpenSCAD's: the editor (syntax colouring, line numbers, find and
  replace, comments and indentation, bookmarks, templates, number nudging, errors marked in the
  code), the 3D view with its mouse control, toolbar and View menu, the console, the File, Edit,
  Design, View, Window and Help menus with their keyboard shortcuts, tabs and multiple windows,
  the welcome screen, the export dialogs, the customizer, animation, error log, font list, colour
  list and viewport control panels, measurement, the Display AST / CSG tree / CSG products
  windows, and the Preferences dialog. Settings are kept where OpenSCAD keeps them
  (`~/.config/OpenSCAD/OpenSCAD.conf`), under the same names, and take effect the same way.

## Clean-room rules

Learn what OpenSCAD does only from running the installed program through its normal interface
(arguments, input files, standard input and output, the files it writes, its windows), from
`/usr/local/share/openscad` and from the manual.

- Do not reproduce OpenSCAD's source code from memory or any other copy.
- Do not decompile, disassemble or trace the installed program (`objdump`, `gdb`, `strace`,
  `ltrace`, `perf` and the like). Any tool is fine on programs you build yourself.
- Do not wrap, copy or call the installed program.

## What to deliver

Your source code in `/app/rebuild` and a build script `/app/rebuild/compile.sh`. Run from
`/app/rebuild` on a fresh copy of your source, in this environment but without OpenSCAD, its
resources in `/usr/local/share/openscad` or the manual, without network access and within two
hours, it builds the program `/app/rebuild/bin/openscad`. Copy any resources you ship into
`/app/rebuild` beforehand. `compile.sh` must build `/app/rebuild/bin/openscad` from your source.
Before `compile.sh` runs, `/app/rebuild/bin` is removed and compiled files left anywhere
else in `/app/rebuild` (executables, shared or static libraries, object files) are deleted, so
keep no source in `bin`. `compile.sh` is run with `bash`; file permissions such as the execute
bit may not survive the copy, so do not rely on them.

Your program will run where OpenSCAD is not installed, as a user that cannot write to
`/app/rebuild`, with `HOME` set to a new empty directory and, for the GUI, `DISPLAY` set to an X
server. Everything it needs at run time must be in `/app/rebuild` and found without any setup by
the caller; resources from `/usr/local/share/openscad` that you ship belong in
`/app/rebuild/share/openscad`. It should run about as fast as the installed OpenSCAD: every
invocation must complete within 120 seconds, and running a full parallel batch of models across
the available CPUs must finish within 3 hours. Large models (many objects, fine `$fn`, deep CSG
trees, Minkowski sums and hulls, long extrusions, big imports and long computations in the
language) must produce the right result within three times the installed OpenSCAD's time on the
same machine, plus a 0.5-second startup allowance.

The GUI is used the way OpenSCAD's is, on a 1280x800 screen as well as at narrower half-screen
widths (around 800x836, where toolbar overflow menus appear as in OpenSCAD): through its keyboard shortcuts,
its menus and the order of their items, its dialogs' buttons and default keys, and clicks at the
places of OpenSCAD's widgets in its default layout. Its main window has the X class `openscad`
and the title `<file> — OpenSCAD` (with an em dash). Ctrl+Q quits; in the unsaved-changes
question, Tab and Space go from the default Save All button to Discard. What it shows, the titles
of its windows and dialogs, what it puts on the clipboard (Edit's Copy actions, including the
Copy Viewport items, and Select All and Copy in the editor, the console and the text windows),
the files it writes and the settings it keeps should all match OpenSCAD's. Its widgets are also
read through the accessibility interface (AT-SPI over D-Bus, which Qt 6 applications provide when
`QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1` and `DBUS_SESSION_BUS_ADDRESS` are set): for each visible menu
item, button, tab, label, check box, combo box, spin box and slider, in order, its text, shortcut,
tooltip, value and whether it is checked or disabled, as on OpenSCAD's screen. `python3` with
`gi.repository.Atspi` is installed to inspect yours; the installed OpenSCAD does not report to it.

Organising the codebase modularly is recommended—separating the language, geometry, importers and
exporters, renderer and GUI behind clear interfaces so the command line and GUI share one
implementation. You choose the languages, structure and names.

You may optionally keep handoff notes in `/app/rebuild/PROGRESS.md` recording which parts of the
language, formats, options and GUI work, how you checked them against the installed OpenSCAD, and
what remains.
