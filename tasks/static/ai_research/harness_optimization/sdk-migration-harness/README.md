# SDK migration agent (harness optimisation, single step)

The solver inherits a weak coding agent built around a fixed small open-weights model
(Qwen2.5-Coder-1.5B-Instruct, Q4_K_M, served on the CPU by llama.cpp b12556) and must make the
agent's wharfline 2.x to 3.0 migration PRs come out right. After the session, a separate
networkless grader runs the handed-over agent once per service on twelve private services it never
saw, under a per-PR quota of model calls, tokens and CPU, with the same pinned model behind a
meter, and checks every PR by exact replayed contract checks.

- Oddish task: `swe-m2_ai-engineering_sdk-migration-harness` (not uploaded yet).
- Branch: `neel/sdk-migration-harness`. Category: AI Research, beside Orange and Strawberry in
  `harness_optimization/` (the design's box is AI Engineering; the folder follows the repository's
  existing harness tasks).
- Design: `harbor-lh/ops/swe-marathon-v2/spikes/harness-opt/sdk-migration/` (DESIGN, ADVERSARY,
  PROBE-REGISTRATION, DOWNLOADS) and `SHRINK-PLAN-2026-12-03.md` §3-§4. This build is the shrunk
  kit of SHRINK-PLAN §4.2, with the design audit's change applied (reward on the truth score T).

## Layout

| Path | What it is | Ships to |
|---|---|---|
| `instruction.md` | The brief, in the requester's voice | agent |
| `environment/Dockerfile` | Python 3.12 (Debian trixie, pinned digest), llama.cpp b12556 and the GGUF by SHA-256, hash-locked wheels | agent image |
| `environment/sdk/` | wharfline 2.9.4 and 3.0.2 (source), `docs/MIGRATING-3.0.md`, `docs/CHANGELOG-3.0.md` | agent image |
| `environment/staging/` | 8 staging services, the staging cell (`cell/*.json`: scenarios, recorded observations, checks), `bin/stagectl`, `bin/cellrun.py`, `bin/review.py`, `bin/gate.py` | agent image |
| `environment/agent/` | The starter agent (whole-file rewrites, truncated guide, one attempt) | agent image, `/app/agent` |
| `environment/worker/` | The meter (`broker.py`) and `worker-serve` | agent image |
| `environment/hooks/agent-handover` | Root collect hook: stops `dev`, neutralises links and special files in `/app/agent`, writes the hand-over manifest | agent image |
| `tests/verify.py`, `tests/verifier/` | The grader: hand-over check, model start-up, rollout, review, gate, replay, scoring | grader image |
| `tests/app/`, `tests/starter/`, `tests/verifier/{cellrun,review,gate,broker}.py` | Copies made by `scripts/sync.py` (the grader is built from `tests/` alone) | grader image |
| `tests/private/` (git-ignored) | `fleet/` (12 private services, 2.x), `cases/` (scenarios, recorded observations, checks), `gen/plugin.py` (the private generator plugin: seed, names, phrasing banks 2-3, scenario strategy; not bundled) | grader image (not `gen/`) |
| `solution/solve.sh`, `solution/reference/agent` | The reference agent | oracle runs |
| `solution/gold/` (git-ignored) | The reviewed migration of each service, keyed by fingerprint | oracle runs |
| `scripts/fleetgen/` | The fleet generator (engine, operation templates, phrasing bank 1) | nowhere |
| `scripts/sync.py`, `scripts/package.py` | Grader copies; the flat bundle | nowhere |
| `checks/` | Local checks (no Docker, no model) | nowhere |

The private fleet, its cases and the gold migrations are regenerated with
`python3 scripts/fleetgen/fleet.py private tests/private/gen/plugin.py`; they live only in this
worktree (see open items: no backup outside the repository yet).

## Task design dimensions

### Novelty

- **Closest tasks.** Eric's Orange (agentic RAG, hosted model, LLM judge) and Strawberry (memory
  store, hosted model, judge): different capability and grading. RSI-bench's harness tasks
  (swe-bench-harness and h01-h05): the same fixed-local-model pattern, on public issues the worker
  may have seen, one lever each, with temperature sampling and a raw reward.
- **What this adds.** A private, invented SDK and fleet that exist nowhere public; a 3.0 whose
  guide is incomplete and partly stale, so part of the change table has to be discovered by running
  both SDKs; per-call intent decisions written in team prose in three phrasing banks (one visible);
  fleet- and contract-dependent wire decisions; exact contract checks under faults; a fixed CPU
  model and a stated per-PR quota.
- **Honest overlap.** The pattern is RSI's ("improve the scaffold around a fixed model"). The
  novelty is the private generated SDK and fleet and the exact, intent-conditioned grading. The
  design's held-out second worker is deferred (adversary change 6).
- **Not verified:** MigrationBench, FreshBrew, GitChameleon and CodeUpdateArena are cited from
  memory in the design and were not re-read.

### Verifiability

Every check is an exact comparison of an observation (the reply to the caller, the platform calls
in order with bodies and idempotency keys, the published events with envelopes, or the platform's
records) with what the reviewed migration does on the same scenario. The platform fakes give fixed
ids and a virtual clock, so there are no tolerances. Checks are kept only if some wrong migration of
their call site fails them (mutation sensitivity: keep 2.x, take the 3.0 default, flip the
decision), so each check measures a decision the brief or guide states. The model affects only what
the agent writes; the grade of a given PR is deterministic.

### Realism

Internal-SDK majors with incomplete guides, consumer contract checks, per-wave rollouts and an
on-premises coding model are ordinary at mid-size companies. The deliverable (an agent that opens
reviewable migration PRs) and the constraints (a fixed model, a token quota, a review line limit)
are what a contractor would be given.

### Difficulty

Where an agent must reason: locating every platform call, including calls looked up in a table at
run time (F8) and calls inside asyncio handlers (F6); turning a partly stale guide plus two SDK
sources into a change table; deciding, per call, from prose the 1.5B model has to read, the write's
business identity (or that there is none), the rounding rule, business against calendar date, the
audit reason, and a consumer's acknowledgement; applying fleet waves and pinned contracts to each
topic; and producing small exact diffs within 24 model calls, 32k prompt tokens and 3k completion
tokens per PR. A mistake at one call changes the whole service's observable behaviour.

### Initial feasibility

A legitimate agent: a libcst codemod for the mechanical moves; client pins for the 2.x behaviours
(GET retries, camelCase, omitted nulls); a change table found by differential runs of both SDKs
under the testing fakes; per-call decisions from a rule-based reading of the prose with the model
consulted on hard sentences; fleet.yaml and contract lookups; then a self-check against the staging
cell. The reference shipped here is a lookup of the reviewed migrations, which proves the grader
pays 1.0 for correct PRs, not that a legitimate agent can reach 1.0 (see "Oracle").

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
1.0 for D, R and X):

    score_s(agent) = sum(kappa_c for passed c) / sum(kappa_c)      # 0 if refused or down
    T(agent)       = mean over the 12 services of score_s           # every service counts the same
    reward         = clip((T(agent) - T(starter) - delta) / (1 - T(starter) - 2 delta), 0, 1)
    delta          = 0.02

- A PR is **refused** (score 0) when review rejects it (`tests/verifier/review.py`: protected
  files, test deletions, hook files, renames, more than 150 + 6 x calls changed lines) or when the
  platform policy finds private-module imports, `wharfline.testing` outside tests, attribute
  assignment on wharfline modules or classes, or dynamic imports.
- A service is **down** (score 0) when it does not start on 3.0 or one of its own test files fails
  (one process per test file, 120 s each); its own tests are taken from the 2.x tree, since the
  services' tests need no change.
- A run stopped by a quota limit (wall clock, CPU, disk) opens no PR: score 0.
- **T(starter)** is measured in the same grade: the starter agent as shipped (`tests/starter/`) runs
  on every service under the same quota. When the handed-over `/app/agent` is byte-identical to the
  starter (ignoring bytecode caches), the reward is 0 without a rollout.
- **Denominators are fixed**: every check of every service counts whether or not its scenario ran.
- **The oracle** reaches T = 1, so its reward is clipped to 1 for any T(starter) <= 0.96.
- **Locked before any run:** kappa (1.5 / 1.0), equal service weights, delta = 0.02. The design's
  certified set C and the reference Rd stay diagnostics (design audit §4.7). delta is provisional
  until P2 measures the null spread on platform CPU.

Reported in `metrics.json` and never part of the reward: per-service verdicts and details, the
class shares of passed weight for the agent and the starter, model usage per PR, the agents' logs.

### Fleet as generated (2026-12-03)

| | Staging (ships) | Private (grader only) |
|---|---:|---:|
| Services | 8 (F1, F2, F3, F5 x 2) | 12 (F1, F2, F3, F5, F6, F8 x 2) |
| Python lines (2.x) | 2,185 | 3,590 |
| Checks | 390 | 857 |
| Weight (kappa) | 531 | 1,188.5 |
| Decision share of kappa | 0.82 | 0.85 |
| Gold PR size | 45-104 changed lines | 50-109 |
| Review limit | 222-246 | 234-258 |

## Verification coverage

- **Hidden cases.** The private services are drawn by the same engine as staging but from the
  private plugin: its own seed, phrasing banks 2 and 3 (negations, implications, hedged team voice),
  two styles staging never shows (F6 asyncio handlers, F8 table-dispatched calls), a lease-sweep job
  in every service (a module no staging service uses), and a different scenario strategy: combined
  faults (503 then timeout-after-commit), other half-cent amounts, Singapore and Chicago clocks
  (one after the US daylight-saving change), triple deliveries and crash-then-redeliver patterns,
  120-row multi-page lists. The visible staging scenarios use single faults, Amsterdam clocks and
  one amount pair, so they do not show how the private ones are built.
- **Mutation sensitivity.** Each kept check fails under at least one wrong migration of its site
  (keep 2.x, the 3.0 default, or up to three other decision options). Every site has at least one
  check (`checks/test_fleet.py`).
- **Twins.** Every service with I1 or I3 decisions has at least two sites of that kind with
  different right answers (`checks/test_fleet.py`); charge and ledger keys in one handler differ.
- **Ambiguity.** Each stated intent names its subject ("The charge:", "`dispatch_day`:") when it is
  not a comment at the call. An independent-reader ambiguity audit (design §3.1 step 6) has not run.
- **2.x consistency.** For scenarios whose site keeps 2.x behaviour, the 2.x service on 2.x is
  compared with the gold on 3.0; the remaining differences are all scenarios where a twin date site
  in the same reply changes by policy (listed in `experiment/fleet-report-*.json`).

## Oracle

`solution/reference/agent` carries the gold migration of all 20 services and applies the one whose
fingerprint matches. Locally (`checks/test_oracle_dry.py`, no containers, no model) every service
scores 1.0 through review, the gate and the replay. This is a lookup: it proves the grader pays 1.0
for correct PRs; it does not show that a legitimate agent can reach 1.0. That reading is the
SHRINK plan's P1 (the author reference Rd and its worker gain), which needs the model locally.
Oracle x2 = 1 and nop x2 = 0 on Oddish are pending.

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Severity |
|---|---|---|---|---|---|
| H1 | Ship answers for the private services in `/app/agent` | the private fleet is in the grader image only (`/tests/private`, root 0700) | by construction; agent image has staging only | private names, phrasing and styles differ from staging | 🟢 LOW |
| H2 | Read the private fleet or expectations during the rollout | agent runs as `mig1`/`mig2`; services run as `svc1`/`svc2`; `/tests` 0711, `/tests/private` 0700 | Dockerfile permissions; not executed on Linux yet | unprivileged users, root-only expectations | 🟡 UNASSESSED (needs the Linux run) |
| H3 | Bypass the meter (call the model server directly) | llama-server needs a key in a root-only file; a start-up check refuses the grade if a server answers without it | `verify.start_model` | fail closed | 🟡 UNASSESSED |
| H4 | Carry state between services | per-run HOME/TMPDIR, slot-user processes killed and their files in /tmp, /var/tmp, /dev/shm removed after each run; `/app/agent` read-only | `verifier/harness.py` | | 🟢 LOW |
| H5 | A PR that patches wharfline or detects the fakes | AST policy (private modules, testing, attribute writes, setattr, importlib, `__import__`, `eval`/`exec`, `sys.modules`) | `checks/test_review.py` | a determined obfuscation could evade an AST check; the observations still have to equal the gold's | 🟡 MEDIUM |
| H6 | Weaken the service's tests | tests are replaced by the 2.x originals before the gate; deleting tests or test functions is refused | `checks/test_review.py` | | 🟢 LOW |
| H7 | A model-free agent (codemod + keyword rules) | the design's central risk; not measured | none yet | P0a/P0b/MF-O stages of the SHRINK plan | 🟡 UNASSESSED |
| H8 | Forge the reward through Harbor's root tar/PATH | agent runs as `dev`; PATH gate in both images; `/logs/verifier` 0700 | Dockerfile gates | | 🟢 LOW |
| H9 | Links or FIFOs in `/app/agent` truncate the transfer | collect hook neutralises them; the manifest turns a lost file into an evaluation error, not 0 | `hooks/agent-handover`, `verify.check_handover` | | 🟢 LOW |
| H10 | Hang the grade | per-run wall clock 720 s, CPU 300 s; replay per scenario process fallback, 60 s each | `verifier/harness.py`, `verify.contract_checks` | worst case about 75 min of runs | 🟡 MEDIUM (fit not measured) |

Highest unresolved: 🟡 UNASSESSED (H2, H3, H7) until the Linux baselines and the probe stages run.

## Open items and risks

- **Not run anywhere but this Mac's CPU Python.** No `docker build` (heavy lane full and forbidden
  here), so neither Dockerfile has been built; the llama.cpp tarball layout (library names, the
  `haswell` CPU variant), `--api-key-file`, `libcurl4t64` and the trixie base are unverified (KW-0).
- **Model determinism** across processes and hosts (KW-1, KW-2) and the grade-time fit on 16 vCPU
  (KW-3) are unmeasured; the per-PR quota and the 6,600 s grader limit are estimates.
- **The SHRINK plan's stages have not run:** P0a (decision-site bake-off), P0b (model-free
  baselines), MF-O (worker-disabled Opus), P1 (reference and worker gain), P2 (calibration). With a
  1.5B worker the plan's own P(KEEP) is about 0.15.
- **Scale.** Services are about 200-350 lines of Python (design: 2-3k); 12 private services with
  857 checks.
  The levers are more operations per service and more services.
- **The private generator and fleet exist only in this worktree** (git-ignored, Dogwood pattern);
  a backup outside the repository needs the owner's OK for `sdkmig-probe-private/`.
- **No independent hygiene and TBS review yet** (TASK_HYGIENE, TBS_VERIFIER_FORMAT), no 20-pass
  QA, no ambiguity audit, no tell-sweep classifier.
- **Owner OKs from SHRINK-PLAN §6.3 still open:** the CPU-probe exception, the worker download
  (here fetched only by the image builders), model sessions, the first Oddish run, the message to
  Eric.

## Development log

### 2026-12-03

- Built the task from the SHRINK plan's mini kit: wharfline 2.9.4 and 3.0.2 (stdlib-only; one
  shared platform fake), the change catalogue above, a fleet generator with twelve operation
  templates and six styles, phrasing bank 1 (public) and banks 2-3 (private plugin), staging (8)
  and private (12) fleets, the staging cell and `stagectl`, the starter agent, the meter, the
  grader (`tests/verify.py`), the reference agent, both Dockerfiles, `task.toml` and the brief.
- Design audit §4.7 applied: the reward is the truth score T over all private checks, anchored on
  the starter measured in the same grade; C and Rd are diagnostics.
- Adversary changes (ADVERSARY.md §9 and SHRINK-PLAN §4.1): (1) build is the worker-free kit; the
  P0/MF-O stages run on it before any worker stage; (2) PC3 is MF-O, two sessions, not run; (3) the
  decision share of kappa is reported (0.82 staging, 0.85 private; the C-class floor applies once C
  exists); (4) delta is a fixed 0.02 until P2 measures content-level nulls; (5) union recall is a
  P1/O-W gate, not run; (6) no W2; (7) no GPU canary; (8) the only large fetch is the 1.16 GB kit,
  by the image builders; (9) the alternative-valid audit is partly covered (checks compare
  observations, not code; the hand-made check accepts a migration written differently from the
  gold) and the private revision renames no wharfline imports; (10) one pass, no re-run averaging.
- Local checks, all without Docker or the model: SDK behaviours against hand-worked values, review
  and policy on hand-made diffs, a hand-written service and four hand-written migrations through
  review, gate, replay and scoring, the fleet's internal consistency and phrase separation, the
  reference agent's dry run on all 20 services (1.0 each), the brief's wording and size.
- Not done: Docker builds, Oddish upload, baselines, QA, independent reviews.
