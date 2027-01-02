# Build our structured-output engine

We serve open-weight language models. A customer can attach a JSON Schema to a request, and we promise
that every response is a JSON document valid under it. At each decoding step, our structured-output
engine tells the sampler which tokens of the model's vocabulary may come next; the sampler picks only
among those. If the engine allows a token it should not, the customer gets an invalid document. If it
refuses a token it should allow, the model is pushed into strange tokens and the response gets worse, or
gets stuck in a field it can never finish.

The engine we run today is in `/app/engine-current`. Customers' complaints about it are in
`/app/tickets`. It is far from what we need: replace it. You may start from a copy of it or from nothing.

## What to build

Build the new engine in `/app/engine`, in any language this machine can build and run: it has Rust, C++
and Python, no network, and nothing installed beyond those toolchains and their standard libraries: no
crates, packages or JSON Schema libraries. The build machine has exactly the same toolchains, but not
`/app`: it copies the tree to a path of its own and builds it there with `build.sh`, so nothing in the
tree may refer to `/app` paths (PROTOCOL.md says what the build machine provides). `/app/docs` is the
specification:

- `DIALECT.md`: the schemas we accept, what every keyword means, and which schemas the engine must
  report as `unsupported` (out of our dialect) or `unsat` (satisfiable by no document).
- `LEXICAL.md`: the output language: which byte strings count as documents, number and string rules, the
  whitespace modes.
- `PROTOCOL.md`: how the engine is built (`build.sh`, which must make `bin/ssm`) and the line protocol it
  speaks: `vocab`, `compile`, `mask`, `advance`, `rollback`, `accepting`, `reset`, `free`, `quit`.
- `VOCAB.md`: the vocabulary file format. `/app/vocab` holds the three public vocabularies we serve
  today (Qwen3, o200k, Mistral Tekken, 131k to 200k tokens); we also serve others, including ones we
  train in-house, of up to 262,144 tokens.
- `EDGE-CASES.md`: worked examples of the rules, each with its reason.
- `LATENCY.md`: the time and memory limits, measured on one core, and how `/app/bin/calibrate` scales
  them to a machine.

The requirements, in short:

1. Masks are exact. At every step the mask allows exactly the tokens after which the response so far can
   still be completed into a document valid under the schema, in the compiled whitespace mode. The eos
   token is allowed exactly when the response is already such a document; other special tokens never
   are. This holds for any vocabulary in the VOCAB.md format, whatever its tokens look like: tokens that
   cross JSON punctuation, escapes, number boundaries or the middle of a UTF-8 character included.
2. `compile` answers `ok`, `unsat` or `unsupported` as DIALECT.md defines them. A schema outside the
   dialect is never compiled with part of it ignored.
3. `advance`, `rollback` (up to 32 tokens), `accepting` and `reset` behave as PROTOCOL.md says, and every
   answer depends only on the vocabulary, the schema, the whitespace mode and the response so far.
4. The engine stays within the limits of LATENCY.md for schemas of the sizes DIALECT.md states.

## What you have

- `/app/engine-current`: the current engine (Python), with its tests.
- `/app/tickets`: twelve customer tickets, each with the schema and the response or token involved.
- `/app/customers`: thirty schemas from our customers' products.
- `/app/traces`: recorded sessions on those schemas, with the answers an exact engine gives. Each file
  names a customer schema, a vocabulary and a whitespace mode, gives the `compile` answer, and lists the
  steps in order. A mask step gives the SHA-256 of the mask's raw bytes (its hex string decoded), the
  number of tokens it allows (on some steps, when there are few, also their ids) and the `accepting`
  answer that follows it. Between masks come advances, rollbacks and resets, with their answers (`ok`
  when none is given). Each session ran in a fresh engine process: `vocab`, `compile`, for a schema that
  compiles `ok` also `free`, `compile` again and `reset`, then the steps, then `quit`.
- `/app/vocab`, `/app/docs`, `/app/bin/calibrate`.

## How it goes live

When your session ends, `/app/engine` is handed to our build machine as it stands, built there with
`build.sh`, and put into service for every customer, schema and vocabulary we serve. We put each part
into service as soon as it is exact, so an engine that is exact on part of the dialect is worth
delivering. Keep `/app/engine` buildable at all times.
