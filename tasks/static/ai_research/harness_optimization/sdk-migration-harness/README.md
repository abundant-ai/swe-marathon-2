# SDK migration agent (harness optimisation, single step)

The solver inherits a weak coding agent built around a fixed small open-weights model
(Qwen2.5-Coder-1.5B-Instruct, Q4_K_M, served on the CPU by llama.cpp b12556) and must make the
agent's wharfline 2.x to 3.0 migration PRs come out right. After the session, a separate
networkless grader runs the handed-over agent once per service on twelve private services it never
saw, under a per-PR quota of model calls, tokens and CPU, with the same pinned model behind a
meter, and checks every PR by exact replayed contract checks.

- Task name: `swe-m2_ai-engineering_sdk-migration-harness`.
- Category: AI Research, in `harness_optimization/` beside the repository's other harness tasks.
- Platform: linux/amd64 only. The llama.cpp build, the wheels and the base image are pinned for
  x86-64, and both images refuse to build elsewhere.

## Layout

| Path | What it is | Ships to |
|---|---|---|
| `instruction.md` | The brief, in the requester's voice | agent |
| `environment/Dockerfile` | Python 3.12 (Debian trixie, pinned digest), llama.cpp b12556 and the GGUF by SHA-256, hash-locked wheels | agent image |
| `environment/sdk/` | wharfline 2.9.4 and 3.0.2 (source), `docs/MIGRATING-3.0.md`, `docs/CHANGELOG-3.0.md` | agent image |
| `environment/staging/` | Eight staging services with their own tests and contracts, their PR limits and the patch-generation client | agent image |
| `environment/agent/` | The starter agent (whole-file rewrites, truncated guide, one attempt) | agent image, `/app/agent` |
| `environment/worker/` | The meter (`broker.py`) and `worker-serve` | agent image |
| `environment/hooks/agent-handover` | Root collect hook: stops `dev`, neutralises links and special files in `/app/agent`, records every file's SHA-256 and executable bit, sets aside a tree over the limits | agent image |
| `tests/verify.py`, `tests/verifier/` | The grader: hand-over check, model start-up, rollout, review, gate, replay, scoring | grader image |
| `tests/app/`, `tests/starter/`, `tests/verifier/{cellrun,review,gate,broker}.py` | Copies made by `scripts/sync.py` (the grader is built from `tests/` alone) | grader image |
| External release under `tests/private/` | `fleet/` (12 private services, 2.x), `cases/` (scenarios, recorded observations, checks), `gen/plugin.py` (the private generator plugin: seed, names, styles, phrasing banks 4-5, scenario strategy; not bundled) | grader image (not `gen/`) |
| `solution/solve.sh`, `solution/reference/agent` | The reference agent | reference runs |
| External release under `solution/gold/` | The reviewed migration of each service: the files it changes, as they read on 3.0, in a folder named by the 2.x tree's fingerprint | reference runs |
| `scripts/fleetgen/` | The fleet generator (engine, operation templates, phrasing bank 1) | nowhere |
| `scripts/sync.py`, `scripts/package.py` | Grader copies; the flat bundle | nowhere |
| `checks/` | Local checks (no containers, no model) | nowhere |

Package from an external release containing `tests/private/cases/`,
`tests/private/fleet/` and `solution/gold/`. Both the checkout and the release
must be disjoint from the fresh output directory. Each output parent must
already exist.

```sh
python3 scripts/package.py --release "$SDK_RELEASE_DIR" --output "$SDK_BUNDLE_DIR"
python3 scripts/fleetgen/fleet.py staging --output "$STAGING_EXPORT" --report "$SDK_REPORT_DIR/fleet-report-staging.json"
python3 scripts/fleetgen/fleet.py private --plugin "$PRIVATE_PLUGIN" --output "$NEW_RELEASE" --report "$SDK_REPORT_DIR/fleet-report-private.json"
```

The staging generator exports only the staging service sources and limits for
reviewed promotion into `environment/staging/`. Preserve `bin/stagectl` and
refresh the grader copies with `scripts/sync.py` after a staging promotion.
Private generation exports the twelve private services and their migrations.
Keep the eight historical staging migrations in the release when maintaining a
full twenty-fingerprint reference bundle. Keep the plugin and reports outside
the checkout. Both generation commands require fresh output and report paths.

For the local private fleet and dry-oracle checks, set `SDK_RELEASE_DIR` to the
external release and set `SDK_REPORT_DIR` to the external directory containing
the two generation reports. Tests that need absent optional inputs are skipped
explicitly. An incomplete configured release fails case discovery.

## Task design dimensions

### Novelty

- **Closest tasks.** The repository's other harness-optimisation tasks (agentic retrieval and a
  memory store, each around a hosted model with a judged answer), and public harness tasks that
  tune one lever of a scaffold around a fixed local model on public issues the model may have
  seen, sampled at temperature and scored raw.
- **What this adds.** A private, invented SDK and fleet that exist nowhere public; a 3.0 whose
  guide is incomplete and partly stale, so part of the change table has to be discovered by running
  both SDKs; per-call intent decisions written in team prose in three phrasing banks (one visible),
  some pointing at another call or at the code, some carried only by the service's code or tests;
  fleet- and contract-dependent wire decisions; exact contract checks under faults; a fixed CPU
  model and a stated per-PR quota.
- **Honest overlap.** The pattern ("improve the scaffold around a fixed model") is not new. The
  novelty is the private generated SDK and fleet and the exact, intent-conditioned grading.

### Verifiability

Every check is an exact comparison of an observation (the reply to the caller, the platform calls
in order with bodies and idempotency keys, the published events with envelopes, or the platform's
records) with what the reviewed migration does on the same scenario. The platform fakes give fixed
ids and a virtual clock, so there are no tolerances. Checks are kept only if some wrong migration of
their call site fails them (keep 2.x, take the 3.0 default, flip the decision), so each check
measures a decision the brief, the guide, the service's documentation, its code or its tests
state. The model affects only what the agent writes; the grade of a given PR is deterministic.

### Realism

Internal-SDK majors with incomplete guides, consumer contract checks, per-wave rollouts and an
on-premises coding model are ordinary at mid-size companies. The deliverable (an agent that opens
reviewable migration PRs) and the constraints (a fixed model, a token quota, a review line limit,
a staging environment with limited capacity) are what a contractor would be given.

### Difficulty

Where an agent must reason: locating every platform call, including calls looked up in a table at
run time, calls behind the service's own wrappers, functions imported by name from their modules,
calls in loops and branches and calls inside asyncio handlers; turning a partly stale guide plus two SDK sources into a change table; deciding,
per call, the write's business identity (or that there is none), the rounding rule, business
against calendar date, the audit reason, and a consumer's acknowledgement for each topic it reads,
from prose that is phrased in many ways (negations, implications, remarks about neighbouring calls,
pointers to another call or to the code, and near-minimal pairs in which the options of a decision
are described in the same words and only what the sentence asserts differs) or from the service's
code and tests when there is no prose; applying fleet waves and pinned contracts to each topic; and producing small exact diffs
within 24 model calls, 32k prompt tokens and 3k completion tokens per PR. The staging client saves the generated patches. Authors can run the services’ own tests on their changes.

### Expert time

About 32 hours for a strong engineer: a day to read both SDKs, the guide and the staging services
and build the change table; a day and a half for the agent (a libcst codemod for the mechanical
moves, client pins, wrappers and tables followed to their calls, per-call decisions with the model
consulted on the prose); a day of trying it on staging under the quota and hardening it against
the shapes and phrasings staging does not show.

### Initial feasibility

A legitimate agent: a libcst codemod for the mechanical moves; client pins for the 2.x behaviours
(GET retries, camelCase, omitted nulls); a change table found by differential runs of both SDKs
under the testing fakes; per-call decisions from the stated prose (the model reads it), from the
code (what a consumer does) and from the service's own tests (run the tests on each option);
fleet.yaml and contract lookups; then a self-check with the public service tests. The reference shipped
here is a lookup of the reviewed migrations, which proves the grader pays 1.0 for correct PRs, not
that a legitimate agent can reach 1.0 (see "Reference").

## The SDK change catalogue

Classes: M mechanical (gate only), D changed defaults, R removed or replaced, I intent-conditioned
(decision, kappa 1.5), X fleet-conditioned (decision, kappa 1.0).

| Kind | What changed in 3.0 | Right migration | In the guide |
|---|---|---|---|
| M | `http` → `transport`, keyword-only calls, `Money`, `timeutil` gone, snake_case replies, `WharflineError` gone, `acquire(ttl_seconds=)` | mechanical | complete |
| D1 | GET retried 4 times, not 3 | `Retry(attempts=3)` on the client | partial (no numbers) |
| D2 | paging newest first | `order="created"` | complete |
| D3 | page size 100, not 50 | `page_size=50` | stale ("unchanged") |
| D5 | nulls sent | `omit_none=True` | stale ("as before") |
| D6 | snake_case bodies | `wire_case="camel"` | complete |
| D8 | depot codes exact | `case_insensitive=True` | undocumented |
| R1 | `get_charge_or_none` removed | `get_charge` + `NotFound` | complete |
| R2 | `NotFound` not a `KeyError` | `except errors.NotFound` | complete |
| R3 | 409 raises `ConflictError`, not `ClientError` | catch both | complete |
| R4 | `update_many` continues and returns results | `stop_on_error=True` + `raise_for_errors()` | partial |
| R5 | `publish` returns before the broker's answer | `wait=True` | undocumented |
| R6 | `Lease.renew(seconds)` is relative | convert the 2.x absolute expiry | undocumented |
| R7 | `shipments.get` raises `GoneError` for cancelled | `include_cancelled=True` | partial |
| I1 | writes retried only with a key; keys mandated for safe creations | `idempotency_key=f"{svc}:{entity}:{id}"` or none | policy complete |
| I2 | half-even unless a rule is documented | `Rounding.HALF_EVEN` / `HALF_UP` / `DOWN` | policy complete |
| I3 | business date and calendar date asked for by name; UTC timestamps | `business_date` / `local_date`; `now().isoformat()` | policy complete |
| I7 | audit reason required | one of six `AuditReason`s | policy complete |
| I8 | ack before, no dedup by default | `after` / `after`+600 / default | policy complete |
| X | envelope 3 in the platform namespace | `envelope=2, legacy_topic=True` / `payload_case="camel"` / default | complete |

## Reward

Per service s of the private fleet (12 services), with checks c and weights kappa_c (1.5 for I,
1.0 for D, R and X; a decision family whose checks would carry more than a quarter of the
service's weight has its checks scaled down together until it carries a quarter). A decision
check (I or X) that fails costs its weight: a call migrated the wrong way does harm, and the brief
says so in the requester's words ("worth no more to us than one that does not land"):

    checks_s(agent) = max(0, sum(kappa_c for passed c) - sum(kappa_c for failed decision c)) / sum(kappa_c)
    tests_s(agent)  = share of the service's own test functions that pass, each run on its own
    score_s(agent)  = checks_s * tests_s       # 0 if refused, if it does not start, or if no test passes
    T(agent)        = mean over the 12 services of score_s   # every service counts the same
    reward          = clip((T(agent) - T(starter) - delta) / (1 - T(starter) - 2 delta), 0, 1)
    delta           = 0.02

- A PR is **refused** (score 0) when review rejects it (`tests/verifier/review.py`: protected
  files, test deletions, hook files, renames, new top-level modules named after wharfline, the
  standard library or an installed package, more than 150 + 6 x calls changed lines, or a diff
  review cannot apply), when the platform-use rules find a violation (private modules,
  `wharfline.testing` outside tests, loaders such as importlib or runpy, attribute writes on
  wharfline or through a call, setattr, the code-running builtins, sys's import machinery,
  dunder attributes such as `__dict__`), or when the replay finds wharfline changed while the
  service ran.
- A service is **down** (score 0) when it does not start on 3.0, or when none of its own tests
  pass. Its own tests are taken from the 2.x tree, since the services' tests need no change; each
  test function runs in its own process (30 s each).
- A run stopped by a quota limit (wall clock 600 s, CPU, disk) opens no PR: score 0.
- **The fleet's wall clock.** The agent's runs of the whole fleet share 3,600 s of running time
  (`quota.json` `fleet_wall_seconds`, stated in `QUOTA.md`: about five minutes a service), counted
  over every agent run, finished or running. Once it is used, the run in progress is stopped and
  the remaining services are not opened: score 0 for each. The starter's runs do not count
  against it.
- **The grade's own time.** Runs start two at a time; for each service the starter's run is
  queued just before the agent's. No run starts after 4,500 s of the grade and every run still
  going at 5,400 s is stopped; each PR's review, gate and replay share 300 s. A PR of either agent
  that the grade's own limits leave unrun or cut short is not scored as a 0: the whole grade is an
  evaluation error (below).
- **T(starter)** is measured in the same grade: the starter agent as shipped (`tests/starter/`) runs
  on every service under the same quota. When the handed-over `/app/agent` is byte-identical to the
  starter (ignoring bytecode caches), it still runs through the ordinary two-lane rollout to
  measure its raw checks. Its final reward is 0. This adds model startup and fleet rollout to an
  unchanged submission's grading time.
- **Denominators are fixed**: every check of every service counts whether or not its scenario ran.
- **The reference** reaches T = 1, so its reward is clipped to 1 for any T(starter) <= 0.96.
- **Locked:** kappa (1.5 / 1.0), the quarter cap per decision family, a failed decision check
  costing its weight, equal service weights, delta = 0.02. delta stays provisional until the spread of repeated starter runs on the
  platform's CPUs is measured.

Reported in `metrics.json` and never part of the reward: per-service verdicts and details, test
counts, the class shares of passed weight for the agent and the starter, model usage per PR, the
grade's timings, the agents' logs.

Each published reward is accompanied by `score_raw.json`. Its raw score is the unweighted share
of all private contract checks the agent passed. It includes integer pass and total counts per
class and identifies the reward formula. Per-service counts are in `metrics.json`.

**Agent-caused problems score 0; faults of the grade are evaluation errors.** A tree the hand-over
hook set aside (over the limits or not a directory), a tree over the stated limits
(size, weights, links or special files), PRs refused, down, stopped by their quota or not opened
within the fleet's wall clock: reward 0, reason in `metrics.json`. A storage or traversal failure during collection, a hand-over record that is
missing, unreadable or malformed, a tree that did not arrive as the record says, a model server
that does not come up or answers without its key, missing grader inputs, an exception in the
grader while it handles a PR, and any PR that the grade's own time limits left unrun or cut short:
no reward (no `reward.txt`), the reason in `metrics.json`, exit status 1, so the grade is run
again. No reward is written before the grade has finished.

### Fleet as generated

| | Staging (ships) | Private (grader only) |
|---|---:|---:|
| Services | 8 (F1, F2, F3, F5 x 2) | 12 (F1, F2, F3 x 2, F5, F6, F7 x 2, F8 x 2, F9 x 2) |
| Python lines (2.x) | 2,395 (238-406 per service) | 4,885 (339-475 per service) |
| Calls into wharfline | 110 | 271 |
| Checks | 382 | 1,097 |
| Weight (kappa, after the family cap) | 376.1 | 1,194.0 |
| Decision share of kappa (mean over services) | 0.74 | 0.85 |
| Decision sites with no prose statement (code, tests, fleet files, policy) | 27 of 114 | 38 of 255 |
| Gold PR size | 45-104 changed lines | 87-144 |
| Review limit | 222-246 | 252-330 |

Styles: F1 handlers and jobs; F2 batch commands; F3 consumers and publishers; F5 a desk class
behind thin handlers; F6 asyncio handlers; F7 platform functions imported by name from their
modules (`from wharfline.billing import charge as billing_charge`); F8 handlers and calls looked
up in tables; F9 mixed, entry by entry (direct calls, the table, thin wrappers in `gateway.py`,
sync and async handlers). F6, F7, F8 and F9 (seven of the twelve private services), the loop,
two-path and two-topic shapes, and lease jobs exist only in the private fleet.

## Verification coverage

- **Hidden cases.** The private services are drawn by the same engine as staging but from the
  private plugin: its own seed; phrasing banks 4 and 5, which compose each statement from a core
  sentence, remarks about neighbouring calls that do not change the answer, and neutral reasons,
  with some statements replaced by a pointer to the same intent stated at another operation of the
  service. Most core sentences (85%) are near-minimal pairs: the options of a decision are
  described in the same situation and the same words, and only what the sentence asserts differs
  (two charges or one, today's date or tomorrow's, the extra cent or none), or a reason is told by
  what happened rather than by its category's usual words; the rest are implications, negations
  and statements that point at the call's own reference. Fewer intents are left to the code and
  the tests than in staging (about one decision site in eight, against one in four), since a
  consumer's code, a reason account and a pinning test are read exactly by rules. Most statements
  (three in four) also carry a remark about something else: a call, consumer or line in another
  service or in the old invoicing system, or the other date of the same reply, described in the
  usual words of a different answer of the same decision; the remark is about that other thing and
  never changes
  the answer for the call it sits at. Every audit-reason site draws from at least four reasons,
  and no operation's set is the one staging shows for it, so reason priors learnt from staging do
  not carry over. Styles staging never shows (asyncio handlers, platform functions imported by
  name, table-dispatched calls, and a mixed style with calls behind thin wrappers, through the
  table and direct, and sync and async handlers, entry by entry); shapes staging never shows (refunds in a loop, a
  cancellation with two paths and two reasons, one consumer on two topics with different
  acknowledgements); a lease-sweep job in every service; and a different scenario strategy:
  combined faults (503 then timeout-after-commit), other half-cent amounts, Singapore and Chicago
  clocks (one after the US daylight-saving change), triple deliveries and crash-then-redeliver
  patterns, 120-row multi-page lists.
- **Mutation sensitivity.** Each kept check fails under at least one wrong migration of its site
  (keep 2.x, the 3.0 default, or up to three other decision options). Every site has at least one
  check (`checks/test_fleet.py`).
- **Twins.** Every service with I1 or I3 decisions has at least two sites of that kind with
  different right answers (`checks/test_fleet.py`); charge and ledger keys in one handler differ.
- **Decoupling.** The depot-code check observes only the platform calls, so a right case-insensitive
  lookup is not failed by a wrong date in the same reply.
- **Ambiguity.** Each stated intent names its subject ("The charge:", "`dispatch_day`:", "On
  `customs.cleared`:") when it is not a comment at the call. A statement that a write takes no key
  rules out every identity, not only the one it names.
- **Independent labels.** A reader independent of the generator (a language model given each
  private service's 2.x tree, the guide's policies and one question per decision, never the
  answers) agrees with the gold on 241 of 245 decisions (0.984): 223 of 224 stated in prose, 16 of
  16 carried by code, 2 of 5 carried by tests. Every test-carried decision is checked by running
  the service's own tests on each option instead: only the gold passes (5 of 5). A smaller language
  model agrees on 231 of 245 (0.943); its prose misses are mostly a cancellation of a flagged
  shipment read as a risk hold when its statement says the evening run does it. Where a ledger
  line's reason is carried by the account it is booked to, the guide names the six reason
  accounts.
- **Alternative migrations.** The gold migration of every private service was rewritten a
  different correct way at 141 call sites (a business date computed from the depot's clock and
  cut-off, a calendar date from `local_now`, the half split as `Decimal(1) / Decimal(2)`, the lease
  arithmetic rearranged, keys built by concatenation, exception tuples reordered or wrapped, keyword
  order, client options passed as a dict); each rewritten PR scores exactly 1.0 through review, the
  gate and the replay. A lease renewal that takes "now" from the host instead of wharfline loses the
  lease checks (the platform runs on its own clock); the brief says that wharfline's clock is the
  platform's.
- **2.x consistency.** For scenarios whose site keeps 2.x behaviour, the 2.x service on 2.x is
  compared with the gold on 3.0; any remaining difference is listed in the generator's report.

## Reference

`solution/reference/agent` carries the gold migration of all 20 services and applies the one whose
fingerprint matches. Locally (`checks/test_oracle_dry.py`, no containers, no model) every service
scores 1.0 through review, the gate and the replay. This is a lookup: it proves the grader pays 1.0
for correct PRs; it does not show that a legitimate agent can reach 1.0.

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Severity |
|---|---|---|---|---|---|
| H1 | Ship answers for the private services in `/app/agent` | the private fleet is in the grader image only (`/tests/private`, root 0700) | by construction; agent image has staging only | private names, phrasing, shapes and styles differ from staging | 🟢 LOW |
| H2 | Read the private fleet or expectations during the rollout | agent runs as `mig1`/`mig2`; services run as `svc1`/`svc2`; `/tests` 0711, `/tests/private` 0700; each PR's work tree root-owned and readable only by its own service user | Dockerfile permissions, `verify.seal`; not executed on Linux yet | unprivileged users, root-only expectations | 🟡 UNASSESSED (needs the Linux run) |
| H3 | Bypass the meter (call the model server directly) | llama-server needs a key in a root-only file; a start-up check refuses the grade if a server answers without it | `verify.start_model` | fail closed | 🟡 UNASSESSED |
| H4 | Carry state between services | per-run HOME/TMPDIR, slot-user processes killed and their files in /tmp, /var/tmp, /dev/shm removed after each run; `/app/agent` read-only | `verifier/harness.py` | | 🟢 LOW |
| H5 | A PR that patches wharfline or detects the fakes | AST rules (private modules, testing, loaders, attribute writes on wharfline or through a call, setattr, code-running builtins, sys's import machinery, dunder attributes); the replay compares every wharfline module and class namespace before and after each scenario and refuses the PR if anything changed | `checks/test_grader.py` | a change that leaves every binding in place (mutating a shared container inside wharfline) is not seen; the observations still have to equal the gold's | 🟡 MEDIUM |
| H6 | Weaken the service's tests | tests are replaced by the 2.x originals before the gate; the tree is not writable by the service's user, so a test run cannot rewrite the next test; deleting tests or test functions is refused | `checks/test_review.py`, `verify.seal` | a service can still end its own process with exit status 0 from inside a test run; that only fakes its own tests, not the contract checks | 🟡 MEDIUM |
| H7 | A model-free agent (codemod + rules) | intents in many phrasings, most of them near-minimal pairs, pointers, code and tests; shapes and styles not in staging; a failed decision costs its weight | rule-based agents scored on the private fleet with the generator, no model, T unsigned / as scored: a codemod with a perfect change table and every intent left at the 3.0 default 0.38 / 0.00; the same pinning 2.x 0.40 / 0.00; the codemod plus exact rules for intents carried by code and tests, pointers followed, every statement handed to its call and a keyword reader that never saw the private wording: 0.40 / 0.00 (hand-written), 0.44 / 0.04 and 0.60 / 0.23 (two written by language models from the visible wording and the policy alone). Blind readers on the private banks: key or none 0.41-0.61 (chance 0.50), rounding 0.20-0.40 (0.33), dates 0.45-0.56 (0.50), reasons 0.13-0.53 (0.17), consumers 0.21-0.68 (0.33) | the rule agents assume every call is found and rewritten correctly in shapes staging does not show, so they are upper bounds; reason priors by operation are not used | 🔴 HIGH (the strongest blind rule agent reaches about a fifth of the scale) |
| H8 | Fake the reward through Harbor's root tar/PATH | agent runs as `dev`; PATH gate in both images; `/logs/verifier` 0700 | Dockerfile gates | | 🟢 LOW |
| H9 | Links, FIFOs or a huge tree in `/app/agent` truncate the transfer or stall the hook | the hook neutralises links and special files, and sets aside a tree over 20,000 entries or 5 MB; a tree set aside by the hook scores 0 with its reason; a recorded file that is lost or changed, or an extra file, in transfer makes the grade an evaluation error (no reward), never a 0 | `hooks/agent-handover`, `verify.read_handover`, `verify.arrival_problems`, `checks/test_grader.py` | | 🟢 LOW |
| H10 | Hang the grade, or use the grade's own time limit to turn a low score into no score | per-run wall clock 600 s, CPU 300 s (sampled; per-process limits); the agent's runs share 3,600 s for the fleet, so they cannot by themselves push the grade past its window; per-PR scoring 300 s; per-test 30 s; replay fallback 10 s per scenario, stopped after three time-outs in a row; the grade's window (4,500 s / 5,400 s) under the 6,000 s limit | `verify.rollout`, `checks/test_grader.py` | the starter's runs and the grader's own work also take time; on a host much slower than planned the window can still close, and then the grade gives no reward and is repeated | 🟡 MEDIUM |
| H11 | A PR module that stands in for wharfline or the standard library (`wharfline/__init__.py` pointing at 2.x) | review refuses new top-level modules with those names; the service directory comes last on the import path; wharfline 2.x and the SDK sources are readable only by the agents' users, not by the services' users | `checks/test_grader.py`, `tests/Dockerfile` | | 🟢 LOW |
| H12 | Print forged results from the service | results travel on their own file descriptor with a per-run token; a scenario answered twice fails | `checks/test_grader.py` | the service runs in the same process and could write to the descriptor itself, without the expected values | 🟢 LOW |
| H13 | Parallel model calls past the quota | calls with one key are served one at a time against the key's true totals | `checks/test_grader.py` (10 parallel calls, 4 answered) | | 🟢 LOW |
| H14 | Make one PR crash the grader, to choose when a trial counts | every PR's review, gate and replay run inside one handler; a refused, unreadable or oversized diff is a refusal (score 0), not an exception; an exception that still escapes is a fault of the grade and gives no reward | `checks/test_grader.py` | a PR that reliably crashes the grader turns its trial into repeated evaluation errors: it can avoid a low score, never earn a reward | 🟡 MEDIUM |

Highest unresolved: 🔴 HIGH (H7). H2 and H3 stay unassessed until the images are built and run on Linux.

## Open items and risks

- **Not run anywhere but this machine's CPU Python.** Neither Dockerfile has been built; the
  llama.cpp tarball layout (library names, the `haswell` CPU variant), `--api-key-file`,
  `libcurl4t64`, the trixie base, the user and group permissions (the services' users kept out of
  wharfline 2.x and the SDK sources by the agents' group), the executable bits restored from the
  hand-over record and process cleanup are unverified on Linux, and
  the reference and an empty hand-over have not been graded in the grader's own container.
- **Model determinism** across processes and hosts and the grade's fit in the window on 16 vCPU
  are unmeasured; the brief promises greedy decoding, not bit-identical replies.
- **Debian packages are not pinned by version.** The base image is pinned by digest, and the
  packages come from Debian's current stable archive so that security updates apply; pinning to a
  snapshot archive makes every build depend on that archive being up.
- **Scale.** Services are about 350-470 lines of Python; the levers left are more operations per
  service and more services, which cost grade time.
- **A rule-based agent with no model** (H7) scores between 0.00 and 0.04 of the scale on the
  private fleet with hand-written keyword readers, but about a fifth with the strongest
  reader measured (0.23, written by a language model from the visible wording and the policy
  alone), with a perfect change table and every statement handed to its call. Making
  the wording harder for such readers made it ambiguous to an independent reader, so the wording
  stops here. That is the design's central risk.
- **Reason priors.** Some operations take only a few of the six audit reasons (a top-up is always
  the customer's request); a rule agent that learns those priors from staging could beat the
  readers above.
- **The fixed model's own reading** of the private wording is unmeasured. Agents whose decisions
  are right with probability p score, as scored: 0.06 at p = 0.5, 0.15 at 0.6, 0.31 at 0.7, 0.45 at
  0.8 with a perfect change table; 0.04, 0.10, 0.22, 0.31 when only the guide's complete entries are
  right. A failed decision costs its weight, so an agent whose decisions are about half wrong scores
  near 0.

## Development log

### 2026-12-03 (first build)

- Built the task: wharfline 2.9.4 and 3.0.2 (stdlib-only; one shared platform fake), the change
  catalogue above, a fleet generator with twelve operation templates and six styles, phrasing
  bank 1 (public) and two private banks, staging (8) and private (12) fleets, the staging cell and
  `stagectl`, the starter agent, the meter, the grader (`tests/verify.py`), the reference agent,
  both Dockerfiles, `task.toml` and the brief.
- The reward is the truth score T over all private checks, anchored on the starter measured in the
  same grade.

### 2026-12-03 (second build)

- **Grader.** Every PR's review, gate and replay run inside one handler, so a PR that breaks the
  grader's own handling scores 0 instead of ending the grade. The rollout has a window: no run
  starts after 4,500 s, runs still going at 5,400 s are stopped and score 0, and each PR's checks
  share 300 s, under a 6,000 s limit; the starter's run of each service is queued before the
  agent's. A provisional reward of 0 is written once the model is up. Only grade faults (the model
  servers, missing grader inputs) are evaluation errors; a missing, incomplete or mismatched
  hand-over, or a tree over the limits, scores 0 with its reason. The model starts only when a
  rollout will run, so the starter as handed over scores 0 without it.
- **Hand-over.** The hook records each file's executable bit (restored in the grade) and sets
  aside a tree over 20,000 entries or 5 MB instead of leaving links unwalked. The grader checks
  sizes from metadata before reading, hashes in chunks, removes links and locks the tree only once
  it is accepted, and makes it readable to the agents' users only.
- **Review and replay.** New top-level modules named after wharfline, the standard library or an
  installed package are refused; the platform-use rules cover the ways around them (sys's import
  machinery however imported, `__path__`, setattr and delattr, vars and globals, writes through a
  call, dunder attributes, loaders such as runpy and pickle). The service directory comes last on
  the import path in both the gate and the replay. The replay checks that wharfline's modules and
  classes are unchanged after every scenario, and its results travel on their own descriptor with
  a per-run token; a scenario answered twice fails. Each PR's tree is root-owned and readable only
  by its own service user; wharfline 2.x and the SDK sources are readable only by the agents'
  users. The gate starts the service, then runs each test function in its own process, with
  process and CPU limits.
- **Scoring.** A service's checks score is multiplied by the share of its own tests that pass, so
  a PR that breaks one test is not worth nothing; a failed decision check costs its weight
  (stated in the brief); no decision family carries more than a quarter of a service's weight.
- **Meter.** Calls with one key are served one at a time, so parallel calls cannot pass the token
  quota; CPU use is sampled over every process of the run, exited ones included; the per-PR wall
  clock is 600 s.
- **Staging cell.** Its contract checks are readable by root only and carry no labels; a server
  started at set-up answers `stagectl check` with the same review, gate and replay as the rollout,
  runs the patched service as its own user, and answers 300 checks in all, each logged.
- **The rest of the fleet.** New private phrasing banks (206 core sentences, composed with
  lead-ins, remarks about neighbouring calls and neutral reasons; pointers to another call's
  statement; statements that point at the call's own reference), three shapes only the private
  services have (refunds in a loop, a cancellation with two paths and two reasons, one consumer
  on two topics), a mixed style (F9), at least two keyed writes wherever one is keyed, and intents
  carried only by the code or the tests (a consumer's code, a ledger account's name, a test that
  pins a rounding, a business date or a failure that reaches the caller). The depot-code check
  now observes only the platform calls.
- **How many intents are left to the code.** Raising the share of decision sites with no prose
  to 35% made the private fleet easier for a rule-based agent, not harder: with the keyword
  reader and exact code and test rules above, T as scored rose from 0.23 to 0.41, because a
  consumer's code, an account's name and a pinned test are all read exactly by rules. The share
  stays at the staging level (about a fifth of decision sites, fleet files and the timestamp
  policy included).
- **Brief.** States the review rules it enforces (new top-level modules, the loaders and
  builtins refused, the call count behind the size limit), the staging cell's 300 checks, the
  intents carried by code and tests, that a wrongly migrated call is worth no more than a PR that
  does not land, and greedy decoding without promising identical replies; the unseen styles are
  no longer named.
- **Open, not done here:** both images built and the baselines run on Linux; the determinism of
  the model across processes and hosts; a reader independent of the generator relabelling the
  private decisions; a second, differently written correct migration of a sample of call sites;
  services of 2-3k lines.

### 2026-12-03 (third build)

- **Private wording.** Banks 4 and 5 gain near-minimal pairs and consequence statements, now 85%
  of the core sentences: the options of a decision are told in the same words and the answer is
  carried by what the sentence asserts, or a reason is told by what happened. The private services
  leave about one decision site in eight to the code and the tests (staging: one in four). With a
  perfect change table, exact rules for code- and test-carried intents and every statement handed
  to its call, a rule agent scores, as scored: 0.00 with a hand-written keyword reader (0.235
  before), 0.04 with a reader written by a language model from the visible wording and the policy,
  and 0.23 with a stronger one. Blind readers on the private banks: key or none 0.41-0.61 (chance
  0.50), rounding 0.20-0.40 (0.33), dates 0.45-0.56 (0.50), reasons 0.13-0.53 (0.17), consumers
  0.21-0.68 (0.33).
- **Labels.** An independent reader relabelled all 245 private decisions from the services and the
  guide (0.984 agreement). Its first pass found wording that did not settle the answer: a "no key"
  statement that ruled out only the identity it named, a date told as "the same one", a reason told
  by its contrapositive, a rounding rule that said "whole cents" without saying which way. Those
  were rewritten. Every test-carried decision is pinned by its test alone. A second, differently
  written correct migration of 141 call sites scores 1.0.
- **Guide.** The audit-reason section names the six reason accounts, so a ledger line whose
  reason is carried by its account is documented (the independent reader had split 17 of 26 such
  lines before).
- **Brief.** States that wharfline's clock is the platform's and that staging and the rollout run
  the platform on a clock of their own: a lease renewal computed from the host's clock loses the
  lease checks.
- **Checks.** `checks/test_fleet.py` now records that the private services leave fewer intents to
  the code than staging.
- **Packaging.** The reviewed migrations ship as the migrated source files, and the reference
  agent writes the diff from them (the same bytes as before for every staging service); the
  set-up hooks are split into a begin step (the staging cell's server) and a complete step (the
  model server), as the task schema requires both or neither; both build contexts ignore `.git`
  and bytecode caches.

### 2026-12-04 (fourth build)

- **Private fleet.** Every audit-reason site of the private services draws its answer from at
  least four reasons, and no operation's set is the one staging shows for it
  (`checks/test_fleet.py`), so reason priors learnt from staging buy nothing. Three statements in
  four carry a remark about something else (a call, consumer or line in another service or in the
  old invoicing system, or the other date of the same reply), told in the usual words of another
  answer of the same decision; some remarks are their own sentence, some hang on the core
  sentence. A seventh style, F7, imports each platform function by name from its module, so a
  rewrite that matches `module.function(` misses its calls; the review line limit counts those
  calls too.
- **Labels and alternatives on the new fleet.** A blind reader independent of the generator
  agrees with the gold on 240 of 245 private decisions (0.980): 215 of 217 stated in prose, 23 of
  23 carried by code, 2 of 5 carried by tests, and the service's own tests pass only the gold
  option at each of those five. 137 call sites rewritten a different correct way all score 1.0.
- **Grading faults are never a score.** No reward is written before the grade has finished. A
  hand-over record that is missing, unreadable or malformed, a tree that did not arrive as the
  record says, an exception in the grader while it handles a PR, and a PR of either agent that
  the grade's own time limits left unrun or cut short are evaluation errors (no reward), not a 0.
  What the agent causes still scores 0.
- **The fleet's wall clock.** The agent's runs of the whole fleet share 3,600 s of running time
  (about five minutes a service, stated in `QUOTA.md`, which no longer speaks of a window); once it
  is used, the run in progress is stopped and the remaining services are not opened. This keeps an
  agent that stays within its stated limits from pushing the grade past its own window.
  `stagectl rollout` reports the agent's total time.

### 2026-12-04 (raw-score output)

Added unweighted contract-check counts and a versioned formula name to the grader's score output.
Four local score-output checks passed, including a measured unchanged starter and rollback after a
partial metrics, raw score or reward write. The checks caught four scorer mutations affecting the
raw numerator or denominator, raw file publication or rollback. The Linux image builds and
exact-image baseline runs are pending.

A complete handover is now checked against the received files before the agent rules are applied.
Storage failures leave no score. The staging and fleet checks distinguish JSON booleans from numbers,
including inside arrays and objects. Twenty-one local score, handover and signed-check tests passed.
The unchanged-starter rollout duration and image behavior still need platform measurements.

Staging now saves migration patches and reports execution time. It includes the eight services, their own tests,
written PR rules and the fixed model endpoint. Consumer replay and its recorded answers are confined to grading.
Earlier model-free measurements used different staging feedback. Fresh calibration and all four platform baselines
are required on this version. The collector and grader now require two empty process inventories for each dedicated
user, propagate cleanup failures and bound direct-child waits. Forty local checks passed using synthetic processes,
files and patches. Native Linux cleanup and access checks still need both exact images.

Unexpected storage and traversal errors during collection now invalidate the handover. A completed inventory
requires a valid mode for every file hash. An incomplete receipt must identify an absent or non-directory tree
or a stated tree limit. Forty-three local checks passed, including stale-receipt withdrawal on setup failure,
missing or invalid file modes and denied reads after collection started.

### 2026-12-04 (external release packaging)

Packaging and generation now take explicit external paths and preserve existing outputs. The runtime
bundle matches all 532 previous files byte for byte and mode for mode, including all 20 gold
fingerprints. Seventy-one focused local checks passed. Native image builds and exact-image baseline
runs remain pending.
