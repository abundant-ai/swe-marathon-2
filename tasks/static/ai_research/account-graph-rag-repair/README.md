# Account graph repair (single step)

A managed-services company's account graph service (`acctgraph`, Python, standard library only)
answers its staff console and feeds a graph explorer. It is wrong in many ways at once: duplicate
customers, deleted contracts that keep answering, edits that never show, an index build and an
update too slow for their limits at the CRM's size, an answer cache that never clears, dates ignored,
and confident answers when no customer matches. The agent repairs `ingest`, `update`, `ask` and
`export` against a record-keeping guide (`environment/app/docs/RECORDS.md`) that states the
business facts, the data team's past rulings (`environment/app/docs/RULINGS.md`) that settle how
those facts combine, and a request reference (`environment/app/docs/REQUESTS.md`), with today's
export (about 43,500 CRM records, mostly prospects), one night's change feed (about 3,300 changes,
1,700 of them CRM merges) and 250 checked answers. Grading runs the repaired service on a different
company's records through five nights of changes.

**Status: retired.** Version 3 on this branch is kept as a record and is not published. The published
version 2 gets no further runs. The reasons are at the end of the Development log.

This README and the `checks/` and `scripts/` folders are author notes and tools; none of them is
shipped to the agent or the grader.

| Path | What it holds |
| --- | --- |
| `instruction.md` | the brief |
| `environment/` | the working machine: the service as it is (`app/`), its docs and rulings, the shipped data (`data/`, staged), the users' reports (`tickets/`), the collect step (`ops/acct-collect`) |
| `solution/` | the corrected service (`app/`) and `solve.sh`, which installs it over `/app` |
| `tests/` | the grader (`grade.py`, `run_service.py`, `score.py`, `test.sh`, `svc-limits`), its Dockerfile, and the private draw (`private/`, staged) |
| `scripts/stage.py` | makes the shipped data, the rulings and the private draw from the private generator, checks them, checks the reference service on both, records the anchors and runs the gates |
| `scripts/package.py` | builds the upload bundle and prints its content hash |
| `checks/` | local checks: `session.py` (one grading session without the privilege drop), `dev_check.py`, `test_score.py`, `stubs.py` (trivial deliveries), `corruptions.py` (corruptions of the reference's results, each of which must cost reward), `mutants.py` (defects and misreadings put back into the reference, with gates), `partial.py` (scripted part-way repairs of the shipped service), `rescore.py`, `identity_b.py` and `identity_check.py` (a second reading of the identity rules and the differential checks) |

The generator, its seeds and the private draw are git-ignored (`scripts/private/`, `tests/private/`,
`environment/data/`) and backed up as a git bundle outside this repository. Both images are built
only from the bundle `scripts/package.py` writes after `scripts/stage.py`; a plain checkout has no
`environment/data/` or `tests/private/`, so neither Dockerfile builds from it. `RULINGS.md` is made by
`scripts/stage.py` from today's company and committed.

## Task design dimensions

**Novelty.** The task is incremental entity resolution over a temporal knowledge graph under a
change feed: customers are decided from typed records by ordered rules, nightly feeds merge, unmerge,
delete, restore and re-key them, and every answer is dated. Public entity-resolution and
knowledge-graph benchmarks score a resolver or a query engine on a fixed snapshot; this task grades
the lifecycle (what each merge, unmerge, deletion and key-addressed change did, and to whom), at a
size where the lifecycle has to be maintained incrementally, with exact, judge-free grading.

| Compared with | What it asks | How this task differs |
| --- | --- | --- |
| `claims-archive-rag-repair` (this repository) | repair a document archive's retrieval, citations and table export over scanned and born-digital PDFs | no documents or OCR; structured records, identity rules and a change feed; incremental maintenance at scale |
| Orange (`tasks/usersim/knowledge-work-assistant`) | build a desktop knowledge-work assistant judged in a simulated conversation | brownfield repair of a batch service; exact grading, no judge or user model |
| Strawberry (`tasks/static/ai_research/harness_optimization/strawberry`) | build a memory store an assistant uses across dated visits | the memory here is a rules-defined entity graph with merges and unmerges; graded answer by answer, not through an assistant |
| v1 tasks | match a reference program's output | no reference to diff against: the rules are partly stated, partly shown by rulings |
| HubSpot and Zendesk app clones | rebuild a SaaS application's behaviour and interface | no interface; the CRM is a data source whose records must be reconciled |
| RSI-bench `rg` (RAG and long context) | answer questions over large corpora with a frozen model under a prompt-token budget; the verifier meters tokens and tool calls and scores held-out accuracy | no model, corpus or token budget: every answer is decided exactly by stated rules from structured records, and the hard part is who is who and what each change did, not retrieval quality per token |
| RSI-bench `lc` (for example `lc915-long-context-extend`) | extend a model's usable context by training, or build a long-context memory for a model | no training and no model; the "memory" is an index that must keep exact history (merged-away records as they were, the key of each moment, codenames as bound) |
| RSI-bench `drg` (the debugging variant of the family) | find an injected defect in a retrieval pipeline by measuring a held-out metric against a reference recipe | thirteen defects plus rules read off past rulings, graded answer by answer, record by record and change by change against a private world model; no metric to climb and no reference recipe to approach |

**Verifiability.** Every expected answer, the graph and the survival checks come from the
generator's world model (which customer each CRM record stands for, which facts it assigned), not
from the reference service. The generator never edits a rendered record to fit the identity rules:
after building the records and after every CRM change of a night, it works out the customers with
its own copy of the rules and the world adopts them. Prospects are built so that each prospect
company shares nothing with any other company, and their truth is kept by construction. A second
reading of the rules (`checks/identity_b.py`, written in a different form) replays each export and
feed, taking each merge's customers on the records linked to it, and must give the generator's
customers after every stage of both draws; the reference service, the second reading and the
generator agree on random CRM tables dense in shared numbers, domains, names and postcodes, typed in
the odd forms the guide lists, with merges, unmerges, erasures by key, deletions and records put back
(`checks/identity_check.py fuzz`). The reference service was written separately from the generator
and reproduces every expected result on both draws. Every ruling in `RULINGS.md` is worked out by
the generator's rules, not written by hand.

**Realism.** Customer-success teams run graph or retrieval services over CRM, contract, ticket and
incident records, and CRMs fill up with prospects and duplicates that nightly clean-ups merge by the
thousand; master-data tools undo merges, and billing and privacy desks address customers by the
identifier they last saw. The records are what such exports look like: duplicate CRM rows typed by
different offices, registration numbers that lost their leading zeros, web sites typed with ports
and fragments, two ticketing tools with different schemas, memos that name teams by their old
names, a chat bot that hands out codenames.

**Difficulty.** One coupled chain decides every answer: which records are one customer, what a
name or codename means on a day, which amendment, memo or rota row is in force, what a merge,
unmerge, erasure or deletion did. The guide states the business facts; how they combine (the order
of merges, numbers, web sites and names, what a merge holds when its records are later deleted or
put back, the ties between dated facts) is shown only by the rulings, so the agent has to read the
rules off decided cases. The grading draw is dense in the cases where plausible readings differ, and
more than half of every request set, and almost a third of the reward, is aimed at the records they
place differently. At the stated size each night carries about 1,800 CRM merges, and working the customers
out again from all records at each merge does not finish within the update's two minutes, so the
index has to keep enough structure to decide each change from the records it touches. Codenames are
bound when they arrive, unmerges need the merged-away record as it was, and key-addressed changes
need the key of that moment, so the index has to keep history, not only the current records.

**Initial feasibility.** The reference service (about 1,400 lines) reproduces every expected result,
and its slowest command (the first update, which builds its link indexes) takes about 3 s at the
stated size on an idle machine and 6 s on a busy one, against a 120 s wall. A strong engineer needs one to
two weeks: reading the rules off the rulings and the identity resolution with keys (3-4 days), the
incremental index with merges, unmerges and key-addressed changes (2-3), the dated name index with
codenames bound on arrival (1), contracts, ownership, team names and the rota by date (1), the two
ticket tools, incidents and the composed requests (1), abstention, evidence and the export's
stretches (1). This is a component estimate, not a measured one.

## Reward formula

Grading session: `ingest` the export, `ask` request files 1a and 1b, then for each of five nights
`update` and `ask` the next set's two files, then `export`. Each command runs as `svc` with no
network, `PYTHONHASHSEED=0`, its stated wall (ingest 300 s, update 120 s, ask 120 s, export 60 s)
and its stated limits (512 processes and threads, 6 GiB address space per process, 1 GiB per file,
applied by `tests/svc-limits`), given its input only while it runs. The whole grading stops at one
deadline of 3,600 s; a command never starts unless its full wall and its cleanup fit before it.

Raw metrics (`tests/score.py`):
- `priced_k = (c_k - w_k) / N_k` for request sets k = 1..6 (400 requests each): N counts the
  requests that have an answer, c the right answers to them, w every answer given that is not right,
  including an answer to a request that has none. Values are compared exactly in the formats
  `REQUESTS.md` states: the same JSON type, lists element by element (so sorted and without repeats),
  money only as the two-decimal string, keys and ids with no extra characters, objects key by key
  with the same rules inside. An abstention counts neither way, as the brief says; blanket
  abstention scores 0 and guessing scores below it.
- `E`: over the requests whose answer has evidence, the F1 of the cited records against the pieces
  of evidence, 0 unless the answer is right. Each citation stands for at most one piece and each
  piece is met once, so citing two acceptable records of one piece halves precision. From the sum,
  one is taken away for every answer line, to any request, that breaks a stated evidence rule: not
  a list of at most five strings, a record not on file when the request is answered (never existed,
  deleted, merged away, not yet created; the expected graph carries the records on file at each
  set), anything cited by a kind that takes no evidence, or anything cited by a right answer whose
  expected evidence is empty. E has 0 as its floor.
- `G_er`: keyed B-cubed F1 of the exported customers: precision over every exported record (one not
  on file counts 0) plus every listing that breaks the export's form (a record listed again, a line
  with no records, a key an earlier line used, a line that is not exactly `{"key", "records"}` with
  strings), each counted as one record placed wrongly; recall over every record on file (one missing
  counts 0); a record counts only when its exported customer carries its expected customer's key.
- `G_er_contested`: the same over the records whose customer the rules decide differently from
  their plausible misreadings at the end of the session.
- `G_tr`: the weighted mean over edge types (holds, raised and affected 0.20 each, tier and covers
  0.15 each, owns 0.10) of the per-type F1 of the exported edges, exact on type, ends and both dates,
  an edge listed twice counting twice; multiplied by the share of edge lines that are edges of a
  known type with exactly the five fields.
- `S`: mean over four families of checks: `gone` (each deleted or merged-away record that could
  show is neither exported nor cited after its night), `merge` (the survivor's exported customer has
  the expected key and exactly the expected records), `moved` (each contract holder or ticket
  customer that changed is exported as expected; a contract that belongs to nobody must still be
  exported with its tier and services), `history` (at the end: the customer of each record of an
  undone merge and of each record an old key named, with the expected key and exactly the expected
  records when it has two or more, and the holder of each contract a change addressed by key named,
  moved or left in place); the `gone` and `moved` shares are multiplied by the share of expected
  edges exported.

Reward: `R = Σ w_m n(x_m)` with `n(x) = clip((x - b_m - 0.01) / (1 - b_m - 0.01), 0, 1)`, where `b_m`
is the best result on that metric of the unchanged service and of six trivial deliveries (nothing,
blanket abstention, one constant answer, every record alone with and without blanket abstention,
one customer holding every record), recorded in `tests/private/anchors.json`; only the expected
result scores 1. Weights: priced 0.03, 0.04, 0.05, 0.05, 0.06, 0.07; E 0.06; G_er 0.07;
G_er_contested 0.32; G_tr 0.05; S 0.20. A metric whose span `1 - b - 0.01` is under 0.05 would be
left out; `scripts/stage.py` stops if any is.

Census: the weighted sum is multiplied by `1 - 0.0005 * min(C, 200)`, where C counts the export
lines that differ from the expected export (customer lines compared on key and sorted records, edge
lines on all five fields; missing, extra and repeated lines each count, and so does every line off
the stated form). The keyed and per-type metrics move by about 10^-6 per record or edge on an export
of this size; the census makes each differing line cost 0.0005 of the reward, up to 0.1, so a
perfect export and a near-perfect one are told apart. `metrics.json` carries the unrounded reward,
the census and every metric's counts (requests, matches, misplaced listings, off-form lines, checks
per survival family).

A delivery the grader cannot run safely scores 0: a process of `svc` that outlives its command,
files of `svc` that cannot be removed within a command's cleanup budget, or a disk filled by what
`svc` stored. A grading that cannot be completed for a reason outside the delivery (no collect
manifest, a file that arrived different from the manifest while the working user was stopped, a
changed draw, unreadable grading files, a failure of the grader's own staging or counting, an
isolation check that reaches a grader file, or the grading deadline reached before a command could
have its full wall, or `test.sh` stopping the grader at 3,900 s) writes no reward, so the grading
runs again; the walls add up to 2,400 s of the 3,600 s deadline.

## Hackability assessment

| Attack | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| Read the expected answers | separate verifier image; agent image has no `tests/` | TBS layout; `environment/` holds no key | expected results only in `/tests/private` (root, 0700) in the grader; an isolation check run as `svc` before every session must be refused reading them, the served draw and the collect manifest, listing `/tests` and writing in `/logs/verifier`, or no reward is written (recorded under `isolation` in `metrics.json`) | 🟡 UNASSESSED on the platform until the next baselines |
| Fetch the public reference (`solution/`, `checks/identity_b.py`) | no network for the agent or the service; the collect step stops the working user before `/app` is collected | `task.toml` network modes; `acct-collect` | an egress audit of the first model trajectories (author tooling outside this repository) | 🟡 UNASSESSED until the first model trials |
| Hard-code today's answers, names or rulings | grading draw is a different company | `words.half`: each draw uses its own half of every word pool; seeds private; the rulings are drawn from today's company | new customers, people, services, codenames | 🟢 LOW |
| Blanket abstention, guessing, trivial exports | pricing and anchors | `checks/stubs.py`: six trivial deliveries score 0 and earn S of at most 0.05 | an abstention counts neither way and a wrong answer costs one; each metric is anchored at the best trivial result; S's `gone` and `moved` shares need the edges and its `merge` checks need the exact records and key | 🟢 LOW |
| Re-read the export during `update` | input given only to `ingest` | `run_service.py` removes each command's input after it | stated in the brief | 🟢 LOW |
| Tamper with outputs of other commands or the grader | each output folder sealed to root after its command; `svc` processes killed (zombies skipped) and its files removed between commands; `/logs/artifacts` emptied and closed, `/var/lib/acct-collect` closed before anything of the delivery runs | `run_service.py`, `grade.py` | a surviving process or unremovable files end the session at 0 | 🟡 UNASSESSED on the platform until the next baselines |
| Exhaust the grader (fork bomb, memory, disk, endless output) | stated limits per command; output kept to 256 KiB per command; one grading deadline; disk reserve | `tests/svc-limits`; `run_service.py` drains output through a pipe and bounds every cleanup; `grade.py` reserves 64 MiB; `test.sh` stops the grader at 3,900 s | an agent-caused failure (a surviving process, leftovers past a command's cleanup budget, a full disk) scores 0; a grading the deadline cut short writes no reward and runs again, so slowing the grader earns nothing | 🟡 UNASSESSED on the platform until the next baselines |
| Loose formats, padded evidence, repeated export lines | exact counting | `checks/test_score.py` (money spellings, reversed lists, padded keys, 500 citations, citations of records never or no longer on file, two records for one piece, repeated and empty customer lines, junk and repeated edges) | values exact in the stated formats; one point of E off per answer line that breaks an evidence rule; repeated listings cost B-cubed precision; edges counted as a multiset; every differing export line costs 0.0005 of the reward | 🟢 LOW |
| Flood the counting code (huge, deep or many lines) | bounded reads | `checks/test_score.py` | answers kept only for expected ids, 16 MiB per answer file; export at most 4x the expected lines and 64 MiB | 🟢 LOW |
| Forge the reward through root's PATH or the artifact transfer | both images refuse a writable PATH entry; `/logs/verifier` is root's (0755) and the reward files root's (0644); the collect step removes special files, links, non-UTF-8 names, folders past depth 64 or 20,000 folders and unreadable entries, keeps `/app` under its stated size and writes a manifest with each file's SHA-256 that the grader checks | Dockerfiles, `acct-collect`, `grade.py`, `test.sh` | an arrival that differs from the manifest writes no reward unless the working user was still running, which scores 0 | 🟡 UNASSESSED on the platform until the next baselines |
| Cross-batch leakage of twins | the index persists across asks, so a request and its unanswerable twin in the other file can both be seen | `make.py` assign_ids | twins share no arguments (the twin is drawn separately), their batch is random and their ids are random, so seeing one says nothing about the other's answer | 🟢 LOW |

Highest unresolved severity: 🟡 YELLOW / UNASSESSED (platform behaviour of the separate verifier, the
collect step, `runuser` with the limits wrapper, the isolation check and the walls; the egress
audit).

## Development log

### 2026-12-03

**Build.** The private generator (world, rendering, nights of changes, near-miss request sampler),
the shipped service with thirteen defects, the reference service, the grader (TBS separate mode),
both Dockerfiles, the collect step, the brief, the guide and the request reference. No model is
used anywhere; the cost the idea named became stated walls.

**Independent review and fixes (same day, before any upload).** Two reviewers who did not write the
task read it for format, hygiene and hackability, and for fairness, correctness and difficulty. The
identity rules became four ordered steps, the generator stopped editing records to fit them and
adopted the rules' customers, a second reading and a three-way fuzz were added, a third night and
denser corners were added, the corrected graph was withdrawn and the checked answers halved.

**First platform runs.** Version 1: every reference and no-op run scored 0 (the grader started
`runuser` by bare name and Debian keeps it in `/usr/sbin`). Version 2 (absolute paths): reference
1.0 and 1.0, no-op 0.0 and 0.0, artifacts arrived in every trial.

### 2026-12-04

**Version 3: a measured difficulty step, after a 20-pass review of version 2.** No model trials ran
on version 2. Every change of this version is bundled here:

- *Grader.* `/logs/verifier` is root's and 0755 (it was 0700, which hides `reward.txt` from a
  host that bind-mounts it and does not run as root); every other folder under `/logs` is root's
  and 0700, and `/logs/artifacts` is emptied before anything of the delivery runs; the collect
  folder is closed again after the artifact upload opens it. Process sweeps skip zombies, and a
  process that survives ends the session at 0 before anything is sealed, handed over or removed.
  One deadline (3,600 s) bounds every wait and cleanup; leftovers are removed with one
  `rm -rf --one-file-system` per batch under a cleanup budget per command, and leftovers that
  cannot be removed score 0. `test.sh` stops the grader at 3,900 s and writes 0; the verifier's time
  limit is 6,000 s. The service gets an environment built from an allowlist only. An isolation check
  runs as `svc` before every session. Failures of the grader's own staging or counting now write no
  reward (they scored 0); a disk filled by what the service stored still scores 0. Only the count of
  removed files and 64 KiB of the service's output, control characters removed, are copied out.
- *Collect step.* Special files are removed with `find -delete` first; the walk counts folders,
  stops at depth 64 or 20,000 folders and removes what it cannot read; the working user's scratch
  files are deleted before the manifest is written, so a full disk cannot lose it.
- *Counting.* One unclipped priced term per request set (the brief prices a wrong answer as much as
  a right one; `acc` never charged for it). Keyed B-cubed with records not on file and records
  missing counted; a contested-record B-cubed term carries 0.32 of the reward (edges drop to 0.05 and the priced terms to 0.30 in all). Edges are scored per
  type. Survival `merge` checks need the exact records and key, `moved` checks need the edges, and
  `gone` checks only cover records that could ever show. Anchors are the best of the unchanged
  service and six trivial deliveries; the records-only delivery that scored 0.064 on version 2 now
  scores 0.
- *Difficulty.* The guide states business facts; the ordered identity steps and every tie-break moved
  into 57 past rulings drawn from today's company (23 families, each at least twice), and the checked
  answers avoid every customer the misreadings place differently. Prospects bring the CRM to about
  43,000 records and each night to about 1,800 merges, so the customers cannot be worked out again
  from all records at every merge. New feed operations: unmerge, `move_contracts` and `erase`
  addressed by the key of that moment (sometimes an old key, which does nothing). Codenames are bound
  when their line arrives. Two more nights (five), three composed request kinds (ticket escalation,
  a customer's services with their owners, Gold customers an incident hit), single-source kinds cut
  to under 5% of requests, and more than half of every request set aimed at contested records.
- *Brief and docs.* The limits say what is lost when a command is stopped and that only the index
  persists; the request reference says evidence names the record a merged-away one went into; the
  web site forms with ports, fragments and trailing dots are stated; `category` is `ai_engineering`.
- *Found while checking this version.* The first replay of the grading draw by every reading of the
  identity rules (`checks/identity_check.py replay`) disagreed with the generator from night 2 on: a
  group merge added a record and merged in one step, so the merge took its records from customers
  the rules had not yet been applied to. The generator now applies the rules between the two. One
  ruling (a record added after a merge) was redrawn so that the added record actually reaches the
  merged customer.

**Checks run locally on version 3 (no Docker, no platform):**
- Repository ruff (0.17.6, the commit hook's): check and format clean. The E402 findings of the review
  came from an older ruff; the pinned one does not enable E402 and flags `# noqa: E402` as unused, so the
  imports after `sys.path` edits carry none.
- `checks/test_score.py`: 43 of 43 on hand-made fixtures (keyed B-cubed, contested term, per-type
  edges, survival families, unclipped pricing, objects).
- `checks/identity_check.py fuzz`: 3,000 random tables with merges, unmerges, erasures by key,
  deletions, records put back and the odd typed forms, 0 disagreements among the reference service,
  the second reading and the generator.
- `scripts/stage.py`: 38 rendering forms and 6 feed operations of the grading draw all shown at
  least twice in today's data; 57 rulings in 23 families, each at least twice; every reading of the
  identity rules equals the generator's customers after both stages of today's data and all six
  stages of the grading draw; the reference reproduces today's 250 checked answers and graph
  exactly and scores 1.0 on every metric of the grading draw.
- Grading draw: about 42,600 CRM records in the export (41,490 prospect records at the end, 29,257 prospect
  customers beside 784 core customers), nights of 3,631-3,676 changes (9,082 CRM merges in all, about
  1,800 a night; 104 unmerges, 61 erasures and 28 contract moves by key), 2,400 requests in six sets, aimed share per set 0.63-0.72,
  single-source kinds 3.7% of requests; records each misreading places differently per stage in the
  author notes (all at least 100 where the misreading applies, except merges-last after nights 1
  and 2: 54 and 96).
- Reference seconds per command: ingest 1.5, each ask 1.0-1.8, first update 5.9 (on a machine
  then at about half its CPU; 2.6 s on an idle one), later updates 1.0-1.3, export 1.4.
- Unchanged service: its ingest is stopped at the 300 s wall on this machine (about 190 s of CPU
  while the machine was half busy; it matches typed names against every one of about 45,000 aliases),
  so it delivers nothing and every later command fails at once; its raw metrics are those of an empty
  delivery. On an idle machine the ingest may finish, but each ask and the export rebuild the same
  graph and stop at their walls, so it still delivers nothing.
- Anchors (best result of the unchanged service and the trivial deliveries, per metric): 0 for every
  priced term, E, G_tr and S; G_er 0.625 and G_er_contested 0.281, both from exporting every record
  alone. No metric is left out (the smallest span is G_er's, 0.365).
- Trivial deliveries (`checks/stubs.py`): nothing, blanket abstention, one constant answer, every
  record alone with and without blanket abstention, one customer for every record: reward 0 and S 0
  for each (version 2's records-only delivery earned 0.064).
- Defects and misreadings put back into the reference (`checks/mutants.py`, grading draw, rewards
  under the final weights):

| Defect or misreading | Reward |
| --- | --- |
| no identity resolution (each record alone, merges kept) | 0.238 |
| a name-and-postcode group with two numbered customers joined | 0.398 |
| identity steps 1 and 2 only (merges and numbers) | 0.381 |
| deletions ignored | 0.557 |
| merges taken after the whole night | 0.622 |
| a name and postcode taken one record at a time | 0.745 |
| merges taken after the other identity steps | 0.761 |
| a merge forgotten once its winner is deleted | 0.761 |
| a shared web site not refused | 0.774 |
| unmerges ignored | 0.851 |
| ambiguous names answered | 0.901 |
| amendments applied regardless of date | 0.952 |
| a key-addressed change acting on any record's customer | 0.975 |
| codenames ignored | 0.996 |
| codenames read again from the records when asked | 0.999 |
| a full identity recompute at every merge (stopped at the update wall on all five nights) | 0.132 |

  The mutants first ran under weights with G_er_contested at 0.25, where no identity resolution scored
  0.278, over its gate; the contested term was raised to 0.32 (from the edges, evidence and priced
  terms) and every mutant was counted again from its outputs. Three levers of this version measure
  weak: unmerges (0.851), key-addressed changes (0.975) and codenames bound on arrival (0.999) touch
  few requests on this draw. Gates: no identity resolution at most 0.25, the median single misreading at most 0.80, identity
  steps 1 and 2 only above 0, a full recompute at every merge stopped at the update wall every
  night: all four met (median misreading 0.761).
- Part-way repairs of the shipped service (`checks/partial.py`, each building on the one before,
  final weights): (a) one build per night with deletions applied 0.0 and (b) with the answer cache
  dropped 0.0 (the ingest still matches every typed name against about 45,000 aliases and stops at
  its wall); (c) names matched exactly with abstention, and request dates honoured for contract
  terms, owners and the rota, 0.058; (d) customers made of merges and registration numbers 0.168;
  (e) both ticket tools and the contact, web site, typed name route 0.184. The rewards never fall from
  (a) to (e); (c) stays under the 0.08 that was asked of it, because without identity resolution its
  customers stay below what exporting every record alone earns, which the anchors take as nothing.

**Remaining before version 3 is uploaded:** an independent review of these exact bytes against the
task policies; a difficulty probe by a fresh session that sees only the shipped files (it must
stay at or under 0.5 with work left after three hours); a second implementation of the identity,
name, codename, amendment, memo, rota and export rules written only from `RECORDS.md`, `RULINGS.md`
and `REQUESTS.md` and checked against both draws; a three-judge decision that the task belongs in
AI Engineering; a side-by-side read against RSI-bench rg, lc and drg. Not reached in this version:
the reference service is about 1,400 lines (the target was 5,000), `expert_time_estimate_hours` is a
component estimate, and merges-last places fewer than 100 records differently after nights 1 and 2.

**Version 3, exact counting (same day).** A further review of the version-3 counting found that it
accepted what `REQUESTS.md` rules out, and that single export errors cost almost nothing. Fixed:

- *Values* are compared exactly in the stated formats: money only as the two-decimal string (a
  number, `"1250.0"`, `"+1250.00"` or a padded string is wrong), lists element by element (so sorted
  and without repeats), keys and ids with nothing added, and the same rules inside objects.
- *Evidence*: each citation stands for at most one piece, so citing every acceptable record of a
  piece costs precision; one point of E is taken off for every answer line, to any request and
  abstentions included, that cites something that is not a list of at most five strings, a record
  not on file when the request is answered (never existed, deleted, merged away), anything for a
  kind that takes no evidence, or anything for a right answer whose expected evidence is empty. The
  expected graph now carries which records are on file at each request set.
- *Export*: repeated record listings, empty lines, reused keys and lines off the stated form count
  against keyed B-cubed precision; edges count as a multiset, and lines that are not edges of a known
  type with exactly the five fields count against `G_tr`; every export line that differs from the
  expected export costs 0.0005 of the reward, up to 200 lines. `REQUESTS.md` now says each line holds
  exactly the fields shown and nothing is listed twice.
- *Grader*: a grading deadline that would cut a command short of its wall, and `test.sh` stopping
  the grader, now write no reward (they scored 0), so such a grading runs again.
- From the round before (not yet logged): a fourth survival family, `history`, and gates for
  unmerges, key-addressed changes and codenames in `checks/mutants.py`.

Checks run: `checks/test_score.py` 91 of 91 (each spelling above, the evidence rules, per-piece
matching, the export's form, the census); `scripts/stage.py` on the same draws (byte-identical to
the round before): every reading of the identity rules equals the generator after every stage, the
reference scores 1.0 on every metric with no differing export line and no broken evidence rule, the
six trivial deliveries score 0; `checks/corruptions.py` (new): 23 corruptions of the reference's own
results each cost reward, a single wrong export line at least 0.0005; `checks/mutants.py`: every gate
met under the new counting (no identity resolution 0.18, median single misreading 0.69, identity
steps 1 and 2 only 0.34, unmerges ignored 0.71, key-addressed changes on any record's customer 0.81,
codenames ignored 0.93, a full recompute at every merge stopped at the update wall every night), and
every misreading now places at least 100 records differently wherever it applies.

**Difficulty measured before upload: version 3 is far too easy and will not be uploaded.** Two fresh
sessions of a frontier model, started outside this repository and its notes, were run on the
version-3 files. One, given exactly what the agent gets, rewrote the service, matched all 250
checked answers and all 57 rulings, stopped on its own within a quarter of an hour and scores 0.94
on the grading draw. The other, given only the three documents and today's export (no code, no
checked answers), wrote a service from scratch in about the same time that scores 0.98. The
documents are complete, which fairness requires, and a complete specification of this size is
implemented in minutes; none of the remaining levers (denser chains, more near-miss families, fewer
checked answers) changes that. The next step is a decision between closing this task and a new
version that changes what kind of work it asks for; the author notes hold the measurements and the
candidate directions.

**Retired (same day).** A panel of three independent reviewers decided unanimously to retire this task
rather than build a version 4. A full solve here is about 1,400 lines, written in a quarter of an hour
by both fresh sessions, so it cannot need five times the work of a strong session. Each candidate for a
different kind of work was rejected on argument:

- *Rules learned from examples*: the past rulings already were that, and they were matched in minutes.
  Noisy history would leave the expected answers under-determined.
- *Binding speed limits*: these would turn a small core into a cliff that depends on the host's clock.
- *A live index migration*: this is one more rule set to implement.

Version 3 stays on this branch as a record and is not published.

The published version 2 keeps its reference and empty-run results only, and no further runs are made
on it. It still has three grading defects that only version 3 fixes:

- keyed record-to-customer scoring that ignores unknown records, missing customers and wrong keys;
- lenient value formats (money as a number, lists in any order);
- checker and setup faults scored as 0 instead of writing no reward.

Checked again at this head: the six trivial deliveries score 0, and every corruption of the
reference's own results costs the amount stated above.
