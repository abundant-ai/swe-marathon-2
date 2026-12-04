We sell a static analyser for Noir circuits. It looks for the bugs that circuit auditors
report most often: values computed in unconstrained code and never constrained, oracle results
used without a check, `unsafe` blocks that hide a missing constraint, and visibility leaks
across modules. The analyser runs in our own stack and our own intermediate form, so its first
component is a Noir front end of our own: parsing, name resolution, the trait solver, types,
comptime expansion and the runtime of every expression.

Every finding downstream points at the wrong code if the front end disagrees with the official
compiler about what a package means. So the front end must report exactly what `nargo check`
from the Noir 1.0.0 release reports: on any package in scope it must reject what `nargo check`
1.0.0 rejects and warn where it warns, with the same severity, file, line, column and message,
and accept what it accepts. Only this behaviour matters; how you build it is up to you.

Our build hosts are locked down: they have no network, and our supply-chain rules keep
third-party compiler builds off them, so no build of Noir or of its tools can be run while you
work. The front end is built from the published language documentation, the standard library
source and our catalogue of the compiler's messages, which are all on the machine.

Please build that front end as a command-line checker at `/app/rebuild/noir-check`.

## What it does

`noir-check PACKAGE_DIR` checks the package whose `Nargo.toml` is in `PACKAGE_DIR` and prints one
JSON object per line on standard output for every diagnostic `nargo check` 1.0.0 prints for that
package, and nothing else. Each object has these keys:

- `severity`: `"error"` or `"warning"`;
- `file`: the file's path relative to the package root, with `/` separators (for example
  `"src/main.nr"`);
- `line` and `column`: 1-based integers, columns counted in characters;
- `message`: the message text.

A package that `nargo check` accepts without warnings prints nothing. Our analyser reads each
diagnostic's severity, file, line, column and message. Code frames, notes, secondary labels and
the closing "Aborting due to N previous errors" line are not used, and the order of diagnostics
may differ. How the program exits is not used (its exit status, or a signal that ends it), and
neither are blank lines.

`noir-check --session PACKAGE_DIR` serves an editor. It starts from the package as it is on disk,
then reads requests from standard input, one JSON object per line:

- `{"set": "src/ledger.nr", "text": "..."}` replaces (or creates) that file's text;
- `{"delete": "src/ledger.nr"}` removes that file;
- `{"check": true}` asks for the package as it stands after every earlier request.

For each `check` it writes one line, `{"diagnostics": [...]}`, holding the same objects the
single-package form prints and ending with a line break, and flushes it. Paths in requests are relative to the package root.
The session ends when standard input closes; anything written after the reply to the last
`check` is not read.

## Packages in scope

Packages of type `bin` or `lib` with no `[dependencies]` and no workspace, of up to 9 source
files and 1,500 lines, in ASCII with no tab characters. A module may live in `src/name.nr` or in
`src/name/mod.nr`. The language is Noir 1.0.0 as the language and project-structure pages of the
documentation describe it, with the standard library exactly as released. Comptime code,
attributes and derives are in scope. `/app/CHECKING.md` states the full scope, including what is
left out.

## What you have

- `/app/CHECKING.md`: how `nargo check` 1.0.0's report maps to the JSON form, the catalogue of
  the messages its front end prints for packages in scope (each with its template, where it is
  reported and when), how types, items and paths are written inside messages, and when one
  diagnostic brings others with it.
- `/app/docs/noir-1.0.0/`: the Noir 1.0.0 documentation, with its licences and an attribution
  note.
- `/app/stdlib/`: the Noir 1.0.0 standard library source as released. Every package is checked
  against this library; your checker may read it from `/app/stdlib` when it runs or carry its
  own copy. A path `std/cmp.nr` in nargo's report is the file `/app/stdlib/cmp.nr`.
- `/app/examples/`: example packages. Each holds the package, `nargo.txt` (exactly what
  `nargo check` 1.0.0 printed for it) and `expected.jsonl` (the same diagnostics in the form
  above). One of them is an editor session instead: its `session.jsonl` holds the requests and
  `replies.jsonl` the reply to each `check`.
- Python 3.11 with its standard library, Go, Rust (`rustc` and `cargo` with the standard library
  only), and C and C++ compilers. There is no network and no package registry.

## How it is run, and limits

- Each run of `noir-check` is one process per package or per session, started as another
  unprivileged user than yours, with the package in a fresh folder of its own. `/app/rebuild`
  is read-only to it, so the program cannot write anything next to itself. `HOME` and `TMPDIR`
  are fresh, empty folders for each run, and nothing written in one run is there in another.
  The environment holds only `PATH` (the same directories as yours:
  `/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin`), `HOME`,
  `TMPDIR`, `LANG` and `LC_ALL` (`C.UTF-8`) and `TZ` (`UTC`). Standard error is discarded.
- There is no network access. Besides the system's own programs and libraries, the machine it
  runs on holds `/app/rebuild`, `/app/stdlib` (the same library as yours) and the package; your
  other folders, such as `/app/examples`, `/app/docs` and your home folder, are not there.
- What a run writes, under `$TMPDIR`, `$HOME` or the package folder, may take at most 1 GB and
  100,000 files, folders and links at a time, not counting the package as it was given.
- A run may start helpers of its own, up to 256 processes and threads in all.
- Memory: 2 GiB of address space for each process, and 2 GiB resident for all of its processes
  together. Plan on one CPU.
- Time: at most 10 seconds for a package; in a session, at most 10 seconds for the first check
  and 2 seconds for each check after it. If the program has to be started again during a
  session (`/app/CHECKING.md` says when), the first check the new process answers also has 10
  seconds. `nargo check` itself takes well under a second on these packages.
- Output stays under 8 MB and 1,000 diagnostics per package, and under 8 MB and 1,000
  diagnostics for each reply of a session (blank lines do not count toward these); no message is longer than 4,096 bytes, and no file
  the program writes grows past 256 MB (a program ended by SIGXFSZ, the signal for a write past
  that size, has gone over this limit).
- Keep `/app/rebuild/noir-check` runnable as it is: the folder `/app/rebuild` is used as you
  leave it. The program runs as another user and sees each file and folder there with the read
  and execute permission that you, its owner, have on it, and with no write permission: what
  you can read or run there, it can read or run. If the folder holds more than 1 GiB when the
  work ends, the intermediate output of Cargo builds in it (`target/*/deps`,
  `target/*/incremental`, `target/*/build` and `target/*/.fingerprint`) is removed first.
  Links inside the folder are kept, to files or to directories: a relative link stays as it
  is, and an absolute link to a place inside the folder is turned into the same relative link.
  Links that lead out of the folder or nowhere, and pipes, sockets and devices, are removed. A
  compiled program or a script with a `#!` line both work.
