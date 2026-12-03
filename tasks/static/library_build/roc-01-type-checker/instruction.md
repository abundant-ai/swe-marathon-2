# A Roc checker for our editor

We sell a workflow product whose customers write their automations in Roc. Our web editor checks
every Roc file a customer saves, and so does our upload pipeline. The product promise is that the
editor never disagrees with the Roc 0.1.0 release compiler: a customer can paste the same file into
`roc check` and must see the same problems at the same places, with the same types in every type
report. We cannot ship the 290 MB compiler into every editor session or run it for every tenant,
so we need a checker of our own, written from the language's documentation and from what the
release build does. Write it.

## What you have

- `/app/CHECKING.md` says exactly what the editor reads from a check: the report headers, every
  problem title our customers' files produce, where each report starts, how types and missing
  patterns are printed, and how our customers weigh each kind of problem. Read it first.
- `/app/docs/` holds the Roc 0.1.0 language reference (`langref/`), the tutorial, `Builtin.roc`
  (the standard library's declarations and code, as the release build embeds it) and the licence
  files.
- `/app/examples/` holds example programs, each in its own folder as `main.roc`, and
  `/app/examples/outputs.json`, what the release build printed for each. Some come from the
  language reference, some from customers. `python3 /app/examples/run_examples.py PROGRAM` runs
  PROGRAM the way the editor runs a checker on every example and lists the ones whose report
  headers or type text differ from the release build's.
- `/app/bin/roc-ref` is a licensed copy of the 0.1.0 release build behind its licence meter
  (`/app/bin/roc-ref --help`). The licence counts each problem report the build prints, and at
  least one per run, and it allows 300 in all; runs on the example programs count as well, and
  reports past the 300th are withheld. Put the Roc projects you want it to check in `/app/work`,
  one folder each.
- Python 3, Go, Rust (`rustc` and `cargo`, standard library only) and a C and C++ toolchain are
  installed. There is no network access, and nothing else can be installed. No Roc source code,
  Zig toolchain or other Roc build is available.

## What to deliver

An executable `/app/rebuild/roc-check`.

- The editor runs `roc-check --no-color main.roc` from the folder that holds a customer's file.
  It must print what `roc check --no-color main.roc` prints there with Roc 0.1.0: the same
  reports, each with the same header (marker, title, path, line and column), and for the titles
  `/app/CHECKING.md` marks "types", the same type text. The prose under a header, the source
  excerpt and carets, the order of the reports, the summary line and the exit status may differ.
- Most files customers save are correct, and on those it must report nothing. On a file with
  problems it must report each one, and only those.
- The files are those `/app/CHECKING.md` describes: headerless apps of up to 2,000 lines using the
  whole 0.1.0 language apart from the parts it lists as out of scope.
- Each run must finish within 8 seconds and use at most 1 GB of memory, with up to four checks
  running at once on a machine with four cores. The release build takes well under a second on
  these files.
- The editor installs the checker by copying `/app/rebuild/` as it is to machines with the same
  tools, and runs it there as an ordinary user who cannot write to `/app/rebuild/`, with the
  project folder as its only input and a new home and temporary folder (`HOME`, `TMPDIR`) that
  are removed after the run; no other folder is writable and nothing persists between runs.
  Everything it needs at run time must be in `/app/rebuild/`.
  Links that lead outside `/app/rebuild/`, pipes, sockets and device files do not survive that
  copy, and a folder over 500 MB or 100,000 entries is not copied at all.
- The checker must not run `/app/bin/roc-ref` or contain any part of the release build; the
  machines it is installed on have neither.

Keep `/app/rebuild/roc-check` runnable at all times.
