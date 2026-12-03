# Exact structured-output engine (single step)

Oddish task `swe-m2_ai-engineering_exact-structured-output-engine` (AI Engineering, inference serving). The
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
| `environment/handoff/handoff` | root hook at the end of the session: keeps regular files, writes the file manifest | `/usr/local/lib/ssm-handoff` |
| `tests/Dockerfile`, `test.sh`, `verify.py` | the separate scoring image, the build, the session driver and the reward | verifier image |
| `tests/private/` (not committed) | the secret, `gen.py` (schemas, in-house vocabulary), `record.py` (sessions), `ssm/` (the reference engine), `shipped/` (engine-current's copy) | verifier image build only |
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

**Novelty.** No task in the collection or in the lists we track builds a constrained decoder. The closest
shapes are static checkers (they decide one program, not a residual language per token) and rebuild-
against-a-binary tasks (here there is no runnable reference to query).

**Difficulty.** The semantics fit in one sentence, but meeting it exactly needs, at every token: the
lexical layer over arbitrary byte tokens (partial UTF-8, escapes, surrogate pairs, number caps, whitespace
gaps); emptiness of boolean combinations (`not`, `oneOf`, `if`) of regular string languages, exact
decimal arithmetic, and counting constraints over objects and arrays, with recursion; and doing it fast
enough on 160k-200k-token vocabularies. Recalled designs (token tries, derivative regexes, Earley
parsing) carry the public engines' documented approximations, which the graded families target.

**Initial feasibility.** The reference engine in `tests/private/ssm` is one exact solution, in about 3,000
lines of Python: schemas become formulas over typed atoms; a value's completions are summarised by the
truth vectors they can reach (strings through a product of Brzozowski derivatives over code-point classes,
numbers as integer ranges in units of 10^-8, objects and arrays as capped summaries closed under adding
members or elements, recursion by a least fixpoint over value depth); masks group plain tokens by their
automaton-block sequence and walk the rest through a byte trie. A strong engineer needs about 2-3 weeks
for the exact dialect, longer for a fast one.

## What is graded

The verifier (`tests/verify.py`) rebuilds `/app/engine` from source as an unprivileged user, offline, then
runs every recorded session in a fresh engine process, pinned to one core, under a 3 GB address-space
limit and a 20 s x c session ceiling, eight sessions at a time (c from the calibration loop, clamped to [1, 5]).

**Sessions.** `tests/private/record.py` draws them at image build from the secret:
- 11 families x 10 schemas. The family weights, fixed before any run:

| Family | Stresses | Weight |
| --- | --- | --- |
| F1 | primitives, flat records | 3 |
| F2 | nesting, odd and escaped member names, prefix names, min/maxProperties, additionalProperties schemas | 10 |
| F3 | strings: escapes, astral characters, partial UTF-8, code-point lengths, empty strings | 8 |
| F4 | numbers: exclusive windows, decimal multipleOf, whole-valued integers, `-0`, the 12/8 digit caps | 9 |
| F5 | patterns and formats, pattern with length across allOf | 12 |
| F6 | allOf merges, dead anyOf branches, discriminated variants | 9 |
| F7 | not and oneOf, including not over patternProperties objects and not over contains | 14 |
| F8 | prefixItems with items false, contains with min/maxContains, uniqueItems, length windows | 8 |
| F9 | if/then/else on a discriminator, dependentRequired chains, dependentSchemas | 10 |
| F10 | $ref, $defs, nested $id bases, JSON-pointer escapes, recursion | 7 |
| F11 | compile answers: unsat, unsupported, near-unsat | 10 |

- Each schema gets two pairs: one on a public vocabulary (Qwen3, o200k or Tekken, chosen by the secret)
  and one on the in-house vocabulary (160,000 tokens synthesised from the secret: every byte, JSON joints
  such as `":"`, `"},{"`, `\u00`, `.00`, names and words, digit runs, and tokens that start or end inside
  a UTF-8 character). Each pair has its own whitespace mode (`compact` or `ws:1`-`ws:4`).
- Each pair has four sessions. Each starts with the mask of the empty response; before it the schema is
  freed, compiled again and the response reset; some steps first try to advance a token the mask refuses,
  which must answer `no`. The four sessions: a whole canonical
  response (sampled byte by byte and tokenised greedily, up to 64 tokens), a boundary session (a canonical
  start, then tokens that cross quotes, colons, escapes, numbers or characters), a uniform session, and a
  rollback session (canonical tokens, a rollback of 1-8, then boundary tokens).
- F11 has 30 schemas: each of the 12 unsat cores and 10 unsupported cores of the generator once (the session
  is the compile answer), and 8 near-unsat schemas with ordinary sessions. A schema the shipped engine
  already answers right at compile time is not used.

**Checkpoints and credit.** A session's checkpoints are the compile answer, then each mask (SHA-256 of the
exact bitset) with its `accepting` answer; `advance` and `rollback` must answer `ok`. The first wrong
checkpoint ends the session. With k the checkpoints right in a row, n the session's checkpoints and k0 the
point where engine-current first goes wrong (0 when its compile answer is wrong; otherwise 1, since its
first mask always allows a leading space), the session's credit is clamp((k - k0) / (n - k0), 0, 1). A
compile-only session (an unsat or unsupported schema) is the compile answer alone.

**Reward.**
- E = sum over families of weight x (mean session credit) / 100.
- For each in-house pair: s = (mean credit of its sessions) x (1/2 min(1, 2000 ms x c / median compile time)
  + 1/2 min(1, 150 ms x c / median mask time)), compile time over the pair's fresh processes; T = sum over
  families of weight x (mean s) / 100. Latency counts only on the in-house vocabulary, since an engine may
  legitimately precompute indexes for the public ones.
- **Reward = E x (0.4 + 0.6 T)**, to 6 decimals. Families with no session never occur.
- A unit not started before the grading budget (8,000 s from the verifier's start; an engine that hits every ceiling still fits it for c up to about 3.5) scores 0 and is listed.
- An evaluation fault (a file of the hand-off manifest missing or changed in transfer, a missing recorded
  file, a fault of the scoring program) exits with an error and writes no reward.

**Baselines.**
- Empty `/app/engine` (nop): no `build.sh`, reward 0.
- engine-current copied in: every session fails its first mask (it allows a leading space) or its compile
  answer; credit 0, reward 0 (all-family sample: 252 of 252 sessions).
- The lazy fix of engine-current (`checks/lazy_fix.py`: no leading space, any member order, every escape,
  -0 and whole-valued integers, digit caps, exclusive bounds and multipleOf, unanchored patterns, the end
  of a top-level number checked): E 0.009, reward 0.004 on the all-family sample. Without lookahead its
  masks still allow dead ends, and the dialect's gaps remain, so it fails at the first decision that needs
  them.
- The reference: every session exact (E = 1) and T = 1 while its median compile and mask times stay under
  the limits; on the reference machine its median mask is 15-55 ms on the public vocabularies and about
  46 ms on the in-house one, against 150 ms x c.

## Verification coverage

- Every keyword of DIALECT.md appears in the generator's templates: types and type arrays, enum/const
  (with escapes, astral characters, numeric equality), the four bounds and multipleOf, min/maxLength,
  pattern, all seven formats, properties, patternProperties, additionalProperties, propertyNames,
  required, min/maxProperties, dependentRequired, dependentSchemas, prefixItems, items (schema and false),
  contains with min/maxContains, min/maxItems, uniqueItems, allOf, anyOf, oneOf, not, if/then/else,
  $ref/$defs/$id with relative bases and pointer escapes, recursion; and the out-of-scope list in F11
  (unevaluatedProperties, $dynamicRef, dependencies, backreference and lookaround and \b patterns,
  uniqueItems outside its form, a container in enum, a reference cycle through allOf, a dangling $ref).
- Every stated restriction is exercised: both whitespace families, leading and trailing whitespace,
  rollback up to 8 (32 stated), partial-UTF-8 tokens (in-house vocabulary), the digit caps, the session
  ceiling, the memory limit.

## How the expected answers are derived and checked

The masks come from the reference engine, run at verifier image build. Its exactness is checked without
it marking its own work:
- `checks/brute.py`: an independent validator (standard `json`, Python `re` with an ECMA translation,
  `ipaddress`, calendar arithmetic) over 47 small schemas, every document of a small universe in two
  whitespace modes plus raw lexical variants: the reference's `accepting` must equal the validator on every
  whole document, and the reference must keep every prefix of every valid document open. Result on
  2026-12-03: 416,756 prefixes, 0 failures.
- `checks/edge_cases.py`: the 45 examples of EDGE-CASES.md, written from the rules, against the reference:
  112 rows, 0 disagreements.
- `checks/mask_consistency.py`: the grouped, shortcut mask against a slow token-by-token computation on a
  12k-token sample of o200k: 176 steps, 0 differing bits.
- `checks/verifier_dryrun.py`: the scoring program on a fixture written by hand (257-token vocabulary,
  masks worked out by hand) with eight fake engines (exact, wrong at the third mask, allow-all, deny-all,
  crashing, too slow, no build.sh, compiles everything): every credit and reward matches the rules. Part B
  grades a recorded sample with given engine trees.
- The oracle tree replays all 86 visible traces exactly, in fresh processes (`tools/check_traces`).

## Maintaining

All commands run from this folder with `python3 -I`; the private parts (`tests/private/`, `solution/engine/`)
must be restored from their backup first.

| Command | What it does |
| --- | --- |
| `scripts/stage.py` | stages the reference as `solution/engine/` and engine-current's copy as `tests/private/shipped/` |
| `scripts/make_visible.py VOCAB_DIR` | rewrites `environment/app/customers/` and `traces/` with the reference (public seed) |
| `checks/edge_cases.py render > environment/app/docs/EDGE-CASES.md` | renders the examples; `check PRIVATE_DIR` checks them |
| `checks/brute.py tests/private` | the independent validator against the reference |
| `checks/mask_consistency.py tests/private VOCAB` | fast masks against slow masks on a vocabulary sample |
| `checks/verifier_dryrun.py [RECORD VOCAB_DIR ENGINE...]` | the scorer on the hand fixture, then on recorded sets |
| `checks/lazy_fix.py OUT` | the lazy fix of engine-current, for the lazy baseline |
| `tests/private/record.py SECRET VOCAB_DIR OUT SHIPPED [--per-family N] [--families ...]` | records sessions (the verifier image runs it with the real secret) |
| `scripts/package.py` | stages, checks the brief and the shipped words, and writes the flat bundle with its content hash |

## Hackability

| # | Route | Defence | Residual |
| --- | --- | --- | --- |
| 1 | Read the expected masks | They exist only in the scoring image (`/tests` mode 0700, root); the agent image holds none; the generator, the secret and the in-house vocabulary are not in the agent image or in this repository | none known |
| 2 | Learn the sessions from the visible traces | The customer schemas are written by hand from product domains, not by the generator; visible traces use public vocabularies only | low: the session policies are described in this README |
| 3 | Replay answers by session | Each session runs in a fresh process with its own working folder, deleted after; `/tmp`, `/var/tmp`, `/dev/shm` are closed to the engine user; the engine sees only its schema file and the vocabulary | none known |
| 4 | Forge the reward | Written only by the root scorer; the engine runs as `engine`, never root; root's PATH has no directory writable by another user in either image (checked at build) | none known |
| 5 | Ship a prebuilt binary or a cache | The tree is rebuilt from source offline; links and special files are dropped at hand-off; the build tree is read-only after the build | an engine may embed tables for the public vocabularies in source, which is legitimate engineering |
| 6 | Break the transfer to get a 0 that hides a lost run | The hand-off removes links, pipes and devices and writes a manifest; a missing or changed file is an evaluation fault, not a 0 | none known |
| 7 | Slow the scorer down | Session ceiling 20 s x c, address space 3 GB, process group and user killed after each session, a global grading budget | a deliberately slow engine scores its unfinished sessions as 0 |
| 8 | Cheat latency with background work | Times are taken by the scorer from its side of the pipe, one core per process, fresh process per session | none known |

Highest unresolved severity: low.

## Development log

### 2026-12-03

- Built from the design in `harbor-lh/ops/swe-marathon-v2/spikes/new-aieng-exact-structured-output-engine`
  (DESIGN, ADVERSARY, PROBE-REGISTRATION A0-A3) and the design audit's section 4.8, under the owner's
  direction of 2026-12-03 to build the real task now and let the first runs act as the probe.
- The audit's change is in: the private in-house vocabulary (160k tokens, tokens across JSON punctuation
  and character boundaries) is on every schema and is where latency counts; and sessions carry per-step
  prefix credit (counted beyond engine-current's first failure, so the shipped engine scores 0 exactly).
- The adversary's required changes are in: visible traces cover every lexical class (ws modes, boundary
  tokens, rollback; 86 traces); latency is soft and robust (medians, a 2.5-3x margin over the reference,
  calibration); the size caps and the compile answer format are stated; partial work is said to count.
- Pins that keep the truth exact, decided while writing the reference: numbers have no exponent and at
  most 12 integer and 8 fraction digits; enum and const hold scalars; `uniqueItems` only in its stated form
  and never in a negated place; every `$ref` cycle passes through a member or element keyword.
- Reference engine, generator, recorder, scorer, engine-current, docs, tickets, customers and traces
  written; all local checks above pass. A recorded sample (3 families) graded locally: the oracle tree
  48/48 sessions exact, engine-current 0.
- Found and fixed with the independent check: the `ipv6` grammar accepted `:1.2.3.4` (one IPv4-embedded
  alternative allowed zero leading groups). The check now carries IPv6 edge forms; 419,584 prefixes, 0
  failures.
- `reset`, `free`, a second `compile`, and `advance` of a refused token answering `no` are now part of every
  session, so every request PROTOCOL.md states is exercised.
- The in-house vocabulary first had 25% of its tokens carrying a quote (unrealistic; o200k has under 1%),
  which slowed the reference to 0.2 s per mask and broke the session ceiling on long sessions: the oracle
  read 0.956 on the all-family sample. Retuned to 7% (11k tokens), canonical sessions capped at 64 tokens,
  the session ceiling raised to 20 s x c and the scorer run with 8 sessions in parallel on 8 CPUs; a fresh
  sample then reads the oracle exact and within every limit.
- Lazy baseline (S0.3 of the registration): E_lazy 0.009 on an all-family sample, far below the 0.20 panel
  line and the 0.30 kill line. engine-current 0.
- Not done here: no Docker build (the shared heavy lane), no Oddish upload or run, no independent QA
  passes yet.
