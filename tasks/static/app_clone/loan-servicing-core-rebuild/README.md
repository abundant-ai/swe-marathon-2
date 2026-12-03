# Loan-servicing core rebuild

This file documents the task for its maintainers; neither image contains it.

The solver rebuilds a multi-tenant loan-servicing core behind its HTTP API from two documents: an API reference
(routes, three-stage request checks with ordered error codes, answer shapes) and a servicing manual (schedules, rate
steps, tranches, interest recalculated per period or on the daily balance, allocation, fees and penalties,
delinquency, backdated replay, reversals, reschedules, charge-offs and write-offs). There is no runnable copy of the
old core. The check replays 24 private tenant sessions against the delivered service and compares every graded
answer exactly.

Category: App Cloning.

## Design rationale

A lending core is ordinary, paid engineering work whose difficulty is exactness under history: every value a loan
shows is a function of its whole history, and a backdated posting changes everything after it. The task keeps that
property and makes it dense. Under daily-balance recalculation one backdated repayment changes the interest of every
later day; a later tranche re-amortizes the installments after it from what has been paid of them at its place; what
is collectible on a date decides whether later repayments are accepted, which penalties are charged and how arrears
age. The documents state requirements rather than an algorithm (the manual's history section says what every value
must equal, not how to compute it), and they settle every graded value: a careful reader of the two documents gets
the same answers as the reference.

Credit is per unit of behaviour, so partial work earns partial credit: static refusals and set-up answers need only
the request checks; ordinary commands, loan reads and money boundaries need the loan arithmetic, and a loan whose
state goes wrong earns nothing more on that loan until a later read of it is right again.

## Files

| Path | In the repository | What |
|---|---|---|
| `instruction.md` | yes | the brief (plain ASCII) |
| `environment/Dockerfile` | yes | `python:3.12.15-slim-bookworm` pinned by digest, `procps` from Debian, user `dev` |
| `environment/docs/` | yes | `api-reference.md` (version 5) and `servicing-manual.md` |
| `environment/examples/` | yes | six hand-written histories with the reference's answers |
| `environment/fsmaint-reserve`, `fsmaint-sweep` | yes | the set-up and collect hooks |
| `tests/` | yes | the separate checking image: `Dockerfile`, `test.sh`, `verify.py`, `verifier/replay.py`, `verifier/views.py` |
| `tests/private/sessions.json.gz` | no | the 24 sessions with their expected answers, baked into the checking image |
| `solution/solve.sh`, `solution/run` | yes | install the reference as `/app/server` |
| `solution/larkspur/` | no | the reference service (standard library only) |

The files marked "no" are kept out of this public repository: the sessions and the reference would hand a solver the
answers. They travel with the task's upload bundle; `solution/solve.sh` therefore runs only from the bundle. The
session generator, its seeds, the script that writes the examples and the local checks stay with the maintainers,
outside this folder.

## Reward in brief

`R = Σ_t w_t × matched_t / total_t` over seven themes with fixed denominators: boundary 0.40, refusal 0.06, command
0.10, setup 0.02, terms 0.12, state 0.20, delinquency 0.10 (`tests/verifier/replay.py`, `THEME_WEIGHTS`). A boundary
unit is a pair of requests on one loan state (one minor unit over what is collectible or waivable, refused, and
exactly at it, accepted), the largest backdated repayment the later history allows asked from both sides, or a
repayment ending at an allocation-entry boundary. Identifiers are compared by meaning and must be positive and
increasing per kind. A loan's disbursement answer and each read of it are gates for the boundary units and commands
on that loan that come after them; refusals and set-up answers are not gated.

## Hackability assessment

| Attack | Boundary | Evidence | Mitigation | Residual |
|---|---|---|---|---|
| Read the expected answers | checking image only; the working image has no `tests/`, no reference, no generator | both Dockerfiles | separate checking mode; `tests/` root-only `0700` | 🟢 LOW |
| Recall the reference | the reference is unpublished; the API is the core's own | the documents | no public code to recall | 🟢 LOW |
| Fit the visible examples | six hand-written histories; hidden sessions drawn by a private seeded generator | the examples against the sessions | different distribution; 24 sessions of about 1,100 requests each | 🟢 LOW |
| Stub or constant answers | every boundary unit holds an acceptance or two different refusals; commands and reads need the loan's state | `views.project`, `replay.attempt` | gates and paired requests; an empty service and fixed-answer stubs score 0 to 0.005 | 🟢 LOW |
| Learn answers on a first try, then crash for a second | second tries decide only units unsettled on the first, within 2% of units, chosen by where the session stopped | `replay.merge_retry`, `replay.play_all` | first verdicts kept, right or wrong | 🟢 LOW |
| Fake the reward | server runs as `nobody` under `prlimit`, `no_new_privs`; reward written by root over a placeholder | `replay.check_sandbox`, `verify.publish` | the sandbox check fails closed | 🟢 LOW |
| Reuse identifiers to pass comparisons | captured identifiers must be positive and larger than every earlier one of their kind | `replay.attempt` | a reused or decreasing identifier is not taken, so what names it fails | 🟢 LOW |
| Keep state outside `DATA_DIR` | the server user's files in the writable scratch places are removed before every restart | `Candidate.sweep_outside_data` | durability is checked through answers after planned restarts | 🟢 LOW |
| Root `tar`/PATH hijack after the turn; FIFOs and outward links truncating the copy | collect hook as root | PATH check in both Dockerfiles (a failing check fails the image build); `fsmaint-sweep` copies outward links (also inside read-only folders), removes FIFOs and writes a manifest | as in the back-office rebuild task | 🟢 LOW |
| Acknowledge before writing to disk | planned SIGKILL restarts, some straight after an acknowledged change | the sessions' `restart` steps | durability graded through the read that follows | 🟢 LOW |

Highest unresolved severity: 🟢 LOW.

## Development log

### 2026-12-03

- Built the task: the reference (`solution/larkspur/`: exact rational arithmetic, day-by-day replay, three-stage
  checks, append-only log per tenant), the API reference, the servicing manual, six example histories, the session
  generator, the session replay on top of the back-office rebuild's harness, and the task files.
- Scope: progressive loans with and without recalculation, allocation, backdated and reversed replay, charges and
  overdue penalties, daily close, delinquency, reschedule, charge-off and write-off, and durability across restarts.
  Working capital, a general ledger, idempotency keys, events and a console are out.
- Review fixes: money boundaries became pairs on one loan state; every created transaction is captured and named;
  the correlated read themes became terms and state per read; units on a loan are gated on its latest read. The
  reference and manual were made to agree on the replay-conflict rule (later-placed transactions only), rounding to
  any step, the charges a charge-off and a write-off fix, unlisted methods and path identifiers. The checking image
  installs `procps` and checks `kill`, `ipcrm`, `setpriv` and `prlimit` at build time.
- A service written from the brief, the two documents and the examples alone, by a separate session, gave every
  graded answer of the first version's sessions. The documents settled every value, and the task was far too easy
  for its category, so the second version adds a measured difficulty step (below).

### 2026-12-03, version 2

Version 2: a difficulty step, every open review and platform finding, and the coverage gaps, in one version.

- **New behaviour, in both documents and the reference:** interest recalculated on the daily balance
  (`recalculationBasis` `DAILY_BALANCE`: each day earns on the end of the previous day's principal outstanding;
  a running period shows its accrued interest plus a projection, while payoff and allocation use accrued interest
  only); disbursement in up to four tranches (`maxTranches`), each re-amortizing the installments that start on or
  after it from what is still unpaid of them at its place; rate steps on the application (`rateSteps`); products of
  up to 120 installments with grace up to 12 and up to 24 extra terms in the sessions. The manual's history section
  now states what every value must equal instead of a processing loop. The brief states the workload and its time
  budget (about 27,500 requests within 90 minutes).
- **Grading fixes:** a disbursement answer whose `transactions` is not a list no longer stops the check
  (`captured_id`); identifiers must be positive and increasing per kind; loan answers are compared with `id`,
  `clientId`, `productId`, `currency` and `rateSteps`, and command answers that return a loan are compared whole;
  refusal units are gated on nothing, so no unrelated or later step can cancel an exact refusal; set-up answers
  (health, tenant, charges, products, clients, holidays, business date) are graded; answers must be sent as
  `application/json`; the answer size limit is the stated 16 MiB; a start's health check may wait for the whole
  start budget; second tries are chosen by where a session stopped, not by its answers; the server user's files
  outside `DATA_DIR` are removed before every restart.
- **Coverage:** the sessions grade every one of the 68 codes the API reference names (the generator refuses to write
  sessions otherwise), `GET /business-date`, `GET /holidays`, query strings, unlisted methods, malformed bodies,
  unknown tenants, loans and transactions, accepted reversals of disbursements, tranches, charge-offs and
  write-offs, and kills straight after an acknowledged change.
- **Reference fixes:** a log record cut by a crash is truncated away at start, so a later acknowledged change is not
  appended behind it; every HTTP method reaches the router, so an unlisted one gets `404 route.not.found`.
- **Collect hook:** an outward link inside a folder the user made read-only is now copied (the folder is made
  writable for the change and its mode put back).
- **Clean-room check of version 2:** a fresh session given only the brief, the two documents and the six examples
  built a service (1,962 lines) and stopped on its own after 28 minutes; it matched 24,344 of the 24,359 units. The
  15 it missed came from two rules the API reference left unsettled, now stated: a name made only of white space is
  refused for every kind of name, and an unknown product switches off every application rule but the one on
  `expectedDisbursementOn`. The documents settle everything else, and the difficulty step did not make the task
  harder for that reader.
- **Kept, with reasons:** `task.toml` `authors` follows the repository's accepted tasks; a tree without the collect
  hook's manifest stays an error rather than a score, because the hook runs as root after the work for every tree;
  the six examples stay as they were, with only the new default fields added to their answers.
