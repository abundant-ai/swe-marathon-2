# Reimplement the `goose` compiler

Write a clean-room replacement for the installed `goose` compiler, which runs,
checks and formats Goose programs. Put it in `/app/rebuild`, with an executable
`/app/rebuild/goose`. Keep that executable runnable at all times.

## What you have

- The sandboxed compiler is installed as `goose` on `PATH`. You may run it as often
  as you like, but may not read its source code or read, copy or inspect its executable.
- Documentation and sample programs are in `/app/docs`. The standard library's
  sources are in `/usr/local/share/goose/stdlib`.
- `/app/examples/examples.json` contains example inputs, and
  `/app/examples/outputs.json` contains their expected outputs.
  `/app/examples/run_examples.py` runs them against an executable and compares results.
- There is no network access. Use the installed tools.

The installed compiler takes precedence wherever the documentation differs,
including where the implementation notes allow alternative behavior. Use its
help and your own experiments to discover its behavior.

## Required behavior and scope

Given the same files, arguments and standard input, return exactly the same
standard output and exit code as the sandboxed compiler for every in-scope input.
This includes rejected programs, runtime aborts, wrong options and missing files.
Match program output, JSON errors and warnings with their wording and positions,
formatting with comments, and command-line responses. Standard error may differ, except
the `bce-line:` report that `--bce-lines` prints there, which must match line for line.
The examples do not limit the required behavior.

Out of scope: `goose build`, `goose fetch` and packages, `goose lsp`, `goose toolchain`,
the options that report on a compile other than `--bce-lines` (`--stats`, `--specs`, `--stacks`, `-v`),
the options `goose help internals` lists and `goose format --verify` (their help text aside),
rewriting files in place with `goose format FILE|DIR`,
threads, calling C (`extern` functions and `extern` blocks in a program's own files, sidecar
`.build` files), and the `os`, `ffi`, `gfx`, `ui`, `audio` and `physics` modules.

Your implementation must not call the sandboxed compiler. It will run where that
compiler is not installed.

## Deployment

The deployment machine provides the same Python 3.12, Go, Rust (`rustc` and `cargo`,
standard library only), C and C++ tools (`gcc`, `g++`, `make`, `cmake`), and standard
library sources at `/usr/local/share/goose/stdlib`. Everything else your program
needs must be inside `/app/rebuild`. An interpreter must be supplied by those
installed tools or included in that directory.

External links are supported only when their targets are part of the machine's
installation and owned by root. Their targets count toward the directory's limits.
Links to your own files outside `/app/rebuild`, pipes, sockets and devices are
unavailable after deployment.

Keep `/app/rebuild`, including those targets, under 4,000,000,000 bytes and 200,000
files, directories and links, with no path inside it longer than 1,000 bytes.
Packing it for the copy must take under 5 minutes, and resolving its links under 2.
Leave enough free disk space for another copy of the directory.
`/app/rebuild/.manifest` and `/app/rebuild/.manifest.json` are reserved for the copy's own records.

## Execution limits

The program runs as an unprivileged user and cannot write to `/app/rebuild`.
Each run starts in `/tmp/goose-case` with only that run's files. `HOME` and `TMPDIR`
point to new empty directories, and no writable state survives from previous runs.
The environment variables and resource limits are those applied by
`/app/examples/run_examples.py`, including the 8 MB stack used by the sandboxed compiler.

Each run finishes within 2 seconds, uses at most 4 GB of memory, and
writes at most 1 GB and 100,000 files.
