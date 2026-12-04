# A Flow checker of our own

Flow is a static type checker for JavaScript. Our review service checks the JavaScript projects
people send us with Flow 0.343.0, and a review bot posts every error Flow reports at its location.
The service is moving to machines where a review rule lets only code we wrote ourselves run,
together with the standard libraries of the toolchains listed below. Flow's official build cannot
run there, and neither can a build of Flow's own source code. We need a checker of our own that
reports what Flow 0.343.0 reports, written from Flow's published documentation, its library
definitions and the outputs we recorded from the official build.

CI runs `flow full-check --json ROOT` on each project and keeps the `passed` value, the exit
status, and for every error (an entry of `errors` whose `level` is `"error"`) its `error_codes`
and its primary location, which is the `loc` of the first part of its `message` (file, start
line and column, end line and column). The bot and our dashboards read nothing else: message
text, the other locations, warnings and the order of the errors are not read, though an error
reported twice counts twice.

People send us changes. Each change reaches CI as two projects: the project as it was before the
change, which Flow passes, and the project after the change. The bot can review a change only
when the checker gets both projects exactly right. Matching every check Flow makes is a large
job, and we will start using the checker before it is complete, on the changes it already gets
right.

## What you have

- `/app/docs/` is Flow's documentation (`/app/docs/docs/`), its README and its changelog.
- `/app/lib/` holds Flow's library definitions and their two licence files. Flow 0.343.0 carries
  its own copy of exactly these definitions. Your implementation may read them from `/app/lib/`
  when it runs.
- `/app/examples/examples.json` lists projects, each an `id` and its `files` (every file's path
  and text, `.flowconfig` included), and `/app/examples/outputs.json` gives for each id what
  Flow 0.343.0 printed for `full-check --json` on that project (`stdout`) and its exit status
  (`exit`). Every error code CI checks appears in at least one example's output. Where the
  documentation and these outputs disagree, the outputs are right.
- Python 3, Go, Rust (`rustc` and `cargo`, standard library only) and a C and C++ toolchain are
  installed. There is no network access, and nothing else can be installed. No Flow code is
  available apart from `/app/lib/`.

## What to deliver

An executable `/app/rebuild/flow`.

- `/app/rebuild/flow full-check --json ROOT` prints one JSON document in Flow's format, at most
  16 MB long, with the same `passed` value (`true` or `false`) and, for every error, the same
  error codes (strings) and primary location (whole numbers for lines and columns), with paths
  relative to ROOT, and ends with the same exit status. Output that is not one such document
  counts as wrong.
- Many projects people send are plain scripts in the core subset: `@flow` files using only `let`,
  `const`, functions with annotated parameters and returns, primitive, literal, array, tuple and
  object type annotations, type aliases, `if`, `for`, `while` and `return`, and imports between
  project files. On those, a correct answer is usually either no errors or a syntax error at
  Flow's location, and they must come out right even when nothing else does.
- Beyond the core subset it covers every check Flow 0.343.0 makes on projects of up to eight files
  that use `@flow` and `@flow strict`, ES modules and CommonJS, `.js.flow` declaration files,
  suppression comments, React components and hooks, enums, opaque types and `match`, with a
  `.flowconfig` at the project root that sets only these: in `[options]`, `all`, `enums`,
  `component_syntax`, `react.runtime` and `no_unchecked_indexed_access`; any `[lints]` severity;
  and `[strict]`. No project CI checks sets anything else, and yours may refuse projects that do.
  A project may hold several errors at once, in one file or across files.
- The projects CI sees fall into these areas: syntax slips in core-subset scripts; primitives,
  literals, operators, names and constant conditions; objects, exactness, spreads, indexers,
  utility types and property access; functions, calls, tuples, arrays and the annotations
  functions need; generics, bounds, variance and implicit instantiation; unions, intersections,
  refinements and type guards; classes, interfaces and `this`; modules, imports, exports,
  `.js.flow` files and library definitions in use; React components, hooks and render types;
  enums, opaque types, `match` and `declare`; suppressions, lints set to error and strict mode.
- CI installs the implementation by copying `/app/rebuild/` as it is to machines with the same
  tools and the same `/app/lib/`, and runs it there as an ordinary user who cannot write to
  `/app/rebuild/`, with the project as its only input, an empty home folder and a small fixed
  environment. Everything it needs at run time is in `/app/rebuild/`, apart from `/app/lib/` and
  the tools listed above. Anything it would cache there, compiled Python for example, has to be
  built before you finish; files keep their modification times in the copy. A link inside
  `/app/rebuild/` that leads to an entry inside it survives as written, except that one written
  as an absolute path is rewritten as a relative link to the same entry. Links that lead outside
  `/app/rebuild/` or to nothing, pipes, sockets, device files, names that are not UTF-8 and paths
  over 1,000 characters do not survive the copy, and a folder over 500 MB or 100,000 entries is
  not copied at all.
- CI checks up to three projects at once on a machine with four cores. Each run must end within
  10 seconds of its start, have at most 512 processes and threads at any one time, and use at
  most 2 GB of memory, counted as the proportional resident memory of all its processes together
  plus the files it keeps in `/dev/shm`; the runs going on at one time may together keep at most
  100,000 files and folders and 2 GB of file data on the machine's disks. A run that breaks one
  of these counts as wrong. Flow 0.343.0 takes about three seconds at most on these projects.
- Out of scope: the server and every command other than `full-check`; lazy mode and saved state;
  `[libs]`, `[declarations]`, `[untyped]`, `[include]` and `[ignore]`; module name mappers and haste;
  code actions, autofixes and coverage; text output without `--json`.

Keep `/app/rebuild/flow` runnable at all times.
