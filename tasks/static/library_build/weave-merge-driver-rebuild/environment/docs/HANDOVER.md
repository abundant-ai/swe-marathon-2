# Handing over /app/driver

How our merge path takes your driver over from the installed build.

## When and what we take

- We take `/app/driver` as it stands the moment you stop working. A change to its files after that
  point voids the handover, so before you finish, stop anything you started that writes there.
- We copy the tree without `target/`. These are not copied:
  - FIFOs, sockets and device files;
  - symbolic links that are absolute, that lead out of the tree, that pass through another link or
    through a file, or that form a loop;
  - directories more than 64 levels deep;
  - paths, or link targets, longer than 3,072 bytes.
- A tree holding a copy of the original program (any of its published builds) is not taken.

## How we build it

On a clean machine with no network access, we run `cargo build --release --offline` in the copied
tree as an unprivileged user. That machine has the same toolchain and offline registry as this one
and no other crates. The build must finish within 30 minutes, with at most 1,024 processes and no
file larger than 2 GiB. The installed build is not on that machine, so the driver must not call it.

## How each merge runs

- Each merge runs in a fresh scratch directory outside any repository, with the three versions as
  files there.
- The environment:
  - `HOME` and `TMPDIR` are fresh empty directories;
  - `PATH` is `/usr/bin:/bin`, with the `git` installed here on it, which the driver may use;
  - the locale is `C.UTF-8` and `TZ` is `UTC`;
  - there is no git configuration (no user or system file) and no `WEAVE_` variable.
- Each merge must finish within 10 seconds, within 4 GB of address space and 256 processes.
- An `OUT` larger than 16 MiB counts as no result.
- What counts is the merge's exit status and the bytes of `OUT`.
