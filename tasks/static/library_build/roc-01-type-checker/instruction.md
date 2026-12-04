# A Roc checker for our editor

We sell a workflow product whose customers write small automations in Roc: single-file,
headerless scripts that run on our built-in platform. Our web editor checks every Roc file a
customer saves, and so does our upload pipeline. The product promise is that the editor never
disagrees with the Roc 0.1.0 release compiler: a customer can paste the same file into
`roc check` and must see the same problems at the same places, with the same types in every type
report. The check runs inside our editor service for every save, so it must be small and fast and
cannot shell out to the 290 MB native compiler, which we cannot ship into every editor session or
run for every tenant. We need a checker of our own, written from the language's documentation and
from what the release build does. Write it.

## What you have

- `/app/CHECKING.md` says exactly what the editor reads from a check: the report headers, every
  problem title our customers' files produce, where each report starts, how types and missing
  patterns are printed, and which kinds of problem matter most to our customers. Read it first.
- `/app/docs/` holds the Roc 0.1.0 language reference (`langref/`), the tutorial, `Builtin.roc`
  (the standard library's declarations and code, as the release build embeds it) and the licence
  files.
- `/app/examples/` holds example programs, each in its own folder as `main.roc`, and
  `/app/examples/outputs.json`, what the release build printed for each. Some come from the
  language reference, some from customers. `python3 /app/examples/run_examples.py PROGRAM` runs
  PROGRAM on every example the way the editor runs a checker (a cleared environment and a new home
  folder for each run) and lists the ones whose report headers or type text differ from the
  release build's.
- `/app/bin/roc-ref` is a licensed copy of the 0.1.0 release build behind its licence meter
  (`/app/bin/roc-ref --help`). The licence holds 300 units. Each run costs the largest of: one
  unit; the number of problem reports the build prints; one unit per started 1,024 bytes of type
  text in those reports; and one unit per started 250 lines of source in the project. Runs on the
  example programs count as well, a run starts only if its lines' cost fits in what is left, and
  reports past the licence are withheld. Put the Roc projects you want it to check in `/app/work`,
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
  problems it must report each one, and only those. On every file, correct or not, it must finish
  within its limits.
- The files are those `/app/CHECKING.md` describes: headerless apps of 10 to 2,000 lines using the
  whole 0.1.0 language apart from the parts it lists as out of scope.
- Each run must be over within 8 seconds of its start. A run is over once its first process has
  exited and none of the processes it started is left; the editor looks every 5 ms, and a run it
  has not seen to be over 8 seconds after its start has not finished. A run must also print at
  most 8 MB on each of standard output and standard error, write at most 256 MB to any one file,
  run at most 512 processes and threads at a time (its user runs nothing else), and stay within
  1 GB of memory: the resident memory of all its processes together is checked every 0.1
  seconds, each process may hold at most 1 GB of data, and where the machine has a memory
  controller the run as a whole is also held to 1 GB. A run past any of these limits has not
  finished. Up to four checks run at once on a machine with four cores. The release build takes
  well under a second on these files.
- The editor installs the checker by copying `/app/rebuild/` as it is to machines with the same
  tools, and runs it there as an ordinary user who cannot write to `/app/rebuild/`, with the
  project folder as its only input (read-only) and a new home and temporary folder (`HOME`,
  `TMPDIR`) that are removed after the run; no other folder is writable, other runs' projects are
  not readable, and nothing persists between runs. Everything it needs at run time must be in
  `/app/rebuild/`.
- In the copy, every file is owned by the installing user with its mode kept except that set-ID
  bits and write access for others are dropped, every file is readable by everyone, and a file
  with any execute bit set is executable by everyone; folders are 0755. Links that lead outside
  `/app/rebuild/`, pipes, sockets and device files do not survive that copy, nor do links written
  as absolute paths that lead nowhere; a link written as an absolute path inside `/app/rebuild/`
  becomes a relative link to the entry it named. A folder over 500 MB or 100,000 entries is not
  copied at all.
- The checker must not run `/app/bin/roc-ref`, and the machines it is installed on have no Roc
  build: the delivered folder must not hold a copy of the release build, whole or in large
  parts, packed or not. Our licence scan reads every file and unpacks gzip, bzip2, xz, zip and
  tar content (recognised by its first bytes) nested up to three levels deep; it refuses a folder
  whose packed content it cannot read, that is nested deeper, or that unpacks to over 2 GB or
  over 100,000 members in all, as it refuses one that holds the build.

Keep `/app/rebuild/roc-check` runnable at all times.
