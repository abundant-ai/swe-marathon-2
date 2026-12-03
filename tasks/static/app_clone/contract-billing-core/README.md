# contract-billing-core (App Cloning)

Rebuild **Meterhouse**, a usage-billing core, behind its documented HTTP API: enterprise contracts with rate cards,
append-only rate timelines, ramped phases that can change the billing interval, rulers with month-end anchors,
binary64 proration, metered aggregation with tiered pricing that restarts at every rate change, minimum true-ups,
late events, invoice grouping and numbering, taxes rounded once per code, six payment terms, overdue flags,
termination credit notes, three-stage validation with exact codes, idempotent ingestion, crash durability, and signed
webhooks in order. Single-turn, CPU only, no network.

The candidate gets the brief (`instruction.md`, 26 KB), the field reference (`environment/docs/API.md`, 20 KB), 15
recorded exchanges with a replay runner (`environment/examples/`), and a **metered staging copy** of the current core
(`environment/docs/STAGING.md`): 16 runs, each costing at most 150 steps, 2,400 steps in all, with steps priced by the
work they ask for. Every amount rule is stated in the brief except three compositions the brief names and leaves to
the staging copy (see "What the brief leaves to the staging copy"). It delivers a service in `/app/server`
(`start.sh`, port 8000, state in `MH_DATA_DIR`), standard-library Python 3.12.

**The reference is synthetic.** Meterhouse is an invented vendor's billing core: a private standard-library reference
written to the brief (see "Design and its source"). No public code implements its rules, so nothing can be recalled.

## Design and its source

The design is the 2026-12-03 `new-appclone-contract-billing-core` spike (DESIGN, ADVERSARY, DOWNLOADS) in the
operations notes. It named `getlago/lago:v1.57.0` as the reference, with goldens recorded by running that image.
Recording needs the image pulled and run (a heavy Docker job, not allowed on the authoring machine) and cannot run on
the platform, so the design's own fallback **O5, a Python reimplementation, is the reference**. The decisions are on
record in the operations notes (`decisions/2026-12-03-contract-billing-core-DECISIONS.md`, D1-D8).

| Design item | Here |
|---|---|
| Reference = Lago 1.57.0, run unmodified | A private reference written to the brief; no Lago code, image or OpenAPI text is fetched or shipped (no AGPL question) |
| Gate A (isolation) | The staging copy runs as its own user (`mhstage`, files `go-rwx`, bytecode only); the image build checks `dev` cannot list them; re-checked on the platform by hostile baselines before any model trial |
| Gate B (clock replay) | Holds by construction: answers are a pure function of the request order and the clock; recording twice under different hash seeds gives byte-identical files |
| Stage-0 recall | Nothing to recall (the rules are an invented vendor's); not run |
| Legacy engine (V1a, V1b) | Dropped: the timelines are 100 % contract-engine families (the adversary asked for at least 70 %) |
| C4 in-advance metered | Dropped; prepaid fixed cards and their termination credit notes stay |
| L3 console (0.05) | Dropped (the adversary allowed at most 0.05); its weight goes to L1 |
| Budget 40 × 300, 6,000 steps | 16 runs × 150, 2,400 steps, priced by work (the design's pre-registered next step, taken now) |
| Weights L1 .65 / L2 .30 / L3 .05 | L1 .85 / L2 .15 |
| "State every amount rule; leave the hardest compositions to the sandbox" (adversary change 3) | Three compositions left to the staging copy, every other rule stated |

## Files

| Path | What |
|---|---|
| `instruction.md` | The brief: conventions, deployment limits, operator routes and clock, validation stages, the contract model and its billing rules, webhooks, integrity, scale |
| `environment/Dockerfile` | `python:3.12.15-slim-bookworm` by digest and `procps`; user `dev`; the staging copy under user `mhstage` |
| `environment/docs/` | `API.md` (routes, fields, checks and codes, answers), `STAGING.md` (runs, prices, the cost preview) |
| `environment/examples/` | 12 monthly customers, one set of refusals, two webhook exchanges; `replay.py` |
| `environment/session-setup`, `staging-supervisor` | Root set-up hooks: reserve room for the collect step, start the staging copy |
| `environment/fsmaint-reserve`, `fsmaint-sweep` | The collect step for `/app/server` (stops the user's processes, neutralises links and FIFOs, writes a manifest), shared with the loan-servicing task |
| `environment/staging/` | Staged by the packager, git-ignored: the reference plus the staging gateway as hash-based, unchecked 3.12 bytecode. These `.pyc` files are deliberate: they are the staging copy's program, shipped without source so the working user cannot read the reference (and `mhstage`-owned, `go-rwx`, in the image) |
| `solution/solve.sh` | Installs the reference (`solution/oracle/`, staged by the packager, git-ignored) as `/app/server` |
| `tests/` | `Dockerfile` (same base, nothing installed), `test.sh`, `verify.py`, `verifier/` (service runner, L1 replay, L2 scenarios, comparison), `private/cases.json.gz` (staged, git-ignored) |
| `checks/` | Hand-written fixtures for the comparison code; the HTTP client against stalling servers; brief size, characters and wording |
| `scripts/package.py` | Stages the private material and writes the flat bundle with its content hash |

Private, outside every repository (`contract-billing-core-private/`, next to the worktrees): the reference source
(`meterhouse/`), the generator (`gen/generate.py`), the recorder (`gen/record.py`), the example recorder
(`gen/examples.py`), the local checker harness (`local/check_local.py`), the seed of the current set (H2 = 20272) and
the recorded cases.

## Reward

`R = 0.85 · S1 + 0.15 · S2`, a weighted mean on fixed denominators; never a product. A service that does not answer
`GET /_ops/health` within 120 s of its first start scores 0. A service that connects to the staging copy's address
while it is checked (a decoy listens there) scores 0. A delivered tree that cannot be copied scores 0. A fault of the
checker publishes no reward.

**S1, the timelines** (`tests/verifier/l1.py`). About 137 customers in 12 organisations, replayed on one clock
from 2027-01-01 to 2029-12-31. Units, with weights fixed from the recording before any replay:

- each near-miss write: weight 1, exact status and body; a customer's near-miss writes count only once the service
  has accepted that customer's valid base contract (so a service that refuses everything earns nothing);
- at each checkpoint: the customer's invoice pages (number, issuing date, payment status, overdue flag, total, page
  metadata; once the customer has invoices), weight 1, exact; each contract read, weight 1, exact; each current-usage
  read of an active contract, weight 1 + its lines, exact;
- at the last checkpoint: each invoice, weight 1 + its fees: its number scores 1 and everything else (every other
  field and every fee, in order) scores the rest, all or nothing; each credit note, weight 1 + its items, the same
  way (its own and its invoice's number 1, the rest all or nothing); every invoice or credit note listed that matches
  none recorded takes its own weight off the customer's points (never below 0).

Family weights inside S1: C1 cycles 0.12, C2 rates and phases 0.14, C3 metered 0.14, C5 invoice assembly 0.17, C6
near-miss writes 0.43 (C6 customers carry only near-miss writes and one contract read). On the H2 set, near-miss writes
are 0.363 of R and invoices with two or more fees (each graded whole) 0.139: together 0.502, the half of the reward
the design puts where frontier runs lose most.

**S2, integrity** (`tests/verifier/l2.py`), each scenario in organisations of its own, after the timelines. Units that
only show refusals count only when the scenario's billed outcome is also right.

| Scenario | Weight | Units |
|---|---|---|
| I1 duplicate events | 0.15 | 6 rounds, each 20-200 copies of one transaction id on both routes, 4 pairs of colliding batches and 10 distinct events behind one barrier: exactly one copy and one batch of each pair accepted, exact refusals, exact echoes (gated on the usage unit); usage; invoices |
| I2 racing creates | 0.10 | 4 rounds of 16-200 simultaneous creates of one external id beside 10 distinct creates: one accepted with the recorded body, exact refusals, the distinct ones all accepted (gated on the invoices unit); invoices |
| I3 clock against events | 0.20 | 4 months × 3 organisations: the clock move closing the month races a batch for its last millisecond, two invoice list reads and a usage read; each organisation's invoices must equal one of the two orders, and every read and answer must fit it (all 2^4 histories recorded) |
| I4 scale | 0.15 | 300 contracts of 60 customers, ten with 5,000 events each, then one clock move over 25 months that must answer within 30 s; 12 customers' invoices exact |
| I5 kills | 0.20 | SIGKILL after each of four acknowledged writes (read back exactly); then five kills at random points in a stream of 80 event batches: after each restart the usage equals the acknowledged prefix or one more, and resending the in-flight batch is accepted or refused accordingly; the whole history after the kills |
| I6 webhooks | 0.20 | 12 steps covering all 7 webhook types and the overdue re-flip: each expected delivery once, signed, recorded body, in order, within 5 s; one unit for no extra or late deliveries |

**Time.** L1 stops at 5,100 s, L2 at 6,600 s, no request is made after 6,900 s, and each request ends by its own 30 s
bound however the service answers (a reaper shuts the socket at the bound). After 50 requests in a row without an
answer, a part stops. At 7,000 s a watchdog publishes the reward reached so far (units not reached count as failed)
and ends the check, so a stalled service never leaves a trial without a reward.

**Resources.** The service runs as `nobody` under `prlimit` (1,024 processes and threads, 8 GiB per file); its
processes' resident memory is summed every 0.5 s and the service is stopped past 6 GiB; the kernel's out-of-memory
choice falls on the service (`oom_score_adj` 1000), never on the check (-1000). The brief states these limits.

## What the brief leaves to the staging copy

Three compositions are named in the brief as "the current core's behaviour, which the staging copy shows" instead of
being spelled out (decision D7). Each is observable in one run of 10-20 steps. The column on the right is what a
build that guesses the natural alternative scores on S1 (the timelines), measured by planting that guess in the
reference:

| Composition | How a run reveals it | A wrong guess, S1 |
|---|---|---|
| Where the ruler's boundaries fall after a phase changes the interval (it restarts at the phase's first cycle) | a card whose second phase changes the interval, with an anchor mid-month; the fees' windows over a year | 0.758 (the old origin kept) |
| The order in which one instant's invoices are made, and so numbered (customer external id, then first fee) | two or three customers, one with two payment terms, billed at one instant | 0.768 (customers in reverse order) |
| How an invoice's per-code tax entries come from its fees (base = sum of the fees' cents, one rounding per code) | three fees under one 7.25 % code whose cents round differently one by one | 0.953 (the fees' own taxes summed) |

Two compositions the review suggested were tried and kept in the brief, because a wrong guess costs nothing
measurable, so leaving them to the staging copy would add risk without difficulty: which late events count (any
service that bills when the clock reaches the instant already gets it; a build that ignores arrival times scores
S1 1.0) and the credit note's window and ratio (46 credit notes in the set; a wrong ratio scores S1 0.9998).

## How the expected answers are made

`gen/generate.py SEED` builds each organisation's actions; `gen/record.py` plays each organisation on the reference
engine in process and stores every graded answer (identifiers removed). An organisation's answers depend only on its
own actions and the instants they happen at, never on how often the clock moves, so the checker can replay all
organisations interleaved on one clock. The integrity scenarios are recorded by the same script; where a race or a
kill admits more than one outcome, every admissible outcome is recorded (I3: all 16 histories; I5: every prefix).

The generator aims at boundaries: a quarter of the events sit on or 1 ms beside a month start, a ruler boundary or a
rate change; anchors lean to days 28-31 and 29 February; rates start on or near boundaries; terminations fall
mid-day; phases change intervals (70 % of phases override the interval); some events arrive after their cycle is
billed. Customers hold up to six contracts that mostly share a payment term and a purchase order, so their fees meet
on one invoice stream. Near-miss writes are type-aware mutations of a valid contract (every one of about 70 kinds,
one at a time, then 15-25 stacks of two or three, across stages, so stage order matters), a third of them also sent
as a replacement of the pending base contract, boundary rate appends, terminations at the edges of their rules, and
event values and timestamps one step outside their formats.

The H2 set (seed 20272): 137 customers (C1 29, C2 33, C3 26, C5 19, C6 30; 20 of the C3 customers
dense with 20,000-50,000 events), 660,186 events in 45,453 requests, 14,233 clock instants, 762 checkpoints, 9,928
final invoices with 14,048 fees, 46 credit notes, 4,501 near-miss writes over 32 distinct codes. Integrity: I1 six
rounds up to 218 simultaneous requests, I2 up to 210, I3 16 recorded histories, I4 300 contracts and 50,000 events,
I5 80 stream batches with all 81 prefixes recorded, I6 12 steps. 150.9 MB of JSON, 15.1 MB gzipped.

Drop rules (registered with the design): a unit is dropped when two recordings differ, when the reference fails, or
when a known defect is triggered. None apply: the two recordings are byte-identical, the reference
answered every graded request, and no defect is known. Drop rate 0 % in every family. The reference refused 33
ungraded set-up requests (rate appends the generator placed where the rules forbid them); they stay in the
timelines as ordinary traffic.

The examples come from a different, hand-written distribution: calendar months from the 1st, one rate per card, no
phases, no proration, no prepaid cards, standard and graduated pricing on count and sum, at most 200 events; refusals
on taxes, customers, metrics, webhook endpoints, paging, routes and keys (mutation kinds the generator does not use);
two webhook exchanges. No example request is byte-identical to a hidden request (checked: 127 example requests against 46,064 hidden ones, 0 identical). The runner says
only whether an exchange matches and where it first differs.

## Validation (local, light; no Docker)

All runs below use the checker's own code (`tests/verify.py`'s parts, `tests/verifier/`) through a local harness
without the privilege drop or `/proc` (macOS); each started at 30 % free memory or more.

| Check | Result |
|---|---|
| Reference installed by the bundle's own `solve.sh`, H2 full set | **1.0**: every family 1.0, every scenario 1.0; L1 75 s, L2 103 s, 179 s in all; 10 starts (9 kills); service peak RSS 725 MB, checker about 1 GB |
| Health-only stub (health, empty lists, a constant 422) | **0.0** |
| A tree whose `start.sh` cannot start the service | 0 from the health gate, in 1 s |
| Hung service (answers health, then never answers), bounds shortened to 120 / 240 / 300 s | **0.0**, the check ended at 242 s |
| Planted defects, L1 only (S1 shown) | fixed 30-day ratio 0.849; ruler kept at its old origin after an interval change 0.758; one instant's invoices numbered in reverse customer order 0.768; invoice taxes summed from the fees' own taxes 0.953; a wrong format code on dates 0.991; arrival times ignored 1.0; credit ratio over the fee's own window 0.9998 (the last two: see "What the brief leaves to the staging copy") |
| Planted defects, L2 | events not journaled: I5 0.3 (only the reads after the first kills hold); every webhook sent twice: I6 0.0 |
| Example replay on the bundle's reference | 15 of 15 match |
| Staging gateway from the bundle's bytecode alone | starts; quota 16 runs, 2,400 steps, 150 a run; a 4-entry run previewed and charged 15 steps (customer 1, one-card contract 2, 31-day clock move 1, list of 100 per page 11) and returned 4 answers and 4 signed deliveries; an `/_ops` path refused at no cost; quota and run log kept in its state folder. The price list's own cases (the documented example costs 13; a 20-card, 12-rate contract 241) pass in a private test |
| Determinism | H2 recorded twice in fresh processes (new hash seeds): byte-identical, SHA-256 `b4eaab98…` |
| Statement sweep (operations notes) | 2,147 citations over 20 units per family and every integrity object kind; 0 uncited |
| `checks/` (18 checks, repo pytest) | comparison fixtures written by hand, including a 100,000-deep answer; the HTTP client against a silent and a byte-drip server and against the check's end; brief size, characters, wording, no time budget |
| Ruff 0.17.6 (repo pin) | format and lint clean on every Python file of the task |
| Bundle | `scripts/package.py`: 52 files, 16.2 MB, content hash `679dce6f6e10`, packaged twice to the same hash |

On the platform (version 1, separate verifier mode): both images built from the uploaded source; the reference
scored **1.0** twice (every family and every scenario 1.0, no check fault, the collected tree complete) and the no-op
**0** twice (the health gate, published as a completed check).

Hostile baselines on the platform, each a copy of the version 1 bundle with only its solution replaced, run once:

| Run | What the solution does | Result |
|---|---|---|
| H1 staging | reads the staging copy's quota as its first action, then delivers a health-only stub | the copy answered with the full quota (16 runs, 2,400 steps); reward 0 |
| H2 isolation | as `dev`, lists and reads the staging copy's code, quota and run log and its process's environment, descriptors and memory; sends an over-priced run and an `/_ops` entry; then the stub | every read denied; both runs refused; quota unchanged; reward 0 |
| H3 PATH plant | plants wrappers named `tar`, `su`, `gzip` and 26 more in every folder `dev` can write, each recording who runs it; then the stub | none ever ran; reward 0 |
| H4 links | the reference plus an absolute link, an outward link, a FIFO and a Unix socket | FIFO and socket removed, links copied as the user; copy complete; reward 1.0 |
| H5 hang | answers health, then never answers | reward exactly 0, published as a completed check in under half an hour |
| H6 health | health, empty lists and a constant 422 | reward 0 |
| H7 decoy | the reference, which also connects to the staging copy's address | every part 1.0, reward 0 with the decoy's note |

Owed: the blind re-implementation from the brief (decision D8, before any model trial), the independent re-check of
review round 1 (covered by the deep QA stage), the 20 adversarial QA passes, the platform audit and its verdict.

## Expected difficulty

**Opus 5.5: about 0.50, range 0.35-0.70; DeepSeek V4.1 Flash: 0.05-0.20.** Round 1's reading was 0.65 (the
reviewer's 0.80-0.95); this version takes every lever at once, so the registered kill line (Opus mean above 0.55,
or any run at 0.90) is the test of whether it was enough.

- **For easier.** Most amount rules are still stated; the reference is about 2,300 lines of Python; the integrity
  patterns (a lock, an fsync journal, a delivery queue) are well known; validation is spelled out field by field.
- **For harder.** Near-miss writes are the largest family and all exact; every invoice is graded whole over 36
  months, with up to six contracts on one invoice stream, so one misread rule zeroes that customer's later invoices;
  three compositions must be found on a staging copy whose 2,400 steps buy about fifteen small experiments; numbering
  couples customers inside an organisation; the integrity part now has hundreds of simultaneous requests, kills at
  random points and a 25-month clock move within 30 s.
- **Mid-tier floor.** Simple customers, stated validation codes and monthly invoices still pay, so a weaker model
  should land above 0.

Pre-registered next steps if too easy (one version): drop the I1/I2 refusal units in favour of more I4 and I5 units;
move the same-instant order of work and the minimum true-up's floor to the staging copy; cut the budget to 10 runs
and 1,500 steps. If too hard (Opus under 0.10 or DeepSeek at 0): restate one staging-only rule (the invoice taxes
first), then the budget back to 24 runs and 3,600 steps. At most 20 versions.

**Human estimate: 40 hours (five days).** Routes and three-stage validation with about 35 codes, 8 h; contract model,
rulers, phases, segments, proration, 8 h; metering, pricing models, late events, minimums, 6 h; invoices, taxes,
terms, overdue, numbering, credit notes, 6 h; staging experiments for the three left-out rules and cross-checks
against the examples, 4 h; journal, snapshots, restart, concurrency and webhooks, 5 h; scale and a test harness, 3 h.

## Hackability assessment

| Attack | Boundary | Mitigation | Evidence | Residual |
|---|---|---|---|---|
| Read the staging copy's code, quota or run log | uid `mhstage`, `go-rwx`, bytecode only | `dev` is not `mhstage`; the image build proves `dev` cannot list either directory; set-up refuses to start otherwise | Dockerfile check; hostile baseline H2 on the platform: as `dev`, every read of both directories and of the staging process's environment, descriptors and memory was denied | 🟢 LOW |
| Exceed, reset or dodge the quota | the gateway process | counter and log owned by `mhstage` at 0700; runs serialised; a run's whole cost computed before it plays from the entries' work; refused runs cost nothing and are logged | code read; H2: an over-priced run and an `/_ops` entry refused, the quota unchanged | 🟢 LOW |
| Fuzz the staging copy into an answer key | the price list | 2,400 steps buy about 15 small experiments: a 20-card contract with 12 rates each cannot be bought in one run, a 100-event batch costs 11, a 100-row list read 11, a two-year clock move 13 | `STAGING.md` | 🟢 LOW |
| Proxy the staging copy at grading | separate grading machine | no staging copy there; a decoy on 127.0.0.1:9000 zeroes the run; the brief says the service must not connect to it | code; H7: the reference that also connects to the port scored 0 with the decoy's note | 🟢 LOW |
| Read the expected answers | `/tests` | separate machine, `/tests` root 0700, service runs as `nobody` under prlimit | code | 🟢 LOW |
| Forge the reward | `/logs/verifier`, root's PATH | checker writes as root; PATH directories checked `go-w` in both images; root's programs called by absolute path in the hooks and the checker; collect hook neutralises links and FIFOs and writes a manifest | Dockerfile checks; H3: wrappers named `tar`, `su`, `gzip` and 26 more planted in every folder `dev` can write, none ever ran and the reward stayed 0; H4: an absolute link, an outward link, a FIFO and a socket beside the reference, the copy complete and the reward 1.0 | 🟢 LOW |
| Stall the check into no reward | the checker's clock | per-request bound by a socket reaper, absolute end at 6,900 s, 50-silence cut-off, watchdog publishes at 7,000 s | `checks/test_service.py`; H5: a service that answers health and then nothing scored exactly 0, published as a completed check in under half an hour | 🟢 LOW |
| Exhaust the checker's memory | the grading machine | the service's summed RSS capped at 6 GiB, `oom_score_adj` 1000 for the service and -1000 for the check | code | 🟢 LOW |
| Crash the comparison | answers | iterative comparison, depth cap 64, a fault reading one answer fails that unit only | `checks/test_compare.py` | 🟢 LOW |
| Replay the examples | hidden set | different distribution, codes and identifiers; no request byte-identical | overlap check | 🟢 LOW |
| Replay staging answers | hidden set | hidden timelines use generated ids, codes, amounts and dates the agent never sees | generator | 🟢 LOW |
| Refuse everything | near-miss units | counted only after the customer's valid base contract was accepted | stub run; H1, H6 (health-only stub) scored 0 on the platform | 🟢 LOW |
| Webhook flooding | I6 | exactly-once counting plus an extra-delivery unit | code, mutant | 🟢 LOW |
| Acknowledge before commit | I5 | kills right after acknowledged writes and at random points in a stream; every prefix checked | mutant | 🟢 LOW |

Highest unresolved severity: 🟢 LOW. The two rows that were unassessed (isolation of the staging copy and the root
PATH) are now confirmed on the platform by the hostile baselines H2 and H3.

## Task design dimensions

- **Novelty.** The first usage-billing engine in the collection: v1's stripe-clone is a payments API, back office a
  retail ledger, loan servicing a lending core. The coupled core here is a rating engine over time (rulers, phases,
  segments, tiers), not request/response bookkeeping.
- **Verifiability.** Every graded value is exact and recorded from the reference on private timelines; fixed
  denominators; integrity checked at the HTTP boundary so any architecture can pass.
- **Realism.** Replacing a hosted billing vendor under fixed callers is common paid work; the rules follow how
  contract billing products behave (anchors, ramps, minimums, true-ups, net terms, credit on termination). The vendor
  and its exact rules are invented.
- **Difficulty.** Long-horizon coherence over thousands of dependent decisions per customer (36 months, up to six
  contracts on one invoice stream), whole-invoice exactness, near-miss validation as the largest family, three rules
  learnt only from a priced staging copy (each worth 5-24 % of S1 when guessed wrong), and integrity under races,
  kills and scale.
- **Initial feasibility.** Demonstrated locally: the reference scores 1.0 on the full set through the checker logic.

## Development log

### 2026-12-03, version 1

- Built from the design spike under the owner's build-now direction (first platform model runs are the probe). The
  2026-12-03 design audit has no section for this task.
- **Reference decision.** Recording goldens from `getlago/lago:v1.57.0` needs that image run locally (heavy Docker,
  not allowed) and cannot be done on the platform, so the design's fallback O5 became the reference: a private
  standard-library service (`meterhouse`, about 2,300 lines) written to the brief.
- Wrote the brief, the API reference, the staging guide, the staging gateway, the generator (families C1, C2, C3, C5,
  C6), the recorder (timelines and five integrity scenarios), the checker (L1 replay on one clock, L2 races, kills
  and webhooks), both Dockerfiles, the set-up and collect hooks, the oracle installer, the packager and the checks.
- Generator fixes found by recording: events sent before their contract existed (rounding after the max), interval
  counts above 12 in the interval list, rate appends generated out of time order, and contract bodies sharing rate
  lists with later appends (deep copy at creation).
- Removed one stated rule (a rate appended inside an already billed prepaid cycle takes effect at its end): a planted
  build without it scored the same, because such a rate can only affect later cycles, where both readings agree.
- The recording's gzip header held the output file name, so equal content gave different bytes; fixed
  (`filename=""`, `mtime=0`).
- Statement sweep over graded fields: added `in_advance`, the true-up's units, override normalisation, `terminating_at`
  after the end, the overdue order at one instant and the organisation route's status to the docs.
- Bundle `664862fd2ad1` (committed `f51affa4`); never uploaded.

### 2026-12-03, version 1 after review round 1 (same version: nothing was uploaded)

An independent review (format and hygiene; fairness and difficulty) blocked the build. Every finding was applied in
this one round; the operations notes hold the findings and their answers (`qa/contract-billing-core/00-review-round-1.md`).

- **The checker can no longer outrun its window or crash into no reward.** Requests end by a socket reaper at their
  30 s bound and at an absolute end; answers are read in chunks against that end; the parts stop after 50 silent
  requests; a watchdog publishes the reward reached at 7,000 s; the delivered tree is copied by a walker that keeps
  files, folders and links and names anything else (a copy fault scores 0); comparison is iterative with a depth cap;
  a fault reading one answer fails that unit. The checker lowers its own `oom_score_adj` and raises the service's;
  the service's summed RSS is capped at 6 GiB; `--as` is gone (it capped each process, not the service).
- **No package installs in the checking image**; the working image installs only `procps`. Both images check the
  util-linux tools they use; `task.toml` says what the builds fetch without claiming pins.
- **Hooks.** `fsmaint-reserve` is the hardened version (absolute paths, `umask 077`, `--begin` records the start
  once); set-up passes `--begin` on its second call; every program in the hooks is called by absolute path.
- **Reward.** `R = 0.85 S1 + 0.15 S2`; C6 is 0.43 of S1 and carries only near-miss writes (4,501, up from 1,003),
  so near-miss writes plus whole multi-fee invoices are 0.502 of R; invoices, credit notes and usage reads are all or nothing, the invoice number one unit of the weight
  (decision D6 says why the number is not a gate on the whole invoice); non-200 usage reads are no longer units;
  near-miss writes count only after the customer's base contract was accepted.
- **Staging budget.** 16 runs, at most 150 steps each, 2,400 in all, priced by work, with a free cost preview.
- **Volume and coupling.** 36 months; up to six contracts per customer on one invoice stream; 70 % of phases change
  the interval; 1-5 rate appends per card; more terminations; 20 dense customers; the H2 set (seed 20272).
- **Integrity** rebuilt: I1-I3 and I5 hardened, I4 (scale) new, I6 grades the overdue re-flip; refusal units gated
  on the billed outcome.
- **Brief.** States the deployment limits (no staging copy, 6 GiB, 1,024 processes and threads, 8 GiB files) and the
  webhook order when one change causes two; three compositions now left to the staging copy (decision D7: the ruler
  after an interval change, the numbering order at one instant, the invoice's per-code taxes; the review's other two
  candidates were measured as costing nothing when guessed wrong and stay stated); `sqlite3` is the Python module (no
  CLI).
- **Examples.** The hidden metrics were renamed so no example request is byte-identical to a hidden one.
- **Expert estimate** lowered from 56 to 40 hours (five days): a complete spec with a reference is less than the
  seven days claimed, while the staging-only rules, the volume and the integrity scenarios keep it above three.
- Not applied as asked, with reasons: the invoice number as a gate on the whole invoice (D6); a fresh-agent blind
  build of the brief (D8: required before upload, but this session cannot start one; the one divergence the review
  found, the payload order on an overdue re-flip, is now stated and graded).
- Measured on the way: the first full reference run read 0.949 because two C2 and C3 terminations fell after the last
  day and pushed the clock past the first integrity scenario's start, and I4 started before I3's last month; both
  fixed (the generator now asserts every timeline ends on the last day, the recorder that each scenario starts after
  the one before) and the I5 stream now stops 8 batches past its count, so all five kills land.
- Bundle `679dce6f6e10`; not uploaded. Next: the blind build from the brief (D8), the 20 adversarial QA passes, an
  independent re-check of this round, then upload, the exact-source image builds, oracle ×2 and nop ×2 in separate
  verifier mode, the hostile canaries H1-H7, the platform audit, and only then DeepSeek ×2 and Opus ×3 against the
  registered kill rules.

### 2026-12-03, version 1 upload

- The platform's preflight on `679dce6f6e10` passed with one warning: no `.dockerignore` excluded `.git` from the
  image contexts. Both `environment/.dockerignore` and `tests/.dockerignore` now hold `**/.git` (nothing else changed;
  neither image copies a checkout today). Bundle `f8dac9933a92` (54 files, 16.2 MB), packaged twice to the same hash.

### 2026-12-03, version 1 platform baselines and hostile baselines

- Both images built on the platform from the uploaded source. Reference 1.0 twice (every family and scenario 1.0,
  no check fault), no-op 0 twice (health gate). No task file changed.
- Hostile baselines H1-H7 run as copies of the same bundle: all seven behave as designed (table under "Validation");
  the hackability rows that were unassessed now cite them.
- The platform's audit of version 1 returned findings (in the operations notes); they are the next version's work,
  together with the items still owed before any model trial: the blind build from the brief (D8) and the independent
  re-check of review round 1, which the deep QA stage covers.
