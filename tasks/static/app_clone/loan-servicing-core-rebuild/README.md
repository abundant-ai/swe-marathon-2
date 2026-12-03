# Loan-servicing core rebuild

This file documents the task for its maintainers; neither image contains it.

The solver rebuilds a multi-tenant loan-servicing core behind its HTTP API from two documents: an API reference
(routes, three-stage request checks with ordered error codes, answer shapes) and a servicing manual (schedules,
interest recalculation, allocation, fees and penalties, delinquency, backdated replay, reversals, reschedules,
charge-offs and write-offs). There is no runnable copy of the old core. The check replays 24 private tenant
sessions against the delivered service and compares every graded answer exactly.

Category: App Cloning.

## Files

| Path | In the repository | What |
|---|---|---|
| `instruction.md` | yes | the brief (plain ASCII) |
| `environment/Dockerfile` | yes | `python:3.12.15-slim-bookworm` pinned by digest, `procps` from Debian, user `dev` |
| `environment/docs/` | yes | `api-reference.md` and `servicing-manual.md` |
| `environment/examples/` | yes | six hand-written histories with the reference's answers |
| `environment/fsmaint-reserve`, `fsmaint-sweep` | yes | the set-up and collect hooks |
| `tests/` | yes | the separate checking image: `Dockerfile`, `test.sh`, `verify.py`, `verifier/replay.py`, `verifier/views.py` |
| `tests/private/sessions.json.gz` | no | the 24 sessions with the reference's answers, baked into the checking image |
| `solution/solve.sh`, `solution/run` | yes | install the reference as `/app/server` |
| `solution/larkspur/` | no | the reference service (standard library only) |
| `private/` | no | the session generator, the script that writes the examples, the seeds, and local checks of the replay logic |

The files marked "no" are kept out of this public repository: the sessions and the reference would hand a solver the
answers. They travel with the task's upload bundle (sessions and reference) or stay with the maintainers (generator,
seeds); `solution/solve.sh` therefore runs only from the bundle.

## Reward

`R = Σ_t w_t × matched_t / total_t` over six themes, on fixed denominators from the private sessions:

| Theme | Weight | Units | What one unit is |
|---|---|---|---|
| `boundary` | 0.42 | 2,253 | requests on one loan state at a money boundary: one minor unit above what is collectible or waivable (refused) with exactly that amount (accepted, often then reversed); the largest backdated repayment that keeps every later one valid (accepted, reversed) with one unit more (refused); a repayment that ends exactly at, or one unit past, an entry of the allocation order |
| `refusal` | 0.06 | 1,068 | one ordered refusal on fields, dates or status: the exact error list |
| `command` | 0.10 | 3,476 | one ordinary command's answer (application, approval, disbursement, repayment, waiver, reversal, fee, reschedule, charge-off, write-off) |
| `terms` | 0.12 | 2,876 | one loan read: every installment's number, dates and amounts due |
| `state` | 0.20 | 2,876 | one loan read: every installment's paid, waived, written-off, outstanding and completion, the whole transaction list, the header and the summary |
| `delinquency` | 0.10 | 3,160 | one loan read's delinquency block, or one delinquency-list read |

- **Identifiers** are compared by meaning: each id in an answer is replaced by the name the session gave the resource
  when it was created (`views.symbolize`), on both sides. Every transaction, loan, client, product, charge and loan
  charge a graded answer can name is captured by the session when it is created, so no graded value depends on how a
  service numbers its resources.
- **Gates.** A loan's disbursement answer (its status, disbursement date and due dates) and each read of the loan (the
  whole answer) are gates. A boundary unit or a command on a disbursed loan counts only when that loan's disbursement
  answer and its latest read before the unit were right; a refusal counts when the disbursement answer of the loan it
  names (for one that names no disbursed loan, the session's first) was right. A service with a loan's state wrong
  earns nothing for what it answers about that loan until a later read is right again; a service that refuses
  everything earns nothing, because every boundary unit includes an acceptance or two different refusals.
- A session plays every step whatever the earlier answers were; only a missing answer stops it. Sessions with a
  planned restart (SIGTERM, or SIGKILL straight after an answer) run alone. The harness around the replay (sandbox,
  limits, restarts, second tries, deadline, reward published over a placeholder) is the back-office rebuild task's.
- A tree that arrives without the collect hook's manifest is an error with no reward, not a score: the hook runs as
  root after the work for every tree, so a missing manifest is a fault of the collection.
- Verifier `timeout_sec` 6,000; replay deadline 5,400 s; the reference replays all 24 sessions in about 75 s
  on one core.

## How the expected answers are made

`private/generate.py` drives the reference in-process from a seed and records every request with its answer. A
session: one tenant (working days, non-working-day rule), an installment fee and an overdue penalty in most tenants,
two specified-date charges, 2-3 products drawn over every setting the API accepts (0, 2 or 3 digits and rounding steps
up to 100, four day counts, recalculation on or off, grace, permuted allocation orders, NEXT/LAST, overpayment on or
off, arrears tolerance, 3-6 delinquency ranges), 14-20 loans with behaviours (on time, early, late, partial, erratic,
prepaying, defaulting, backdating, paying on the last day of a penalty's grace), holidays added along the way,
240-520 days of business dates running mostly through the leap year 2028, loan reads at random days and on the last
day of a penalty's grace, the delinquency list every 25-45 days, and boundary requests built from the reference's exact
state at that moment. Some disbursements are sized so that the first period's interest is a rounding tie, and about
half the charge-offs fall on a period's nominal end, the day the next period starts. The visible
examples are six fixed scripts with round figures and the default allocation order, written by hand
(`private/examples.py`); they share no generator.

## Hackability assessment

| Attack | Boundary | Evidence | Mitigation | Residual |
|---|---|---|---|---|
| Read the expected answers | checking image only; the working image has no `tests/`, no reference, no generator | both Dockerfiles | separate checking mode; `tests/` root-only `0700` | 🟢 LOW |
| Recall the reference | the reference is unpublished; the API is the core's own | the documents | no public code to recall | 🟢 LOW |
| Fit the visible examples | six hand-written histories; hidden sessions drawn by a private seeded generator | `private/examples.py` against `private/generate.py` | different distribution; 24 sessions of about 780 requests (18,710 in all) | 🟢 LOW |
| Stub or constant answers | every boundary unit holds an acceptance or two different refusals; units on a loan are gated on its disbursement answer and latest read | `views.project`, `replay.attempt` | gates and paired requests | 🟢 LOW |
| Learn answers on a first try, then crash for a second | second tries decide only units unsettled on the first, within 2% of units | `replay.merge_retry` | first verdicts kept | 🟢 LOW |
| Fake the reward | server runs as `nobody` under `prlimit`, `no_new_privs`; reward written by root over a placeholder | `replay.check_sandbox`, `verify.publish` | the sandbox check fails closed | 🟢 LOW |
| Root `tar`/PATH hijack after the turn; FIFOs and outward links truncating the copy | collect hook as root | PATH check in both Dockerfiles (a failing check fails the image build); `fsmaint-sweep` neutralises links and FIFOs and writes a manifest; both images built and the hook's manifest arrived complete in every separate-mode run | as in the back-office rebuild task | 🟢 LOW |
| Acknowledge before writing to disk | planned SIGKILL restarts in about a third of the sessions | the sessions' `restart` steps | durability graded through later answers | 🟢 LOW |

Highest unresolved severity: 🟢 LOW.

## Development log

### 2026-12-03

- Built the task: the reference (`solution/larkspur/`: exact rational arithmetic, day-by-day replay, three-stage
  checks, append-only log per tenant), the API reference, the servicing manual, six example histories, the generator,
  the session replay on top of the back-office rebuild's harness, and the task files. The answers come from this
  reference and the written manual, not from a recording of an existing product, so every graded value follows from
  the two documents.
- Scope: progressive loans with and without recalculation, allocation, backdated and reversed replay, charges and
  overdue penalties, daily close, delinquency, reschedule, charge-off and write-off, and durability across restarts.
  Working capital, a general ledger, idempotency keys, events and a console are out.
- Reference fixes made while writing the manual: actual/actual looped forever across a year end; a write-off charged
  fees on installments that should have been cancelled; the body check ran after the tenant check; product value
  errors were not in field-table order. The reference's restart reloads its log without the checks only a refusal
  could fail (0.4 s for 24 tenants, the same state for every loan).

### 2026-12-03, second pass

- Grading: money boundaries are now pairs on one loan state (one unit over, refused; exactly at, accepted, often then
  reversed), the largest backdated repayment the later history allows is asked from both sides, and some repayments
  end exactly at an allocation entry. Static refusals are a theme of their own with a small weight. The four
  correlated read themes are now two units per read (terms; state), plus delinquency. Boundary units and commands on a
  loan are gated on the loan's latest read as well as its disbursement.
- Identifiers: every transaction a graded answer names is now captured when it is created, including accepted boundary
  requests, and the generator refuses to record an answer holding an identifier the session never named.
- Data: histories run mostly through 2028, so actual/actual and leap days matter; payments on the last day of an
  overdue penalty's grace, reads on that day, disbursements whose first interest is a rounding tie and charge-offs on
  the day a period starts are common.
- Reference and manual, made to agree: a new transaction is refused for `transaction.replay.conflict` only when a
  transaction placed after it in the history no longer fits (the reference had also checked earlier-placed ones); the
  manual defines rounding to any step, including the even-multiple rule for `inMultiplesOf` above 1; the write-off
  and charge-off rules name the specified-date penalties they fix; the API reference states that an unlisted method
  gives `route.not.found` and how a path identifier is written. A path identifier must be ASCII digits.
- Images: the checking image installs `procps`, whose `kill` ends the server user's processes in one call, and checks
  for `kill`, `ipcrm`, `setpriv` and `prlimit` at build time; it creates `/app`, not the artifact path itself. The
  working image no longer installs the `sqlite3` program (Python's `sqlite3` module is part of the standard library).
  `fsmaint-reserve` records the start of the work once, at its `--begin` run, under `umask 077`, with absolute paths.
- Kept as they were, with reasons: `task.toml` `authors` follows the repository's other tasks; a tree without the
  collect hook's manifest stays an error rather than a score (above); the six examples stay, since they are the
  solver's only worked cases for the ordered checks and the allocation order.

### 2026-12-03, third pass

- Both images built from these files on the remote runner, so both PATH checks and the checking image's program
  checks (`kill`, `ipcrm`, `setpriv`, `prlimit`) passed there. In separate mode, the reference scored 1.000000 twice
  (15,709 of 15,709 units, 9 planned restarts, the replay taking 527 s and 581 s) and an empty `/app/server` scored
  0.000000 twice. Each run used one attempt, and no run logged a copy warning. The collect hook ran as root every
  time. Its manifest arrived as `complete 6 78229` for the reference and `complete 0 0` for the empty directory. Its
  sweep line shows the set-up hook's record of the user's process limit (16,384).
- The manual was checked against an implementation written from `instruction.md`, the two documents and the six
  examples alone, without the reference, the sessions or the generator. Replayed over HTTP with the check's own code,
  it gave every graded answer the reference gives (15,709 of 15,709 units; no difference in any graded answer). Of
  the five points it named as its own choices, the reference agrees on four:
  - a penalty check on the charge-off date itself still charges;
  - replay conflicts concern only later-placed transactions;
  - a transaction a reversal leaves no longer fitting keeps its place, with any excess as overpayment, and a waiver
    waives only what is owed;
  - the principal checks are skipped when the product is unknown.
  The fifth is whether reversing a disbursement keeps the loan's reschedules: the reference keeps them, the
  documents do not say, and no session reverses a disbursement. The documents were left unchanged.
- Coverage found while checking, for the next version: the sessions never accept the reversal of a disbursement, a
  charge-off or a write-off, never call `GET /business-date` or `GET /holidays`, and grade none of 14 documented
  codes (`body.invalid`, `field.required`, `charge.not.found`, `charge.currency.mismatch`,
  `charge.calculation.invalid`, `product.not.found`, `product.charge.currency.mismatch`, `product.charges.invalid`,
  `product.repayments.range.invalid`, `holiday.dates.invalid`, `loan.charged.off`, `loan.already.charged.off`,
  `reschedule.installment.not.found`, `write.off.before.last.transaction`).
