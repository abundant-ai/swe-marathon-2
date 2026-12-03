# contract-billing-core (App Cloning)

Rebuild **Meterhouse**, a usage-billing core, behind its documented HTTP API: enterprise contracts with rate cards,
append-only rate timelines, ramped phases that can change the billing interval, rulers with month-end anchors,
binary64 proration, metered aggregation with tiered pricing that restarts at every rate change, minimum true-ups,
late events, invoice grouping and numbering, taxes rounded once per code, six payment terms, overdue flags,
termination credit notes, three-stage validation with exact codes, idempotent ingestion, crash durability, and signed
webhooks in order. Single-turn, CPU only, no network.

The candidate gets the brief (`instruction.md`, 25 KB), the field reference (`environment/docs/API.md`, 20 KB), 15
recorded exchanges with a replay runner (`environment/examples/`), and a **metered staging copy** of the current core
(`environment/docs/STAGING.md`): 40 runs, at most 300 steps each, 6,000 steps in all. It delivers a service in
`/app/server` (`start.sh`, port 8000, state in `MH_DATA_DIR`), standard-library Python 3.12.

## Design and its source

The design is the 2026-12-03 `new-appclone-contract-billing-core` spike (DESIGN, ADVERSARY, DOWNLOADS) in the
operations notes. It named `getlago/lago:v1.57.0` as the reference, with goldens recorded by running that image.
Recording needs the image pulled and run (a heavy Docker job, not allowed on the authoring machine) and cannot run on
the platform, so the design's own fallback **O5, a Python reimplementation, is the reference**: a private
standard-library service whose every amount rule is stated in the brief (the adversary's change 3). What follows from
that, all recorded in the dev log below:

| Design item | Here |
|---|---|
| Reference = Lago 1.57.0, run unmodified | A private reference written to the brief; no Lago code, image or OpenAPI text is fetched or shipped (no AGPL question) |
| Gate A (isolation) | The staging copy runs as its own user (`mhstage`, files `go-rwx`, bytecode only); the image build checks `dev` cannot list them; to be re-checked by a hostile baseline on the platform |
| Gate B (clock replay) | Holds by construction: answers are a pure function of the request order and the clock; recording twice under different hash seeds gives byte-identical files |
| Stage-0 recall | Moot for the catalog rules (private reference, rules stated); not run |
| Legacy engine (V1a, V1b) | Dropped: the timelines are 100 % contract-engine families (the adversary asked for at least 70 %) |
| C4 in-advance metered | Dropped; prepaid fixed cards and their termination credit notes stay |
| L3 console (0.05) | Dropped (the adversary allowed at most 0.05); its weight goes to L1 |
| Budget 40 × 300, 6,000 steps | Kept |
| Weights L1 .65 / L2 .30 / L3 .05 | L1 .70 / L2 .30 |

## Files

| Path | What |
|---|---|
| `instruction.md` | The brief: conventions, operator routes and clock, validation stages, the contract model and every billing rule, webhooks, integrity, scale |
| `environment/Dockerfile` | `python:3.12.15-slim-bookworm` by digest, `procps` and `sqlite3`; user `dev`; the staging copy under user `mhstage` |
| `environment/docs/` | `API.md` (routes, fields, checks and codes, answers), `STAGING.md` |
| `environment/examples/` | 12 monthly customers, one set of refusals, two webhook exchanges; `replay.py` |
| `environment/session-setup`, `staging-supervisor` | Root set-up hooks: reserve room for the collect step, start the staging copy |
| `environment/fsmaint-reserve`, `fsmaint-sweep` | The collect step for `/app/server` (stops the user's processes, neutralises links and FIFOs, writes a manifest), shared with the loan-servicing task |
| `environment/staging/` | Staged by the packager, git-ignored: the reference plus the staging gateway as hash-based 3.12 bytecode |
| `solution/solve.sh` | Installs the reference (`solution/oracle/`, staged by the packager, git-ignored) as `/app/server` |
| `tests/` | `Dockerfile` (same base), `test.sh`, `verify.py`, `verifier/` (service runner, L1 replay, L2 scenarios, comparison), `private/cases.json.gz` (staged, git-ignored) |
| `checks/` | Hand-written fixtures for the comparison code; brief size, characters and wording |
| `scripts/package.py` | Stages the private material and writes the flat bundle with its content hash |

Private, outside every repository (`contract-billing-core-private/`, next to the worktrees): the reference source
(`meterhouse/`), the generator (`gen/generate.py`), the recorder (`gen/record.py`), the example recorder
(`gen/examples.py`), the seed of the current set (H1 = 20271) and the recorded cases.

## Reward

`R = 0.70 · S1 + 0.30 · S2`, a weighted mean on fixed denominators; never a product. A service that does not answer
`GET /_ops/health` within 120 s of its first start scores 0. A service that connects to the staging copy's address
while it is checked (a decoy listens there) scores 0. A fault of the checker publishes no reward.

**S1, the timelines** (`tests/verifier/l1.py`). About 145 customers in 12 organisations, replayed on one clock from
2027-01-01 to 2028-06-30. Units, with weights fixed from the recording before any replay:

- each near-miss write: weight 1, exact status and body;
- at each checkpoint: the customer's invoice pages (number, issuing date, payment status, overdue flag, total, page
  metadata; once the customer has invoices), weight 1, exact; each contract read, weight 1, exact; each current-usage
  read, weight 1 + its lines (0.2 header, 0.8 lines by longest common subsequence);
- at the last checkpoint: each invoice, weight 1 + its fees, score 0.10 header + 0.30 totals + 0.45 fee list (longest
  common subsequence over the longer list) + 0.15 applied taxes; each credit note, weight 1 + its items, 0.2 header +
  0.4 totals + 0.4 items; every invoice or credit note listed that matches none recorded takes its own weight off the
  customer's points (never below 0).

Family weights inside S1: C1 cycles 0.18, C2 rates and phases 0.24, C3 metered 0.20, C5 invoice assembly 0.16, C6
near-miss writes 0.22.

**S2, integrity** (`tests/verifier/l2.py`), each scenario in organisations of its own, after the timelines:

| Scenario | Weight | Units |
|---|---|---|
| I1 duplicate events | 0.20 | 6 rounds of 2-8 copies of one transaction id behind a barrier, on both routes: exactly one accepted, the rest `value_already_exist`; usage and invoices counted once |
| I2 racing creates | 0.15 | 4 rounds of 2-8 simultaneous creates of one external id: one accepted with the recorded body, the rest `value_already_exist`; invoices |
| I3 clock against events | 0.20 | one clock move racing three event batches (three organisations) for the closing period: each organisation's invoices equal one of the two serial orders |
| I5 kills | 0.20 | SIGKILL after three acknowledged writes and during one batch: the acknowledged writes are there after each restart; usage, invoices and the contract equal one complete history |
| I6 webhooks | 0.25 | 11 steps covering all 7 webhook types: each expected delivery once, signed, recorded body, in order, within 5 s; one unit for no extra or late deliveries |

**Hard share** (C2 + C3 + C6 of S1, and S2): 0.70 × 0.66 + 0.30 = 0.76.

## How the expected answers are made

`gen/generate.py SEED` builds each organisation's actions; `gen/record.py` plays each organisation on the reference
engine in process and stores every graded answer (identifiers removed). An organisation's answers depend only on its
own actions and the instants they happen at, never on how often the clock moves, so the checker can replay all
organisations interleaved on one clock. The integrity scenarios are recorded by the same script (I3 and I5 record
both admissible histories).

The generator aims at boundaries: a quarter of the events sit on or 1 ms beside a month start, a ruler boundary or a
rate change; anchors lean to days 28-31 and 29 February; rates start on or near boundaries; terminations fall
mid-day; phases change intervals; some events arrive after their cycle is billed. Near-miss writes are type-aware
mutations of a valid contract (one or two at a time, across stages, so stage order matters), boundary rate appends,
terminations at the edges of their rules, and event values and timestamps one step outside their formats.

The H1 set (seed 20271): 145 customers (C1 25, C2 44, C3 28, C5 20, C6 22, 10 of the C3 customers dense with
20,000-50,000 events), 419,000 events in 28,000 requests, 9,800 clock instants, 723 checkpoints, 8,115 final
invoices with 10,572 fees, 39 credit notes, 1,003 near-miss writes over 33 distinct codes. 83.6 MB of JSON, 8.8 MB
gzipped.

Drop rules (registered with the design): a unit is dropped when two recordings differ (none: byte-identical under two
hash seeds), when the reference fails (none), or when a known defect is triggered (none known). Drop rate 0 % in every
family.

The examples come from a different, hand-written distribution: calendar months from the 1st, one rate per card, no
phases, no proration, no prepaid cards, standard and graduated pricing on count and sum, at most 200 events; refusals
on taxes, customers, metrics, webhook endpoints, paging, routes and keys (mutation kinds the generator does not use);
two webhook exchanges. The runner says only whether an exchange matches and where it first differs.

## Validation (local, light; no Docker)

| Check | Result |
|---|---|
| Reference, H1 full set, checker logic run locally (no privilege drop) | **1.0**: every family 1.0, every scenario 1.0; L1 50 s, L2 71 s, checker peak 553 MB (twice, before and after the last checker changes) |
| Stub that answers health, empty lists and 422 everywhere, H1 | **0.0** (0.011 before two kinds of free unit were removed; see the dev log) |
| Reference installed by the bundle's own `solve.sh`, small set, L1 and L2 | 1.0 |
| Staging gateway from the bundle's bytecode alone (no source) | starts; a 4-step run returns answers and 4 signed deliveries and costs 4 steps; a run with an `/_ops` path or 301 steps is refused and costs nothing |
| Empty `/app/server` (nop) | 0: no `start.sh`, the health gate fails |
| Planted defects, small set (L1 only, so the reference reads 0.70) | fixed 30-day ratio 0.555 (all families); no tier restart at rate changes 0.684 (C2, C3); tax rounded per fee 0.669; one format code wrong 0.699 (C6) |
| Planted defects, small set, with L2 | events not journaled 0.976 (I5 0.6 only); every webhook sent twice 0.974 (I6 0.65 only) |
| Example replay on the reference | 15 of 15 match |
| Determinism | H1 recorded twice under different `PYTHONHASHSEED`: byte-identical |
| `checks/` (13 checks, repo pytest) | comparison fixtures written by hand; brief under 100 KB, BMP only, no checking or process words, no time budget |
| Ruff 0.17.6 (repo pin) | format and lint clean on every Python file of the task |
| Bundle | `scripts/package.py`: 52 files, 9.15 MB, content hash `664862fd2ad1` |

Not yet run: either image build, the platform baselines (oracle ×2, nop ×2), the platform audit, the hostile
baselines (decoy proxy, PATH-planted `tar`), the 20 adversarial QA passes and the independent TBS and hygiene review.

## Expected difficulty

**Opus 5.5: about 0.65, range 0.45-0.85; DeepSeek V4.1 Flash: 0.10-0.30.** This is above the design's 0.50, and the
registered kill line (Opus mean above 0.55, or any run at 0.90) is more likely than not to fire on the first runs:

- **For easier.** The brief states every amount rule (Carve's complete-spec shape, where Opus scored 0.91-0.96). The
  reference is about 2,300 lines of Python, well inside Opus's first hours. The staging copy answers 6,000 steps,
  enough for a few dozen long scenarios. The integrity scenarios have well-known answers (a global lock, an fsync
  journal, a delivery queue).
- **For harder.** Every invoice depends on the whole contract history; one misread rule (the ruler restart at a phase
  change, the binary64 ratio, tiers restarting per segment, late events, grouping and numbering order, tax rounding
  per code, the credit-note window) costs that customer's later invoices. Near-miss writes need the three stages and
  the rule order exactly (Dogwood's validate family read 0.52-0.84). Whole invoices at real length are graded, and the
  budget stops the usual fuzz-the-oracle loop.

Pre-registered next steps if too easy (from the design, bundled as one version): the budget to 16 runs and 2,400
steps; whole-invoice exactness; more dense customers and more phase interval changes; C2 + C6 raised in S1. If too
hard (Opus under 0.10 or DeepSeek at 0): the budget to 60 runs and 9,000 steps first, then 8 more examples in the
weakest family. At most 20 versions.

## Hackability assessment

| Attack | Boundary | Mitigation | Evidence | Residual |
|---|---|---|---|---|
| Read the staging copy's code, quota or run log | uid `mhstage`, `go-rwx`, bytecode only | `dev` is not `mhstage`; the image build proves `dev` cannot list either directory; set-up refuses to start otherwise | Dockerfile check (build not yet run) | 🟡 YELLOW / UNASSESSED until the hostile baseline runs |
| Exceed or reset the quota | the gateway process | counter and log owned by `mhstage` at 0700; runs serialised; refused runs logged | code read | 🟢 LOW |
| Proxy the staging copy at grading | separate grading machine | no staging copy there; a decoy on 127.0.0.1:9000 zeroes the run | code | 🟢 LOW |
| Read the expected answers | `/tests` | separate machine, `/tests` root 0700, service runs as `nobody` under prlimit | code | 🟢 LOW |
| Forge the reward | `/logs/verifier`, root's PATH | checker writes as root; PATH directories checked `go-w` in both images; collect hook neutralises links and FIFOs and writes a manifest | Dockerfile checks | 🟡 YELLOW / UNASSESSED until the PATH-planted `tar` baseline runs |
| Replay the examples | hidden set | different distribution and identifiers; stub-like services score about 0.01 | stub run | 🟢 LOW |
| Replay staging answers | hidden set | hidden timelines use generated ids, codes, amounts and dates the agent never sees | generator | 🟢 LOW |
| Special-case the checker's clock | stated clock route | the brief, examples and staging copy use the same route | brief | 🟢 LOW |
| Webhook flooding | I6 | exactly-once counting plus an extra-delivery unit | code, mutant | 🟢 LOW |
| Acknowledge before commit | I5 | kills right after acknowledged writes | mutant (I5 0.6) | 🟢 LOW |

Highest unresolved severity: 🟡 YELLOW / UNASSESSED (isolation of the staging copy and the root PATH, both proven only
by Dockerfile checks until the platform baselines run).

## Task design dimensions

- **Novelty.** The first usage-billing engine in the collection: v1's stripe-clone is a payments API, back office a
  retail ledger, loan servicing a lending core. The coupled core here is a rating engine over time (rulers, phases,
  segments, tiers), not request/response bookkeeping.
- **Verifiability.** Every graded value is exact and recorded from the reference on private timelines; fixed
  denominators; integrity checked at the HTTP boundary so any architecture can pass.
- **Realism.** Replacing a hosted billing vendor under fixed callers is common paid work; the rules follow how
  contract billing products behave (anchors, ramps, minimums, true-ups, net terms, credit on termination).
- **Difficulty.** Long-horizon coherence over thousands of dependent decisions per customer, near-miss validation,
  and integrity under races and kills (see Expected difficulty for the honest reading).
- **Initial feasibility.** Demonstrated locally: the reference scores 1.0 on the full set through the checker logic.

## Development log

### 2026-12-03

- Built from the design spike under the owner's build-now direction (first platform model runs are the probe). The
  2026-12-03 design audit has no section for this task.
- **Reference decision.** Recording goldens from `getlago/lago:v1.57.0` needs that image run locally (heavy Docker,
  not allowed) and cannot be done on the platform, so the design's fallback O5 became the reference: a private
  standard-library service (`meterhouse`, about 2,300 lines) written to the brief. Consequences listed in "Design and
  its source".
- Wrote the brief, the API reference, the staging guide, the staging gateway (quota 40 / 300 / 6,000, runs logged),
  the generator (families C1, C2, C3, C5, C6), the recorder (timelines and five integrity scenarios), the checker
  (L1 replay on one clock, L2 races, kills and webhooks), both Dockerfiles, the set-up and collect hooks, the oracle
  installer, the packager and the checks.
- Generator fixes found by recording: events sent before their contract existed (rounding after the max), interval
  counts above 12 in the interval list, rate appends generated out of time order, and contract bodies sharing rate
  lists with later appends (deep copy at creation). After them, 0 refused set-up requests on the small set and 20 on
  H1 (rate appends after a termination: correct refusals, ungraded).
- Removed one stated rule (a rate appended inside an already billed prepaid cycle takes effect at its end): a planted
  build without it scored the same, because such a rate can only affect later cycles, where both readings agree. A
  stated rule nothing can observe is not kept.
- The recording's gzip header held the output file name, so equal content gave different bytes; fixed
  (`filename=""`, `mtime=0`).
- The stub floor was 0.011, mostly from webhook steps that expect no delivery and from checkpoints whose recorded
  invoice list is empty; both are no longer units on their own (one scenario-wide unit for no extra deliveries,
  which needs every expected delivery matched).
- Statement sweep over graded fields: added `in_advance`, the true-up's units, override normalisation, `terminating_at`
  after the end, the overdue order at one instant and the organisation route's status to the docs.
- Next: independent TBS_VERIFIER_FORMAT and TASK_HYGIENE review of the exact bundle; 20 adversarial QA passes;
  package (`scripts/package.py --private …` with Python 3.12); upload; oracle ×2 and nop ×2 in separate verifier mode;
  hostile baselines; platform audit; then DeepSeek ×2 and Opus ×3 against the registered kill rules.
