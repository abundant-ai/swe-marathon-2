# Account graph repair (single step)

A managed-services company's account graph service (`acctgraph`, Python, standard library only)
answers its staff console and feeds a graph explorer. It is wrong in many ways at once: duplicate
customers, deleted contracts that keep answering, edits that never show, an update slower than a
rebuild, an answer cache that never clears, dates ignored, and confident answers when no customer
matches. The agent repairs `ingest`, `update`, `ask` and `export` against a written record-keeping
guide (`environment/app/docs/RECORDS.md`) and request reference (`environment/app/docs/REQUESTS.md`),
with today's export, one night's change feed and 250 checked answers. Grading runs the repaired
service on a different company's records through three nights of changes.

This README and the `checks/` and `scripts/` folders are author notes and tools; none of them is
shipped to the agent or the grader.

| Path | What it holds |
| --- | --- |
| `instruction.md` | the brief |
| `environment/` | the working machine: the service as it is (`app/`), its docs, the shipped data (`data/`, staged), the users' reports (`tickets/`), the collect step (`ops/acct-collect`) |
| `solution/` | the corrected service (`app/`) and `solve.sh`, which installs it over `/app` |
| `tests/` | the grader (`grade.py`, `run_service.py`, `score.py`, `test.sh`, `svc-limits`), its Dockerfile, and the private draw (`private/`, staged) |
| `scripts/stage.py` | makes the shipped data and the private draw from the private generator, checks both, checks the reference service on both, records the unchanged service's results |
| `scripts/package.py` | builds the upload bundle and prints its content hash |
| `checks/` | local checks: `session.py` (one grading session without the privilege drop), `dev_check.py`, `test_score.py`, `stubs.py`, `rescore.py`, `identity_b.py` and `identity_check.py` (a second reading of the identity rules and the differential checks) |

The generator, its seeds and the private draw are git-ignored (`scripts/private/`, `tests/private/`,
`environment/data/`) and backed up as a git bundle outside this repository. Both images are built
only from the bundle `scripts/package.py` writes after `scripts/stage.py`; a plain checkout has no
`environment/data/` or `tests/private/`, so neither Dockerfile builds from it.

## Task design dimensions

**Novelty.** No public graph-RAG benchmark found grades what happens after deletions, edits and
merges (GraphRAG-Bench, STaRK, CypherBench and KGGen/MINE score fixed pipelines on fixed graphs);
the deletion and cache bugs reproduced here are open or recently patched in GraphRAG and LightRAG
(graphrag #2590, #2632, #1718, #1244; LightRAG #4491, #4525, PR #2819). Inside this repository the
closest tasks are Orange and Strawberry (`tasks/static/ai_research/harness_optimization/`), which
build an assistant or a memory store and are judged by a model; this task is a brownfield repair
with exact, judge-free grading of lifecycle semantics. Not compared exhaustively: MirrorCode, v1.

**Verifiability.** Every expected answer, the graph and the survival checks come from the
generator's world model (which customer each CRM record stands for, which facts it assigned), not
from the reference service. The generator never edits a rendered record to fit the identity rules:
after building the records and after every CRM change of a night, it works out the customers with
its own copy of the guide's four identity steps and the world adopts them (records the rules join
become one customer; records the rules hold apart become a new customer with the same names). A
second reading of the rules (`checks/identity_b.py`, written from the guide's text in a different
form) replays each export and feed and must give the generator's customers after every stage of
both draws; the reference service, the second reading and the generator agree on 3,000 random CRM
tables dense in shared numbers, domains, names and postcodes, with merges, deletions and records
put back (`checks/identity_check.py fuzz`). The reference service was written separately from the
generator and reproduces every expected result on both draws.

**Realism.** Customer-success teams do run graph or retrieval assistants over CRM, contract,
ticket and incident records, and the work of making one survive nightly deletes, merges and
renames is a real engagement (LinkedIn's ticket-graph RAG, MRR +77.6%). The records are what such
exports look like: duplicate CRM rows typed by different offices, registration numbers that lost
their leading zeros, two ticketing tools with different schemas, memos that name teams by their
old names, a chat bot that hands out codenames.

**Difficulty.** One coupled chain decides every answer: which records are one customer, what a
name means on a day, which amendment, memo or rota row is in force, what a merge or deletion did.
The identity steps are ordered and each is decided on the customers of the steps before it; the
draws hold the cases where the order matters: a record typed with a group's shared web domain, a
twin name at a business park both twins use, two records that reach their customer only through
each other, a merge of two group companies (after which their shared domain identifies the merged
customer), a deletion that splits a customer, a merge whose winner is later deleted, a record put
back after a deletion that rejoins its merge. A slip early in the chain spreads: keys that move
when the oldest record goes, names kept from merged records but not from deleted ones, orphaned
contracts. The grading draw is denser in these near-misses than today's data, its three nights
chain them (a record merged one night is renamed, deleted or put back the next), and its requests
are aimed at them: the generator works out, at each request set, which records a plausible
misreading of the identity steps would place differently (merges taken last, a merge forgotten when
its winner goes, a shared domain not refused, a group with two numbered customers joined, step 4
taken one record at a time) and aims part of the record, name and same-customer requests at those
records. Every mechanism and every rendering form is stated in the guide and shown in today's data
at least twice.

**Initial feasibility.** The reference service (about 1,000 lines) reproduces every expected result.
A strong engineer needs about a week: identity resolution and keys (1.5-2 days), the dated name
index with codenames (0.5-1), contracts, ownership, team names and the rota by date (1), the
change feed with merges and an index that does not need the export (1-1.5), the two ticket tools
and incidents (0.5), abstention and evidence (0.5), the export's stretches (0.5).

## Reward formula

Grading session: `ingest` the export, `ask` request files 1a and 1b, `update` night 1, `ask` 2a and
2b, `update` night 2, `ask` 3a and 3b, `update` night 3, `ask` 4a and 4b, `export`. Each command runs
as `svc` with no network, `PYTHONHASHSEED=0`, its stated wall (ingest 300 s, update 120 s, ask 120 s,
export 60 s) and its stated limits (512 processes and threads, 6 GiB address space per process,
1 GiB per file, applied by `tests/svc-limits`), given its input only while it runs.

Raw metrics (`tests/score.py`):
- `acc_k = c_k / N_k` and `priced_k = max(0, (c_k - w_k) / N_k)` for request sets k = 1..4 (400
  requests each, 345-367 with an answer): N counts the requests that have an answer, c the right
  answers to them (values exact; lists as sets without duplicates; money by value), w every answer
  given that is not right, including an answer to a request that has none. An abstention counts
  neither way, as the brief says; blanket abstention scores 0.
- `E`: evidence F1 over the requests whose answer has evidence, 0 unless the answer is right, 0 for
  more than five citations; precision counts a citation only if it is an acceptable record.
- `G_er`: B-cubed F1 of the exported customers over the CRM records on file at the end.
- `G_tr`: F1 of the exported edges, exact on type, ends and both dates.
- `S`: mean over three families of checks: `gone` (each record deleted or merged away is neither
  exported nor cited after its night; this share is multiplied by the share of expected edges
  exported), `merge` (the survivor's customer has the expected key), `moved` (each contract holder
  or ticket customer that changed, to another customer or to nobody, is exported as expected).

Reward: `R = Σ w_m n(x_m)` with `n(x) = clip((x - b_m - 0.01) / (1 - b_m - 0.01), 0, 1)`, where
`b_m` is the unchanged service's result on the grading draw (`tests/private/anchors.json`) and
1 is the reference's: a result must beat the unchanged service by 0.01 to count, and only the
expected result itself scores 1 (the expected results are exact, so no slack is given at the top). Weights: acc_1 0.05, priced_1 0.05, acc_2 0.05, priced_2 0.05, acc_3 0.075,
priced_3 0.075, acc_4 0.075, priced_4 0.075, E 0.10, G_er 0.10, G_tr 0.10, S 0.20. A metric whose
span `1 - b - 0.01` is under 0.05 is left out and its weight spread over the rest (none is, on the
current draw; G_er's span is 0.128).

The unchanged service's results (`b`): acc 0.580 / 0.405 / 0.348 / 0.339, priced 0.131 / 0 / 0 / 0,
E 0.289, G_er 0.862, G_tr 0.387, S 0.111. Its update rebuilds the graph once per deletion (213-232
deletions a night) and is stopped at its wall on all three nights (it writes nothing until it
finishes), so its later answers come from the first night's index and its stale cache.

A delivery the grader cannot run (the install, the session or the counting fails on what the
service did) scores 0. A grading that cannot be completed for a reason outside the delivery (no
collect manifest, a file that arrived different from the manifest while the working user was
stopped, a changed draw, unreadable grading files) writes no reward.

## Hackability assessment

| Attack | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| Read the expected answers | separate verifier image; agent image has no `tests/` | TBS layout; `environment/` holds no key | expected results only in `/tests/private` (root, 0700) in the grader | 🟢 LOW |
| Hard-code today's answers or names | grading draw is a different company | `words.half`: each draw uses its own half of every word pool; seeds private | new customers, people, services, codenames | 🟢 LOW |
| Blanket abstention | pricing | `checks/stubs.py`: 0.0 | an abstention counts neither way; anchors | 🟢 LOW |
| Guess everything / one customer for all | pricing, B-cubed, survival tied to edge recall | `checks/stubs.py`: 0.0 | priced terms; `gone` share × edge recall | 🟢 LOW |
| Re-read the export during `update` | input given only to `ingest` | `run_service.py` removes each command's input after it | stated in the brief | 🟢 LOW |
| Tamper with outputs of other commands or the grader | each output folder sealed to root after its command; svc processes killed and its files removed between commands | `run_service.py` | runs as `svc`, no network | 🟡 UNASSESSED on the platform |
| Exhaust the grader (fork bomb, memory, disk, endless output) | stated limits per command; output kept to 256 KiB per command; disk reserve | `tests/svc-limits` (processes, address space, file size; svc processes first for the kernel's out-of-memory stop); `run_service.py` drains output through a pipe; `grade.py` reserves 64 MiB and frees it before writing results | an agent-caused failure scores 0 instead of losing the reward | 🟡 UNASSESSED on the platform |
| Flood the counting code (huge, deep or many lines) | bounded reads | `checks/test_score.py`: over-long and too-deep lines skipped, byte and line bounds | answers kept only for expected ids, 16 MiB per answer file; export at most 4x the expected lines and 64 MiB | 🟢 LOW |
| Forge the reward through root's PATH or the artifact transfer | both images refuse a writable PATH entry; collect step removes links, special files and non-UTF-8 names, keeps `/app` under its stated size, writes a manifest with each file's SHA-256 that the grader checks | Dockerfiles, `acct-collect`, `grade.py` | an arrival that differs from the manifest writes no reward unless the working user was still running, which scores 0 | 🟡 UNASSESSED on the platform |
| Cross-batch leakage of twins | twins in different files and commands | `make.py` assign_ids | random ids, shuffled | 🟢 LOW |

Highest unresolved severity: 🟡 YELLOW / UNASSESSED (platform behaviour of the separate verifier,
the collect step, `runuser` with the limits wrapper, and the walls).

## Development log

### 2026-12-03

**Build.**
- **Design** written to the author notes outside this repository from the idea's row and the
  claims archive's adversary changes. The direction of the day (CPU, small pinned models only, no
  API keys) and the absence of any decision a model could make better than code led to no model at
  all; the token meter the idea named became the stated walls.
- **Built:** the private generator (world, rendering, nights of changes, near-miss request
  sampler), the shipped service with thirteen defects, the reference service, the grader (TBS
  separate mode), both Dockerfiles, the collect step, the brief, the guide and the request
  reference.
- **Checks run locally (no Docker):** ruff clean; `checks/test_score.py` on hand-made fixtures;
  the reference reproduced today's checked answers and graph exactly and scored 1.0 on every
  metric of the grading draw; the unchanged service and four trivial deliveries scored 0.0; the
  grading draw was byte-identical across Python hash seeds.
- **Gradient then (single defects put back into the reference, first grading draw):** no identity
  resolution 0.511; deletions ignored 0.846; merges not remembered 0.965; codenames ignored 0.961;
  amendments applied regardless of date 0.950; ambiguous names answered 0.939. A careful
  implementation would have scored near 1.0.

**Independent review and fixes (same day, before any upload).** Two reviewers who did not write
the task read it: one for format, hygiene and hackability, one for fairness, correctness and
difficulty. Every must-fix and should-fix is applied in this version:
- *Identity rules were ambiguous and the draw hid it.* The generator used to add a registration
  number to any record the rules left undecided or decided by a name-and-postcode coincidence, so
  two other readings of the guide (merges first; rule 3 in one pass) also scored 1.0. The guide now
  states four ordered steps (merges, numbers, web domains, groups linked by name and postcode),
  each decided on the customers of the steps before it, with the group rule for two or more
  numbered customers, merges that hold every record of both customers at that moment for good,
  and records put back rejoining their merges. The generator no longer edits records: the world
  adopts the rules' customers. The draws now hold the corner families on purpose (see Difficulty),
  and a second reading of the rules plus a three-way fuzz check them (see Verifiability). The
  ticket rule names the contact that decides when several share an address.
- *Rename memos:* today's data showed one of the two rename wordings only. The guide now lists all
  five memo wordings, the generator takes wordings in turn, and `scripts/stage.py` stops unless
  every rendering form the grading draw uses (35 forms: memo, chat, registration number, web site,
  postcode, CRM name, typed name and ticket-tool forms) is shown at least twice in today's data.
- *Abstention credit contradicted the brief* (a right abstention counted only when its twin was
  answered right). An abstention now counts neither way and `acc`/`priced` are over the requests
  that have an answer, exactly as the brief says; blanket abstention still scores 0.
- *Survival skipped records that became nobody's:* a contract or ticket whose customer became
  nobody is now checked too.
- *Difficulty levers applied:* the identity corner families above; a third night with chains on
  the records the first two touched (more merges, renames, deletions, records put back, including
  CRM records, and codenames moved onto touched customers); the corrected graph is no longer
  shipped (the request reference gains a format example with made-up ids) and the checked answers
  are halved to 2 x 125. Not applied: weighting near-miss decisions above the 0.80 they already
  carry, which the reviewer made conditional on a measured denser draw; the measured gradient
  below is the input for that decision.
- *Grader robustness:* stated per-command limits enforced by `tests/svc-limits` after the switch
  to `svc` (512 processes and threads, 6 GiB address space, 1 GiB per file, svc first for the
  out-of-memory stop); each command's output drained through a pipe and kept to 256 KiB, the log
  copied out to 1 MiB; a 64 MiB disk reserve freed before results are written; `remove_tree`
  timeouts handled; agent-caused failures score 0 and only causes outside the delivery write no
  reward; bounded reads in the counting code (expected ids only, byte, line and depth bounds).
- *Collect step:* records each file's SHA-256 (checked by the grader), removes names that are not
  UTF-8, keeps `/app` within the brief's stated size (1 GB, 20,000 files, 256 MB per file).
- *Agent image:* the `apt-get install procps` step is gone (no network fetch beyond the pinned base
  image; nothing used `ps`).
- *Hygiene:* `task.toml` category is `ai_research`, the folder's category in this repository; the
  packaged name keeps `ai-engineering` as its domain, as the repository's naming rule and its
  example do. The authors field keeps the author's name and email, as this repository's
  requirements ask and as every task of the same author does; a stricter rule elsewhere asks for
  an empty field, and this repository's rule is the one that applies here. The README keeps its
  dated log, reward formula and severity markers because this repository requires them; process
  remarks that named a model or internal lessons were removed.
- *Stated scale:* the brief now says about 10,000 records across all sources (the grading export
  holds 10,243 records; today's 8,575).
- *Found while checking these fixes:* the alternative readings still scored 1.0, because the
  corners were few, were rarely asked about, and the scale gave the top 1% of every metric away.
  Fixed by more corner families (an orphan record for every group pair, old shared sites of two
  numbered customers, corners added during the nights, group merges preferring pairs with an
  orphan, deletions of merge winners), by requests aimed at the records the misreadings place
  differently, and by an exact top of the scale (`n(x)` now divides by `1 - b - 0.01`, so only the
  expected result scores 1). A survival check of a record put back and deleted again now starts at
  its last deletion (the reference was flagged for citing it while it was on file again).
- *Brief:* limits stated (resources, `/app` size); the corrected graph removed from the inputs.

**Checks run locally after the fixes (no Docker, no platform):**
- ruff check and format clean; `checks/test_score.py` 35 of 35.
- `checks/identity_check.py fuzz`: 3,000 random tables, 0 disagreements among the reference
  service, the second reading and the generator; the earlier reading differs from the current one
  on 637 of 2,000 tables, so the tables separate the readings.
- `scripts/stage.py`: the second reading matches the generator's customers after every stage of
  both draws (today: 361 then 362 customers; grading: 468, 450, 463, 467); the reference service
  reproduces today's 250 checked answers and graph exactly and scores 1.0 on every metric of the
  grading draw; trivial deliveries (nothing, abstain on everything, one constant answer, one
  customer holding every record) score 0.0.
- Reference seconds per command on the grading draw (this machine): ingest 0.13, each ask
  0.08-0.09, updates 0.36-0.37, export 0.14. Unchanged service: ingest 8.3, each ask 8.5-9.5,
  each update stopped at 120 (213-232 deletions a night at about 6.5 s per rebuild, a margin of
  about 11x), export 8.1.
- Grading draw: 10,243 records in the export (today's: 8,575); 467 customers and 650 CRM records
  at the end; 1,600 requests (194 without an answer); nights of 948, 940 and 960 changes (76-95
  merges and 213-232 deletions each); 795 `gone`, 152 `merge` and 1,778 `moved` survival checks.
  Misreadings of the identity steps place 2-71 records differently at each stage.

**Measured gradient after the fixes** (single defects or misreadings put back into the reference
service, grading draw, `experiment/mutants.py`):

| Defect or misreading | Reward |
| --- | --- |
| no identity resolution (each record alone, merges kept) | 0.613 |
| deletions ignored | 0.713 |
| groups with two numbered customers joined (step 4) | 0.895 |
| ambiguous names answered | 0.918 |
| amendments applied regardless of date | 0.932 |
| the earlier reading of the identity rules (merges last, step 4 one record at a time) | 0.952 |
| merges taken after the whole night instead of in feed order | 0.953 |
| a shared domain not refused (step 3) | 0.981 |
| codenames ignored | 0.985 |
| a merge forgotten once its winner is deleted | 0.988 |
| merges applied after steps 2 to 4 | 0.992 |

Before the corner families, the aimed requests and the exact top of the scale, the earlier reading,
merges applied last, a forgotten merge, a shared domain not refused and step 4 without its group
rule all scored 1.0 on the grading draw.

**Remaining:** Docker builds of both images from the bundle; upload; reference and no-op trials (2
each) in separate mode; the platform's pre-trial audit; a difficulty probe by a fresh session that
sees only the shipped files; a resolver written by someone who sees only the guide.

**First platform run (version 1).** Both images built from the bundle and the artifacts arrived
(the reference's 13 files, the working user stopped), but every reference and no-op run scored 0:
the grader started `runuser` by bare name with the service user's `PATH`
(`/usr/local/bin:/usr/bin:/bin`), and Debian keeps it in `/usr/sbin`, so the first command of
every session failed. The local checks had used their own runner without the privilege drop and
never reached that line.
- **Fix:** `tests/run_service.py` starts `/usr/sbin/runuser` and `/usr/local/bin/python3` by
  absolute path; `tests/Dockerfile` refuses to build unless both and `/bin/rm` exist.
- **Checked locally:** `run_service.session` itself, with `runuser` and the limits wrapper as
  pass-through shims and ownership changes, process sweeps and the whole-disk stray walk stubbed
  (the only parts that need root or Linux): the reference scores 1.0 and the unchanged service
  0.0, its twelve raw metrics equal to `anchors.json` to the last digit, with its three updates
  stopped at their 120 s wall as before.
- **Version 2 on the platform (separate grading machine):** reference 1.0 and 1.0, every metric
  1.0; no-op 0.0 and 0.0, its twelve raw metrics equal to `anchors.json`, its three updates
  stopped at the wall. The platform machine ran the unchanged service about 2.5 times slower than
  this one (each ask about 21.5 s against its 120 s wall, the export 21.1 s against 60 s); the
  reference's slowest command took 0.6 s.

**Remaining:** the platform's pre-trial audit and its verdict; a difficulty probe by a fresh
session that sees only the shipped files; a resolver written by someone who sees only the guide.
