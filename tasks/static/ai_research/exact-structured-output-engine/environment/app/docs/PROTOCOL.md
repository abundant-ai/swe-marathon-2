# The engine protocol

## Build

`/app/engine` is the engine's source tree. When the session ends, our build machine receives it as it
stands, as regular files and folders with their execute bits. What a source tree does not hold is left
out; the paths left out are counted, and the first 200 of them named, in the build report:
- links, pipes, sockets and devices;
- Cargo build folders (a folder holding Cargo's `CACHEDIR.TAG` and `.rustc_info.json` files beside a
  `debug/` or `release/` folder, whatever its name) and Python `__pycache__` folders;
- entries whose names are not UTF-8;
- entries nested more than 32 folders deep.

The tree must stay under 50,000 files and 1 GiB. A file that starts with the signature of a native
executable or library (ELF, Mach-O, or an `ar` archive such as an `.rlib`) is refused, whether or not the
rest of it is one: the engine is built from source on the build machine. `bin/ssm` is removed from the copy before the build, so the build must make it.

The build machine copies the tree to a folder of its own, not `/app/engine`, and runs `build.sh` with bash
(`bash ./build.sh`) from inside that copy, as an unprivileged user, with no network, at most 256 processes
and 256 MiB per file, for at most 15 minutes. So `build.sh` and the engine must not use `/app` paths:
`/app/vocab` and `/app/docs` do not exist there. During the build only the copy and the folder in `$HOME`
and `$TMPDIR` are writable (`/tmp` is not), and `PYTHONDONTWRITEBYTECODE` is set. The build must leave
`bin/ssm` in the tree as a regular file with an execute bit; a link the build makes is resolved (a link to
a regular file of the tree becomes a copy of it) or removed, and so is any file in the tree that the build
user does not own. After the build the tree is read-only, and it must hold at most 4 GiB in all (the
sizes of its files as listed, sparse files at their full size). The
build machine has the same Rust toolchain, C++ compiler and Python as `/app`'s machine, and no crates,
packages or libraries beyond them.

## Serving

`bin/ssm serve` runs from an empty working folder of its own and talks over standard input and standard
output. Each request is one line of ASCII ending in `\n`; the engine answers each request with exactly one
line ending in `\n` and flushes it, after reading the request: a line written before its request is a
protocol error and ends the session. Standard error is not read. One process serves one vocabulary and, at
any moment, one schema.

| Request | Answer | Meaning |
| --- | --- | --- |
| `vocab <path>` | `ok <size>` | Load the vocabulary file at `<path>` (VOCAB.md). Sent once, first. The answer is exactly `ok` and the size. |
| `compile <mode> <path>` | `ok`, `unsat` or `unsupported` | Compile the schema in the file at `<path>` for whitespace mode `<mode>`: `compact`, `ws:1`, `ws:2`, `ws:3` or `ws:4` (LEXICAL.md), and start an empty response. It may come at any time, also while a schema is compiled (the same one or another): it replaces the schema and the response, and nothing before it can be rolled back. |
| `mask` | `mask <hex>` | The tokens allowed next (below). |
| `advance <id>` | `ok` or `no` | Append token `<id>` to the response. `no` when the token is not allowed now; nothing changes then. |
| `rollback <k>` | `ok` or `no` | Remove the last `k` tokens appended, 1 <= k <= 32. `no` exactly when the response holds fewer than `k` tokens appended since the last `compile` or `reset`; nothing changes then. |
| `accepting` | `yes` or `no` | Whether the response is already a complete document valid under the schema. |
| `reset` | `ok` | Back to an empty response under the same schema. |
| `free` | `ok` | Drop the schema. Until the next `compile`, `mask`, `advance`, `rollback`, `accepting` and `reset` are requests the engine cannot serve. |
| `quit` | none | Exit with status 0, without an answer. |

**Answers.** Every answer except `compile`'s and `error <text>` is exactly the line the table shows, with
nothing else on it: `ok`, `no`, `yes`, `ok <size>`, `mask <hex>`.

**Compile answers** (DIALECT.md, "Compile answers"). Only the first word counts; anything after a space is
ignored, however long, and need not be ASCII. After `unsat` or `unsupported` the engine holds no schema,
as after `free`, also when it held one before that `compile`.

**Masks.** The hex string has exactly `ceil(size / 8)` bytes, two lowercase hex digits each
(`0`-`9`, `a`-`f`). Token `i` is bit
`i mod 8` of byte `i div 8`, counting the least significant bit as bit 0. Bit `i` is 1 exactly when
token `i` is allowed. Bits past `size - 1` are 0.
- A text token is allowed exactly when the response, followed by that token's bytes, can still be
  completed into a document valid under the schema.
- The eos token (VOCAB.md) is allowed exactly when the response is already such a document.
- Every other special token is never allowed.
- `advance` never receives the eos id.

**Rollback.** After `rollback k`, the response is what it was before the last `k` successful advances
since the last `compile` or `reset`, and every answer is what it was then. A rollback of 1 to 32 tokens
works whenever the response holds that many tokens appended since the last `compile` or `reset`, whatever
rollbacks came before it.

**Other answers.** A request the engine cannot serve (for example `mask`, `advance`, `rollback` or
`accepting` when no schema is compiled) is answered with `error <text>`, where `<text>` is not empty, and
changes nothing.

Masks and answers depend only on the vocabulary, the schema, the whitespace mode and the response.
