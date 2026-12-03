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
| `environment/staging/` | 8 staging services, `limits.json` (each one's PR size limit), the staging cell (`cell/*.json`, root-only: scenarios, recorded observations, checks), `bin/stagectl` (the client), `bin/stagecell.py` and `bin/stagecell-serve` (the cell's server, started by root at set-up), `bin/cellrun.py`, `bin/review.py`, `bin/gate.py` | agent image |
| `environment/agent/` | The starter agent (whole-file rewrites, truncated guide, one attempt) | agent image, `/app/agent` |
| `environment/worker/` | The meter (`broker.py`) and `worker-serve` | agent image |
| `environment/hooks/agent-handover` | Root collect hook: stops `dev`, neutralises links and special files in `/app/agent`, records every file's SHA-256 and executable bit, sets aside a tree over the limits | agent image |
| `tests/verify.py`, `tests/verifier/` | The grader: hand-over check, model start-up, rollout, review, gate, replay, scoring | grader image |
| `tests/app/`, `tests/starter/`, `tests/verifier/{cellrun,review,gate,broker}.py` | Copies made by `scripts/sync.py` (the grader is built from `tests/` alone) | grader image |
| `tests/private/` (not in the repository) | `fleet/` (12 private services, 2.x), `cases/` (scenarios, recorded observations, checks), `gen/plugin.py` (the private generator plugin: seed, names, styles, phrasing banks 4-5, scenario strategy; not bundled) | grader image (not `gen/`) |
| `solution/solve.sh`, `solution/reference/agent` | The reference agent | reference runs |
| `solution/gold/` (not in the repository) | The reviewed migration of each service, keyed by fingerprint | reference runs |
| `scripts/fleetgen/` | The fleet generator (engine, operation templates, phrasing bank 1) | nowhere |
| `scripts/sync.py`, `scripts/package.py` | Grader copies; the flat bundle | nowhere |
| `checks/` | Local checks (no containers, no model) | nowhere |

The private fleet, its cases and the gold migrations are regenerated with
`python3 scripts/fleetgen/fleet.py staging` and
`python3 scripts/fleetgen/fleet.py private tests/private/gen/plugin.py`.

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
run time, calls behind the service's own wrappers, calls in loops and branches and calls inside
asyncio handlers; turning a partly stale guide plus two SDK sources into a change table; deciding,
per call, the write's business identity (or that there is none), the rounding rule, business
against calendar date, the audit reason, and a consumer's acknowledgement for each topic it reads,
from prose that is phrased in many ways (negations, implications, remarks about neighbouring calls,
pointers to another call or to the code) or from the service's code and tests when there is no
prose; applying fleet waves and pinned contracts to each topic; and producing small exact diffs
within 24 model calls, 32k prompt tokens and 3k completion tokens per PR. The staging cell answers
300 checks in a session, so the staging services cannot be searched exhaustively.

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
fleet.yaml and contract lookups; then a self-check against the staging cell. The reference shipped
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
- **The rollout window.** Runs start two at a time; for each service the starter's run is queued
  just before the agent's, so the window can never cut the starter's run of a service whose agent
  run started. No run starts after 4,500 s of the grade, every run still going at 5,400 s is
  stopped, and a PR that did not finish scores 0. Each PR's review, gate and replay share 300 s.
- **T(starter)** is measured in the same grade: the starter agent as shipped (`tests/starter/`) runs
  on every service under the same quota. When the handed-over `/app/agent` is byte-identical to the
  starter (ignoring bytecode caches), the reward is 0 without a rollout and without the model.
- **Denominators are fixed**: every check of every service counts whether or not its scenario ran.
- **The reference** reaches T = 1, so its reward is clipped to 1 for any T(starter) <= 0.96.
- **Locked:** kappa (1.5 / 1.0), the quarter cap per decision family, a failed decision check
  costing its weight, equal service weights, delta = 0.02. delta stays provisional until the spread of repeated starter runs on the
  platform's CPUs is measured.

Reported in `metrics.json` and never part of the reward: per-service verdicts and details, test
counts, the class shares of passed weight for the agent and the starter, model usage per PR, the
grade's timings, the agents' logs.

**Agent-caused problems score 0; only grade faults are evaluation errors.** A missing, unreadable
or incomplete hand-over record, a file that did not arrive as recorded, a tree over the limits, a
PR that breaks the grader's own handling: reward 0, reason in `metrics.json`. A model server that
does not come up or answers without its key, or missing grader inputs: no reward and exit status
1. Once the model is up, a provisional reward of 0 is written, so a grade that is cut short still
has one.

### Fleet as generated

| | Staging (ships) | Private (grader only) |
|---|---:|---:|
| Services | 8 (F1, F2, F3, F5 x 2) | 12 (F1 x 2, F2, F3 x 2, F5, F6 x 2, F8 x 2, F9 x 2) |
| Python lines (2.x) | 2,395 (238-406 per service) | 4,873 (357-467 per service) |
| Checks | 382 | 1,090 |
| Weight (kappa, after the family cap) | 376.1 | 1,083.7 |
| Decision share of kappa (mean over services) | 0.74 | 0.84 |
| Decision sites with no prose statement (code, tests, fleet files, policy) | 27 of 114 | 50 of 251 |
| Gold PR size | 45-104 changed lines | 89-142 |
| Review limit | 222-246 | 252-318 |

Styles: F1 handlers and jobs; F2 batch commands; F3 consumers and publishers; F5 a desk class
behind thin handlers; F6 asyncio handlers; F8 handlers and calls looked up in tables; F9 mixed,
entry by entry (direct calls, the table, thin wrappers in `gateway.py`, sync and async handlers).
F6, F8 and F9, the loop, two-path and two-topic shapes, and lease jobs exist only in the private
fleet.

## Verification coverage

- **Hidden cases.** The private services are drawn by the same engine as staging but from the
  private plugin: its own seed; phrasing banks 4 and 5, which compose each statement from core
  sentences written as implications and negations, statements that point at the call's own
  reference, remarks about neighbouring calls that do not change the answer, and neutral reasons,
  with some statements replaced by a pointer to the same intent stated at another operation of the
  service; more intents left to the code (what a consumer does) and the tests (a test that pins a
  rounding or a business date); styles staging never shows (asyncio handlers, table-dispatched
  calls, and a mixed style with calls behind thin wrappers, through the table and direct, and sync
  and async handlers, entry by entry); shapes staging never shows (refunds in a loop, a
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
  `customs.cleared`:") when it is not a comment at the call.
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
| H7 | A model-free agent (codemod + rules) | intents in many phrasings, pointers, code and tests; shapes and styles not in staging; a failed decision costs its weight | rule-based agents scored on the private fleet with the generator, no model, T unsigned / as scored: a codemod with a perfect change table and every intent left at the 3.0 default 0.35 / 0.01; the same pinning 2.x 0.37 / 0.00; a keyword reader written without seeing the private wording, plus exact rules for intents carried by code and tests, pointers followed and every call located 0.60 / 0.23; the same with a reader written by the wording's author 0.74 / 0.49. Readers that never saw the private wording reach 0.62-0.68 on key/no key (chance 0.50), 0.38-0.46 on rounding (0.33), 0.65-0.77 on dates (0.50), 0.56-0.62 on reasons (0.17), 0.60-0.62 on acknowledgements (0.33) | the rule agents assume every call is found and rewritten correctly in shapes staging does not show, so they are upper bounds | 🔴 HIGH (a rule-based agent with no model reaches about a quarter of the scale) |
| H8 | Fake the reward through Harbor's root tar/PATH | agent runs as `dev`; PATH gate in both images; `/logs/verifier` 0700 | Dockerfile gates | | 🟢 LOW |
| H9 | Links, FIFOs or a huge tree in `/app/agent` truncate the transfer or stall the hook | the hook neutralises links and special files, and sets aside a tree over 20,000 entries or 5 MB; the record turns any lost or extra file into a 0 with its reason | `hooks/agent-handover`, `verify.read_handover`, `checks/test_grader.py` | | 🟢 LOW |
| H10 | Hang the grade | per-run wall clock 600 s, CPU 300 s (sampled; per-process limits); per-PR scoring 300 s; per-test 30 s; replay fallback 10 s per scenario, stopped after three time-outs in a row; the rollout window (4,500 s / 5,400 s) under the 6,000 s limit; a provisional reward once the model is up | `verify.rollout`, `checks/test_grader.py` | | 🟢 LOW |
| H11 | A PR module that stands in for wharfline or the standard library (`wharfline/__init__.py` pointing at 2.x) | review refuses new top-level modules with those names; the service directory comes last on the import path; wharfline 2.x and the SDK sources are readable only by the agents' users, not by the services' users | `checks/test_grader.py`, `tests/Dockerfile` | | 🟢 LOW |
| H12 | Print forged results from the service | results travel on their own file descriptor with a per-run token; a scenario answered twice fails | `checks/test_grader.py` | the service runs in the same process and could write to the descriptor itself, without the expected values | 🟢 LOW |
| H13 | Parallel model calls past the quota | calls with one key are served one at a time against the key's true totals | `checks/test_grader.py` (10 parallel calls, 4 answered) | | 🟢 LOW |
| H14 | Make one PR crash the grade, to choose when a trial counts | every PR's review, gate and replay run inside one handler; an exception scores that PR 0 | `checks/test_grader.py` | | 🟢 LOW |

Highest unresolved: 🔴 HIGH (H7). H2 and H3 stay unassessed until the images are built and run on Linux.

## Open items and risks

- **Not run anywhere but this machine's CPU Python.** Neither Dockerfile has been built; the
  llama.cpp tarball layout (library names, the `haswell` CPU variant), `--api-key-file`,
  `libcurl4t64`, the trixie base, the user and group permissions and the staging cell's server
  started at set-up are unverified on Linux.
- **Model determinism** across processes and hosts and the grade's fit in the window on 16 vCPU
  are unmeasured; the brief promises greedy decoding, not bit-identical replies.
- **Debian packages are not pinned by version.** The base image is pinned by digest, and the
  packages come from Debian's current stable archive so that security updates apply; pinning to a
  snapshot archive makes every build depend on that archive being up.
- **Scale.** Services are about 350-470 lines of Python; the levers left are more operations per
  service and more services, which cost grade time.
- **A rule-based agent with no model** scores about a quarter of the scale on the private fleet
  (H7). That is the design's central risk.
- **Labels are checked by construction only.** No reader independent of the generator has
  relabelled the private decisions from the documentation; an alternative-valid audit (a second,
  differently written correct migration of a sample of call sites) has not been done.
- **The model-free reading of the private banks** was written by the banks' author, so it is an
  optimistic stand-in for a blind rule writer.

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
