# Handing `dogwood` over

What our tools read of `dogwood`'s output, how a copy of `/app/dogwood-rebuild` reaches our
release machines, and how our CI runs `dogwood`.

## What our tools read

- Every change to a policy goes through `dogwood validate --format json` in our CI. The exit status
  decides whether the change can merge, and the review page shows each finding's message at its
  byte span. Authors also run `dogwood check-parse` and plain `dogwood validate` before they
  commit, and our commit hook shows them what both print, as printed.
- Our replay job runs recorded agent traces through `dogwood replay` against the policies they
  were recorded under and keeps the decision streams, plain and `--format json`. Our incident
  tools read them decision by decision: ALLOW or DENY, the rules listed for it, the errors of a
  decision that failed closed, and the events of the trace that were not taken into the history.
- Our policy store takes what `dogwood lower` emits as it is: the Cedar policies, the augmented
  schema and its Cedar JSON form. It files each version by checksum, so a lowered policy or schema
  that differs by one byte is a new version to it.
- Reviewers read `dogwood explain` next to every policy change, and the review page uses its
  `--format json` phrase tree to link each phrase to its place in the policy. Our editors run
  `dogwood format` when a policy is saved.
- Our schema repository checks every file with `dogwood schema action`, `schema event` and
  `schema providers`, and keeps what they print beside the file, plain and `--format json`.
- Our developer portal publishes `dogwood --help`, each command's `--help` and `dogwood --version`
  as they print, byte for byte. Our scripts act on the exit status of every call, a usage or
  I/O error's included.

Our tools read standard output, with `--format human` and with `--format json`, and the exit
status. Nothing of ours reads standard error, so what yours writes there is up to you.

In `--format json` output, layout and the order of keys inside an object do not matter. The rules
listed for a decision are a set to our incident tools, so their order does not matter either.
Everything else reaches our tools as it is printed: the order of lists, every field name, every
message, every span and every number. The Cedar texts `lower` emits, its Cedar JSON form included,
are filed byte for byte.

Our traces always have strictly increasing timestamps. What the build does with a trace whose
timestamps repeat or go back does not matter to us.

## The build we run, and what is out of scope

The 1.2.0 build has arithmetic in comparison operands switched on: it is the
`experimental-arithmetic` build that the guide describes. Out of scope, because nothing of ours
uses it, and you need not make any of it work:
- MCP schema generation (the 1.2.0 build has no `schema mcp`, and neither does ours);
- Dogwood's Rust library interface;
- the `net` feature and its `http_get` host function, which our build does not have.

## The copy to our release machines

When you finish, anything you left running is stopped, and a copy of `/app/dogwood-rebuild` goes
to our release machines, which build it:
- the copy takes ordinary files and directories, and a link to a file inside the directory as that
  file. It leaves out `target/` and any other directory of cargo's build output, links to
  directories, links that lead out of the directory or nowhere, pipes, sockets and devices, names
  that are not UTF-8, and anything nested more than 32 directories deep or with a path in the
  directory longer than 1,000 bytes. What it takes may hold at most 100,000 entries (files,
  directories and links) and 1 GB; nothing of a larger project is copied;
- the release machines use the same Rust toolchain and offline crate registry as this machine,
  without network access, on 4 cores and 8 GB of memory, and give the build 20 minutes. That
  registry holds the libraries our team has approved, Cedar 4.14.0 among them;
- they run `cargo build --release --offline` from outside the directory, with their own cargo
  settings: a `.cargo` configuration or a toolchain file in the directory is not read. They run
  no code of the project's own while building, so a project with a build script (`build.rs`) or a
  procedural-macro crate among its own packages is not built, nor is one that puts a package of
  its own in a registry library's place (`[patch]` or `[replace]`); the registry's libraries keep
  their build scripts and macros. Nor is a project with a file or folder name that holds a
  control character, a space character other than the plain space, or a backslash;
- everything the build needs, apart from the toolchain and the registry, must be inside the
  directory. The built `dogwood` is then installed on its own, so it must not read anything from
  the project when it runs.

## How our CI runs `dogwood`

- It runs as an unprivileged user, in a new, empty working directory holding only the files its
  command line names, with `HOME` and `TMPDIR` set to new empty directories.
- The environment holds only `PATH=/usr/local/bin:/usr/bin:/bin`, `LANG` and `LC_ALL` set to
  `C.UTF-8`, `TERM=dumb`, `NO_COLOR=1`, `HOME` and `TMPDIR`.
- Standard input holds what a command reads from `-` and is empty otherwise, standard output is a
  pipe, and none of the standard streams is a terminal.
- Runs share nothing: whatever one run leaves is gone before the next starts.
- Each run finishes within half a second and uses at most 2 GB of memory; CI stops any `dogwood`
  still running then. The 1.2.0 build finishes each of our runs well within that.
- A change's whole suite runs in one sitting: the build, then every run one after another, each
  given its full half second. CI sets no other time limit on the suite.
