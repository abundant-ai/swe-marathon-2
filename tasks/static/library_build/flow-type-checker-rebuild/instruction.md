# A Flow checker of our own

Flow is a static type checker for JavaScript. Our review service checks the JavaScript projects
people send us with Flow 0.343.0, and a review bot posts every error Flow reports at its location.
We are replacing Flow in the service with a checker of our own, which we will maintain and extend
ourselves. To start, it has to report what Flow 0.343.0 reports. We have Flow's published
documentation, its library definitions and the outputs we recorded from the official build.

CI runs `flow full-check --json ROOT` on each project and keeps the `passed` value, the exit
status, and for every error (an entry of `errors` whose `level` is `"error"`) its `error_codes`
and its primary location, which is the `loc` of the first part of its `message` (file, start
line and column, end line and column). The bot and our dashboards read nothing else: message
text, the other locations, warnings and the order of the errors are not read, though an error
reported twice counts twice.

People send us changes. Each change reaches CI as two projects: the project as it was before the
change, which Flow passes, and the project after the change. The bot can review a change only when
the checker gets both projects exactly right. Matching every check Flow makes is a large job, and
we will start using the checker before it is complete, on the changes it already gets right, once
it gets right at least three changes whose project after the change has an error that only checking
types finds. Such an error has a code that is not one of the codes Flow gives for what can be found
without inferring types, which are: `cannot-reassign`, `cannot-resolve-module`,
`cannot-resolve-name`, `deprecated-type`, `deprecated-utility`, `duplicate-class-member`,
`duplicate-module`, `illegal-this`, `illegal-typeof`, `import-type-as-value`,
`import-value-as-type`, `internal-type`, `invalid-declare-class`, `invalid-export`, `lint-setting`,
`missing-empty-array-annot`, `missing-export`, `missing-function-type-param-name`,
`missing-local-annot`, `name-already-bound`, `nonstrict-import`, `reassign-const`,
`reference-before-declaration`, `type-as-value`, `unclear-type`, `unreachable-code`,
`unsafe-getters-setters`, `unsupported-syntax`, `unsupported-variance-annotation`,
`untyped-import`, `untyped-type-import`, `value-as-type`, and any code starting with
`react-rule-hook`. A syntax error has no code. Until then, the bot uses none of the checker's
answers.

## What you have

- `/app/docs/` is Flow's documentation (`/app/docs/docs/`), its README and its changelog.
- `/app/lib/` holds Flow's library definitions and their two licence files. Flow 0.343.0 carries
  its own copy of exactly these definitions. Your implementation may read them from `/app/lib/`
  when it runs.
- `/app/examples/examples.json` lists projects, each an `id` and its `files` (every file's path
  and text, `.flowconfig` included), and `/app/examples/outputs.json` gives for each id what
  Flow 0.343.0 printed for `full-check --json` on that project (`stdout`) and its exit status
  (`exit`). Where the documentation and these outputs disagree, the outputs are right.
- Python 3, Go, Rust (`rustc` and `cargo`, standard library only) and a C and C++ toolchain are
  installed. There is no network access, and nothing else can be installed. No Flow code is
  available apart from `/app/lib/`.

## What to deliver

An executable `/app/rebuild/flow`.

- `/app/rebuild/flow full-check --json ROOT` prints one JSON document in Flow's format, at most
  16,000,000 bytes long, with the same `passed` value (`true` or `false`) and, for every error,
  the same error codes and primary location (lines and columns written as JSON integers), with
  paths relative to ROOT, and ends with the same exit status. As in Flow's output, every entry of
  `errors` is an object with a string `level`, and every error carries `error_codes`, a list of
  strings (an empty list for an error without a code). Output that is not one such strict JSON
  document (no `NaN` or `Infinity`, no key twice in one object) counts as wrong; how deeply the
  parts CI does not read are nested, and how long their numbers are, does not matter.
- Many projects people send are plain scripts in the core subset: `@flow` files using only `let`,
  `const`, functions with annotated parameters and returns, primitive, literal, array, tuple and
  object type annotations, type aliases, `if`, `for`, `while` and `return`, and imports between
  project files. On those, a correct answer is usually either no errors or a syntax error at
  Flow's location, and they must come out right even when nothing else does.
- Beyond the core subset it covers every check Flow 0.343.0 makes on projects of up to eight
  source files (`.js` and `.js.flow` files; the root `.flowconfig` is not counted) that use
  `@flow` and `@flow strict`, ES modules and CommonJS, `.js.flow` declaration files,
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
  over 1,000 characters do not survive the copy, and a folder whose files hold over 500,000,000
  bytes or that has over 100,000 entries is not copied at all.
- CI checks up to three projects at once on a machine with four cores. Each run must end within
  10 seconds of its start: CI times it from just before it starts the program to the moment the
  program's main process has ended, and ends the run at 10 seconds. A run may have at most 512
  processes and threads at any one time. Its memory is the proportional resident memory of all
  its processes together plus the files it keeps in `/dev/shm`; CI measures it about ten times a
  second while the run goes on, and a measurement over 2,000,000,000 bytes makes the run wrong
  (memory used only between two measurements is not seen). The runs going on at one time may
  together keep at most 100,000 files and folders of their own, `/dev/shm` included, and
  2,000,000,000 bytes of disk space on the machine's disks, counted as the blocks the file system
  allocates to those files and folders (folders included) and to the files their processes hold
  open after deleting them; what is kept in `/dev/shm` counts as memory instead. The project and
  the empty home folder do not count. If CI cannot see which files a run's processes hold open,
  it counts the disks' whole growth in bytes and in entries instead. CI counts this whenever the
  disks' use has grown by 1,000,000,000 bytes or 50,000 entries since its last count or their
  free space runs low, and counts what each run leaves behind when it ends. Runs cannot create
  POSIX message queues. A run that breaks one of these counts as wrong. Flow 0.343.0 takes about
  three seconds at most on these projects.
- Out of scope: the server and every command other than `full-check`; lazy mode and saved state;
  `[libs]`, `[declarations]`, `[untyped]`, `[include]` and `[ignore]`; module name mappers and haste;
  inline import types (`import('./m').T` and `typeof import('./m')`); code actions, autofixes and
  coverage; text output without `--json`.

Keep `/app/rebuild/flow` runnable at all times.
