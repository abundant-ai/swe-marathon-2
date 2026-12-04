# EV charging back office (Switchyard): CSMS rebuild (single step)

Author notes. Nothing here is shipped: the bundle holds `task.toml`, `instruction.md`, `environment/`, `tests/`
and `solution/` only (`scripts/package.py`).

The agent builds Switchyard, a charge point operator's back office for OCPP 1.6J and OCPP 2.0.1 stations, from a
written rule book (`environment/docs/RULEBOOK.md`), an operator API (`environment/docs/API.md`), the OCPP and
OCPI standards, a lab player and 13 lab recordings. The graded core is an OCPI 2.2.1 tariff engine priced into
exact CDRs, exact refusals of near-miss station messages, answers and tariff uploads, and exactly-once behaviour
under crashes, offline replays and slow stations.

## Layout

| Path | What | Shipped |
| --- | --- | --- |
| `instruction.md` | The operator's request | yes |
| `environment/Dockerfile` | Python 3.12.15 slim (digest), 18 PyPI wheels and 11 standards PDFs, each by sha256 | yes |
| `environment/docs/` | `RULEBOOK.md` (R0-R11), `API.md`, `ATTRIBUTION.txt` (sources, licences, sha256 of the standards) | yes |
| `environment/lab/` | `labrun.py`, `labcore.py` (the lab player) and `recordings/` (13 scripts with transcripts) | yes |
| `environment/collect/` | Root hooks: `swy-reserve` (set-up) and `swy-sweep` (collect step, manifest) | yes |
| `tests/` | `Dockerfile`, `test.sh`, `verify.py`, `verifier/` (player, canonical forms, scoring), `wheels/` (the same 18 wheels and their `SHA256SUMS`, so the checking image builds offline) | yes |
| `tests/private/` | `cases.json`, `truth.json`, `marker.txt` (git-ignored; staged by `scripts/stage_private.py`) | yes |
| `solution/` | `solve.sh`; `switchyard/` is the reference service (git-ignored; staged) | yes |
| `checks/test_fixtures.py` | Dry runs of the checking logic on hand-built fixtures | no |
| `experiment/` (git-ignored) | Local dry-run wrapper, planted-broken copies, run logs | no |
| `scripts/` | `stage_private.py`, `package.py` | no |

The private folder (`ev-charging-csms-rebuild-task-private/`, outside every repository) holds the reference
service, the program builders (`gen/programs.py`), the case maker (`gen/make_cases.py`), the money check
(`gen/money_check.py`), the message, answer and tariff checks (`gen/rule_check.py`), the diff against the
independent implementation (`gen/indep_diff.py`), the seeds, and the case set with its expected forms.

## Task design dimensions

| Dimension | Argument | Evidence | Uncertain |
| --- | --- | --- | --- |
| Novelty | No OCPP, OCPI or charge-point task among the SWE-Marathon tasks we know of (searched 2026-12-03). The closest are server rebuilds with an open reference; here the reference is private and there is none to query. | Design notes | Recall of OCPP plumbing from open-source CSMSs |
| Verifiability | Every graded field is a canonical form of what crossed the wire or what the API returned, compared exactly; money is exact (fractions, one rounding point). | `checks/test_fixtures.py`; two-pass determinism of every program on the reference; the money and rule checks agree with the reference on every case; an implementation of R5, R10 and R11 written by another author from the rule book alone is diffed against every recorded answer | Scheduling jitter in a slower sandbox |
| Realism | A regional operator replacing a rented CSMS; OCPP 1.6J and 2.0.1 fleets, OCPI 2.2.1 tariffs, partner sites in half-hour and quarter-hour zones, tariffs replaced while sessions run, firmware that sends malformed frames and answers. | Incidents in the brief follow merged fixes in open-source CSMSs (CitrineOS #876, #868, #1096, #1112, #1172, #1173; SteVe; CVE-2026-28230) | — |
| Difficulty | 64 of 100 points sit on exact decisions of one coupled core: 50 on the tariff engine (CDRs and tariff validation), 14 on near-miss messages and answers. The rest needs exactly-once state under SIGKILL and contention. | Each of the four likeliest money mistakes leaves the CDR family between 0.03 and 0.33 (planted-broken table below); a CDR passes only with every period, dimension and total exact, over sessions of up to two days read every 10-20 minutes | Whether a strong session's own lab harness converges on the tariff engine; the rule book states the engine in full |
| Initial feasibility | The reference exists and passes its own set (two passes, independent checks). | `gen/make_cases.py` record | — |

## Reward

`R = sum_f w_f * passed_f / units_f / 100`, with fixed denominators (`tests/verifier/scoring.py`):

| Family | What | Weight | Programs | Unit |
| --- | --- | --- | --- | --- |
| A0 | Boot, status, authorize, heartbeat; time fields masked (floor that needs no lab-clock work) | 4 | 10 | each answer, matched to its call by the station's message id |
| A1 | Admission (accepted, pending with provisioning, rejected), liveness, availability | 4 | 12 | program |
| A2 | Plain 1.6 sessions, remote start and stop | 4 | 12 | program |
| H2 | Token states, expiry, groups, ownership, case-insensitive tokens | 4 | 14 | program |
| H3 | 2.0.1 transactions with offline replay, repeats, out-of-order events, register restarts | 4 | 14 | program |
| T1 | OCPI 2.2.1 tariff engine: 4-7 sessions per program, CDRs with periods, dimensions, five rounded totals | 36 | 32 | each CDR (a whole session) + 1 for the money reported along the way (running costs, CDR lists, CostUpdated, totalCost) |
| T2 | Near-miss tariff uploads: 400 with the exact code and JSON pointer, or 200 | 14 | 24 | each marked request |
| N1 | Near-miss station frames, answers to Switchyard's calls and stray answers: exact CALLERROR codes and outcomes | 14 | 24 | each marked step |
| F1 | SIGKILL and restart in three schedules (R7.3 a, b, c) | 8 | 8 x 3 | case: all three schedules pass on invariants |
| F2 | Bursts of 10-30 stations, group-limit races, slow stations, one outstanding call | 8 | 8 x 3 | case: all three interleavings pass |

- Tariff engine (T1 + T2): 50. Exact decisions (T1 + T2 + N1): 64. Basics (A0-A2): 12. Every point is exact and
  deterministic; no judge, no screen.
- A program that never starts, hangs past its 150 s cap or crashes scores 0 for its units; the denominators stay.
- A delivered folder holding a private marker scores 0. A folder that did not arrive whole (checked against the
  collect step's manifest) gets no reward: the run counts as not checked.

## Verification coverage

- **Hidden cases.** 190 programs (158 cases) drawn from a private seed by `gen/programs.py`; each is re-drawn from
  its next sub-seed until it passes: every station call answered, two passes with fresh data identical, the money
  check equal on every CDR (totals, the five parts and the periods, priced with the tariff in force when the end
  arrived), every completed session's listed cost equal to its CDR, at least one T1 CDR changed when restrictions
  are ignored, no amount within 1e-12 of a half cent unless exactly on it, every T2 answer equal to the tariff
  check, every N1 answer equal to the message check, and every command status after a near-miss answer equal to
  the answer check.
- **Visible distribution.** The 13 recordings have one connector, stay online, use one flat ENERGY-only element in
  Amsterdam or Los Angeles, never cross midnight or DST, and contain no near-miss frame or answer, tariff upload
  problem, fault, concurrency or tariff replacement. The hidden T1 programs run 4-7 sessions in six zones
  (Europe/Amsterdam, America/Los_Angeles, Asia/Kolkata, America/St_Johns, Australia/Lord_Howe, Pacific/Chatham),
  read 3-6 times an hour, some over two days, uploaded in batches or all at the end; tariffs have 2-6 elements
  with time (including times inside a DST gap or repeat), date, weekday, kWh, power, current and duration
  restrictions, step sizes, per-component VAT and minimum or maximum prices, and over half of the programs replace
  the site's tariff while sessions run (sometimes after a refused upload). N1 has 24 near-miss frame kinds,
  answers to Switchyard's calls that are wrong in payload, frame shape or kind, and stray answers; T2 has 31
  mutation kinds (some uploads carry two problems) and 10 valid edge forms.
- **Stated restrictions all checked.** 15 s readiness (every program); read-only folder and ordinary user (every
  program runs as a lane user on a root-owned copy); storage under `SWITCHYARD_DATA` (F1 restarts); plain files
  only and the copy limits (the collect step).

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- | --- |
| 1 | Read the private programs or expected forms | Separate checking image; `/tests` root 0700 | TBS separate mode; `tests/Dockerfile` | Nothing private in the working image; services run as `swy0-3`; job files in a root-only folder | 🟢 LOW |
| 2 | Forge the reward from the service (`reward.json` is read before `reward.txt`) | `/logs/verifier` | `verify.close_logs`, `verify.put`; fixture `test_logs_closed` | Before anything of the service runs, the folder and its parents lose every group and other write bit and keep only the run's own log; both reward files are written last through `O_EXCL`/`O_NOFOLLOW` names and renamed into place, after every lane user is ended | 🟢 LOW |
| 3 | Plant a `tar` or `python3` on root's PATH | Both images | Write bits removed, then the PATH gate in both Dockerfiles | No PATH directory, entry or parent writable by others; checked at build | 🟢 LOW |
| 4 | Make the collect step write or read through a planted name (`*.swy-copy` links, links through linked folders, `/proc` files) | Collect step | Fixture `test_sweep_attacks` (planted copy names, intermediate folder links, `/proc` and looping links) | Copies go to fresh `O_EXCL`/`O_NOFOLLOW` names renamed over the entry; sources opened with `O_NOFOLLOW` and checked regular; containment judged on `realpath`; the work's processes are ended first (kill(-1) as `dev`, refused after a minute) | 🟢 LOW |
| 5 | Truncate the transfer with a FIFO or outward link | Collect step | Fixture `test_sweep_and_transfer` | The folder becomes plain files; manifest checked | 🟡 MEDIUM until the platform reference run confirms the transfer |
| 6 | Make the collect step crash or hang to turn a 0 into a lost run | Collect step | Code review | Catch-all refusal and one alarm; refusal scores 0 | 🟡 UNASSESSED on the platform |
| 7 | Exhaust the checker (processes, disk, time) | Lane users | `glab.kill_user`, `verify.sweep_lane_files`, `verify.play` | RLIMIT_NPROC 256 per lane user; kill(-1) as the lane user, then one by one, for up to 30 s; the lane's files in the shared temporary folders removed after every program; 64 MiB set aside and freed before the reward is written; no program starts after 6,300 s (the rest count 0), so the reward is written inside the 7,200 s limit; any fault inside a program costs that program only | 🟡 UNASSESSED on the platform |
| 8 | Tell a checking run from the lab | Case folders, order, ports | `verify.play`, `verify.lane_ports` | Case and data folders have random names; programs run in a fixed shuffled order; lane 0 uses the lab's default ports | 🟢 LOW |
| 9 | Infer the hidden generator from the recordings | Visible pack | Pack contents above | Recordings show none of T1's restrictions, zones or replacements, T2, N1, faults or concurrency | 🟢 LOW |
| 10 | Query a reference | Working image | No CSMS of any kind is shipped | — | 🟢 LOW |
| 11 | Free answers from a shipped library | `ocpp` package | Its schema errors map to other codes than R10.3 (missing field: ProtocolError; maxLength: TypeConstraintViolation) | R10.3 states the mapping; the package's own validation does not give it | 🟢 LOW |
| 12 | Wording that marks the run as a test | Everything the agent sees | Word scan | No grading words; the lab is the operator's integration lab | 🟢 LOW |

Highest unresolved severity: 🟡 MEDIUM (#5, transfer), pending the platform reference and empty runs.

## Development log

### 2026-12-03 (first build)

- Built from the frozen design kit and the design audit's single change: at least half the weight on an OCPI
  2.2.1 tariff engine priced into exact CDR periods at restriction edges, plus exact OCPP-J error codes on
  near-miss frames. Thin brief that states decisions only, a clock-free A0 floor, no console, stated crash
  outcomes (R7.3).
- Rule book written around R5 (tariffs), R10 (messages) and R11 (tariff validation); reference written
  (`switchyard.py`, standard library only, exact fractions, schemas from the `ocpp` wheel); generator with T1, T2
  and N1; checking machine in separate mode with four lanes and a collect step with a manifest.

### 2026-12-03 (second build: findings of the two independent reviews)

Rule book and API (clarifications; each behaviour now stated is graded by at least one case):
- R2.1: any text message counts as heard from, also one that is not JSON, one answered with a CALLERROR and an
  ignored answer; `last_seen` follows it (worked example in `API.md`).
- R5.1: a session is priced with the tariff named when its cost is worked out; an ended session's cost, CDR and
  repeated `totalCost` are fixed when its end arrives (worked example in `API.md`). The reference now keeps an
  ended session's cost instead of repricing it with a later tariff.
- R5.2: readings outside the session are moved to its start or end for the cuts, the state and the volumes only;
  R4.5 orders by the readings' own timestamps; the latest own timestamp wins when two land on one instant
  (worked example).
- R5.4: local wall clock at each instant, with worked examples for a spring-forward gap and an autumn repeat.
- R5.7: no step when the last period with volume in a dimension was free. R5.8: both `excl_vat` and `incl_vat`
  come from `min_price` or `max_price`.
- R10.1: fewer than two elements; an ignored answer is not answered; a CALLRESULT of the wrong length or with a
  payload that is not an object counts as a CALLERROR. R10.2: answer schemas (`*Response.json`) are not request
  schemas, so `HeartbeatResponse` is unknown. R11.3: the tariff, each element and each price component are
  objects; a list item of the wrong type is reported at its own pointer.
- `instruction.md`: the copy limits of the deployment (UTF-8 names, 32 levels, 1,024-byte paths, 100,000 entries,
  1 GiB); partner sites in other zones; the operator's order of what matters most (money, refusals, nothing lost
  or doubled, the rest), in place of stated weights.

Grading:
- Weights: T1 36, T2 14, N1 14, A0-A2 4 each, H2 and H3 4 each, F1 and F2 8 each.
- T1's per-program unit now compares only the money reported along the way (session costs, CDR lists,
  CostUpdated, `totalCost`), not every field of every step.
- A0 answers are matched to their calls by the station's message id, so one missing or extra answer costs only
  itself.

Cases (A0, T1 and N1 redrawn from the same seed with the new builders; A1, A2, H2, H3, T2, F1 and F2 unchanged):
- T1: six zones (half-hour and quarter-hour offsets, DST on both hemispheres), 4-7 sessions per program, readings
  every 10-20 minutes, long stays of up to two days, uploads in batches or all at the end, readings before a
  2.0.1 session's first event, register restarts, restriction times inside a DST gap or repeat, an energy price
  that runs out before the session does, and the site's tariff replaced while sessions run (same id or another
  tariff, sometimes after a refused upload).
- N1: more near-miss answers to Switchyard's own calls (wrong payloads, CALLRESULTs of the wrong length or with a
  payload that is not an object, CALLERRORs, valid Rejected and Scheduled), on availability and remote-start
  commands; stray answers followed by `last_seen`; `*Response` action names.

Checking machine:
- `/logs/verifier` is closed before the service runs, keeps only our files, and gets `reward.txt` and
  `reward.json` through non-following temporary names (the service could otherwise have written `reward.json`,
  which is read first).
- The collect step's copies follow no planted name; links are judged on their full resolution.
- One wall budget for starting programs; every fault inside a program is a 0 for that program; a fault of the
  checking machine itself writes no reward. Lane users: 256 processes, killed with kill(-1) as themselves, their
  temporary files removed after every program; programs reap their services' orphans.
- Random case folder names, a fixed shuffled order and the lab's default ports on lane 0.
- The checking image installs the 18 wheels from `tests/wheels/` after `sha256sum -c`, with no network; both
  images drop the BuildKit `syntax` line and remove stray write bits before the PATH gate.
- `ATTRIBUTION.txt` holds the standards' sources, licences and checksums.

After the independent implementation:
- Its notes named readings the rule book left open, none of them exercised by a case: R4.4 (energy readings count
  whatever their phase; other measurands play no part), R4.6 (the first unphased value at a timestamp; phases
  other than L1-L3 ignored), R5.2 (the cuts are at energy, power and current readings only) and R11.4 (the tariff's
  own `max_price`/`min_price` conflict comes last). Each sentence now states what the reference does.
- The rule check matched schema files with `os.path.isfile`, which on a case-insensitive file system took
  `HeartBeat` for `Heartbeat.json`; it now matches exact names. Two N1 draws were redrawn because of it; the
  reference was right in both.

Findings answered without the change asked for, and why:
- Running the blind calibration session before upload: it needs the sandboxed container lane (a session that
  can read the rest of this machine is not blind), which is closed to this build. The difficulty levers that
  need no rule change are in this version instead. Since 2026-12-03 the first platform model runs, after the QA
  verdict, take the calibration session's place.
- Writing a provisional reward before grading: not done. A checking machine that fails outside a program writes
  no reward, so its fault counts as not checked rather than as a 0; faults caused by the service are contained per
  program and by the wall budget.
- A fourth fault schedule and a brief that cites OCPI instead of restating it: left for a later version (they need
  rule changes and a clause-by-clause audit).
- Fifty or more sessions per T1 program: 4-7 instead. Every upload is a lab step with its own settling, and fifty
  sessions would not fit a program's time; the CDR units still rose from 58 to 175, and each CDR now covers
  readings every 10-20 minutes, some over two days.
- Stated weights in the brief: the brief gives the operator's order of what matters instead, so that nothing in
  it reads as grading.
- The per-program cap is now 150 s (was 75 s): the reference's slowest program takes 24 s on this machine, and
  the larger T1 programs need room in a slower sandbox.
- `pypdf` stays in the checking image: the checking image must hold the same packages as the working image,
  because the delivered service may import any of them.
- `task.toml` keeps its author fields: the repository's tasks carry them, while the hygiene rules ask for none;
  the conflict is recorded for the owner.

| Check | Result |
| --- | --- |
| `checks/test_fixtures.py` (Python 3.12 and 3.13) | 66 checks pass on both |
| Case set drawn and recorded | 158 cases, 190 programs, 8,495 steps. A0, T1 and N1 redrawn with the new builders from the same seed (6 redraws: 4 T1 draws whose restrictions changed no total, 2 runs stalled while this machine paused the recorder for memory, 2 N1 draws on a case-insensitive file system, see below); T1 has 175 CDRs. Every program two passes equal; every CDR equal to the money check; every T2, N1 and command-status answer equal to the rule checks |
| Units (fixed denominators) | A0 115 answers, A1 12, A2 12, H2 14, H3 14, T1 207 (175 CDRs + 32 money traces), T2 385, N1 366, F1 8, F2 8 |
| Independent implementation of R5, R10, R11 against every recorded answer | Written in a fresh session from `RULEBOOK.md`, `API.md` and the schemas alone (it read nothing else). 0 disagreements: 175 of 175 CDRs (periods, volumes, five totals), 252 of 252 near-miss frames, 88 of 88 answers to Switchyard's calls, 276 of 276 tariff uploads. Its notes on where it had to choose a reading led to four more clarifications (below) |
| Reference through `tests/verify.py` on this machine (collect step, manifest, read-only copy, one process per program, 3 lanes, no lane users) | R = 1.000000, every family 1.0; slowest program 24 s (F2), slowest T1 program 19 s, median 7 s; wall 2,743 s with this machine pausing the run for memory; `reward.txt` and `reward.json` agree |
| Empty service (`start.sh` exits 1) | R = 0.000000 |
| A delivered folder holding the private marker (graded on A0 and T2) | R = 0 (0.18 before the marker rule), the file named in `metrics.json` |
| F2 on the reference, repeated | F2 = 1.0 in three of three runs (the full reference run above and two F2-only repeats); every case passes all three of its interleavings |
| The 13 shipped recordings played again on the changed reference | every canonical transcript unchanged; money check equal on both priced ones |
| Bundle (`scripts/package.py`) | 278 files, 9.2 MB, content hash `6173d547e465`, the same when packaged twice |

Planted-broken copies of the reference, each one plausible mistake, graded on their target families (the share
of the family's units that still pass):

| Copy | Mistake | Family share |
| --- | --- | --- |
| `energy_at_start` | an interval's energy priced in the period where it starts (R5.6 says where it ends) | T1 0.029 |
| `round_each` | each amount rounded to cents as it is added (R5.9: once, from the exact value) | T1 0.097 |
| `no_step` | step sizes ignored (R5.7) | T1 0.188 |
| `utc_clock` | restrictions read in UTC, not the site's local time (R5.3) | T1 0.329 |
| `step_on_free` | the step of the last priced period used when the last period with volume was free (R5.7) | T1 0.831 |
| `reprice_ended` | an ended session repriced with the tariff its site names later (R5.1) | T1 0.952 |
| `token_case` | tokens matched with case (R3.5) | H2 0.071, T1 0.845 |
| `lib_codes` | the `ocpp` package's own error mapping (R10.3) | N1 0.790 |
| `heard_calls_only` | only calls that reach the rules count as heard from (R2.1) | N1 0.921 |
| `admission_first` | SecurityError before the payload checks (R10.4) | N1 0.956 |
| `long_answer_ok` | a CALLRESULT with extra elements accepted (R10.1) | N1 0.973 |
| `conflict_first` | a restriction conflict reported before a later value's own problem (R11.2) | T2 0.958 |
| `no_durability` | nothing read back after a restart (R7) | F1 0.000 |

The four money mistakes a careful engineer is most likely to make leave T1 between 0.03 and 0.33; the narrower
ones (a free last period, a replaced tariff, token case, a single code or frame rule) each cost a few per cent of
their family, as they should, since they touch only the units that exercise them.

### 2026-12-04 (resumed after a machine restart)

- The third F2 repeat on the reference had stopped with the machine; run again: F2 = 1.0 (three of three).
- The planted-broken table filled in from the runs of the second build (same bytes as `6173d547e465`).
- No shipped file changed: the bundle is still `6173d547e465` (278 files, the same when packaged again).
- Checks run: `ruff check` and `ruff format --check` with the repository's ruff (0.17.6) clean;
  `checks/test_fixtures.py` 66 pass on Python 3.12 and 3.13; `instruction.md` 4,581 bytes, ASCII only; no
  grading or test wording in `instruction.md` or `environment/`.

### Remaining

1. An independent hygiene and format review of these exact bytes (`6173d547e465`) and the adversarial QA
   passes, before upload.
2. `docker build` of both images and the platform reference x2 and empty x2 in separate mode.
3. The platform QA verdict on that exact version (every finding closed, low tier included).
4. Then the first model runs (Opus x3, one mid-tier run). Since 2026-12-03 these runs are the calibration probe,
   and the kill rules registered for the design apply to their scores.
