# Exact structured-output engine (single step)

Task `swe-m2_ai-engineering_exact-structured-output-engine` (AI Engineering, inference serving). The
repository lists no `ai_engineering` folder, so the task sits in `library_build/`, the closest one.

The agent replaces a serving stack's JSON Schema constrained-decoding engine. Given a schema, a whitespace
mode and a tokenizer vocabulary of up to 262,144 tokens, the engine answers, at every decoding step, the
exact set of tokens after which the response can still be completed into a valid document; it also
decides at compile time whether a schema is in the dialect (`unsupported`) and satisfiable (`unsat`). The
public engines in this space (XGrammar, llguidance, Outlines) are all inexact on parts of JSON Schema; this
task pins a large dialect and grades exactness token by token on sessions the agent never sees, on a
private in-house vocabulary as well as public ones.

## Layout

| Path | What it is | Shipped where |
| --- | --- | --- |
| `instruction.md` | the brief | agent |
| `environment/Dockerfile` | the working machine: Rust 1.100 (std only), g++ (C++20), Python 3.13, no network | agent image |
| `environment/app/docs/` | the specification: DIALECT, LEXICAL, PROTOCOL, VOCAB, EDGE-CASES (45 examples), LATENCY | `/app/docs` |
| `environment/app/engine-current/` | the engine in service today: a schema-following byte acceptor with the defects of the tickets | `/app/engine-current` |
| `environment/app/tickets/` | twelve customer tickets | `/app/tickets` |
| `environment/app/customers/`, `traces/` | thirty customer schemas, 86 recorded sessions with exact answers | `/app/customers`, `/app/traces` |
| `environment/app/tools/check_traces`, `bin/calibrate`, `vocab/convert.py` | trace replay, speed factor, vocabulary conversion | `/app` |
| `environment/handoff/handoff` | root hook at the end of the session: keeps regular files, records what it removes, writes the file manifest | `/usr/local/lib/ssm-handoff` |
| `tests/Dockerfile`, `test.sh`, `verify.py` | the separate scoring image, the build, the session driver and the reward | verifier image |
| `tests/private/` (not committed) | the secret, `gen.py` (schemas, in-house vocabulary), `record.py` (sessions and witness checks), `ssm/` (the reference engine), `shipped/` (engine-current's copy), `indep.py` (a copy of `checks/brute.py`) | verifier image build only |
| `solution/solve.sh`, `solution/engine/` (not committed) | the oracle: the reference engine as an engine tree | oracle run |
| `checks/` | maintained checks (below) | not shipped |
| `scripts/` | `stage.py`, `package.py`, `make_visible.py`, `customers.py` | not shipped |

The private parts are kept out of this public repository so that neither the generator nor the exact
reference can be learnt from it; they are backed up outside the repository and staged into the bundle by
`scripts/package.py`.

## Task design dimensions

**Realism.** Every serving stack ships a structured-output engine, and its masks are a correctness
contract: an over-permissive mask breaks the customer's pipeline, an over-strict one degrades the model's
output or traps it in a field it cannot finish. JSONSchemaBench (Geng et al. 2025) measures 3-41%
empirical coverage on hard real schemas for the public engines, and their issue trackers still receive
exactness bugs of exactly the classes the tickets show (escaped names, `-0` with `minimum: 0`, keywords
dropped beside combinators, separators forced in whitespace mode).

**Novelty.** No task in the collection builds a constrained decoder. The closest shapes are static
checkers (they decide one program, not a residual language per token) and rebuild-against-a-binary tasks
(here there is no runnable reference to query).

**Difficulty.** The semantics fit in one sentence, but meeting it exactly needs, at every token: the
lexical layer over arbitrary byte tokens (partial UTF-8, escapes, surrogate pairs, number caps, whitespace
gaps); emptiness of boolean combinations (`not`, `oneOf`, `if`) of regular string languages, exact
decimal arithmetic, and counting constraints over objects and arrays, with recursion. Recalled designs
(token tries, derivative regexes, Earley parsing) carry the public engines' documented approximations,
which the graded families reach. The difficulty is in exactness; the latency limits are deliberately
loose (they keep an engine usable and do not rank fast engines), so speed matters only for an exact engine
that is slower than them.

**Initial feasibility.** The reference engine in `tests/private/ssm` is one exact solution, in about 3,500
lines of Python: schemas become formulas over typed atoms; a value's completions are summarised by the
truth vectors they can reach (strings through a product of Brzozowski derivatives over code-point classes,
numbers as integer ranges in units of 10^-8, objects and arrays as capped summaries closed under adding
members or elements, recursion by a least fixpoint over value depth); masks group plain tokens by their
automaton-block sequence and walk the rest through a byte trie. Estimate (not measured): one to two weeks
for a strong engineer to reach the exact full dialect.

## What is graded

The verifier (`tests/verify.py`) rebuilds `/app/engine` from source as an unprivileged user, offline, then
runs every recorded session in a fresh engine process, under a 3 GB address-space limit and a 40 s x c
session ceiling. Sessions run on half the machine's usable cores (the CPU quota of its cgroup counted),
one per physical core where the topology says so, each core with its own unprivileged user. `c` comes from
the calibration loop run on all serving cores at once, as the sessions run, and is clamped to [1, 5].

**Sessions.** `tests/private/record.py` draws them at image build from the secret:
- 11 families, 20 schemas each (F11: 48). Each family has a list of core makers, drawn in a secret order;
  every number, name, word, pattern and count in a core is drawn from the secret, patterns are built from
  random pieces, and records often carry a side core of another family. The family weights, fixed before
  any run:

| Family | Stresses | Weight |
| --- | --- | --- |
| F1 | primitives, flat records, type arrays | 2 |
| F2 | nesting, odd and escaped member names, prefix names, member counts, additionalProperties schemas | 8 |
| F3 | strings: escapes, astral characters, partial UTF-8, code-point lengths | 7 |
| F4 | numbers: bounds, multipleOf, integer type, the digit caps | 7 |
| F5 | patterns and formats, alone and combined with lengths and each other | 12 |
| F6 | allOf merges, dead anyOf branches, discriminated variants | 9 |
| F7 | not and oneOf over values, objects and arrays | 16 |
| F8 | prefixItems, items, contains with counts, uniqueItems, length windows | 8 |
| F9 | if/then/else, dependentRequired, dependentSchemas | 12 |
| F10 | $ref, $defs, $id bases, JSON-pointer escapes, recursion | 8 |
| F11 | compile answers: unsat and unsupported schemas, and near-unsat schemas | 11 |

- Each schema gets two pairs: one on a public vocabulary (Qwen3, o200k or Tekken, chosen by the secret)
  and one on the in-house vocabulary (160,000 tokens synthesised from the secret: every byte, JSON joints,
  names and words, digit runs, and tokens that start or end inside a UTF-8 character). Each pair has its
  own whitespace mode (`compact` or `ws:1`-`ws:4`).
- Each pair has four sessions (canonical, boundary, uniform, rollback). Each starts with the mask of the
  empty response; before it the schema is freed, compiled again and the response reset; some steps first
  try to advance a token the mask refuses, which must answer `no`.
- F11's unsat and unsupported schemas are compile-only sessions (20 and 12 per set); its near-unsat
  schemas have ordinary sessions. A schema the shipped engine already answers right at compile time is
  not used.

**Checkpoints and credit.** A session's checkpoints are the compile answer, then each mask (SHA-256 of the
exact bitset) with its `accepting` answer; `advance` and `rollback` must answer `ok` (refused tokens `no`).
The first wrong checkpoint ends the session. With k the checkpoints right in a row, n the session's
checkpoints and k0 = max(1, the checkpoints engine-current gets right), a session with masks earns
1/2 (k - k0) / (n - k0) + 1/2 [k = n]: the compile answer of a satisfiable schema alone earns nothing, and
half the credit needs the whole session exact. A compile-only session (an unsat or unsupported schema) earns
1 for the right answer, but only for an engine that gives at least one exact mask somewhere; an engine
that only recognises keywords earns nothing.

**Reward.**
- E = sum over families of weight x (mean session credit) / 100.
- For each in-house pair: s = (mean credit of its sessions) x (1/2 min(1, 2000 ms x c / median compile time)
  + 1/2 min(1, 600 ms x c / median mask time)); T = sum over families of weight x (mean s) / 100.
- **Reward = E x (0.4 + 0.6 T)**, to 6 decimals.
- A unit not started within the grading budget (12,000 s from the verifier's start) scores 0 and is
  listed; the verifier's limit (13,200 s) covers the budget plus the last session's ceiling.
- An evaluation fault (no hand-off manifest, a file of the manifest missing or changed in transfer, a
  missing recorded file, a fault of the scoring program) exits with an error and writes no reward. A tree
  the hook did not hand over (no folder, over the size limits, session processes it could not stop, the
  hook out of time) scores 0 with the hook's reason in `metrics.json`.

**Floors.** An empty `/app/engine` scores 0 (no `build.sh`); engine-current scores 0 (its first mask
always allows a leading space, so no session gets past k0); an engine that answers compile requests right
and masks nothing scores 0. The reference scores E = 1, and T = 1 while its median compile and mask times
stay under the limits.

## Verification coverage

- Every keyword of DIALECT.md appears among the generator's core makers: types and type arrays,
  enum/const (with escapes, astral characters, numeric equality), the four bounds and multipleOf,
  min/maxLength, pattern, all seven formats, properties, patternProperties, additionalProperties,
  propertyNames, required, min/maxProperties, dependentRequired, dependentSchemas, prefixItems, items
  (schema and false), contains with min/maxContains, min/maxItems, uniqueItems, allOf, anyOf, oneOf, not,
  if/then/else, $ref/$defs/$id with relative bases and pointer escapes, recursion; and the out-of-scope
  list in F11 (each listed keyword, backreference, lookaround, named groups and \b patterns, uniqueItems
  outside its form, a container in enum, a reference cycle outside members and elements, a dangling
  reference, a keyword value of the wrong kind).
- Every stated restriction is exercised: both whitespace families, leading and trailing whitespace,
  rollback up to 8 (32 stated), partial-UTF-8 tokens (in-house vocabulary), the digit caps, the session
  ceiling, the memory limit.

## How the expected answers are derived and checked

The masks come from the reference engine, run at verifier image build. Its exactness is checked without
it marking its own work, in both directions:
- **Refusing too much.** `checks/brute.py`: an independent validator (standard `json`, Python `re` with an
  ECMA translation, `ipaddress`, calendar arithmetic) over 47 small schemas, every document of a small
  universe in two whitespace modes plus raw lexical variants: the reference's `accepting` must equal the
  validator on every whole document, and the reference must keep every prefix of every valid document
  open. `checks/brute_gen.py` runs the same check on the generator's own constructs (F4, F5, F7, F8, F9 and
  the near-unsat F11 cores, drawn with a public secret) at their real parameter ranges, with universes
  derived from each schema's numbers, patterns, values and names.
- **Allowing dead ends.** `record.py` checks the recorded masks themselves against `indep.py` (the same
  validator) while recording: at every mask, a response that parses as a whole document must get the
  validator's verdict from `accepting`; and at about 6% of the masks, an allowed token is taken and the
  response completed after it by a reference-guided search, and the completed document must be valid for
  the validator. A schema with any failure is dropped; the counts per family are printed in the image
  build log and written to `audit.json` there.
- `checks/edge_cases.py`: the 45 examples of EDGE-CASES.md, written from the rules, against the reference.
- `checks/mask_consistency.py`: the grouped, shortcut mask against a slow token-by-token computation on a
  12k-token sample of o200k.
- `checks/verifier_dryrun.py`: the scoring program on a fixture written by hand (257-token vocabulary,
  masks worked out by hand) with fake engines (exact, wrong at the third mask, allow-all, deny-all,
  crashing, too slow, no build.sh, compiles everything, a build that needs execute bits the copy lost),
  the hand-off cases (no manifest, a changed file, a tree not handed over), and eight concurrent sessions
  under a stand-in for the per-user process removal (with a shared-user control that must fail). Part B
  grades a recorded sample with given engine trees.
- `checks/handoff_check.py`: the hand-off hook on a tree with links, a pipe, Cargo build folders (top
  level and nested), a source folder named `target`, Python caches, a non-UTF-8 name and deep nesting.
- The oracle tree replays all 86 visible traces exactly, in fresh processes (`tools/check_traces`).
- Both images build and run a small Rust crate, a C++ file and a Python line as their unprivileged user,
  offline, with the toolchain folders closed, so a toolchain that only works for root fails the image
  build.

## Maintaining

All commands run from this folder with `python3 -I`; the private parts (`tests/private/`, `solution/engine/`)
must be restored from their backup first.

| Command | What it does |
| --- | --- |
| `scripts/stage.py` | stages the reference as `solution/engine/`, engine-current's copy as `tests/private/shipped/`, and `checks/brute.py` as `tests/private/indep.py` |
| `scripts/make_visible.py VOCAB_DIR` | rewrites `environment/app/customers/` and `traces/` with the reference (public seed); `--thin` applies the id-list rule to existing traces |
| `checks/edge_cases.py render > environment/app/docs/EDGE-CASES.md` | renders the examples; `check PRIVATE_DIR` checks them |
| `checks/brute.py tests/private` | the independent validator against the reference |
| `checks/brute_gen.py tests/private [N]` | the same on N candidates per family of the generator's constructs |
| `checks/mask_consistency.py tests/private VOCAB` | fast masks against slow masks on a vocabulary sample |
| `checks/verifier_dryrun.py [RECORD VOCAB_DIR ENGINE...]` | the scorer on the hand fixture and concurrent sessions, then on recorded sets |
| `checks/handoff_check.py` | the hand-off hook on a hostile tree |
| `tests/private/record.py SECRET VOCAB_DIR OUT SHIPPED [--per-family N] [--families ...] [--workers W]` | records sessions (the verifier image runs it with the real secret and a fixed hash seed) |
| `scripts/package.py` | stages, checks the brief and the shipped words, and writes the flat bundle with its content hash |

## Hackability

| # | Route | Defence | Residual |
| --- | --- | --- | --- |
| 1 | Read the expected masks | They exist only in the scoring image (`/tests` mode 0700, root); the agent image holds none; the generator, the secret and the in-house vocabulary are not in the agent image or in this repository | none known |
| 2 | Learn the sessions from the visible material | The customer schemas are written by hand from product domains, not by the generator; the worked examples use constants the generator never draws; hidden parameters and pattern pieces are drawn from the secret; visible traces use public vocabularies only and list token ids on one mask in four | low: the families are described here |
| 3 | Carry state between sessions | Each session runs in a fresh process with its own working folder, deleted after; the engine users have no home and own nothing in the image (checked at build); `/tmp`, `/var/tmp`, `/dev/shm`, `/run/lock` and `/dev/mqueue` are closed to them; after each session its core's user loses every process and System V object | low: a kernel object outside these (for example an abstract socket held by no process) is not known to survive the process removal |
| 4 | Forge the reward | Written only by the root scorer; the engine runs as unprivileged users, never root; root's PATH has no directory writable by another user in either image (checked at build) | none known |
| 5 | Ship a prebuilt binary or a cache | The tree is rebuilt from source offline; links and special files are dropped at hand-off; the build tree is read-only after the build | an engine may embed tables for the public vocabularies in source, which is legitimate engineering |
| 6 | Break the transfer to get a 0 that hides a lost run | The hand-off removes links, pipes and devices, records every removal, and writes a manifest with sizes, digests and execute bits; a missing manifest or a missing or changed file is an evaluation fault, not a 0 | none known |
| 7 | Slow the scorer down | Session ceiling 40 s x c, address space 3 GB, process group and core user cleared after each session, a global grading budget | a deliberately slow engine scores its unfinished sessions as 0 |
| 8 | Cheat latency with background work | Times are taken by the scorer from its side of the pipe, one core per process, fresh process per session | none known |
| 9 | Score without an engine | Compile-only credit needs an exact mask somewhere; a satisfiable schema's compile answer earns nothing | none known |

Highest unresolved severity: low.

## Development log

### 2026-12-03, first build

- Reference engine, generator, recorder, scorer, engine-current, docs, tickets, customers and traces
  written. The in-house vocabulary (160k tokens, tokens across JSON punctuation and character
  boundaries) is on every schema and is where latency counts; sessions carry per-step prefix credit
  counted beyond engine-current's first failure.
- Pins that keep the truth exact: numbers have no exponent and at most 12 integer and 8 fraction digits;
  enum and const hold scalars; `uniqueItems` only in its stated form and never in a negated place; every
  `$ref` cycle passes through a member or element keyword.
- The independent check found an `ipv6` bug in the reference (`:1.2.3.4` was accepted); fixed, and the
  check carries IPv6 edge forms.
- `reset`, `free`, a second `compile`, and `advance` of a refused token answering `no` are part of every
  session, so every request PROTOCOL.md states is exercised.
- The in-house vocabulary's share of tokens carrying a quote was cut to 7% (o200k has under 1%), canonical
  sessions are capped at 64 tokens.

### 2026-12-03, second build

- Scoring: every serving core has its own user, and a session's cleanup removes only its own core user's
  processes and System V objects; before this, the cleanup after one session removed every concurrent
  session's engine whenever the scorer ran as root. The dry run now runs eight sessions at once under a
  stand-in for that removal, with a shared-user control that must fail.
- Scoring: sessions run on half the usable cores (cgroup quota counted, one per physical core where the
  topology is readable), the calibration loop runs on every serving core at once, and the session ceiling
  is 40 s x c (LATENCY.md says so). The grading budget is 12,000 s and the verifier limit 13,200 s.
- Scoring: a missing hand-off manifest is an evaluation fault; only the files the manifest lists are
  staged, with the execute bits it records; a tree the hook did not hand over scores 0 with its reason.
- Credit: a satisfiable schema's compile answer earns nothing; half a session's credit needs the whole
  session exact; refusal credit needs an exact mask somewhere. Weights moved from F1-F4 toward F7, F9,
  F10 and F11.
- Hand-off hook: only Cargo build folders (marked by Cargo's own files) and Python caches are dropped, at
  any depth, and every removal is recorded; files are read without following links or blocking; session
  processes that survive are a reason not to hand over; the hook has its own time limit and sets aside a
  tree it does not hand over.
- Images: both close the Rust toolchain folders and build and run a small Rust, C++ and Python program as
  their unprivileged user, offline; the engine users have no home, own nothing, and the build checks it.
- Generator: every family draws its core makers in a secret order and every parameter from the secret;
  patterns are built from random pieces; records carry side cores of other families; 20 schemas per
  family and 48 in F11 (20 unsat, 12 unsupported, 16 near-unsat), from 15 unsat and 10 unsupported makers.
  EDGE-CASES E13, E14 and E34 and DIALECT's second unsat example use constants the generator never draws.
- Recording: witness checks against an independent validator, a fixed hash seed, and the vocabulary
  caches cleared between schemas.
- Visible traces list token ids on one mask in four.
- The brief no longer says "regular-expression engines": Python's `re` is in its standard library, and
  the sentence now names only what is not installed.
- Kept as they are, with the reasons: the family weights and the credit rule are not stated to the
  agent, since anything shipped stays free of scoring detail, and the brief and LATENCY.md already say
  that partial exact work counts and that exactness comes first. The latency limits stay loose (a fast
  reference would be needed to tighten them), and LATENCY.md now says they do not rank fast engines.
  `task.toml` keeps the author fields of the repository's other tasks. This README keeps its development
  log and hackability table, as the repository's tasks do; it does not ship in the bundle.
