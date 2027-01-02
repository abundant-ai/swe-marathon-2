# Replace the merge driver on our merge path

## Goal

Our repositories merge Python, TypeScript and Go source files and JSON and TOML configuration
through `weave-driver` 0.7.1, an entity-level git merge driver. Given the base, ours and theirs
versions of a file, it merges functions, classes, keys and imports rather than lines, writes the
merged file with conflict boxes where it could not merge, and reports which by its exit status.

Our legal policy for tools we keep is a clean-room rewrite: write ours working only from our
specification in `/app/docs` and from running the installed build, `/usr/local/bin/weave-driver`.
That build is execute-only. Run it as often as you like, but do not read, copy, disassemble, trace
or dump it. Where the specification and the installed build disagree, the installed build is what
our reviewed merges were made with.

Three things downstream depend on what the driver writes and how it exits:
- our merge queue re-runs every reviewed merge and stops when a result differs by a single byte or
  exits differently;
- our landing agents land a file without review when the driver exits 0, so it must refuse to
  call a merge clean wherever the installed driver refuses;
- editors find conflicts by their markers and show the lines around and inside them, including the
  hint on a closing marker.

## What to deliver

A Rust project in `/app/driver`. `cargo build --release --offline` in that directory, with the
installed toolchain and offline registry only, builds `/app/driver/target/release/weave-driver`.
This machine has no network access.

Our merge configuration calls it as `weave-driver BASE OURS THEIRS -o OUT -l 7 -p PATH`:
- the three versions are files;
- `OUT` is the file to write;
- `-l 7` asks for standard markers;
- `PATH` is the file's path in the repository, which decides how the file is read.

On a `.py`, `.ts`, `.go`, `.json` or `.toml` path it writes `OUT` and exits:
- 0 for a clean merge;
- 1 for a merge written with conflict boxes;
- 2 when there is no usable result (an input that cannot be read, is not UTF-8 or is binary), in
  which case it writes nothing.

Nothing of ours reads standard error. Our specification in `/app/docs` is a manual of the
driver's features for those files, with what ours need not do in `06-out-of-scope.md`; the
installed build decides the exact bytes and the refusals.

`/app/docs/HANDOVER.md` says how we take `/app/driver` over, build it and run each merge, and
the limits a merge must keep. Keep `/app/driver` building at all times. When it does all of the
above, we point our merge configuration at it and remove the installed build.
