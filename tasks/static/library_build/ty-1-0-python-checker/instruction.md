# A ty 1.0 compatibility mode for our Python checker

We sell a Python type checker. Many of our customers' code bases grew up around ty 1.0.0: they
silence single diagnostics with `# ty: ignore[rule]` comments, which ty matches by rule name on
the line where the diagnostic starts, they set rule levels under `[tool.ty.rules]`, and their
review bot posts every diagnostic ty prints at its location. To move those code bases onto our
own engine without re-triaging every suppression, we need a ty 1.0 compatibility mode: a checker
that reports the same rule at the same place that ty 1.0.0 does. Our product ships only code we
wrote ourselves, so the mode cannot run ty or any build of its source code. It has to be written
from ty's published documentation, the standard-library stubs ty reads, and the output we
recorded from the official ty 1.0.0 build.

## What you have

- `/app/docs/ty-1.0.0/` is ty 1.0.0's documentation, its changelog and its licence.
  `docs/reference/rules.md` describes every rule and its default level, and
  `docs/coming-from-mypy-or-pyright.md` maps ty's rules to mypy's error codes and pyright's
  settings.
- `/app/typeshed/` holds the standard-library stubs exactly as ty 1.0.0 carries them
  (`stdlib/`, with typeshed's licence). They are the stubs the checker reads for the standard
  library, and your implementation may read them from `/app/typeshed/` when it runs.
- `/app/PROJECTS.md` says what our customers' projects contain, the configuration CI checks them
  with, and the table of rules they can produce, with each rule's level and where its location
  starts.
- `/app/SEMANTICS.md` describes how ty 1.0.0 behaves on such projects, from the documentation
  and from ty's recorded output, with pointers to examples.
- `/app/examples/` holds example projects. Each `<id>/` folder has `project/` (its Python
  files), `expected.jsonl` (one JSON object for each diagnostic ty 1.0.0 printed on it: `path`,
  `line`, `column`, `end_line`, `end_column`, `rule`, `severity` and `message`) and
  `exit_status`. Where the documentation and these outputs disagree, the outputs are right.
- Python 3.13, Go, Rust (`rustc` and `cargo`, standard library only) and a C and C++ toolchain
  are installed. There is no network access, and nothing else can be installed. No code of ty or
  of any other type checker is available; Python's own `ast`, `tokenize`, `typing` and
  `inspect` modules are part of its standard library and may be used.

## What to deliver

An executable `/app/checker/tycheck`.

- `/app/checker/tycheck PROJECT_DIR` checks every `.py` file under PROJECT_DIR as one project,
  the way CI runs `ty check` on it with the configuration in `PROJECTS.md`, and prints one JSON
  object per line to standard output for each diagnostic, for example
  `{"path": "pkg/mod.py", "line": 12, "column": 5, "rule": "invalid-argument-type"}`. Paths are
  relative to PROJECT_DIR, with forward slashes. Lines and columns count from 1 and give where
  the diagnostic's primary location starts; the projects are ASCII, so a column counts
  characters. Other keys, such as `severity` and `message`, may be added and are not read.
- It exits with status 1 if it printed any diagnostic and 0 if it printed none. Output that is
  not of this form, or any other exit status, counts as a failed run.
- Diagnostics of both levels the configuration turns on, `error` and `warn`, are printed; rules
  at level `ignore` are not.
- Our customers key suppressions and the review bot on the rule name and the primary location
  (file, line, column) of each diagnostic. The message text is free; we do not read it. The
  order of diagnostics does not matter, but a diagnostic printed twice counts twice.

## How we will accept it

We accept the mode on our customers' projects of two kinds.

- Small projects (1 to 8 modules, up to 1,200 lines) must match ty 1.0.0 exactly: every
  diagnostic ty reports, with the same rule and location, nothing extra, and no output at all
  for a project ty accepts. They reach us in groups of two or three versions of the same code:
  one that ty accepts, one with changes that ty reports diagnostics on, and sometimes a third
  with changes that ty also accepts. A group counts only when every version in it matches.
- Full-size projects (3 to 8 modules, one of them 300 to 1,500 lines) count each diagnostic on
  its own: a missing or an extra diagnostic costs only itself, measured as the balance of the
  two (twice the matched diagnostics, over twice the matched plus the missing plus the extra).
  A failed run matches nothing.
- Small projects carry about seven-eighths of the weight and full-size projects about one-eighth.

## How CI runs it

- CI installs the implementation by copying `/app/checker/` as it is to machines with the same
  tools and the same `/app/typeshed/`, and runs it there as an ordinary user who cannot write to
  `/app/checker/`, with the project as its only input, an empty home folder and a small fixed
  environment. Everything it needs at run time is in `/app/checker/`, apart from
  `/app/typeshed/` and the tools listed above; the documentation, the notes and the examples are
  not on those machines. Anything it would cache there, compiled Python for example, has to be
  built before you finish; files keep their modification times in the copy.
- A link inside `/app/checker/` that leads to an entry inside it survives as written, except
  that one written as an absolute path is rewritten as a relative link to the same entry. Links
  that lead outside `/app/checker/` or to nothing, pipes, sockets, device files, names that are
  not UTF-8 and paths over 1,000 characters do not survive the copy, and a folder over 500 MB or
  100,000 entries is not copied at all.
- CI checks up to six projects at once on a machine with eight cores. Each run must end within
  10 seconds of its start (30 seconds for a full-size project), have at most 512 processes and
  threads at any one time, and use at most 2 GB of memory, counted as the proportional resident
  memory of all its processes together plus the files it keeps in `/dev/shm`; the runs going on
  at one time may together keep at most 100,000 files and folders and 2 GB of file data on the
  machine's disks. A run that breaks one of these is a failed run. ty 1.0.0 takes well under a
  second on each of these projects.

Keep `/app/checker/tycheck` runnable at all times.
