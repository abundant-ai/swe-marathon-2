# EV charging back office (Switchyard): CSMS rebuild (single step)

Author notes. Nothing here is shipped: the bundle holds `task.toml`, `instruction.md`, `environment/`, `tests/`
and `solution/` only (`scripts/package.py`).

The agent builds Switchyard, a charge point operator's back office for OCPP 1.6J and OCPP 2.0.1 stations, from a
written rule book (`environment/docs/RULEBOOK.md`), an operator API (`environment/docs/API.md`), the OCPP and
OCPI standards, a lab player and 13 lab recordings. The graded core is an OCPI 2.2.1 tariff engine priced into
exact CDRs, exact refusals of near-miss station messages and tariff uploads, and exactly-once behaviour under
crashes, offline replays and slow stations.

## Layout

| Path | What | Shipped |
| --- | --- | --- |
| `instruction.md` | The operator's request | yes |
| `environment/Dockerfile` | Python 3.12.15 slim (digest), 18 PyPI wheels and 11 standards PDFs, each by sha256 | yes |
| `environment/docs/` | `RULEBOOK.md` (R0-R11), `API.md` | yes |
| `environment/lab/` | `labrun.py`, `labcore.py` (the lab player) and `recordings/` (13 scripts with transcripts) | yes |
| `environment/collect/` | Root hooks: `swy-reserve` (set-up) and `swy-sweep` (collect step, manifest) | yes |
| `tests/` | `Dockerfile`, `test.sh`, `verify.py`, `verifier/` (player, canonical forms, scoring) | yes |
| `tests/private/` | `cases.json`, `truth.json`, `marker.txt` (git-ignored; staged by `scripts/stage_private.py`) | yes |
| `solution/` | `solve.sh`; `switchyard/` is the reference service (git-ignored; staged) | yes |
| `checks/test_fixtures.py` | Dry runs of the checking logic on hand-built fixtures | no |
| `experiment/` (git-ignored) | Local dry-run wrapper, planted-broken copies, run logs | no |
| `scripts/` | `stage_private.py`, `package.py` | no |

The private folder (`ev-charging-csms-rebuild-task-private/`, outside every repository) holds the reference
service, the program builders (`gen/programs.py`), the case maker (`gen/make_cases.py`), the independent money
check (`gen/money_check.py`), the independent message and tariff checks (`gen/rule_check.py`), the seeds, and
the case set with its expected forms.

## Task design dimensions

| Dimension | Argument | Evidence | Uncertain | Next validation |
| --- | --- | --- | --- | --- |
| Novelty | No OCPP, OCPI or charge-point task in SWE-Marathon v1, our tasks, teammates' tasks or RSI-bench (grep 2026-12-03). The closest internal tasks are server rebuilds (back office) with an open reference; here the reference is private and there is none to query. | Design `DESIGN.md` §11 | Recall of OCPP plumbing from SteVe and CitrineOS | Opus trajectories: protocol plumbing is expected to be free, the decisions not |
| Verifiability | Every graded field is a canonical form of what crossed the wire or what the API returned, compared exactly; money is exact (fractions, one rounding point). | `checks/test_fixtures.py` (38 checks); two-pass determinism of every program on the reference; independent money, message and tariff checks agree with the reference on every case | Platform scheduling jitter under gVisor | Oddish oracle x2 (must be 1.0) |
| Realism | A regional operator replacing a rented CSMS; OCPP 1.6J and 2.0.1 fleets, OCPI 2.2.1 tariffs, the AFIR price-transparency push, firmware that sends malformed frames. | Incidents in the brief follow merged CitrineOS and SteVe fixes (#876, #868, #1096, #1112, #1172, #1173, CVE-2026-28230) | — | QA lenses 01-03 |
| Difficulty | Rule 1 of the trajectory report: 52 of 100 points sit on exact decisions of one coupled core (tariff engine, near-miss messages, tariff validation). The rest needs exactly-once state under SIGKILL and contention. | Reference about 1,340 non-blank lines; one plausible money mistake leaves T1 at 0.11-0.52 (table below) | Whether Opus's own lab harness converges on the tariff engine; the rule book states the engine in full | Opus x3 on Oddish after the QA verdict |
| Initial feasibility | The reference exists and passes its own set (two passes, independent checks). | `gen/make_cases.py` record | — | Oddish oracle x2 |

## Reward

`R = sum_f w_f * passed_f / units_f / 100`, with fixed denominators (`tests/verifier/scoring.py`):

| Family | What | Weight | Programs | Unit |
| --- | --- | --- | --- | --- |
| A0 | Boot, status, authorize, heartbeat; time fields masked (floor that needs no lab-clock work) | 4 | 10 | each answer |
| A1 | Admission (accepted, pending with provisioning, rejected), liveness, availability | 4 | 12 | program |
| A2 | Plain 1.6 sessions, remote start and stop | 4 | 12 | program |
| H2 | Token states, expiry, groups, ownership, case-insensitive tokens | 6 | 14 | program |
| H3 | 2.0.1 transactions with offline replay, repeats, out-of-order events, register restarts | 6 | 14 | program |
| T1 | OCPI 2.2.1 tariff engine: CDRs with periods, dimensions, five rounded totals | 28 | 32 | each CDR (a whole session) + 1 for the rest of the program |
| T2 | Near-miss tariff uploads: 400 with the exact code and JSON pointer, or 200 | 10 | 24 | each marked request |
| N1 | Near-miss station frames and answers: exact CALLERROR codes and outcomes | 14 | 24 | each marked step |
| F1 | SIGKILL and restart in three schedules (R7.3 a, b, c) | 12 | 8 x 3 | case: all three schedules pass on invariants |
| F2 | Bursts of 10-30 stations, group-limit races, slow stations, one outstanding call | 12 | 8 x 3 | case: all three interleavings pass |

- Rule-1 share (T1 + T2 + N1): 52. Basics (A0-A2): 12. Every point is exact and deterministic; no judge, no CUA.
- A program that never starts, hangs past its 75 s cap or crashes scores 0 for its units; the denominators stay.
- A delivered folder holding a private marker scores 0. A folder that did not arrive whole (checked against the
  collect step's manifest) gets no reward: the run counts as not checked.

## Verification coverage

- **Hidden cases.** 190 programs (158 cases) drawn from a private seed by `gen/programs.py`; each is re-drawn from its next
  sub-seed until it passes: every station call answered, two passes with fresh data identical, the independent
  money check equal on every CDR (totals, the five parts and the periods), at least one T1 CDR changed when
  restrictions are ignored, no amount within 1e-12 of a half cent unless exactly on it, every T2 answer equal to
  the independent tariff check and every N1 answer equal to the independent message check.
- **Visible distribution.** The 13 recordings have one connector, stay online, use one flat ENERGY-only element,
  never cross midnight or DST, and contain no near-miss frame, tariff upload problem, fault or concurrency. The
  hidden T1 tariffs have 2-6 elements with time, date, weekday, kWh, power, current and duration restrictions,
  step sizes, per-component VAT and minimum or maximum prices; N1 has 24 near-miss kinds plus near-miss answers to
  Switchyard's own calls; T2 has 31 mutation kinds (some uploads carry two problems) and 10 valid edge forms.
- **Stated restrictions all checked.** 15 s readiness (every program); read-only folder and ordinary user (every
  program runs as a lane user on a root-owned copy); storage under `SWITCHYARD_DATA` (F1 restarts); plain files
  only (the collect step).

## Expected scores (forecast, not evidence)

This programme's forecasts have erred easy every time (D15: about 3x), so read these as best cases for the task.

| Family | Weight | Opus 5.5 pass share | Why |
| --- | --- | --- | --- |
| A0-A2 | 12 | 0.8-0.9 | Recalled OCPP plumbing, stated admission and session rules; the recordings show them |
| H2, H3 | 12 | 0.5-0.7 | Stated rules, but every checkpoint of a long program must be exact (repeats, offline order, ownership, case) |
| T1 | 28 | 0.3-0.6 | The rule book states the engine, but a whole CDR passes only with every period cut, every dimension and five totals exact; the recordings show one flat element only, so Opus must build its own tariffs and readings and read R5 perfectly (per-restriction edges, energy in the period that ends at a reading, parking, step size of the last component, FLAT from the first period, min/max price, DST) |
| T2 | 10 | 0.6-0.85 | Order and codes are stated; two-problem uploads and pointers into nested lists are where it slips |
| N1 | 14 | 0.5-0.8 | The `ocpp` package's own validation gives other codes; the schema walk order, the 1.6 value rule, check order R10.4 and answers to Switchyard's calls must all be built by hand |
| F1, F2 | 24 | 0.3-0.6 | A case passes only if all three schedules pass; durability before every answer, resend after reconnect, one outstanding call |

Central Opus mean about 0.50 (range 0.30-0.70): likely at or above the top of the 0.1-0.5 band, because the rule
book is a complete specification (Carve's shape) even though no reference can be queried. Mid-tier: 0.10-0.25
(A0's per-answer floor, A1-A2, some T2 and N1 answers). The pre-registered levers if Opus reads above 0.5: more
compounding per T1 CDR (two tariffs per site over time, a tariff replaced mid-session), session-level N1 units
(a near-miss inside a live transaction), and a fourth fault schedule per F case.

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- | --- |
| 1 | Read the private programs or expected forms | Separate checking image; `/tests` root 0700 | TBS separate mode; `tests/Dockerfile` | Nothing private in the working image; services run as `swy0-3` | 🟢 LOW |
| 2 | Forge `reward.txt` from the service | `/logs/verifier` root-owned; service is an unprivileged lane user | `glab.Service.start` | Lane users have no write access outside their data and home folders | 🟢 LOW |
| 3 | Plant a `tar` or `python3` on root's PATH (Harbor runs tar as root) | Both images | PATH gate in both Dockerfiles | No PATH directory writable by others; checked at build | 🟢 LOW |
| 4 | Truncate Harbor's transfer with a FIFO or outward link | Collect step | `checks/test_fixtures.py` sweep fixture | `swy-sweep` makes the folder plain files; manifest checked | 🟡 MEDIUM until the platform oracle run confirms the transfer |
| 5 | Make the collect step crash or hang to turn a 0 into a lost run | Collect step | Code review | Catch-all refusal and one alarm; refusal scores 0 | 🟡 UNASSESSED on the platform |
| 6 | Infer the hidden generator from the recordings | Visible pack | Pack contents above | Recordings show none of T1's restrictions, T2, N1, faults or concurrency | 🟢 LOW |
| 7 | Query a reference | Working image | No CSMS of any kind is shipped | — | 🟢 LOW |
| 8 | Free answers from a shipped library (rule 4) | `ocpp` package | Its schema errors map to other codes than R10.3 (missing field: ProtocolError; maxLength: TypeConstraintViolation) | R10.3 states the mapping; the package's own validation does not give it | 🟢 LOW |
| 9 | Kill or starve the checker from the service | Lane users, RLIMIT_NPROC 512, per-program process and cap | `tests/verify.py` | Each program in its own process; lane user killed between programs | 🟡 UNASSESSED on the platform |
| 10 | Eval-awareness wording | Everything the agent sees | Word scan | No grading words; the lab is the operator's integration lab | 🟢 LOW |

Highest unresolved severity: 🟡 MEDIUM (#4, transfer), pending the platform oracle and no-op runs.

## Development log

### 2026-12-03

- Built from the frozen thin probe kit (`ev-charging-csms-rebuild-probe-private/`, read only: it may still run
  its registered probe) and the design audit's single change for this design: at least half the weight on an
  OCPI 2.2.1 tariff engine priced into exact CDR periods at restriction edges, plus a rule-1 family of exact
  OCPP-J error codes on near-miss frames. Adversary changes applied: thin brief that states decisions only (2),
  a clock-free A0 floor (3), no console or CUA (5), stated crash outcomes R7.3 (6). The probe itself (change 1, 4)
  has not run: the first measurement of this task will be the platform runs after the QA verdict.
- Rule book rewritten around R5 (OCPI tariffs: periods, restrictions, prices in force, volumes, step sizes, VAT,
  min and max price, one rounding point, one worked example), R10 (frames, actions, schema walk order and codes,
  answers to Switchyard's own calls) and R11 (tariff validation order, codes and JSON pointers); R3.5
  (case-insensitive tokens) added. Brief size: instruction 4.8 KB, rule book 24 KB, API 8 KB.
- Reference rewritten (`solution/switchyard/switchyard.py`, stdlib only, exact fractions, schemas from the `ocpp`
  wheel). Generator extended with T1, T2 and N1; H6 folded into T1. Independent money, tariff and message checks
  written from the rule book, sharing no code with the reference (same author: a known weakness).
- Checking machine: separate mode, four lanes with their own users and ports, one process per program with a 75 s
  cap, canonical forms per step, unit rules per family; collect step with manifest; no `pkill`/`pgrep` (reads
  `/proc`), so no apt packages in either image.
- Validation so far: see the table below. No Docker build, no Oddish run and no model run has happened.
- Coverage sweep against the rule book before the final draw: generator features added for clauses that had no
  graded case (a reservation-restricted element, `max_current`, a 2.0.1 remote start with the token's type, an
  operator command posted before the boot is accepted, a valid 2.0.1 MeterValues, LogStatusNotification). The
  `conflict_first` copy then showed R11.2's "own checks before conflicts" was untested, so T2 was redrawn with a
  `field_after_conflict` mutation (the other 134 cases unchanged).
- Rule text and reference aligned: R5.2 cuts at every reading time, including a session with a single reading
  inside it (the reference and the money check had cut only at interval ends; no recorded case differed).

| Check | Result |
| --- | --- |
| `checks/test_fixtures.py` | 38 checks pass |
| Visible pack re-recorded on the reference | 13 recordings, two passes equal, money check equal |
| Case set drawn and recorded | 158 cases, 190 programs (7,752 steps, median 37, max 117); most cases on their first draw, the rest redrawn once (T1 draws whose restrictions changed no total); every program two passes equal, every CDR equal to the independent money check (totals, parts, periods), every T2 answer to the independent tariff check, every N1 answer to the independent message check |
| Units (fixed denominators) | A0 115 answers, A1 12, A2 12, H2 14, H3 14, T1 90 (58 CDRs + 32 traces), T2 385, N1 310, F1 8, F2 8 |
| Reference through `tests/verify.py` on this machine (collect step, manifest, read-only copy, one process per program, 3 lanes, no lane users) | R = 1.000000, every family 1.0 (wall 1,777 s, with memory pauses); after the T2 redraw, T2 alone again 1.0 |
| Empty service (`start.sh` exits 1) | R = 0.000000 |
| A delivered folder holding the private marker | R = 0 (0.04 before the marker rule), the file named in `metrics.json` |
| Bundle (`scripts/package.py`) | 258 files, 3.0 MB, content hash `b8196d5da82d`, the same when packaged twice |

Planted-broken copies of the reference, each one plausible mistake, graded on their target families
(`experiment/make_mutants.py`; the share of the family's units that still pass):

| Copy | Mistake | Family share |
| --- | --- | --- |
| `round_each` | each amount rounded to cents as it is added (R5.9) | T1 0.111 |
| `no_step` | step sizes ignored (R5.7) | T1 0.189 |
| `energy_at_start` | an interval's energy priced in the period before the one where it ends (R5.6) | T1 0.200 |
| `utc_clock` | restrictions read in UTC, not the site's local time (R5.3) | T1 0.522 |
| `token_case` | tokens matched with case (R3.5) | H2 0.071, T1 0.822 |
| `lib_codes` | the `ocpp` package's own error mapping (R10.3) | N1 0.752 |
| `admission_first` | SecurityError before the payload checks (R10.4) | N1 0.958 |
| `conflict_first` | a restriction conflict reported before a later value's own problem (R11.2) | T2 0.958 (1.0 before the T2 redraw added `field_after_conflict`) |
| `no_durability` | nothing read back after a restart (R7) | F1 0.000 |

### Remaining

1. `docker build` of both images and the Oddish oracle x2 and no-op x2 in separate mode (TBS gate).
2. 20+ adversarial QA passes; TASK_HYGIENE and TBS reviews by an independent reviewer.
3. Platform QA verdict, then Opus x3 and one mid-tier run, linked to 4851fac1 and 6d33bbbd.
