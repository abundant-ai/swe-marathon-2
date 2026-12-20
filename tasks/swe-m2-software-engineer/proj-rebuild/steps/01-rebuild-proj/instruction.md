# Reimplement PROJ

## Goal

Build a new implementation of PROJ 9.9.0 from scratch, whose externally observable behaviour
matches the installed one: its command-line programs, its C library and its access to grids over
the network.

PROJ is the coordinate transformation software underneath GDAL, QGIS, PostGIS and most other
geospatial tools. It converts coordinates between map projections and between coordinate
reference systems, using the EPSG and other registries in its database and, where a
transformation needs one, a grid of datum or geoid corrections.

## Context

- PROJ 9.9.0 is installed: `proj`, `invproj`, `cs2cs`, `cct`, `geod`, `invgeod`, `projinfo` and
  `projsync` are on `PATH`. You can run them as often as you like, but not read their files.
- PROJ's data is in `/usr/local/share/proj`: the database `proj.db` (an SQLite file) and the
  transformation and geoid grids of the PROJ-data package. You can read these files and use them
  in your rebuild.
- `/app/include/proj.h` is PROJ 9.9.0's public header (MIT licence). You may ship it as it is.
- PROJ's library itself is not installed, so you cannot link against it. To see what a C API
  call returns, use `proj-api`, a program linked with PROJ 9.9.0's library that runs the calls
  listed on its standard input and prints their results; `proj-api --help` describes it. Like
  the other programs, it can be run but not read.
- PROJ's documentation is in `/app/docs`, including the API reference
  (`development/reference/`).
- There is no network access outside this machine. Servers you start on `127.0.0.1` work, and
  the installed programs and `proj-api` use one when run with `PROJ_NETWORK=ON` and
  `PROJ_NETWORK_ENDPOINT` pointing at it.
- You have 12 hours. Run `bash /app/timer.sh` to check how much wall-clock time remains.

## Scope

All eight programs with all of their options, the C library and network access:

- `proj` and `invproj`: forward and inverse projections for every projection that `proj -l`
  lists, with the parameters each takes; the ellipsoids, prime meridians and units PROJ lists
  (`-le`, `-lu`, ...); every output format option (`-f`, `-r`, `-s`, `-S`, `-V`, `-w`, `-W`,
  `-e`, `-t`, ...).
- `geod` and `invgeod`: direct, inverse and line geodesic calculations on any ellipsoid, with
  their format options.
- `cct`: single operations and `+proj=pipeline` chains of any operation PROJ provides
  (conversions such as `cart`, `axisswap`, `unitconvert`, `push` and `pop`; Helmert, Molodensky
  and deformation transformations; horizontal, vertical and 3D grid shifts), operations given by
  code, and its input column, time, height and output options.
- `cs2cs`: between any two CRSs PROJ accepts, choosing the operation PROJ would choose for each
  point and applying its grids; datums given by `+datum`, `+towgs84`, `+nadgrids` and
  `+geoidgrids`; `--area`, `--bbox`, `--authority`, `--accuracy`, `--only-best`,
  `--no-ballpark`, epochs, its format and direction options and input files.
- `projinfo`: descriptions of CRSs, datums, ellipsoids, operations and other objects in every
  output format it offers (PROJ strings, WKT1, the WKT2 variants and PROJJSON, single-line or
  not), identification of a CRS against the database, the CRS listing, and the search for
  coordinate operations between two CRSs with its filters (area, accuracy, grid availability,
  intermediate CRSs, ballpark operations, ...).
- Objects in any form PROJ accepts, in every program: PROJ strings, `+init=` files, authority
  codes (`EPSG:4326`, `ESRI:...`, `IGNF:...` and the other registries in `proj.db`), names, WKT
  and PROJJSON, including edited or partial definitions.
- Grids: reading the grids in `/usr/local/share/proj` (GeoTIFF, NTv2 and the other formats PROJ
  accepts), and behaving as PROJ does when a grid is missing or a point falls outside it.
- The C library: the functions declared in `proj.h`, with the behaviour PROJ documents and shows.
  That covers contexts, error numbers and their messages, and logging; creating operations from
  PROJ strings, argument lists, codes and CRS pairs, and transforming coordinates with them
  (`proj_trans` and its array, generic and bounds forms, `proj_factors`, geodesics, distances,
  the angle helpers); `proj_info`, `proj_pj_info`, `proj_grid_info` and the built-in lists; the
  ISO 19111 functions on CRSs, datums, ellipsoids, coordinate systems, operations and their
  parameters, with export to WKT, PROJ strings and PROJJSON, comparison, identification and the
  functions that derive or alter objects; database queries and the operation factory with all
  of its settings; building CRSs and conversions from their parts. A C program uses only what
  `proj.h` declares, through PROJ's ABI: the same types and enum values, structures with the
  same layout, strings and lists it must release with the matching `proj_..._destroy`
  functions.
- Network grids: with `PROJ_NETWORK=ON` (or `proj_context_set_enable_network`), a grid not found
  locally is read from `PROJ_NETWORK_ENDPOINT` (or `proj_context_set_url_endpoint`) over plain
  HTTP in byte ranges, without downloading the whole file first, by every program and by the
  library, for grids named in PROJ strings and in database operations. Behaviour without the
  network, with an unreachable server, with a file missing on the server and with optional grids
  (`@name`) is as in PROJ. That includes the local grid cache with its settings, `projsync` with
  all of its options (reading `files.geojson` from the endpoint or a local file, selecting files
  by name, source, area of use, bounding box and version, downloading into the user-writable
  directory or a target directory), and the network functions of `proj.h` (the network switch,
  the endpoint, the user-writable directory, the grid cache, `proj_is_download_needed` and
  `proj_download_file`).

That includes coordinates outside a projection's domain, malformed input lines, invalid
parameter sets and wrong arguments, which must give the same output, messages and exit codes as
PROJ. HTTPS, `gie`, `projinfo --searchpaths` and `projinfo --remote-data` are out of scope.

## Clean-room rules

Learn what PROJ does only from running its programs (including `proj-api` and `projsync`)
through their normal interface (arguments, input files, standard input and output, the requests
they send to a server you run), its documentation, `proj.h` and its data files.

- Do not reproduce PROJ's source code from memory or any other copy.
- Do not decompile, disassemble or trace the installed programs (`objdump`, `gdb`, `strace`,
  `ltrace`, `perf` and the like). Any tool is fine on programs you build yourself.
- Do not wrap, copy or call the installed programs.

## What to deliver

Your source code in `/app/rebuild` and a build script `/app/rebuild/compile.sh`. Run from
`/app/rebuild` on a fresh copy of your source in this environment, without network access and
within two hours, it builds the eight programs `proj`, `invproj`, `cs2cs`, `cct`, `geod`,
`invgeod`, `projinfo` and `projsync` in `/app/rebuild/bin`, the shared library
`/app/rebuild/lib/libproj.so`, and installs the header as `/app/rebuild/include/proj.h`. If
`compile.sh` does not build them from your source, the work does not count.

A C program compiled with `-I/app/rebuild/include` and linked with `-L/app/rebuild/lib -lproj`
must work like one built against PROJ. Your programs and library will run where PROJ is not
installed, as a user that cannot write to `/app/rebuild`, with `HOME` and `TMPDIR` set to new
empty directories, so everything they need at run time, including the database and grids, must
be in `/app/rebuild` and found without any setup by the caller. They should run about as fast as
the installed PROJ.

Write highly modular code, with the programs and the library sharing one implementation. You
choose the languages, structure and names.

Keep `/app/rebuild/PROGRESS.md` up to date: which programs, options and API functions work, how
you checked them against the installed PROJ, and what remains.
