# A Flow checker of our own

Flow is a static type checker for JavaScript. Our review service checks the JavaScript projects
people send us with Flow 0.343.0, and a review bot posts every error Flow reports at its location.
The service is moving to machines that run only programs we build from source with the toolchains
listed below, so the official Flow build, a prebuilt binary, cannot run there any more. We need a
checker of our own that reports what Flow 0.343.0 reports, written from Flow's published
documentation, its library definitions and the outputs we recorded from the official build.

CI runs `flow full-check --json ROOT` on each project and keeps the `passed` value, the exit
status, and for every error its error codes and the primary location Flow gave it (file, start
line and column, end line and column). The bot and our dashboards read nothing else: message
text, the other locations, warnings and the order of the errors are not read.

Matching every check Flow makes is a large job, and we will start using the checker before it is
complete: every project it gets exactly right is one the bot can review on the new machines.

## What you have

- `/app/docs/` is Flow's documentation (`/app/docs/docs/`), its README and its changelog.
- `/app/lib/` holds Flow's library definitions and their two licence files. Flow 0.343.0 carries
  its own copy of exactly these definitions. Your implementation may read them from `/app/lib/`
  when it runs.
- `/app/examples/examples.json` holds projects and `/app/examples/outputs.json` what Flow 0.343.0
  printed for each. `python3 /app/examples/run_examples.py check <program>
  /app/examples/examples.json /app/examples/outputs.json -v` runs them against any program and
  lists the ones that differ. Where the documentation and these outputs disagree, the outputs are
  right.
- Python 3, Go, Rust (`rustc` and `cargo`, standard library only) and a C and C++ toolchain are
  installed. There is no network access, and nothing else can be installed. No Flow code is
  available apart from `/app/lib/`.

## What to deliver

An executable `/app/rebuild/flow`.

- `/app/rebuild/flow full-check --json ROOT` prints JSON in Flow's format with the same `passed`
  value and, for every error, the same error codes and primary location, with paths relative to
  ROOT, and ends with the same exit status.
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
- The projects CI sees fall into these areas, in about these shares: syntax slips in core-subset
  scripts 7%; primitives, literals, operators, names and constant conditions 12%; objects,
  exactness, spreads, indexers, utility types and property access 16%; functions, calls, tuples,
  arrays and the annotations functions need 9%; generics, bounds, variance and implicit
  instantiation 10%; unions, intersections, refinements and type guards 15%; classes, interfaces
  and `this` 6%; modules, imports, exports, `.js.flow` files and library definitions in use 6%;
  React components, hooks and render types 8%; enums, opaque types, `match` and `declare` 8%;
  suppressions, lints set to error and strict mode 3%.
- CI installs the implementation by copying `/app/rebuild/` as it is to machines with the same
  tools and the same `/app/lib/`, and runs it there as an ordinary user who cannot write to
  `/app/rebuild/`, with the project as its only input. Everything it needs at run time is in
  `/app/rebuild/`, apart from `/app/lib/` and the tools listed above. Anything it would cache
  there, compiled Python for example, has to be built before you finish; files keep their
  modification times in the copy. Links that lead outside `/app/rebuild/`, pipes, sockets and
  device files do not survive that copy, and a folder over 500 MB or 100,000 entries is not
  copied at all.
- CI checks up to three projects at once on a machine with four cores. Each run finishes within
  10 seconds, uses at most 2 GB of memory and starts at most 512 processes and threads. Flow
  0.343.0 takes under two seconds on these projects.
- Out of scope: the server and every command other than `full-check`; lazy mode and saved state;
  `[libs]`, `[declarations]`, `[untyped]`, `[include]` and `[ignore]`; module name mappers and haste;
  code actions, autofixes and coverage; text output without `--json`.

Keep `/app/rebuild/flow` runnable at all times.
