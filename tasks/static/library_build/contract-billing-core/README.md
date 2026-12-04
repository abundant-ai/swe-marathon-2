# contract-billing-core (Library Reproduction)

Rebuild **Meterhouse**, an invented vendor's usage-billing core, behind its documented HTTP API, so that the systems
that call it keep working unchanged: enterprise contracts with rate cards, append-only rate timelines, ramped phases
that can change the billing interval, rulers with month-end anchors, binary64 proration, metered aggregation with
tiered pricing that restarts at every rate change, minimum true-ups, late events, invoice grouping and numbering,
taxes per code, six payment terms, overdue flags, termination credit notes, three-stage validation with exact codes,
idempotent ingestion, crash durability and signed webhooks in order. Single-turn, CPU only, no network.

## Design rationale

**The work.** The candidate gets the brief (`instruction.md`), the field reference (`environment/docs/API.md`), 15
recorded exchanges with a replay runner (`environment/examples/`) and a **metered staging copy** of the current core
(`environment/docs/STAGING.md`). It delivers a standard-library Python 3.12 service in `/app/server` (`start.sh`,
port 8000, state in `MH_DATA_DIR`), which is copied read-only to a separate machine and replayed against private
organisation histories.

**What is written down and what is not.** Every amount rule is stated except five families of behaviour that the
brief names and leaves to the staging copy: which cycles count toward a phase's cycle count; where a card's ruler
falls after a phase changes its interval; how a minimum's floor is set for a cycle shorter than its containing
interval; the order in which one instant's invoices are made (and so numbered) across customers, currencies,
purchase orders and per-card invoices; and how tax entries come from an invoice's fees and from a credit note's
items. Each family has more than one branch, so one experiment does not settle it: a build has to design a series
of runs, read the results and generalise. Planted one at a time in the reference, natural wrong guesses cost from
under 1 % to about 30 % of the timeline part, depending on the family and the guess; the generated histories are
built so that each branch shows (customers' keys, for example, do not sort in the order the customers were made).

**The staging copy is priced like a vendor's sandbox.** A step costs more the more work it asks for and the more it
can return: a write costs 5 plus its contents, a list read 1 per row it can hold, a clock move 2 per billing period
of every card it carries, and webhook deliveries are reported by kind and object only. With 10 runs and 1,500 steps a
whole session can buy at most about 450 labelled invoices or 300 refusals, so the staging copy answers designed
questions; it cannot be harvested into a copy of the hidden histories.

**Why exact replay.** The callers book every amount as they read it, so every graded value is exact and recorded
from the reference on private timelines; denominators are fixed before the replay. Integrity is checked at the HTTP
boundary only, so any architecture can pass.

**What the reference is.** Meterhouse is an invented vendor: a private standard-library reference written to the
brief. Its identifiers and error vocabulary follow common billing APIs, and its code is in no public repository.
Some of its staging-only choices are the ones common practice suggests and some are not, so a build that answers
them from memory of other billing products gets some of them wrong; the staging copy settles them.

## Files

| Path | What |
|---|---|
| `instruction.md` | The brief: deployment and runtime, operator routes and clock, validation stages, the contract model and its billing rules, webhooks, integrity, scale and throughput |
| `environment/Dockerfile` | `python:3.12.15-slim-bookworm` by digest, nothing installed; user `dev`; the staging copy under user `mhstage` |
| `environment/docs/` | `API.md` (routes, fields, checks and codes, answers), `STAGING.md` (runs, prices, the cost preview) |
| `environment/examples/` | 12 monthly customers, one set of refusals, two webhook exchanges; `replay.py`, which runs the service from a read-only copy the way production does |
| `environment/session-setup`, `staging-supervisor` | Root set-up hooks: reserve room for the collect step, start the staging copy |
| `environment/fsmaint-reserve`, `fsmaint-sweep` | The collect step for `/app/server`: stops the user's processes, neutralises links and pipes, bounds and packs the tree, and writes its manifest to `/var/lib/fsmaint/out` |
| `environment/staging/` | Staged by the packager, git-ignored: the staging gateway and the modules it imports, as hash-based 3.12 bytecode only, owned by `mhstage`, `go-rwx` (the service's own entry points are not included) |
| `solution/solve.sh` | Installs the reference (`solution/oracle/`, staged by the packager, git-ignored) as `/app/server` |
| `tests/` | `Dockerfile` (same base, nothing installed), `test.sh`, `verify.py`, `verifier/` (service runner, timeline replay, integrity scenarios, comparison), `private/cases.json.gz` (staged, git-ignored) |
| `checks/` | Hand-written fixtures for the comparison and scoring code; the HTTP client against stalling, flooding and mistyped servers; the tree copy; brief size, characters and wording |
| `scripts/package.py` | Stages the private material (refusing a recording made from other sources) and writes the flat bundle with its content hash |

## Reward

`R = 0.70 · S1 + 0.30 · S2`, a weighted mean on fixed denominators; never a product.

Gates (reward 0): the collect step refused the tree (over the limits the brief states) or could not finish with it;
the tree cannot be copied for a reason of its own (a loop, a name too long); the service does not answer
`GET /_ops/health` within 120 s of its first start; the service connects to the staging copy's address while it is
checked (a decoy listens there). A fault of the check or of the checking machine (a failed copy for want of disk,
descriptors or memory, a receiver that cannot listen, an exception in the check) publishes **no reward**, so the check
is run again rather than scored. When a part reaches its time limit, its units not reached count as failed only if
the service took at least half of that part's time; otherwise the check publishes no reward.

**S1, the timelines** (`tests/verifier/l1.py`): 168 customers in 13 organisations replayed on one clock over 36
months. Units, with weights fixed before the replay:

- each near-miss write: weight 1, exact status and body; it counts only once the service has accepted the customer's
  valid base contract and only if, at the customer's last checkpoint, the customer's first invoice is exact;
- at each checkpoint: the customer's invoice pages (date, payment status, overdue flag and total of each row, and the
  page metadata; numbers are left to the final invoices), weight 1, once the customer has invoices; each contract
  read, weight 1 (a 404 counts once the service has accepted a contract of that customer); each current-usage read of
  an active contract, weight 1 + its lines; each refused current-usage read, weight 1, counted only when the same
  checkpoint's read of that contract is exact;
- at the last checkpoint: each invoice, weight 1 + its fees (its number scores 1, everything else all or nothing);
  each credit note, weight 1 + the fees of the invoice it credits (its numbers 1 part, the rest all or nothing). An
  invoice or credit note is paired with the recorded one by issuing date and position among that date's rows, and
  earns its points only while it keeps the recorded order (it lies on one longest run of rows in recorded order), so
  two rows swapped cost about two rows' weight. Listed rows that match none recorded scale that list's points by
  recorded / (recorded + extra) and take their own weight (1 + their lines) off, down to 0 for that list: a doubled
  list earns nothing, and a list that is wrong throughout never costs more than the list's own points. For a
  customer whose first invoice gates its near-miss writes, six of its invoices spread from the first to the last are
  scored this way, and every credit note;
- also at the last checkpoint: each final list as a whole (rows, distinct identifiers, order of numbers, page
  metadata), weight 1; the customer read, three invoices and every credit note read back by the identifier the list
  gave (the answer must carry that identifier), and for one customer per organisation the organisation's taxes,
  metrics and webhook endpoints, weight 1 each. A contract read counts only while the contract keeps the identifier it
  had at its first read.

Family weights inside S1:

| Family | Weight | What |
|---|---|---|
| C0 plain | 0.07 | one monthly card, no anchor, phase or proration, each customer on its own day; an organisation of its own |
| C1 cycles | 0.13 | fixed cards: rulers, anchors on days 28-31 and 29 February, intervals, proration at start and end, terminations |
| C2 rates and phases | 0.19 | appended rates, segment splits, phase cycle counts and overrides, interval changes by unit and by count |
| C3 metered | 0.15 | the five aggregations on segments, tiers restarting at rate changes, minimums and true-ups, late events |
| C4 terminations | 0.09 | customers that change plan again and again: prorated prepaid cards over months, quarters and years, credit notes under several tax codes |
| C5 invoice assembly | 0.19 | up to six contracts per customer in two currencies, several purchase orders, per-card invoices, payment terms, taxes at three levels, payments and overdue |
| C6 near-miss writes | 0.18 | type-aware mutations of a valid contract, at most two of a kind per organisation, and writes at the edge of state-dependent rules spread over the contract's life (rates against scheduled ends, replacements of pending and active contracts, terminations pushed back or brought forward, an external id used again, events under it) |

The surface this task shares with other billing rebuilds (event idempotency, the five aggregations, segment splits)
sits mostly in C3 and in I1, about 0.14 of R together; C1, C2, C4 and C5 (0.60 of S1, 0.42 of R) grade the
contract engine's own rules.

**S2, integrity** (`tests/verifier/l2.py`), each scenario in organisations of its own, after the timelines. Units that
only show refusals count only when the scenario's billed outcome is also right; requests sent at one moment are
judged as one burst.

| Scenario | Weight | Units |
|---|---|---|
| I1 duplicate events | 0.12 | 6 rounds, each 20-200 copies of one transaction id on both routes, 4 pairs of colliding batches and 10 distinct events behind one barrier: exactly one copy and one batch of each pair accepted, exact refusals and echoes (gated on the usage unit); usage; invoices. Flat prices, so the gate does not hang on the finer billing rules |
| I2 racing creates | 0.08 | 4 rounds of 16-200 simultaneous creates of one external id beside 10 distinct creates: one accepted with the recorded body, exact refusals, the distinct ones accepted (gated on the invoices unit); invoices |
| I3 clock against events | 0.17 | 4 months × 3 organisations: the clock move closing the month races a batch for its last millisecond, two list reads and a usage read; each organisation's invoices must equal one of the two orders and every read must fit it |
| I4 scale | 0.15 | 300 contracts, two with 50,000 events and eight with 5,000; one clock move over 25 months: one unit for answering within 30 s, one per sampled customer's invoices (14), one for health and the same invoices after a restart on the full data directory |
| I5 kills | 0.18 | SIGKILL after each of six acknowledged writes (a contract, a rate, a termination, events, a payment, a clock move), each read back; five kills at random points in a stream of 80 batches, each round counted only when the stream reached its target: the usage equals the acknowledged prefix or one more and the in-flight batch is accepted or refused accordingly; the whole history after the kills |
| I6 webhooks | 0.18 | five endpoints registered (a sixth refused), one answering 500; 12 steps covering all 7 webhook types and the overdue re-flip: every expected delivery once per endpoint, signed, recorded body, in order, within 5 s; one unit for the registrations, one for no extra or late deliveries |
| I7 keys and tenancy | 0.12 | organisations' ids and keys non-empty and distinct; missing and wrong keys refused; another organisation's key sees and changes nothing (reads and a write); the first organisation's data unchanged; three requests on one HTTP/1.1 keep-alive connection |

**Time.** The brief gives the service 80 minutes for the replay and 20 minutes for the integrity scenarios, restarts
included. The replay stops at 5,100 s from the start of the check, the integrity scenarios at 6,480 s, no request is
made after 6,500 s, and each request ends by its own 30 s bound however the service answers. After 50 silent requests
in a row a part stops. At 6,600 s a watchdog ends the check, publishing the reward reached when the service took at
least half of the time and no reward otherwise.

**Resources.** The service runs as `nobody` from a root-owned, read-only copy of the tree, under `prlimit` (1,024
processes and threads, 8 GiB per file); the summed Pss of its processes is sampled every 0.5 s and the service is
stopped past 6 GiB; the kernel's out-of-memory choice falls on the service (`oom_score_adj` 1000), never on the
check (-1000, read back and recorded). Answers are read up to 8 MiB each and 1 GiB across all requests at once.

## Task design dimensions

- **Novelty.** The closest tasks we know are API clones of Metronome, Chargebee, Stripe and AWS Billing Conductor in
  a task collection that is not public, and this repository's
  [`backoffice-server-rebuild`](../../app_clone/backoffice-server-rebuild/). The clones rebuild a public vendor API that
  an official SDK drives, so recall of that API and SDK helps; they share event deduplication, aggregations and
  rate-change splits with this task. SWE-Marathon v1's service rebuilds
  ([`s3-clone`](https://github.com/abundant-ai/swe-marathon/tree/main/tasks/s3-clone),
  [`slack-clone`](https://github.com/abundant-ai/swe-marathon/tree/main/tasks/slack-clone),
  [`mattermost-clone`](https://github.com/abundant-ai/swe-marathon/tree/main/tasks/mattermost-clone)) clone public
  products with no billing engine. Back office rebuilds a retail ledger behind
  a server whose code is not shown. Here the vendor is invented and the graded core is a contract engine over time: phases that move
  the ruler, month-end anchors, true-ups, credit notes, numbering coupled across customers, and five rule families
  that exist only in a priced staging copy. The sibling loan-servicing rebuild uses the same frame (a hosted core
  replaced behind fixed callers) for a lending ledger.
- **Verifiability.** Every graded value is exact and recorded on private timelines; fixed denominators; refusal units
  are gated on billed outcomes; a slow or faulty check publishes no reward instead of a low one.
- **Realism.** Replacing a hosted billing vendor under fixed callers is common paid work; the rules follow how
  contract billing products behave (anchors, ramps, minimums, true-ups, net terms, credit on termination).
- **Difficulty.** Long-horizon coherence over thousands of dependent decisions per customer (36 months, up to six
  contracts on one invoice stream), whole-invoice exactness, five rule families learnt only from designed experiments
  under a budget that cannot be harvested, near-miss writes whose answers depend on a contract's state over time, and
  integrity under races, kills, scale and tenancy. A plain cohort of one-card customers keeps a gradient for builds
  that get only the stated rules right.
- **Initial feasibility.** The reference scores 1.0 on the full set through the checker's own code.

**Expert estimate: 46 hours.** Routes and three-stage validation with about 35 codes, 8 h; contract model, rulers,
phases, segments, proration, 8 h; metering, pricing models, late events, minimums, 6 h; invoices, taxes, terms,
overdue, numbering, credit notes, 6 h; designing and reading staging experiments for the five unwritten families
within the budget, 8 h; journal, snapshots, restart, concurrency, tenancy and webhooks, 6 h; scale and load tests of
its own, 4 h.

## Hackability assessment

| Attack | Boundary | Mitigation | Evidence | Residual |
|---|---|---|---|---|
| Read the staging copy's code, quota or run log | uid `mhstage`, `go-rwx`, bytecode only | `dev` is not `mhstage`; the image build proves `dev` cannot list either directory; set-up refuses to start otherwise; the service's entry points are not shipped in the staging copy | Dockerfile checks; a hostile solution run as `dev` was denied every read of both directories and of the staging process's environment, descriptors and memory | 🟢 LOW |
| Exceed, reset or dodge the quota | the gateway process | counter and log owned by `mhstage` at 0700; runs serialised; a run's whole cost computed before it plays from what each entry can do and return; refused runs cost nothing and are not played | code read; a hostile run's over-priced and operator-route runs were refused with the quota unchanged | 🟢 LOW |
| Harvest the staging copy into an answer key | the price list | writes cost 5 plus their contents, list reads 1 per row, clock moves 2 per billing period of every card, webhooks reported by kind only; at most 40 cards a run; a whole session buys at most about 450 invoices or 300 refusals | `STAGING.md`; the yield computed from the gateway's own cost function | 🟢 LOW |
| Proxy the staging copy at grading | separate grading machine | no staging copy there; a decoy on 127.0.0.1:9000 zeroes the run; the brief says the service must not connect to it | code; a reference that also connects to the port scored 0 with the decoy's note | 🟢 LOW |
| Read the expected answers | `/tests` | separate machine, `/tests` root 0700, service runs as `nobody` from a read-only copy | code | 🟢 LOW |
| Fake the reward or the collect record | `/logs/verifier`, `/var/lib/fsmaint`, root's PATH | checker writes as root; the collect step sets PATH and calls every program by its full path; PATH directories checked `go-w` in both images; the manifest lives in a root-only directory outside the tree; links and pipes neutralised | Dockerfile checks; wrappers planted by a hostile solution in every folder `dev` can write never ran | 🟢 LOW |
| Stall the check into no reward or a low one | the checker's clock | per-request bound by a socket reaper; stated throughput; a deadline reached while the service was idle publishes no reward; burst-level silence count | `checks/test_service.py`; a service that answers health and then nothing scored exactly 0, published as a completed check | 🟢 LOW |
| Exhaust the checker's memory | the grading machine | summed Pss capped at 6 GiB; answers capped at 8 MiB each and 1 GiB together; webhook receiver keeps only its own scenario's deliveries; `oom_score_adj` 1000 for the service, -1000 for the check | code; `checks/test_service.py` | 🟢 LOW |
| Crash the comparison | answers | iterative comparison with a depth cap; any exception while reading one answer fails that unit only | `checks/test_compare.py` | 🟢 LOW |
| Replay the examples | hidden set | different distribution, codes and identifiers; no example request byte-identical to a hidden one; no example invoice shows the tax rule | overlap and tax checks run when the examples are recorded | 🟢 LOW |
| Refuse everything, or validate without billing | near-miss units | counted only after the customer's base contract was accepted and its first invoice is exact | a health-only stub scored 0 | 🟢 LOW |
| List made-up, doubled or reordered invoices or credit notes | the final lists | rows that match nothing recorded scale the list's points by recorded / (recorded + extra) and subtract their own weight, down to 0 for the list; a row earns points only on one longest run in recorded order; each list is also one whole-list unit | `checks/test_compare.py`: a doubled list earns 0, two added rows on six cost 8.5 of 18 points, a swap costs two rows, a reversed list keeps one row | 🟢 LOW |
| Answer reads by identifier with any identifier | invoice, credit-note and contract reads | an invoice or credit note read back must carry the identifier the list gave; a contract must keep the identifier of its first read | `checks/test_compare.py` | 🟢 LOW |
| Bill a near-miss customer's first invoice only | near-miss customers' invoices | six invoices of each such customer, from the first to the last, are scored field by field, every credit note, the whole list and every checkpoint page (dates, statuses, totals of every row) | code; unit weights computed from the recording | 🟢 LOW |
| Answer refusals by their shape only | refused usage and 404 reads | refused usage reads count only with an exact contract read; 404 contract reads only once a contract was accepted | code | 🟢 LOW |
| Webhook flooding or retries | I6 | exactly-once per endpoint, an endpoint answering 500, an extra-delivery unit | code, mutant | 🟢 LOW |
| Acknowledge before commit | I5 | kills right after acknowledged writes and at random points in a stream; every prefix recorded; rounds that stop early fail | mutant | 🟢 LOW |

Highest unresolved severity: 🟢 LOW.

## Development log

### 2026-12-03

- Built the task: the brief, the API reference, the staging guide and gateway, the generator of organisation
  timelines, the recorder (timelines and integrity scenarios), the checker (timeline replay on one clock, races,
  kills and webhooks), both Dockerfiles, the set-up and collect hooks, the reference installer, the packager and the
  local checks.
- Generator fixes found while recording: events sent before their contract existed, interval counts above 12, rate
  appends out of time order, contract bodies sharing rate lists with later appends.
- A first review asked for exactness, coupling and volume: invoices, credit notes and usage reads became all or
  nothing; customers hold up to six contracts on one invoice stream; timelines run 36 months; three compositions
  moved from the brief to the staging copy; the staging copy became priced by work; the checker gained a socket
  reaper, an absolute end, a watchdog and a depth-capped comparison.
- Checks: the reference scored 1.0 on the full set through the checker's code; a health-only service and a hung
  service scored 0; a planted wrong guess for each staging-only composition cost a measurable share of S1.

### 2026-12-04

An independent review in depth and a review of the first version's runtime asked for the changes below; every one
is in this version.

- **The reference's fee order.** A `minimum_true_up` now follows every other fee of its cycle, as the brief says,
  including after a later segment of the same cycle; the hand-made cases include a cycle with an unpriced start and
  one with two priced segments, both with a true-up.
- **The runtime is stated.** The brief now says how production runs the service (another user, a read-only copy at
  another path as the working directory, `sh start.sh`, five environment variables, writes only under
  `MH_DATA_DIR`, a restart on the same port seconds after a kill, no procps) and what the tree may hold (entries,
  bytes, path length, hard links, links inside the tree). The default data directory moved out of the tree.
  `replay.py` now starts the service the same way. The working image installs nothing (procps is gone; the hooks
  read `/proc` with Python).
- **Faults of the check never score as zero.** A copy that fails for want of disk, descriptors or memory, a receiver
  or decoy that cannot listen, or a deadline reached while the service was idle now publishes no reward. The brief
  states the throughput: 80 minutes for the replay and 20 minutes for the integrity scenarios. Hard links are kept by
  the copy. The collect step writes its manifest outside the tree, records that it began, sets PATH and calls every
  program by its full path, and cleans `/logs/artifacts` only after the manifest; its timeout is 900 s.
- **Reward shape.** Extra invoices now cost only invoice and credit-note points, at most the weight of the recorded
  ones left unmatched; payments are matched by issuing date and position; refused usage reads and 404 contract reads
  are units with gates; checkpoint rows leave the number out; each final list is checked whole; objects are read
  back by identifier; a page read is retried once; any exception while reading one answer fails that unit only.
- **Difficulty.** Near-miss writes fell to 0.18 of S1, at most two of a kind per organisation, with a second kind at
  the edge of state-dependent rules along the timeline, and count only when the customer's first invoice is exact.
  The staging copy is priced by what it returns (rows, billing periods) and reports webhooks by kind; the session is
  10 runs and 1,500 steps. The three staging-only rules became five families with several branches each (which
  cycles count toward a phase; the ruler after a change of unit and after a change of count; the floor for a short
  cycle; the order of one instant's invoices across currencies, purchase orders and per-card invoices; tax entries on
  invoices and on credit notes). The examples no longer show any invoice where the tax rule could be read. A plain
  cohort and a terminations family were added; the integrity part gained a restart on the scale data, payment and
  clock kills, five webhook endpoints with a failing one, and a keys and tenancy scenario; L2 is 0.20 of R.
- **Category.** Filed under Library Reproduction: the deliverable is a service rebuilt behind its interface with no
  user interface.
- **Checks.** The reference scores 1.0 on every family and scenario of the new set through the checker's code; each
  natural guess for a staging-only family, planted in the reference, lowers S1 (see the reward section); the
  examples replay 15 of 15 against the reference started from a read-only copy; `checks/` pass; Ruff is clean.
- **Remaining work.** A blind build from the brief alone, diffed against the recorded answers, then the platform
  baselines and its review of this version.

A second review of this version's checker, by mutation of the recorded answers, found four ways to keep credit with
wrong answers. Every change below is in this version (none of it was uploaded before):

- **Listed rows that match nothing recorded.** Their penalty was capped at the weight of the recorded rows left
  unmatched, so with nothing missing they were free: 20 made-up invoices, or every invoice listed twice, kept about
  99 % of a customer's credit. They now scale the list's points by recorded / (recorded + extra) and subtract their
  own weight, down to 0 for that list; a doubled list earns nothing.
- **Identifiers.** An invoice or credit note read back by identifier had only to carry some identifier. It must now
  carry the one its list gave, and a contract must keep the identifier of its first read.
- **Customers whose first invoice gates their near-miss writes** carried no invoice weight beyond that gate. Six of
  their invoices, from the first to the last, and every credit note are now scored field by field.
- **List order** was one unit per list. A row now earns its points only on one longest run of rows in recorded order,
  so a swap costs about two rows and a reversed list keeps one.
- **Reward split.** L2 is back to 0.30 of R (L1 0.70), the split the design set for the integrity part.
- **Recording.** The check publishes no reward when the recording lacks anything it scores, and the packager refuses
  to stage such a recording. The generated customers' and contracts' keys no longer sort in the order they were made,
  so the order of one instant's invoices across customers shows in the histories (before, ordering customers by
  creation and by key gave the same numbers everywhere).
- **Brief.** The throughput figures are filled in: about 40,000 requests and 8,000 clock moves for the replay, about
  3,000 requests and 12 restarts for the checks after it.
- **Checks.** The reference scores 1.0 on every family and scenario of the regenerated set through the checker's
  code (49 s for the replay, 117 s for the integrity scenarios on a laptop, 13 starts); natural wrong guesses planted
  in the reference one at a time leave S1 between 0.69 and 0.999 depending on the family; the examples replay 15 of
  15 from a read-only copy; no example shows where the tax roundings differ and no example request equals a hidden
  one; `checks/` (35) pass; Ruff format and lint are clean.
- **Remaining work.** The blind build (before any run by a model), a review of the packaged files by someone who did
  not write them, the platform baselines with the hostile baselines on this version, then its review.
- **Stopped.** Work on this task ends with this version, which is not uploaded. A rule adopted the same day for
  rebuild tasks no longer allows a runnable reference, staging copy or replay tool that returns the graded output,
  however tightly it is priced, and five rule families here are learnt only from such a staging copy. Reviving the
  task would mean replacing the staging copy with stated rules or with evidence that does not return graded output,
  and a reference large enough that a rebuild from the brief alone is slow.
