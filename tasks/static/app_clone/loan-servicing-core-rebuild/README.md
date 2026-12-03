# Loan-servicing core rebuild

Author notes. Nothing in this file is shipped to the candidate or to either image.

The candidate rebuilds a multi-tenant loan-servicing core behind its HTTP API from two documents, an API reference
(routes, three-stage request checks with ordered error codes, answer shapes) and a servicing manual (schedules,
interest recalculation, allocation, fees and penalties, delinquency, backdated replay, reversals, reschedules,
charge-offs and write-offs). There is no runnable copy of the old core. The check replays 24 private tenant
sessions against the delivered service and compares every graded answer exactly.

Category: App Cloning. Oddish task name: `swe-m2_software-engineering_loan-servicing-core-rebuild`.

## Design and its source

The design work is in harbor-lh `ops/swe-marathon-v2/spikes/new-appclone-loan-servicing-core-rebuild/` (DESIGN,
ADVERSARY, PROBE-REGISTRATION, DOWNLOADS). This build departs from that design in one deliberate way:

- **The truth is a private reference engine, not a recording of Apache Fineract 1.16.1.** The design audit's main
  change for this design was to take the metered vendor sandbox to 0 runs, so no Fineract reaches the agent image. With
  no sandbox, every graded value has to follow from the written manual (the design's own agreement filter keeps only
  values where a manual model and Fineract agree, so the graded truth is the manual model either way). Recording
  Fineract would need its 629 MB stack built and run blind on the platform, with no local check possible, only to mask
  disagreements. The reference here is the manual model itself: written together with the manual, so the drop rate is
  zero by construction and nothing graded is unstated. The API is the core's own (`/api/tenants/{tenant}/...`), not
  Fineract's, so recall of Fineract does not help and cannot mislead.
- **Scope cuts** (adversary change 4, and what can be built and graded exactly now): working capital, the GL and trial
  balance, idempotency keys, events, the console and the CUA journeys are out. What remains is the design's L1 core
  (progressive loans with and without recalculation, allocation, backdated and reversed replay, charges and overdue
  penalties, daily close, delinquency, reschedule, charge-off and write-off) plus durability across restarts.
- **Rule 1 of the Opus-trajectory rules** (`PERFECT-TASK-DEFINITION.md` section 8) is applied directly: half the reward
  is near-miss requests whose exact outcome turns on the loan's exact state (an amount one minor unit above what is
  collectible, a waiver one unit above what is waivable, a backdated repayment that makes a later one overpay, a date
  one day before a charge-off, a reschedule of a period that has just started, and the ordered three-stage refusals).

## Files

| Path | Ships | What |
|---|---|---|
| `instruction.md` | yes | the brief (3.5 KB, ASCII) |
| `environment/Dockerfile` | yes | `python:3.12.15-slim-bookworm` pinned by digest, `procps` and `sqlite3` from Debian, user `dev` |
| `environment/docs/` | yes | `api-reference.md` (22.6 KB) and `servicing-manual.md` (16.4 KB) |
| `environment/examples/` | yes | six hand-written histories with the reference's answers |
| `environment/fsmaint-reserve`, `fsmaint-sweep` | yes | set-up and collect hooks (from the back-office task, adapted) |
| `tests/` | yes | separate verifier image: `Dockerfile`, `test.sh`, `verify.py`, `verifier/replay.py`, `verifier/views.py` |
| `tests/private/sessions.json.gz` | yes, git-ignored | the 24 sessions with recorded answers (1.9 MB) |
| `solution/solve.sh`, `solution/run` | yes | installs the reference as `/app/server` |
| `solution/larkspur/` | yes, git-ignored | the reference service (standard library only) |
| `private/` | no, git-ignored | `generate.py` (session generator), `examples.py`, `seeds.json` (H1, and H2/H3 in reserve) |
| `scripts/check_verifier.py` | no | hand-written check of the replay logic |
| `scripts/package.py` | no | builds the upload bundle in `experiment/bundle/` |

The private files are also kept in a private folder outside every repository.

## Reward

`R = Σ_t w_t × matched_t / total_t` over seven themes, on fixed denominators from the private sessions:

| Theme | Weight | Units (H1) | What one unit is |
|---|---|---|---|
| `nearmiss` | 0.50 | 3,272 | one near-miss request: status plus the exact error list, or the accepted transaction or loan |
| `command` | 0.10 | 3,991 | one ordinary command's answer (application, approval, disbursement, repayment, reversal, fee, reschedule, charge-off, write-off) |
| `schedule` | 0.08 | 2,894 | one loan read: every installment's number, dates and amounts due |
| `installments` | 0.08 | 2,894 | one loan read: every installment's paid, waived, written-off, outstanding and completion |
| `transactions` | 0.10 | 2,894 | one loan read: the whole transaction list |
| `summary` | 0.07 | 2,894 | one loan read: status, dates, counts and the summary |
| `delinquency` | 0.07 | 3,188 | one loan read's delinquency block, or one delinquency-list read |

- Identifiers are compared by meaning: each id in an answer is replaced by the name the session gave the resource
  when it was created (`views.symbolize`), on both sides.
- **Gate.** A near-miss unit counts only when the answer to the disbursement of the loan it names (for a probe that
  names no disbursed loan, the session's first disbursement) had the right status, disbursement date and due dates.
  Without it a server that refuses everything with the commonest code earned 0.0089; with it, 0.
- A session plays every step whatever the earlier answers were; only a missing answer stops it. Sessions with a
  planned restart (9 of 24) run alone. The rest of the harness (sandbox, limits, restarts, second tries, deadline,
  reward published over a placeholder) is the back-office task's, unchanged.
- 24 sessions, 15,831 requests, 22,027 graded units. About two thirds of the near-miss units turn on money state
  (a repayment one unit over what is collectible, a waiver one unit over what is waivable or exactly at it, a
  backdated repayment that makes a later one overpay, an exact payoff); the rest are ordered refusals on dates, status
  and fields.
- Verifier `timeout_sec` 6,000; replay deadline 5,400 s; the reference replays all 24 sessions in about 60 s on one
  local core.

## How the expected answers are made

`private/generate.py` drives the reference in-process from a seed and records every request with its answer. A
session: one tenant (working days, non-working-day rule), 0-2 product charges plus two specified-date charges, 2-3
products drawn over every setting the API accepts (0, 2 or 3 digits and rounding steps up to 100, four day counts,
recalculation on or off, grace, permuted allocation orders, NEXT/LAST, overpayment on or off, arrears tolerance,
3-6 delinquency ranges), 14-20 loans with behaviours (on time, early, late, partial, erratic, prepaying, defaulting,
backdating), holidays added along the way, 240-520 days of business dates, loan reads at random days, the
delinquency list every 25-45 days, and near-miss probes built from the reference's exact state at that moment. The
visible examples are six fixed scripts with round figures and the default allocation order, written by hand
(`private/examples.py`); they share no generator.

## Validation (local, light; no Docker)

| Check | Result |
|---|---|
| Hand-checked schedule (12,000 at 12% over 12 months, 30/360) | 106.62 level installment; interest 12.00, 11.05, 10.10 match a hand calculation |
| Generator determinism | two generations of H1 byte-identical (`c65e80c5…`) |
| Reference over HTTP, all 24 sessions, 9 planned restarts (SIGTERM and SIGKILL) | **1.0**, 22,027 of 22,027 units |
| Reference restart: reload of all 24 tenants' logs | 0.4 s; every loan's view (425) identical to a reload with all checks on |
| Stub answering 404 everywhere | 0.0 |
| Stub answering `200 {}` everywhere | 0.0 |
| Stub refusing every change with `409 loan.status.invalid` | 0.0089 before the gate, **0.0** after |
| Mutant: half-up instead of half-even rounding | 0.956 (every theme loses 3-8%) |
| Mutant: the product's allocation order ignored | 0.661 (reads lose 40-64%; near-miss 17%) |
| Mutant: overdue-penalty check one day early | 0.949 |
| Mutant: nothing kept across restarts | 0.805 (the nine restart sessions lose everything after the restart) |
| `scripts/check_verifier.py` (hand-written session and server, own ids) | identifier mapping, a one-cent difference, a wrong code, a failed gate and the weighted tally all behave as written |
| `ruff format`, `ruff check` (repo config) | clean on `tests/` and `scripts/` |
| Bundle (`scripts/package.py`) | 26 files, 2.3 MB, content digest `15fbe139ddf3` |

Not yet done: the two image builds, the separate-mode oracle and no-op trials, the platform audit. They run on Oddish.

## Expected difficulty

- The brief is complete by design, so this is the shape the adversary warned about (Carve scored 0.91-0.96 from a
  complete spec). What separates it: no reference to fuzz, half the reward on exact near-miss decisions coupled to
  money state, whole multi-month histories with backdating that rewrite earlier fixed interest, penalties and arrears,
  and nine planned restarts. The half-up mutant shows one systematic slip costs about 4.5 points.
- Forecast for Opus 5.5 at 9.6 h: 0.45-0.70 (central 0.55, matching the design audit's revised 0.55). Mid-tier: 0.10-0.30.
- **Registered reading of the first Oddish model runs** (the design's probe rules, applied to full runs): KILL (too
  easy) when the Opus mean is 0.40 or more, or any run reaches 0.95; KEEP when the mean is 0.10-0.37 and mid-tier is
  above 0; PANEL otherwise. A KILL is not a park: the levers, in order, are (T1) gate near-miss credit on the loan's
  latest read being exact, (T2) cut the examples from six to three, (T3) deepen compounding (more backdating, earlier
  reschedules, longer histories), then a fresh seed set H2.

## Hackability assessment

| Attack | Boundary | Evidence | Mitigation | Residual |
|---|---|---|---|---|
| Read the expected answers | verifier image only; agent image has no `tests/`, no reference, no generator | Dockerfiles | separate verifier mode; `tests/` root-only `0700` | 🟢 LOW |
| Recall the reference | the reference is private and post-cutoff; the API is the core's own | design | no public code to recall | 🟢 LOW |
| Fit the visible examples | six hand-written histories; hidden sessions drawn by a private seeded generator | `private/examples.py` vs `generate.py` | different distribution; 24 × ~600 requests | 🟢 LOW |
| Stub or constant answers | near-miss credit gated on the loan's disbursement answer | stub runs above | gate | 🟢 LOW (0.0 measured) |
| Learn answers on a first try, then crash for a second | second tries decide only units unsettled on the first, within 2% of units | harness (back-office, audited) | `merge_retry` | 🟢 LOW |
| Forge the reward | server runs as `nobody` under prlimit, no_new_privs; reward written by root over a placeholder | harness | sandbox check fails closed | 🟢 LOW |
| Root `tar`/PATH hijack after the turn; FIFOs and outward links truncating the copy | collect hook as root | PATH gate in both Dockerfiles; `fsmaint-sweep` neutralises links and FIFOs and writes a manifest | as back office | 🟡 UNASSESSED on this image until the first platform run |
| Acknowledge before writing to disk | planned SIGKILL restarts in 9 sessions | oracle replay | durability graded through later answers | 🟢 LOW |

Highest unresolved severity: 🟡 UNASSESSED (the collect hook and PATH gate have not yet run on this image).

## Development log

### 2026-12-03

- Built the task from the design folder under the owner's direction of 2026-12-03 (build now; the first Oddish model
  runs are the probe). Applied the design audit's main change (no sandbox, so no Fineract in the image) and replaced
  recorded Fineract with a private reference engine and a complete manual (reasons above).
- Wrote the reference (`solution/larkspur/`: exact rational arithmetic, day-by-day replay, three-stage checks,
  append-only log per tenant), the API reference, the servicing manual, six example histories, the generator and its
  near-miss probes, the session replay on top of the back-office harness, and the task files.
- Found and fixed while writing the manual: actual/actual looped forever across a year end; a write-off charged fees
  on installments that should have been cancelled; the body check ran after the tenant check; product value errors
  were not in field-table order.
- Added the disbursement gate after a constant-refusal stub scored 0.0089.
- The allocation-order mutant kept 87% of near-miss units, so too many probes did not depend on money state. Shifted
  the probe mix toward amount and waiver boundaries and made the waiver family two-sided (refusals one unit over,
  acceptances exactly at the waivable amount); regenerated H1.
- The reference's restart reloaded its log through every check and view (17.5 s for 24 tenants, near the 60 s start
  limit on a slower core); the reload now skips checks only a refusal could fail and the answer views (0.4 s), with
  identical state for every loan.
- Validation as in the table above. Remaining: Oddish upload, image builds, oracle and no-op ×2 in separate mode, the
  platform audit, 20+ QA passes, the independent TBS_VERIFIER_FORMAT and TASK_HYGIENE review, then model runs.
