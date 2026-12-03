# The engine protocol

## Build

`/app/engine` is the engine's source tree. Our build machine receives it as it stands at hand-over, as
regular files and folders, with their execute bits (the copy holds no links, pipes or other special
files, and no Cargo build folders or Python `__pycache__` folders), and runs `./build.sh` from inside it,
as an unprivileged user, with no network, for at most 15 minutes. The build must leave the executable
`bin/ssm` in the tree. After the build the tree is read-only. The build machine has the same Rust
toolchain, C++ compiler and Python as `/app`'s machine, and no crates, packages or libraries beyond them.
The tree must stay under 50,000 files and 1 GiB.

## Serving

`bin/ssm serve` talks over standard input and standard output. Each request is one line of ASCII ending
in `\n`; the engine answers each request with exactly one line ending in `\n` and flushes it. Standard
error is not read. One process serves one vocabulary and, at any moment, one schema.

| Request | Answer | Meaning |
| --- | --- | --- |
| `vocab <path>` | `ok <size>` | Load the vocabulary file at `<path>` (VOCAB.md). Sent once, first. |
| `compile <mode> <path>` | `ok`, `unsat` or `unsupported` | Compile the schema in the file at `<path>` for whitespace mode `<mode>`: `compact`, `ws:1`, `ws:2`, `ws:3` or `ws:4` (LEXICAL.md), and start an empty response. |
| `mask` | `mask <hex>` | The tokens allowed next (below). |
| `advance <id>` | `ok` or `no` | Append token `<id>` to the response. `no` when the token is not allowed now; nothing changes then. |
| `rollback <k>` | `ok` or `no` | Remove the last `k` tokens appended, 1 <= k <= 32. `no` when fewer than `k` appended tokens can be removed; nothing changes then. |
| `accepting` | `yes` or `no` | Whether the response is already a complete document valid under the schema. |
| `reset` | `ok` | Back to an empty response under the same schema. |
| `free` | `ok` | Drop the schema. The next request is `compile` or `quit`. |
| `quit` | none | Exit with status 0. |

**Compile answers** (DIALECT.md, "Compile answers"). Only the first word counts; anything after a space is
ignored. After `unsat` or `unsupported`, the next request is `free`, `compile` or `quit`.

**Masks.** The hex string has exactly `ceil(size / 8)` bytes, two hex digits each. Token `i` is bit
`i mod 8` of byte `i div 8`, counting the least significant bit as bit 0. Bit `i` is 1 exactly when
token `i` is allowed. Bits past `size - 1` are 0.
- A text token is allowed exactly when the response, followed by that token's bytes, can still be
  completed into a document valid under the schema.
- The eos token (VOCAB.md) is allowed exactly when the response is already such a document.
- Every other special token is never allowed.
- `advance` never receives the eos id.

**Rollback.** After `rollback k`, the response is what it was before the last `k` successful advances
since the last `compile` or `reset`, and every answer is what it was then. At least the last 32 advances
can always be rolled back.

**Other answers.** A request the engine cannot serve is answered with `error <text>`.

Masks and answers depend only on the vocabulary, the schema, the whitespace mode and the response.
