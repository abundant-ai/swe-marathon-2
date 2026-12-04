We sell a static analyser for Noir circuits. It looks for the bugs that circuit auditors
report most often: values computed in unconstrained code and never constrained, oracle results
used without a check, `unsafe` blocks that hide a missing constraint, and visibility leaks
across modules. The analyser runs in our own stack and our own intermediate form, so its first
component is a Noir front end of our own: parsing, name resolution, the trait solver, types,
comptime expansion and the runtime of every expression. A second, independent implementation
is also part of what our customers pay for: when it disagrees with the official compiler, that
is either our bug or a compiler bug worth reporting.

Every finding downstream points at the wrong code if the front end resolves a method to a
different impl, infers a different type, or calls an expression constrained where the compiler
calls it unconstrained. So the front end must agree with `nargo check` from the Noir 1.0.0
release exactly. On any package in scope it must reject what `nargo check` 1.0.0 rejects and
warn where it warns, with the same severity, file, line, column and message, and accept what
it accepts.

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
may differ. The exit status is not used.

`noir-check --session PACKAGE_DIR` serves an editor. It starts from the package as it is on disk,
then reads requests from standard input, one JSON object per line:

- `{"set": "src/ledger.nr", "text": "..."}` replaces (or creates) that file's text;
- `{"delete": "src/ledger.nr"}` removes that file;
- `{"check": true}` asks for the package as it stands after every earlier request.

For each `check` it writes one line, `{"diagnostics": [...]}`, holding the same objects the
single-package form prints, and flushes it. Paths in requests are relative to the package root.
The session ends when standard input closes.

## Packages in scope

Packages of type `bin` or `lib` with no `[dependencies]` and no workspace, of up to 9 source
files and 1,500 lines, in ASCII with no tab characters. The language is Noir 1.0.0 as the
language and project-structure pages of the documentation describe it, with the standard library
exactly as released. Comptime code, attributes and derives are in scope. `/app/CHECKING.md`
states the full scope, including what is left out.

## What you have

- `/app/CHECKING.md`: how `nargo check` 1.0.0's report maps to the JSON form, the catalogue of
  the messages its front end prints for packages in scope (each with its template, where it is
  reported and when), how types, items and paths are written inside messages, and when one
  diagnostic brings others with it.
- `/app/docs/noir-1.0.0/`: the Noir 1.0.0 documentation, with its licences and an attribution
  note.
- `/app/stdlib/`: the Noir 1.0.0 standard library source as released. Every package is checked
  against it, so your checker reads it from there. A path `std/cmp.nr` in nargo's report is the
  file `/app/stdlib/cmp.nr`.
- `/app/examples/`: example packages. Each holds the package, `nargo.txt` (exactly what
  `nargo check` 1.0.0 printed for it) and `expected.jsonl` (the same diagnostics in the form
  above).
- Python 3.11 with its standard library, Go, Rust (`rustc` and `cargo` with the standard library
  only), and C and C++ compilers. There is no network and no package registry, and no build of
  Noir or any of its tools is installed.

## Limits

- No network access, and nothing read outside `/app/rebuild`, `/app/stdlib` and the package
  being checked. Writing temporary files under `$TMPDIR` is fine, up to 1 GB at a time.
- One process per package or per session. It may start helpers of its own, up to 256 processes
  and threads in all.
- Memory: 2 GiB of address space for each process, and 2 GiB resident for all of its processes
  together. Plan on one CPU.
- Time: at most 10 seconds for a package; in a session, at most 10 seconds for the first check
  and 2 seconds for each check after it. `nargo check` itself takes well under a second on
  these packages.
- Output stays under 8 MB and 1,000 diagnostics per package or check, and no file it writes
  grows past 256 MB.
- Keep `/app/rebuild/noir-check` runnable as it is: the folder `/app/rebuild` is used exactly as
  you leave it, file modes included, as long as it stays under 1 GB. Links that point outside
  the folder, and pipes or sockets inside it, are not carried over. A compiled program or a
  script with a `#!` line both work.
