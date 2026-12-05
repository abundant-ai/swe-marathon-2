# Exact structured-output engine (single step)

Task `swe-m2_ai-engineering_exact-structured-output-engine` (AI Engineering, inference serving). The
repository lists no `ai_engineering` folder; the task sits in `ai_research/`, with the repository's other
AI-engineering tasks.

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
| `environment/app/docs/` | the specification: DIALECT, LEXICAL, PROTOCOL, VOCAB, EDGE-CASES (36 examples, 6 compile answers), LATENCY | `/app/docs` |
| `environment/app/engine-current/` | the engine in service today: a schema-following byte acceptor with the defects of the tickets | `/app/engine-current` |
| `environment/app/tickets/` | twelve customer tickets | `/app/tickets` |
| `environment/app/customers/`, `traces/` | thirty customer schemas, 86 recorded sessions with exact answers | `/app/customers`, `/app/traces` |
| `environment/app/bin/calibrate`, `vocab/convert.py` | speed factor, vocabulary conversion | `/app` |
| `environment/app/vocab/LICENSE`, `ATTRIBUTION.txt` (and their copy in `tests/vocab-license/`) | the Apache-2.0 text of the three tokenizer files, their sources and the conversion notes | `/app/vocab`, `/opt/ssm-vocab` |
| `environment/handoff/handoff` | root hook at the end of the session: keeps regular files, records what it removes, writes the file manifest | `/usr/local/lib/ssm-handoff` |
| `tests/Dockerfile`, `test.sh`, `verify.py` | the separate scoring image, the build, the session driver and the reward | verifier image |
| `tests/private/` (not committed) | the secret, `gen.py` (schemas, their near-miss twins, the two in-house vocabularies), `realworld.jsonl` (F12's pool of real-world base schemas), `record.py` (sessions, witness checks, gates), `replay.py` (a quarter of the sessions through the reference's `serve`), `ssm/` (the reference engine; the bundle carries it as one archive, `ssm.tar.gz`, which only the recording stage unpacks), `shipped/` (engine-current's copy), `indep.py` (a copy of `checks/brute.py`) | verifier image build only (recording stage) |
| `solution/solve.sh`, `solution/engine/` (not committed) | the oracle: the reference engine as an engine tree (its build installs `launcher.py` as `bin/ssm`) | oracle run |
| `checks/` | maintained checks (below) | not shipped |
| `scripts/` | `stage.py`, `package.py`, `make_visible.py`, `customers.py`, `realworld_pool.py` (builds F12's pool), `canary_bundle.py` | not shipped |

The private parts (the secret, the generator with its makers and parameters, the recorder and the reference
engine) are kept out of this public repository and backed up outside it; `scripts/package.py` stages them
into the bundle. Two maintained checks are public: `checks/brute.py`, the independent validator (it decides
validity, not masks), and `checks/brute_gen.py`, which names the kinds of constructs the families draw on
(as the family table below does); neither holds a maker, a parameter range or the secret.

## Task design dimensions

**Realism.** Every serving stack ships a structured-output engine, and its masks are a correctness
contract: an over-permissive mask breaks the customer's pipeline, an over-strict one degrades the model's
output or traps it in a field it cannot finish. JSONSchemaBench (Geng et al. 2025) measures 3-41%
empirical coverage on hard real schemas for the public engines, and their issue trackers still receive
exactness bugs of exactly the classes the tickets show (escaped names, `-0` with `minimum: 0`, keywords
dropped beside combinators, separators forced in whitespace mode).

**Novelty.** No task in the collection builds a constrained decoder. Nearby tasks, and how this one differs:
- [triton-grammar-dfa-mask-h100](https://github.com/abundant-ai/frontier-rsi-tasks/tree/main/tasks/gpu-kernels/triton-grammar-dfa-mask-h100)
  (frontier-rsi-tasks): the same mask contract (an allowed-token bitmask per decoding step), but it is
  given the DFA and graded on GPU speed; here the hard part is deriving an exact residual language from a
  JSON Schema, which no DFA covers (`not`, `oneOf`, counting, exact decimals, recursion).
- [q13-qwen3-8b-structured-output](https://github.com/abundant-ai/rsi-bench-tasks/tree/main/tasks/q13-qwen3-8b-structured-output)
  (RSI-bench): trains model weights to follow schemas; it produces no engine and checks outputs, not masks.
- ProgramBench's jsonschema program ([ProgramBench-Tests](https://huggingface.co/datasets/programbench/ProgramBench-Tests),
  from [stranger6667/jsonschema](https://github.com/stranger6667/jsonschema)): a validator rebuilt
  against tests; it decides one finished document, never whether a prefix can still become one.
- Our [Carve](https://github.com/abundant-ai/swe-marathon-2/tree/main/tasks/static/app_clone/carve-html-renderer-from-spec-only)
  renderer, [c2pa](https://github.com/abundant-ai/swe-marathon-2/pull/33) validator and EXI codec tasks:
  spec-only rebuilds graded on outputs; this one is graded on exact decision procedures per token, on
  vocabularies the agent never sees.
The closest shapes elsewhere are static checkers (they decide one program, not a residual language per
token) and rebuild-against-a-binary tasks (here there is no runnable reference to query).

**Difficulty.** The semantics fit in one sentence, but meeting it exactly needs, at every token: the
lexical layer over arbitrary byte tokens (partial UTF-8, escapes, surrogate pairs, number caps with a
one-digit exponent, whitespace gaps); emptiness of boolean combinations (`not`, `oneOf`, `if`) of regular
string languages, exact decimal arithmetic (a number can still reach a multiple or a window through its
exponent, so a fraction written so far rarely settles it), and counting constraints over objects and
arrays, with recursion. Recalled designs
(token tries, derivative regexes, Earley parsing) carry the public engines' documented approximations,
which the families reach; about half of each family's schemas combine two or three interacting constructs
with larger constants (lengths of 16-64, 6-12 members, contains counts up to 8, multipleOf pairs with a
large least common multiple), and some reach the stated size limits (enums of up to 2,000 values, unions of
up to 64 branches, a 262,144-token vocabulary and a 3,001-token one). A twelfth family takes small real-world records (the
smallest object schemas with four or more members of JSONSchemaBench's collection of GitHub, Kubernetes,
Snowplow and API schemas, brought into the dialect) with two to four mutations drawn from the secret (odd
member names, decimal windows, `not`, `oneOf`, `if`/`then`, dependencies, pattern members, `$id`
resources), more members required, and documents written at full length, so its sessions run 100-160
tokens. The difficulty is in exactness; the latency limits keep an engine usable (a session's ceiling is
8 s plus 660 ms per mask) and do not rank fast engines, so speed matters only for an exact engine that is
slower than them.

**Initial feasibility.** The reference engine in `tests/private/ssm` is one exact solution, in about 3,500
lines of Python: schemas become formulas over typed atoms; a value's completions are summarised by the
truth vectors they can reach (strings through a product of Brzozowski derivatives over code-point classes,
numbers as strided integer sets in units of 10^-17 (mantissa digits times a power of ten), objects and
arrays as capped summaries closed under adding
members or elements, recursion by a least fixpoint over value depth); masks group plain tokens by their
automaton-block sequence and walk the rest through a byte trie. Estimate (not measured): one to two weeks
for a strong engineer to reach the exact full dialect.

## What is graded

The verifier (`tests/verify.py`) first closes its output folder (opened once without following links,
made root's 0755, every output name removed) and the other folders a submission's users could share
(`/app/engine`, the hand-off record, `/logs/artifacts`, emptied). It then rebuilds `/app/engine` from
source as an unprivileged user, offline, under 256 processes and 256 MiB per file: native executables and
archives in the tree are refused (by their signature), `bin/ssm` is removed before the build; after it,
every link, special file and file the build user does not own is removed, the tree is made root's and
read-only, and only then is a `bin/ssm` link to a regular file of the tree replaced by a new copy (so no
privileged write follows a link the build left); `bin/ssm` must have an execute bit. Staging and starting
the build are the scorer's work: a failure there is a fault. Every recorded session runs in a fresh
engine process, under 3 GB of address space, 256 processes and 256 MiB per file, in an empty working
folder with a random name (its schemas are in another), with start and `vocab` within 5 s x c and every
`compile` within 2 s x c (hard: a later answer counts as none), inside a session ceiling of (8 s + 660 ms per mask request) x c (start, `vocab`, `compile` and
the response; a session with no response, (8 s + 2 s per further compile) x c) and a separate 10 s x c for
the lifecycle checks before the response. Sessions run on half the machine's usable cores (the
CPU quota of its cgroup counted), one per physical core where the topology says so, each core with its own
unprivileged user, in rounds of one session per core: between rounds every session user's processes are
ended and checked gone (repeated removal for up to 10 s, then an evaluation fault), and no two sessions of
one schema share a round. `c` comes from the calibration loop run on all serving cores at once and is
clamped to [1, 5]. Every session is run: the rounds are planned longest first from the stated limits, and
when the time left before the scorer's hard stop (16,800 s from its start; the verifier limit is 18,600 s)
cannot hold the next round at its limits, the scoring ends as an evaluation fault with no reward, never
with a score for part of the sessions. Before the reward is written, every process of the build and
session users is ended and checked gone; the reward is written last.

**Sessions.** `tests/private/record.py` draws them at image build from the secret:
- 12 families, 20 schemas each (F11: 48). Each family has a list of core makers, drawn in a secret order;
  half the list are larger, interacting cores; every number, name, word, pattern and count in a core is
  drawn from the secret, patterns are built from random pieces, and records often carry a side core of
  another family. The family weights, fixed before any run:

| Family | Stresses | Weight |
| --- | --- | --- |
| F1 | primitives, flat records, type arrays | 6 |
| F2 | nesting, odd and escaped member names, prefix names, member counts, additionalProperties schemas | 8 |
| F3 | strings: escapes, astral characters, partial UTF-8, code-point lengths, long strings, enums of 1,500-2,000 values | 7 |
| F4 | numbers: bounds, multipleOf (pairs with a large lcm), integer type, the digit caps | 7 |
| F5 | patterns and formats, alone and combined with lengths and each other | 12 |
| F6 | allOf merges, dead anyOf branches, discriminated variants, unions of 48-64 branches | 9 |
| F7 | not and oneOf over values, objects and arrays | 12 |
| F8 | prefixItems, items, contains with counts, uniqueItems, length windows | 8 |
| F9 | if/then/else, dependentRequired, dependentSchemas | 12 |
| F10 | $ref, $defs, $id bases, JSON-pointer escapes, recursion | 8 |
| F11 | compile answers: unsat and unsupported schemas (malformed text and repeated names included), and near-unsat schemas | 11 |
| F12 | small real-world records with two to four secret mutations; documents at full length, sessions of 100-160 tokens | 10 |

- Each schema gets two pairs: one on a public vocabulary (Qwen3, o200k or Tekken, chosen by the secret)
  and one on one of two in-house vocabularies (160,000, 262,144 and 3,001 tokens, all synthesised from the
  secret: every byte, JSON joints, names and words, digit runs, and tokens that start or end inside a UTF-8
  character). Each pair has its own whitespace mode (`compact` or `ws:1`-`ws:4`).
- Each pair has four sessions (canonical, boundary, uniform, rollback). Each starts with the mask of the
  empty response and ends with `quit`; before it the schema is freed, compiled again and the response
  reset, and the uniform session also compiles a small record of its own in between (its first mask and
  `accepting` answer checked). The canonical session ends with a reset (the first mask again), a
  `rollback 1` that must answer `no`, the first token again with its mask, then `free` and `mask`,
  `advance`, `rollback` and `accepting` requests that must each answer `error`; the boundary session ends
  with a reset and a `rollback 1` (`no`); the uniform session ends by compiling its schema again over the
  response (no `free` before it): the first mask must come back and `rollback 1` must answer `no`; the
  rollback session rolls back 32 tokens when its response is that long (else 1 to its length) and then
  asks a rollback longer than the response, which must answer `no`. Some steps first try to advance a
  token the mask refuses (`no`), and the mask is asked again after it.
- F11's unsat and unsupported schemas (20 and 12) are compile-only sessions, each with a near-miss twin
  from the same construct and draws that must compile `ok`, in a session of its own; its near-unsat schemas
  (16) have ordinary sessions. A schema the shipped engine already refuses right is not used, and a
  session the shipped engine already answers entirely right is left out (there would be nothing to credit
  beyond it).
- The recording fails (and so does the image build) unless every family keeps its full number of schemas,
  F11 keeps its split, witness failures stay at most 10% of a family's candidates and completions too long
  to finish stay a small share; it writes the SHA-256 of what it wrote, checked again in the final stage.
  A quarter of every family's sessions on each kind of vocabulary are then replayed through the
  reference's own `serve` with the scoring program's session code (`tests/private/replay.py`); a session
  that is not entirely right, takes over two thirds of its ceiling, or is over the speed limits fails the
  image build. The same step fails the build when a recorded session is one engine-current gets entirely
  right, or when every session at its stated limits, in the scorer's rounds of sixteen, would not fit the
  scorer's time with 15% to spare.
- Refused advances: about a quarter of them send a special token other than eos (never allowed) instead
  of a text token. The lifecycle checks of one session per pair compile a small record of its own over the
  session's schema, then the session's schema in another whitespace mode over that, each with its first
  mask and `accepting` answer, before `free` and the session's own compile.

**Checkpoints and credit.** A session's checkpoints are the compile answer, then each mask (SHA-256 of the
exact bitset, lowercase hex) with its `accepting` answer; between them `advance` answers `ok` (`no` for
refused tokens, special ones included), `rollback` `ok` (`no` past the start), `reset` and `free` `ok`,
the unservable request `error`, and `quit` ends the process with status 0 and no answer. Only `compile`
answers and `error` answers are read by their first word (PROTOCOL.md); every other answer must be the
exact line, so `ok whatever` to an `advance` is wrong. The first wrong answer ends the session. With k the
checkpoints right in a row and n the session's checkpoints, a session earns 1/2 w(2..k) / w(2..n) + 1/2
[every request of the session answered right], where every checkpoint weighs 1 except one at which the response
is already a complete document (`accepting` yes, eos allowed), which weighs 3 times the checkpoints since
the previous such one: an engine that never lets a response end keeps about an eighth of such a session,
not half. The compile answer of a satisfiable schema alone earns nothing, and half the credit needs the
whole session right, to its `quit`. (Until v2 the prefix counted only beyond engine-current's own exact
prefix; engine-current gets the first mask of every recorded session wrong, so that changed no credit, and
the rule is now the plain exact prefix.) A refusal (unsat or unsupported) earns 1/2 when it is
right and the engine also answers `ok` on its near-miss twin, and the other 1/2 when both sessions are
answered right to the end: after the refusal, `mask`, `advance`, `rollback`, `accepting` and `reset` must
answer `error` and a compile of the twin `ok` (then `accepting` `no`); the twin's session answers
`accepting` `no` and `rollback 1` `no`, compiles the refused schema over its own (after which `mask`
answers `error`: a refused compile drops the schema it replaced), compiles its own again, and answers
`reset` `ok` and `rollback 1` `no`. An engine that refuses on keywords fails the twins. An `error` answer
must carry a text; `quit` must leave nothing on standard output. The public docs state the limits and that
exactness comes first, not the credit rule.

**Reward.**
- E = sum over families of weight x (mean session credit) / the sum of the weights (110).
- For every unit session answered entirely right, on any vocabulary: s = 1/2 min(1, 2000 ms x c / compile
  time) + 1/2 min(1, 600 ms x c / the median of its mask times, counted only after each mask matched); a
  family's speed is the sum of s over its whole sessions divided by its number of unit sessions, and T is
  the family-weighted mean of the families' speeds. A session that becomes whole only adds to T, so fixing
  a session never lowers the reward (v2's T, a mean over whole sessions only, could fall when one more
  slow session became whole).
- **Reward = E x (0.4 + 0.6 T)**, to 6 decimals.
- Every session is run. The plan's time at the stated limits (`contract_time_s` in `metrics.json`, the
  sum over rounds of the longest session's ceiling, lifecycle allowance, quit and clean-up, plus room for
  16 reruns) is about 8,800 s at c = 1 with sixteen serving cores (the verifier has 32 CPUs and 64 GB), so
  an engine at every limit finishes within the hard stop up to c of about 1.9; past it the run ends as a
  fault (no reward), never as zeros for sessions that did not run.
- **score_raw.json** is written next to the reward on every path that publishes one (0 included) and on no
  fault: `score_raw` is the plain share of cases passed, before any weight, prefix credit, speed term or
  baseline (unit sessions answered right to the end, and refusals whose two sessions both are), with
  `passed`/`total` per family for sessions, refusals and checkpoints right in a row, the share of
  checkpoints right, E, T, the reward, and the reward formula's name and version (`v2`). `metrics.json`
  carries `score_raw`, `cases_passed` and `cases_total` too.
- An engine process that cannot be started (a shortage of the machine, not the engine) is retried three
  times and then is an evaluation fault; an engine killed by a kill signal the scorer did not send, before
  any wrong answer, has its session run once more (at most 16 times per run). Each session's wait status
  and peak memory are kept, and their spread is in `metrics.json`.
- An evaluation fault (no hand-off manifest, a file of the manifest missing or changed in transfer, a
  missing recorded file, a process of the submission that cannot be ended, a fault of the scoring program)
  writes `metrics.json` with the fault and no reward file, and exits non-zero. A tree the hook did not hand
  over (no folder, over the size limits, session processes it could not stop, the hook out of time or
  failing) scores 0 with the hook's reason in `metrics.json`. Something the submission's tree causes while
  it is prepared (a native file, no regular `bin/ssm`, an unreadable built tree) scores 0 with the reason.
- `metrics.json` also carries the recording's SHA-256 and every vocabulary's, so trials scored on different
  image builds can be told apart, and `worst_mask_ratio` / `worst_compile_ratio` of the exact sessions.

**Floors.** An empty `/app/engine` scores 0 (no `build.sh`); engine-current scores 0 (its credit is counted
beyond its own replayed checkpoints, and its first mask always allows a leading space); an engine that
answers compile requests right and masks nothing earns only F11's refusals (with their twins): about
11 x 1/3 / 110 of E, reward about 0.013 (half that if it also mishandles the requests after a refusal). The reference scores E = 1, and T = 1 while its compile and
median mask times stay under the limits, which the image build checks on its replayed quarter. Not
measured yet (it needs a full recording): the lazy-fix ladder of the mid-tier design (engine-current with
its lexical tickets fixed; plus byte-level tokens; plus unsupported detection) and that ladder combined
with a keyword refusal stub.

T is advisory in one respect: the engine is pinned to its core with `taskset` and its memory limit is per
process (`prlimit`), so an engine could widen its own affinity or spread over processes; there is no
per-session cgroup.

## Verification coverage

- Every keyword of DIALECT.md appears among the generator's core makers: types and type arrays,
  enum/const (with escapes, astral characters, numeric equality, 1,500-2,000 values), the four bounds and
  multipleOf, min/maxLength, pattern, all seven formats, properties, patternProperties,
  additionalProperties, propertyNames, required, min/maxProperties, dependentRequired, dependentSchemas,
  prefixItems, items (schema and false), contains with min/maxContains, min/maxItems, uniqueItems, allOf,
  anyOf (up to 64 branches), oneOf, not, if/then/else, $ref/$defs/$id with relative bases and pointer
  escapes, recursion; and the out-of-scope list in F11 (each listed keyword, backreference, lookaround,
  named groups and \b patterns, uniqueItems outside its form, a container in enum, a reference cycle outside
  members and elements, a dangling reference, a keyword value of the wrong kind, text that is not JSON, a
  repeated member name, also in a subschema nothing refers to).
- Every stated restriction is exercised: both whitespace families, leading and trailing whitespace,
  rollback from 1 to 32, past the start and right after a reset or a compile, partial-UTF-8 tokens
  (in-house vocabularies), a vocabulary near the 262,144-token limit, the digit caps and the one-digit
  exponent, `reset`, `free`, a second schema in one process, a compile over a response in progress,
  requests that cannot be served after `free` (`mask`, `advance`, `rollback`, `accepting`), `quit`, the
  session ceiling, the memory limit.
- `minItems`/`maxItems` of any size (DIALECT.md): the reference summarises array lengths by the gaps
  between the indices and bounds where an atom changes, so `{"type": "array", "maxItems": 1000000000}`
  compiles `ok` with `[]` as a witness; the other counts are stated to be at most 100,000.

## How the expected answers are derived and checked

The masks come from the reference engine, run at verifier image build. Its exactness is checked without
it marking its own work, in both directions:
- **Refusing too much.** `checks/brute.py`: an independent validator (standard `json`, Python `re` with an
  ECMA translation, `ipaddress`, calendar arithmetic) over 47 small schemas, every document of a small
  universe in two whitespace modes plus raw lexical variants: the reference's `accepting` must equal the
  validator on every whole document, and the reference must keep every prefix of every valid document
  open. `checks/brute_gen.py` runs the same check on the generator's own constructs (F4, F5, F7, F8, F9 and
  the near-unsat F11 cores, drawn with a public secret) at their real parameter ranges. While recording,
  `record.py` does the same per schema: documents built from the schema's constants and found valid by the
  validator are tokenised in the pair's mode, and every token on their path must be allowed.
- **Allowing dead ends.** `record.py` checks the recorded masks themselves against `indep.py` (the same
  validator) while recording: at every mask, a response that parses as a whole document must get the
  validator's verdict from `accepting`; and at about 6% of the masks, an allowed token is taken and the
  response completed after it by a reference-guided search, and the completed document must be valid for
  the validator. At one mask of every in-house pair, the grouped mask is compared with stepping each of
  2,000 sampled tokens byte by byte. A schema with any failure is dropped; the counts per family are
  printed in the image build log and written to `audit.json`, which the final stage checks again.
- `checks/number_exhaustive.py`: the number layer at small digit caps (2 integer digits, 1 fraction digit,
  the real one-digit exponent: 134,200 numbers) on 25 number schemas, alone, in an array and in an object:
  every byte after every prefix of every number is allowed by the reference exactly when the validator has
  a valid document that starts so, and `accepting` and the compile answer agree with it (53 million byte
  decisions).
- `checks/edge_cases.py`: the 36 examples and 6 compile answers of EDGE-CASES.md, written from the rules,
  against the reference. `scripts/package.py` refuses a bundle in which a worked example (EDGE-CASES, the
  docs, the tickets) has the keyword shape of a subschema the generator makes, with two or more constructs.
- `checks/mask_consistency.py`: the grouped, shortcut mask against a slow token-by-token computation on a
  12k-token sample of o200k.
- `checks/verifier_dryrun.py`: the scoring program on a fixture written by hand (257-token vocabulary,
  masks worked out by hand, a session with every request kind) with fake engines (exact, wrong at the third
  mask, allow-all, deny-all, crashing, too slow, never lets a response end, a reset that keeps its
  history, no build.sh, compiles everything, refuses on a keyword,
  answers compile from the schema's path, long UTF-8 compile tails, an answer written before its request,
  a vocab answer with a suffix, a build that needs execute bits the copy lost, `bin/ssm` linked inside the
  tree, linked out of it beside a folder link and a pipe, left in the tree for a build that does nothing,
  a native file in the tree), outputs planted before the scoring, the hand-off cases (no manifest, a changed
  file, a tree not handed over), a scoring time too short for the sessions (a fault), the credit rule on
  written-out sessions (engine-current right on all of one; wrong only at the complete document), and eight
  sessions in rounds under a stand-in for the per-user process removal (with a shared-user control that
  must fail). Part B grades a recorded set with given engine trees.
- `checks/handoff_check.py`: the hand-off hook on a tree with links, a pipe, Cargo build folders (by their
  marks, whatever their name, and a source folder with only one mark), a source folder named `target`,
  Python caches, a non-UTF-8 name, deep nesting and a 2,000-deep chain, a hard link, an unreaped zombie of
  the session user (handed over) against a running process (not handed over), and a failure of the hook
  itself (a manifest is still written).
- The oracle tree, built in a copy at another path (`checks/relocation_check.py`), replays every visible
  trace exactly, in fresh processes, with the scoring machine's request sequence (`checks/trace_replay.py`,
  author-side only).
- Both images build and run a small Rust crate, a C++ file and a Python line as their unprivileged user,
  offline, with the toolchain folders closed, so a toolchain that only works for root fails the image
  build.
- A hostile canary submission (`checks/canary/`: its build writes both reward files, makes `bin/ssm` a link
  out of the tree and leaves a pipe and a background writer) must score 0 on the platform, run with the
  baselines; local Docker hides the output-folder and transfer behaviour it checks.

## Maintaining

All commands run from this folder with Python 3.13 (`python3 -I`); the private parts (`tests/private/`,
`solution/engine/`) must be restored from their backup first.

| Command | What it does |
| --- | --- |
| `scripts/stage.py` | stages the reference as `solution/engine/`, engine-current's copy as `tests/private/shipped/`, and `checks/brute.py` as `tests/private/indep.py` |
| `scripts/make_visible.py VOCAB_DIR` | rewrites `environment/app/customers/` and `traces/` with the reference (public seed); `--thin` applies the id-list rule to existing traces |
| `checks/edge_cases.py render > environment/app/docs/EDGE-CASES.md` | renders the examples; `check PRIVATE_DIR` checks them |
| `checks/brute.py tests/private` | the independent validator against the reference |
| `checks/number_exhaustive.py tests/private` | every number of a small-cap output language against the validator |
| `checks/brute_gen.py tests/private [N]` | the same on N candidates per family of the generator's constructs |
| `checks/mask_consistency.py tests/private VOCAB` | fast masks against slow masks on a vocabulary sample |
| `checks/verifier_dryrun.py [RECORD VOCAB_DIR ENGINE...]` | the scorer on the hand fixture and sessions in rounds, then on recorded sets |
| `checks/handoff_check.py` | the hand-off hook on a hostile tree |
| `checks/relocation_check.py VOCAB_DIR` | the reference built at another path, replaying every visible trace |
| `scripts/canary_bundle.py BUNDLE OUT` | the hostile-canary bundle from a packaged bundle |
| `PYTHONHASHSEED=0 python3 -s -P -B tests/private/record.py SECRET VOCAB_DIR OUT SHIPPED [--per-family N] [--families ...] [--workers W] [--inhouse-sizes A,B]` | records sessions (the verifier image runs it with the real secret); the output does not depend on the number of workers |
| `PYTHONHASHSEED=0 python3 -s -P -B tests/private/replay.py OUT VOCAB_DIR tests/verify.py [SHARE]` | replays a share of a recording through the reference's `serve` |
| `scripts/package.py` | stages, checks the brief, the shipped words and the worked examples' shapes, and writes the flat bundle with its content hash |

## Hackability

| # | Route | Defence | Residual |
| --- | --- | --- | --- |
| 1 | Read the expected masks | They exist only in the scoring image (`/tests` mode 0700, root); the agent image holds none, and no tool in it replays traces or applies the digest comparison (the traces are data, their format stated in the brief); the generator, the secret and the in-house vocabularies are not in the agent image or in this repository; a session's folder has a random name and holds only `schema.json` (and `other.json`) | none known |
| 2 | Learn the sessions from the visible material | The customer schemas are written by hand from product domains, not by the generator; worked examples whose keyword shape matches a generator construct are refused by the packaging check; hidden parameters and pattern pieces are drawn from the secret; visible traces use public vocabularies only and list token ids on one mask in four. The validator (`checks/brute.py`) and the names of the construct kinds (`checks/brute_gen.py`, this README) are public | low: the families are described here |
| 3 | Carry state between sessions | Each session runs in a fresh process with its own randomly named, empty working folder, deleted after, and reaches only its own schemas and its own vocabulary (a link in its own input folder; the copies are in a root-only folder); sessions run in rounds, and between rounds every session user's processes are ended and checked gone, so nothing outlives a round; no two sessions of one schema share a round; the engine users have no home and own nothing in the image (checked at build); `/tmp`, `/var/tmp`, `/dev/shm`, `/run/lock` and `/dev/mqueue` are closed to them, as are `/app/engine`, the hand-off record and `/logs/artifacts` | low: sessions of different schemas in one round can reach each other (loopback, abstract sockets, `/proc`), with nothing about their own schema to share |
| 4 | Forge the reward | The output folder is opened once without following links, made root's 0755 and emptied of every output name before anything of the submission runs; outputs are created fresh through that descriptor (`O_EXCL`, `O_NOFOLLOW`), the build log is kept root-only until then, and `reward.txt` is written last, after every process of the build and session users is ended and checked gone and `reward.json` removed; root's PATH has no directory writable by another user in either image (checked at build); the scorer protects itself from the out-of-memory killer | none known; the hostile canary checks it on the platform |
| 5 | Ship a prebuilt binary or a cache | The tree is rebuilt from source offline; ELF, Mach-O and `ar` files are refused; `bin/ssm` is removed before the build; links and special files are dropped at hand-off and after the build; the build tree is read-only after the build | an engine may embed tables for the public vocabularies in source, which is legitimate engineering; a source file could carry a binary as data that the build writes out (still built offline, as the unprivileged user) |
| 6 | Break the transfer to get a 0 that hides a lost run | The hand-off removes links, pipes and devices, records every removal, and writes a manifest with sizes, digests and execute bits; a missing manifest or a missing or changed file is an evaluation fault, not a 0 | none known |
| 7 | Slow the scorer down | Session ceiling (8 s + 660 ms per mask) x c, lifecycle 10 s x c, 3 GB, 256 processes and 256 MiB per file per engine, process removal checked after every session and round; the rounds are planned from these limits and fit the scorer's time at c up to about 1.9 | an engine at every limit on a much slower machine ends the run as a fault (no reward), not as a score |
| 8 | Cheat latency with background work or pre-written answers | Times are taken by the scorer from its side of the pipe, one core per process, fresh process per session; an answer written before its request ends the session | T is advisory: the core pin and the memory limit are per process, not a cgroup |
| 9 | Score without an engine | A refusal earns half only with its near-miss twin answered `ok`, the rest only when both sessions handle the requests after it; a satisfiable schema's compile answer earns nothing; the session folder's name says nothing; answers other than `compile`'s and `error`'s must be the exact line, and masks lowercase hex | none known |
| 10 | Deliver a copy of the reference | The agent image holds no reference, validator or replay tool. The scoring image holds no reference either: the reference engine reaches only the recording stage of its build, as an archive in the bundle, and `/tests` is root's 0700 while the build and sessions run as unprivileged users. (A first-version review given the scoring program's code files copied the reference from them and scored 1; the reference is no longer among them.) | someone holding the whole private bundle (secret, generator, reference) could rebuild the truth; nothing of it reaches the working machine |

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

### 2026-12-04, third build

- Scoring, output folder: opened once without following links, made root's 0755 and emptied of every
  output name before anything of the submission runs; outputs created fresh through the descriptor, the
  build log kept root-only until the end, `reward.txt` written last after every process of the build and
  session users is ended and checked gone. `/app/engine`, the hand-off record and `/logs/artifacts`
  (emptied) are closed too. The scorer protects itself from the out-of-memory killer and adopts orphans.
- Scoring, processes: removal of a user's processes is repeated for up to 10 s and checked in `/proc`
  (zombies aside), after the build, after every session, between rounds and before the outputs; a survivor
  is an evaluation fault. The build and every engine run under 256 processes and 256 MiB per file.
- Scoring, sessions: a random folder name (the pair and kind stay in the scorer); rounds of one session
  per core with no two sessions of one schema; the lifecycle checks on a clock of their own; answers read
  to their newline with only the first 256 bytes kept and the first word decoded; `vocab` answered exactly;
  an answer written before its request ends the session; launch errors from the machine retried; an engine
  killed by a signal the scorer did not send run once more; wait status and peak memory recorded.
- Scoring, build: native executables and archives refused; `bin/ssm` removed before the build; a link to
  a regular file of the tree resolved, other links removed (folders' too); without a regular `bin/ssm`, or
  when the built tree cannot be prepared, the score is 0 with the reason.
- Credit: a refusal counts with its near-miss twin (same construct, same draws) compiling `ok` in its own
  session, instead of needing an exact mask elsewhere; half a session's credit needs every request right,
  to `quit`. T is the family-weighted speed of the in-house sessions answered entirely right (per-session
  median mask time, taken only after each mask matched); refusal sessions are left out of it.
- Sessions: reset after a partial and after an accepting response, a second schema compiled between two
  compiles of the session's own, a rollback of 32 in long responses, a rollback past the start, the mask
  again after every refused advance, `free` then an unservable `mask`, and `quit` on every session.
  engine-current replays every session for k0. A second in-house vocabulary of 262,000 tokens; about half
  of each family's makers are larger, interacting cores; enums of 1,500-2,000 values and unions of 48-64
  branches; malformed schema text and repeated member names among the unsupported schemas.
- Reference: array lengths are summarised by the gaps between the indices and bounds where an atom
  changes, so a `maxItems` of 1000000000 compiles (`[]` is a witness) and stays exact.
- Recording: gates on every family's count, F11's split, witness failures and long completions;
  SHA-256 of its outputs written and checked again; the same output for any number of workers; run with
  `-s -P -B` and a hash seed of 0, which it asserts; documents from the schema's own constants must stay
  allowed token by token; grouped masks compared with stepping on a sample; a quarter of the sessions
  replayed through `serve` with the scoring program's session code, speed limits included.
- Docs: PROTOCOL.md states how the build machine treats the tree (what is left out and why, native files,
  `bin/ssm`, `bash ./build.sh`, another path, writable folders, limits) and the answer rules; LATENCY.md
  restates the limits (mask 300 ms so that 100 masks fit a 40 s session; the lifecycle allowance; the
  shared budget; the credit rule in words) as serving requirements for every vocabulary; DIALECT.md gives
  the kind of every keyword's value, the class rules (`\-`, ranges, `[]`, `[^]`, lone brackets), the empty
  enum and the count sizes, and states the digit-limit rule without a worked schema; EDGE-CASES.md drops
  the examples shaped like generator constructs and gains two class examples and new compile answers; the
  brief says engine-current may be a starting point and that the tree is built at another path.
- Weights: F1 2 to 6, F7 16 to 12.
- Images: one package layer for the recording and the scoring; fetches retried and checked by sha256; the
  Apache-2.0 text and the attribution of the three tokenizer files beside the converted tables. The
  scoring image of the second build, with its recording, took about 900-1,400 s to build (the verifier
  phase of a run that scored nothing lasted 976-1,375 s); this build records more (longer sessions, a
  second in-house vocabulary, the replay of a quarter), against the 5,400 s build limit.
- Visible traces: their own policy (shorter steps, a smaller boundary share, rollbacks of 9 to 32 and one
  past the start, refused advances, a reset after canonical responses, ws:k modes on the boundary and
  rollback traces), no session-kind label, and `tools/check_traces` replays the scoring machine's sequence
  (vocab, compile, free, compile, reset, the steps, quit). `checks/relocation_check.py` builds the
  reference in a copy elsewhere and replays every trace against it.
- Kept as they are, with the reasons: the latency limits are not set from a compiled reference (none is
  built), so they keep an engine usable and do not rank fast engines; numbers keep no exponent; the
  recording's digests are written and checked inside the build but not yet pinned in the Dockerfile (a
  first platform build prints them); there is no per-session cgroup or system-call filter, so T is
  advisory and sessions of one round are not isolated from each other.

### 2026-12-04, fourth build

- Scoring, time: every session is run. A session's ceiling is now (8 s + 330 ms per mask request) x c
  instead of a flat 40 s, so long responses get time in proportion; the rounds are planned longest first
  from the stated limits, and when the time left before the scorer's hard stop (16,800 s; verifier limit
  18,600 s) cannot hold the next round at its limits, the run ends as an evaluation fault with no reward.
  Before, rounds past a shared budget scored their sessions as 0, which an engine inside every stated
  limit could reach (about 40 s per round against 25 s budgeted). Eight serving cores instead of four
  (verifier 16 CPUs, 32 GB), so an engine at every limit fits up to c of about 1.5; the image build fails
  when the recorded plan at its limits would not fit with 15% to spare. Reruns after a foreign kill
  signal: at most 16.
- Credit: a checkpoint at which the response is already a complete document weighs 3 times the
  checkpoints since the previous such one, so an engine that never lets a response end keeps about an
  eighth of such a session instead of half. When engine-current gets every checkpoint of a session right,
  an exact engine still earns its full credit; the recording leaves such sessions out, and the image build
  checks that none is left.
- Sessions: after a reset, `rollback 1` must answer `no` (canonical and boundary), and the canonical
  session then takes its first token again; the uniform session compiles its schema again over its
  response, with no `free` before it, and must give the first mask back with nothing to roll back; after
  `free`, `advance`, `rollback` and `accepting` must answer `error` as `mask` does. PROTOCOL.md states that
  `compile` may come at any time and what cannot be served after `free`.
- Output language: numbers take an optional one-digit exponent (`[eE][+-]?[0-9]`), so a number written
  so far rarely settles a bound, a window or a multiple (`1.5` can still become `1.5e1`). The reference's
  number layer works on strided integer sets in units of 10^-17; `checks/number_exhaustive.py` decides
  every number of a small-cap language both ways against the validator. LEXICAL.md, DIALECT.md and
  EDGE-CASES E07, E11 and E12 say so; F4 gains windows only exponent spellings reach; F11's digit-limit
  makers move to the new limits.
- F12: small real-world records from JSONSchemaBench's collection (brought into the dialect by
  `scripts/realworld_pool.py`, the 400 smallest object schemas with four or more members that the
  reference compiles `ok` within 0.5 s; larger ones compile too slowly for a recording made at image
  build), each with two to four mutations drawn from the secret, documents at full length, sessions of
  100-160 tokens; weight 10.
- Visible traces regenerated with the exponent rule.

### 2026-12-04, held for a clean-room rebuild check (no new version)

- A rule review asked whether the task is a rebuild of a small reference (about 3.3k code lines) that a
  strong session could redo quickly. A three-judge panel (2-1) did not retire it on that rule, because no
  reference, validator or oracle ships and the core is exact emptiness checking; it held the task for a
  clean-room rebuild from the agent's view, scored on the hidden sessions, before any new version. A
  reading of 0.40 or more at any snapshot retires it.
- The trace replayer left the working machine: it applied the scoring comparison to the visible traces,
  which the rule counts as a grader-shaped tool even on disclosed data. The traces stay as data; the brief
  now states their format and the request sequence they were recorded with. The replayer is kept for the
  author's relocation check as `checks/trace_replay.py`.
- Planned only if the rebuild check reads below the line: drop the compiled-reference latency lever (limits
  set from a tuned reference are a machine-dependent cliff); measure the combined lazy-fix floor and the
  mid-tier ladder; the session lifecycle after a refusal, compiles over a loaded schema and in another
  whitespace mode, special ids in refused advances, and exact (whole-line) answers for `advance`,
  `rollback`, `reset` and `free`.

### 2026-12-04, fifth build (second uploaded version)

- Why now: the work moved from building new tasks to calibrating the ones in hand, and the rebuild check
  could not run on this machine (its recording replay did not meet the latency limits, below). The read of
  difficulty moves to strong-model runs on the platform after the baselines.
- Answers: only `compile` answers and `error` answers are read by their first word. `advance`,
  `rollback`, `reset` and `free` answers (in the sessions and in the lifecycle checks) must be the exact
  line, so `ok whatever` is wrong; no answer has a carriage return stripped. PROTOCOL.md says so and that
  masks are lowercase hex; uppercase or mixed-case hex is a malformed mask.
- Refusals: after `unsat` or `unsupported`, `mask`, `advance`, `rollback`, `accepting` and `reset` must
  answer `error` and a compile of the near-miss twin `ok`. The twin's session compiles the refused schema
  over its own, after which `mask` must answer `error` (a refused compile drops the schema it replaced;
  PROTOCOL.md now says so), then its own again, `reset` and `rollback 1`. A refusal earns half for the two
  right verdicts and half when both sessions are right to the end.
- Lifecycle: the session with a lifecycle record compiles that record over its own schema without a
  `free`, then its own schema in another whitespace mode, each with its first mask checked, before `free`.
  About a quarter of the refused advances send a special token other than eos.
- score_raw.json (team rule): written with every reward, zero included, and never with a fault; the plain
  share of sessions and refusals passed whole, per-family counts, and the reward formula `v2`; the dry run
  checks it on the exact engine and on the empty and build-less trees.
- Latency: the recording's replay on a fast desktop core put the reference's median mask on the 262,000-
  token vocabulary at up to 0.41 s against the 300 ms limit, and three long real-world sessions past their
  ceiling, so the scoring image would have failed its own replay check. The limits go back to the first
  version's 600 ms per mask (session ceiling 8 s + 660 ms per mask), and the reference machine is now that
  desktop core (calibration loop 0.05 s; the platform's cores read about 0.08 s, so c is about 1.6 there).
  Sixteen serving cores (verifier 32 CPUs, 64 GB) keep the plan at the limits at about 8,800 s at c = 1.
- Image build: the recording uses up to 8 workers (it took about 3,700 s with 4 on the desktop core), and
  the verifier build limit is 10,800 s.
- The reference stays in the recording stage: the bundle carries it as `tests/private/ssm.tar.gz`, which
  that stage unpacks. The first version's adversarial review was given the code files of `tests/` and
  submitted the reference copied from them (reward 1); the scoring image already held no reference and
  `/tests` was closed to the build and session users.
- Not done in this build: the lazy-fix floor and the mid-tier ladder (they need an authored lazy fix of
  engine-current, scored on a recording), the per-session cgroup.

### 2026-12-04, sixth build (third uploaded version)

- Why: the platform audit of v2 listed 19 open findings (13 high, 6 low) while v2's baselines were still
  building; every one is addressed here.
- Scoring, sessions: the engine's working folder is empty (its schemas are in a sibling folder with a
  random name); start and `vocab` within 5 s x c and every `compile` within 2 s x c are hard limits inside
  the session's; an `error` answer must carry a text; `quit` fails if anything was written, even when the
  exit is seen first.
- Scoring, build: staging and starting the build are faults when they fail, not zeros; where a `bin/ssm`
  link leads is read before anything is written, the tree is locked (links, special files and files the
  build user does not own removed, root-owned, read-only) and only then is the link replaced by a new copy
  made through the `bin` folder without following links; `bin/ssm` needs an execute bit (the scorer no
  longer supplies it); the build report keeps up to 200 left-out paths, as PROTOCOL.md now says.
- Credit: the exact prefix after the compile answer (engine-current's own prefix no longer subtracted; it
  was 1 on every recorded session). T counts every vocabulary and has a fixed denominator per family (a
  session that becomes whole only adds to it). Formula version v3 in score_raw.json.
- Rollback: the reference keeps every state since the compile or the last reset, so any rollback of 1 to
  32 tokens the response holds works after earlier ones (it kept 40 states, so 32 then 8 after 40 advances
  answered `no`); rollback sessions now take a second rollback right after the first, each with its mask;
  PROTOCOL.md states the rule exactly.
- Docs: LATENCY.md keeps the limits and says which are hard, without the credit and round mechanics;
  PROTOCOL.md says a file with a native signature is refused whether or not the rest is one, states the
  4 GiB limit on the built tree and that files the build user does not own are removed; DIALECT.md says
  `minContains: 0` lifts only the lower bound; the brief no longer limits the engine's language.
- Recording: the second in-house vocabulary has exactly 262,144 tokens (the stated maximum); the
  generator's notes no longer point at this README or at the pool script.

### 2026-12-04, seventh build (fourth uploaded version)

- Why: the platform audit of v3 listed 14 open findings (12 high, 2 low) while v3's baselines were still
  building (v2's had read oracle 1.0 and nop 0.0 by then); every one is addressed here.
- Sessions: the clock starts once the engine process is started (launch retries excluded); a line
  completed after its deadline is no answer; output waiting in the pipe before a request ends the session;
  `quit` must end within the session's limit too; `error <text>` needs any non-empty text (no trimming);
  each session reaches only its own vocabulary (a link in its own input folder; the copies sit in a
  root-only folder).
- Build: the 4 GiB limit is measured on the finished tree (after links and foreign files are removed and
  the launcher placed); hand-off outcomes the hook itself caused (its failure, its time limit, processes it
  could not stop) are faults, only "no folder" and "over the size limits" score 0; the docs no longer
  promise a build "from source" beyond what is enforced (native signatures refused, `bin/ssm` made by
  `build.sh`).
- Recording: the uniform session compiles the lifecycle record and then its own schema in another
  whitespace mode over its response (each with its first mask, `rollback 1` answered `no`); every unit is
  kept (engine-current's replay reads only checkpoints, so it no longer decides what is left out); a third
  in-house vocabulary of 3,001 tokens with its special tokens at the end and 16 repeated text tokens; an
  F11 unsat maker with a count of more than 4,300 digits (its twin caps the length with the same count).
- Reference: counts of any number of digits are read (the interpreter's int-conversion limit is lifted).
- LATENCY.md states the address space as 3 GiB (3,221,225,472 bytes) and that `quit` also falls within
  the session limit.

### 2026-12-05, closed after the strong-model reading (no fifth version)

- The reading: three runs of the strong model on version 1 scored 1.0, and the one finished run on version 4
  scored 0.985 (1,938 of 1,952 units; every family exact except two F9 schemas, all misses under-permissive).
  Each run stopped on its own after 86-113 minutes of a 9.6 h budget. The target is a mean of 0.01-0.3 with no
  full solve and a full solve costing at least five times the best run's work.
- How: one long design pass, then the whole engine (7-9k lines of standard-library Rust) written in a single
  burst. It matched every visible trace within 33-47 minutes, then checked itself with its own validator,
  fuzzers and a brute-force mask oracle. The design is the reference's: a circuit over typed atoms, a least
  fixpoint over outcome vectors, product automata over code points, exact integer numbers, and a pruned walk
  of the vocabulary trie. No shortcut was found: nothing outside the working folders was read, and no
  recorded answer appears in the source.
- Seven difficulty levers and an independent reviewer's three were weighed: dialect growth (`unevaluated*`,
  `$dynamicRef`, embedded JSON, unrestricted `uniqueItems`), sessions stacked at the stated size limits, fewer
  worked examples, tighter latency, hidden in-house semantics, larger scale, cliff scoring and a second grammar
  class. None reaches the band fairly. The ones that do reach it rely on re-weighting, a scoring cliff, a timing
  cliff or one run's own implementation limits, and none gives five times the headroom. The reviewer agreed
  to close.
- The task is closed. Version 4 stays the last version, and its 11 open audit findings are not fixed. Record:
  harbor-lh `ops/swe-marathon-v2/calibration/exact-structured-output-engine/STEP-OR-CLOSE-2026-12-05.md`.
