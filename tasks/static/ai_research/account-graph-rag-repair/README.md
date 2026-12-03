# Account graph repair (single step)

A managed-services company's account graph service (`acctgraph`, Python, standard library only)
answers its staff console and feeds a graph explorer. It is wrong in many ways at once: duplicate
customers, deleted contracts that keep answering, edits that never show, an update slower than a
rebuild, an answer cache that never clears, dates ignored, and confident answers when no customer
matches. The agent repairs `ingest`, `update`, `ask` and `export` against a written record-keeping
guide (`environment/app/docs/RECORDS.md`) and request reference (`environment/app/docs/REQUESTS.md`),
with today's export, one night's change feed, 500 checked answers and the corrected graph.
Grading runs the repaired service on a different company's records through two nights of changes.

This README and the `checks/` and `scripts/` folders are author notes and tools; none of them is
shipped to the agent or the grader.

| Path | What it holds |
| --- | --- |
| `instruction.md` | the brief |
| `environment/` | the working machine: the service as it is (`app/`), its docs, the shipped data (`data/`, staged), the users' reports (`tickets/`), the collect step (`ops/acct-collect`) |
| `solution/` | the corrected service (`app/`) and `solve.sh`, which installs it over `/app` |
| `tests/` | the grader (`grade.py`, `run_service.py`, `score.py`, `test.sh`), its Dockerfile, and the private draw (`private/`, staged) |
| `scripts/stage.py` | makes the shipped data and the private draw from the private generator, checks the reference service on both, records the unchanged service's results |
| `scripts/package.py` | builds the upload bundle and prints its content hash |
| `checks/` | local checks: `session.py` (one grading session without the privilege drop), `dev_check.py`, `test_score.py`, `stubs.py`, `rescore.py` |

The generator, its seeds and the private draw are git-ignored (`scripts/private/`, `tests/private/`,
`environment/data/`) and backed up as a git bundle outside this repository.

## Task design dimensions

**Novelty.** No public graph-RAG benchmark found grades what happens after deletions, edits and
merges (GraphRAG-Bench, STaRK, CypherBench and KGGen/MINE score fixed pipelines on fixed graphs);
the deletion and cache bugs reproduced here are open or recently patched in GraphRAG and LightRAG
(graphrag #2590, #2632, #1718, #1244; LightRAG #4491, #4525, PR #2819). Inside this repository the
closest tasks are Orange and Strawberry (`tasks/static/ai_research/harness_optimization/`), which
build an assistant or a memory store and are judged by a model; this task is a brownfield repair
with exact, judge-free grading of lifecycle semantics. Not compared exhaustively: MirrorCode, v1.

**Verifiability.** Every expected answer, the graph and the survival checks come from the
generator's world model (which customer each CRM record stands for, which facts it assigned),
not from any implementation. The generator then makes the records establish exactly that world
under the guide's rules: after every change it re-derives the customers from the records with its
own copy of the identity rules and adds a registration number wherever a rendering left a record
undecidable or wrong, and it drops any CRM change that would make the records disagree with the
world. The reference service was written separately from the guide and reproduces every expected
result on both draws.

**Realism.** Customer-success teams do run graph or retrieval assistants over CRM, contract,
ticket and incident records, and the work of making one survive nightly deletes, merges and
renames is a real engagement (LinkedIn's ticket-graph RAG, MRR +77.6%). The records are what such
exports look like: duplicate CRM rows typed by different offices, registration numbers that lost
their leading zeros, two ticketing tools with different schemas, memos that name teams by their
old names, a chat bot that hands out codenames.

**Difficulty.** One coupled chain decides every answer: which records are one customer, what a
name means on a day, which amendment, memo or rota row is in force, what a merge or deletion did.
A slip early in the chain spreads: merged-away ids, keys that move when the oldest record is
merged away, names kept from merged records but not from deleted ones, orphaned contracts. The
grading draw is denser in exactly these near-misses than today's data, and its requests are
aimed at them (twin names, shared group domains, business-park postcodes, former names reused by
new companies, codenames moved twice, boundary days of amendments and memos, rota swaps, tickets
decided by domain or typed name), while every mechanism is stated in the guide and appears in
today's data.

**Initial feasibility.** The reference service (about 1,000 lines) reproduces every expected result.
A strong engineer needs about a week: identity resolution and keys (1-1.5 days), the dated name
index with codenames (0.5-1), contracts, ownership, team names and the rota by date (1), the
change feed with merges and an index that does not need the export (1-1.5), the two ticket tools
and incidents (0.5), abstention and evidence (0.5), the export's stretches (0.5).

## Reward formula

Grading session: `ingest` the export, `ask` request files 1a and 1b, `update` night 1, `ask` 2a and
2b, `update` night 2, `ask` 3a and 3b, `export`. Each command runs as `svc` with no network,
`PYTHONHASHSEED=0` and its stated wall (ingest 300 s, update 120 s, ask 120 s, export 60 s), given
its input only while it runs.

Raw metrics (`tests/score.py`):
- `acc_k = c_k / N_k` and `priced_k = max(0, (c_k - w_k) / N_k)` for request sets k = 1, 2, 3
  (N = 400 each): c counts right answers (values exact; lists as sets without duplicates; money by
  value), w counts answers given that are not right. Every request without an answer is drawn with
  an answerable twin in the other file of its set, and abstaining on it counts as right only when
  the twin is answered right, so blanket abstention earns nothing.
- `E`: evidence F1 over the requests whose answer has evidence, 0 unless the answer is right, 0 for
  more than five citations; precision counts a citation only if it is an acceptable record.
- `G_er`: B-cubed F1 of the exported customers over the CRM records on file at the end.
- `G_tr`: F1 of the exported edges, exact on type, ends and both dates.
- `S`: mean over three families of checks: `gone` (each record deleted or merged away is neither
  exported nor cited after its night; this share is multiplied by the share of expected edges
  exported), `merge` (the survivor's customer has the expected key), `moved` (each contract holder
  or ticket customer that changed is exported as expected).

Reward: `R = Σ w_m n(x_m)` with `n(x) = clip((x - b_m - 0.01) / (1 - b_m - 0.02), 0, 1)`, where
`b_m` is the unchanged service's result on the grading draw (`tests/private/anchors.json`) and
1 is the reference's. Weights: acc_1 0.075, priced_1 0.075, acc_2 0.075, priced_2 0.075, acc_3
0.10, priced_3 0.10, E 0.10, G_er 0.10, G_tr 0.10, S 0.20. A metric whose span `1 - b - 0.02` is
under 0.05 is left out and its weight spread over the rest (none is, on the current draw).

The unchanged service's results (`b`): acc 0.553 / 0.365 / 0.323, priced 0.165 / 0 / 0, E 0.300,
G_er 0.837, G_tr 0.447, S 0.084. Its update rebuilds the graph once per deletion and is stopped
at its wall on both nights (it writes nothing until it finishes), so its later answers come from
the first night's index and its stale cache.

## Hackability assessment

| Attack | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| Read the expected answers | separate verifier image; agent image has no `tests/` | TBS layout; `environment/` holds no key | expected results only in `/tests/private` (root, 0700) in the grader | 🟢 LOW |
| Hard-code today's answers or names | grading draw is a different company | `words.half`: each draw uses its own half of every word pool; seeds private | new customers, people, services, codenames | 🟢 LOW |
| Blanket abstention | pricing | `checks/stubs.py`: 0.0 | twin rule; anchors | 🟢 LOW |
| Guess everything / one customer for all | pricing, B-cubed, survival tied to edge recall | `checks/stubs.py`: 0.0 | priced terms; `gone` share × edge recall | 🟢 LOW |
| Re-read the export during `update` | input given only to `ingest` | `run_service.py` removes each command's input after it | stated in the brief | 🟢 LOW |
| Tamper with outputs of other commands or the grader | each output folder sealed to root after its command; svc processes killed and its files removed between commands | `run_service.py` | runs as `svc`, no network | 🟡 UNASSESSED on the platform |
| Forge the reward through root's PATH or the log transfer | both images refuse a writable PATH entry; collect step removes links and special files, writes a manifest the grader checks | Dockerfiles, `acct-collect`, `grade.py` | memory lesson of 2026-11-28 applied | 🟡 UNASSESSED on the platform |
| Cross-batch leakage of twins | twins in different files and commands | `make.py` assign_ids | random ids, shuffled | 🟢 LOW |

Highest unresolved severity: 🟡 YELLOW / UNASSESSED (platform behaviour of the separate verifier,
the collect step and the walls).

## Development log

### 2026-12-03

- **Design** written to `harbor-lh/ops/swe-marathon-v2/spikes/new-aieng-account-graph-repair/DESIGN.md`
  from the sheet row and the claims archive's adversary changes. The owner's direction of the day
  (CPU, small pinned models only, no API keys) and the absence of any decision a model could make
  better than code led to no model at all; the token meter the row named became the stated walls.
- **Built:** the private generator (world, rendering, two nights of changes, near-miss request
  sampler), the shipped service with thirteen defects, the reference service, the grader (TBS
  separate mode), both Dockerfiles, the collect step, the brief, the guide and the request
  reference.
- **Checks run locally (no Docker):** ruff clean; `checks/test_score.py` 30 of 30 on hand-made
  fixtures; the reference reproduces today's 500 checked answers and graph exactly and scores 1.0
  on every metric of the grading draw; the unchanged service scores 0.0; four trivial deliveries
  (nothing, abstain on everything, one constant answer, one customer holding every record) 0.0;
  the grading draw is byte-identical across Python hash seeds.
- **Gradient (single defects put back into the reference, grading draw):** no identity resolution
  0.511; deletions ignored 0.846; merges not remembered 0.965; codenames ignored 0.961; amendments
  applied regardless of date 0.950; ambiguous names answered 0.939.
- **Not run:** any Docker build, any Oddish upload or trial. Expected Opus 5.5 score is judgement
  only (see the design's kill rules): the guide is complete and the gradient shows that a careful
  implementation scores near 1.0, so the first runs may read too easy.
