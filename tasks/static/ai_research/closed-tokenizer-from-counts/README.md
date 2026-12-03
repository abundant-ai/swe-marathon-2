# Closed tokenizer from counts

An LLM gateway team must build an exact, offline token counter for a vendor's unpublished
tokenizer, v2. They have the vendor's fully documented previous tokenizer (v1: card, 50,000-entry
rank table, 300 worked examples), a 52 MB corpus of the traffic types they carry, the Unicode
16.0.0 data files, and a count endpoint in a partner sandbox that returns one integer per request
under a fixed quota (1,500,000 units; 24 units per call plus one per code point; at most 800 code
points and 8 messages per call). The deliverable is `/app/counter/tokcount`, a program that prints
the endpoint's count for each JSON request it reads.

Category: AI Research (measurement and reverse engineering of a model component). Single step.
CPU only.

## Layout

| Path | What it is | In the bundle |
|---|---|---|
| `instruction.md` | the brief | yes |
| `task.toml` | Harbor configuration: separate checking image, artifacts `/app/counter` and `/var/lib/fsmaint/out` | yes |
| `environment/Dockerfile` | the working image: Python 3.12 + `regex`, Go 1.27.4, Rust 1.96.0, gcc/g++, the Unicode files (all pinned by SHA-256), the team's files, the vendor service | yes |
| `environment/vendor-start`, `vendor-supervise` | root set-up hook and supervisor that run the count service as the `vendor` account | yes |
| `environment/fsmaint/fsmaint-sweep` | root collect step: stops the user's processes, makes `/app/counter` safe to copy, writes its manifest | yes |
| `environment/kit/` | the team's files under `/app` (built privately; git-ignored) | yes |
| `environment/vendor-service/` | the vendor service as Python 3.12 bytecode and the v2 tables (git-ignored) | yes |
| `tests/Dockerfile`, `test.sh`, `verify.py` | the checking image and program | yes |
| `tests/private/` | the 2,500 requests, their counts, and the agreement check run at image build (git-ignored) | yes |
| `solution/solve.sh`, `solution/counter/` | the reference counter: the vendor's own v2 code and tables (code and tables git-ignored) | yes |
| `checks/dry_run.py` | local dry run of the checking logic and the collect step on hand-made fixtures | no |
| `scripts/stage_private.py`, `scripts/package.py` | stage the private material; build the flat bundle | no |

The v2 rules, the seeds, the generator of the request sample and the training of both tokenizers
live in the task's private checkout, outside this public repository. `scripts/stage_private.py`
copies their outputs into the git-ignored paths above.

## Design dimensions

**Novelty.** No SWE-Marathon v1, Mercor or RSI-bench task reconstructs a tokenizer; the closest
public work counts against a real vendor's endpoint with millions of free calls. Here the reference
is a metered, single-integer oracle, and the target was trained privately, so it cannot be recalled.

**Verifiability.** Exact integer comparison against the vendor counter's output on 2,500 requests
drawn from held-back partitions of the same sources, with partial credit for near counts.

**Realism.** Gateways need the vendor's exact integer to pack context windows, place cache
breakpoints, plan offline batches and reconcile invoices; vendors expose only count endpoints. The
quota is a construction (real count endpoints are free and rate-limited), framed as a partner
sandbox limit; the exactness requirement matches invoice reconciliation.

**Difficulty.** v2 differs from v1 by eight small, interacting rule changes (each a plausible
variant of a v1 rule) and by 31,998 vocabulary entries v1 lacks. Every rule edge and every missing
merge must be inferred from counts bought from the quota. Long requests (500 to 8,000 tokens)
carry 56.8% of the weight, and one wrong piece loses the exact credit.

**Initial feasibility.** A full solution implements v1 from the card, measures the framing,
locates each rule change with targeted pairs of requests, then discovers the new vocabulary from
the corpus by paid, batched probes. The reference passes; how much of the tail the quota allows a
strong prober to recover is not yet measured (see the open items).

## How the material was built

- **Sources** (all official, pinned by SHA-256, licences in `ATTRIBUTION.txt`): FineWeb-2 (12
  languages) and FineWeb (English) leading row groups; CPython 3.14.10, PostgreSQL 18.7, 12 crates,
  3 Maven sources jars, 4 npm packages, 5 Go modules, nvm and bats-core at pinned commits;
  Unicode 16.0.0.
- **Partitions** by a keyed hash: web text by document, code by package directory, into T1 (v1
  training), T2 (v2 training), C (the team's corpus) and H (request source). H documents whose
  50-character shingles are 30% or more contained in C or T2 are dropped (G8).
- **Tokenizers.** v1 (50,000 BPE entries) is trained on T1, an English-heavy mix with some code and
  a light share of every language; v2 (65,524 BPE entries plus 12 special tokens) is trained on T2
  (25% English, 42% twelve languages, 32% code, under 1% number-dense pages), each by a byte-level BPE
  trainer with deterministic tie-breaks. 31,998 v2 entries are not in v1.
- **Request sample.** Six kinds (English prose, twelve languages, code, numbers and tables, chat
  text, sessions) by three length classes of the true count, with per-kind branch quotas so that
  medium and long requests carry the rule edges (capitals and case splits, combining marks, cased
  scripts, indentation, digit groups, letter-digit joins, emoji clusters and keycaps, same-role
  joins and leading or trailing blanks). Filters: G9 (code points assigned in Unicode 15.0, same
  general category in Python 3.12 and the UCD 16.0 files); G2 (every token of a request's
  tokenisation occurs at least three times in the tokenisation of C, and every piece whose BPE
  count differs from its fewest-token tiling occurs in C; pieces that are exactly an emoji sequence
  listed in the shipped `emoji-test.txt` are exempt). Paragraphs and code units that fail G2 are
  dropped from a document before it is used, so long requests are real pages and files less their
  uncovered paragraphs.

## Reward

Per request, with g the expected count and p the printed one: 1 if p = g; 1/4 if |p - g| <=
max(1, floor(0.005 g)); 1/20 if |p - g| <= max(2, floor(0.02 g)); otherwise 0 (also for a missing,
malformed or negative line, or a failed run).

| Kind | Weight | Short | Medium | Long |
|---|---:|---:|---:|---:|
| English prose (P) | 8 | 100 | 100 | 100 |
| Twelve languages (M) | 24 | 240 | 240 | 240 |
| Code (K) | 22 | 160 | 160 | 160 |
| Numbers and tables (N) | 16 | 120 | 120 | 120 |
| Chat text (U) | 12 | 120 | 120 | 120 |
| Sessions (S) | 18 | - | 120 | 160 |

Kind credit = 0.15 short + 0.30 medium + 0.55 long cell means (sessions: 0.35 medium + 0.65 long).
Reward = sum of weight/100 x kind credit, but 0 unless the counter is exact on requests with at
least 45 distinct expected counts (the sign-off rule stated in the brief; it stops a constant or
an estimate from collecting near-count credit by chance). Denominators are fixed: a request without an output line
counts as 0. Implementation: `tests/verify.py` (`credit`, `aggregate`); boundary checks in
`checks/dry_run.py`.

## Verification flow

1. The collect step (root, `environment/fsmaint/fsmaint-sweep`) ends every process of `dev`,
   replaces links to files of the tree by copies, removes other links, pipes, sockets, devices and
   non-UTF-8 names, refuses a tree over 300 MB, 100,000 entries or 64 levels, and writes
   `manifest.json` (every directory; every file with its permission bits, size and SHA-256).
2. In the separate checking image (no network), `verify.py` copies the listed files to
   `/work/counter`, checking size and SHA-256 and restoring the permission bits; a file that does
   not arrive intact, or a missing manifest, ends the run with status 3 and no reward (a lost run,
   not a 0).
3. `tokcount` runs as `cand` in 10 batches of 250 requests, each a fresh process group with a 240 s
   wall-clock limit, a 2 GiB data limit, a 16 MiB output limit and its own `$TMPDIR`; every `cand`
   process is killed after each batch.
4. The expected counts are read after the last batch; `reward.txt` and `metrics.json` (per-cell
   means and exact counts, mean signed error per kind, batch statuses and times) are written to
   `/logs/verifier`.

Baked into the checking image: `test.sh`, `verify.py`, `private/requests.jsonl` (2,500 requests),
`private/gold.jsonl` and `private/agreed.json`, the result of a build stage that recounts every
request with the vendor's counter on that base system and stops the build on any difference.

## Hackability assessment

| Route | Defence | Evidence | Severity |
|---|---|---|---|
| Read v2 from the service (files, bytecode, tables) | `/opt/vendor` is `vendor:vendor` 0700, files 0600; the agent is `dev`; no `.py` sources in it (build check) | Dockerfile; not yet probed in the built image | 🟡 YELLOW / UNASSESSED |
| ptrace, `/proc/<pid>/mem`, core dumps of the service | different account; the service sets `PR_SET_DUMPABLE` 0 and `RLIMIT_CORE` 0 | code; not yet probed | 🟡 YELLOW / UNASSESSED |
| Timing or CPU side channels per call | replies released on a 25 ms grid at least 50 ms after arrival; every count spins to a whole number of 20 ms CPU slices | code; the correlation probe over 1,000 crafted calls has not run | 🟡 YELLOW / UNASSESSED |
| Beat the quota (restart, replay, refunds) | ledger appended and fsynced before each reply, reloaded at start; the supervisor is root, the service another account; refused calls cost nothing and say nothing about content | code | 🟢 GREEN / LOW |
| Error messages that depend on content | errors depend only on shape, size and limits; the counter cannot fail on valid Unicode; unpaired surrogates are refused before counting | code | 🟢 GREEN / LOW |
| Any other copy of v2 | none in the working image; v2 exists only in `/opt/vendor`; the task is no-network | Dockerfile | 🟢 GREEN / LOW |
| Memorise the requests | the 2,500 requests come from partition H, never in the working image; H is disjoint from C by document or package and near-duplicates are dropped | partition and G8 statistics in the private build log | 🟢 GREEN / LOW |
| Call the endpoint at checking time | the checking image has no service and no network | tests/Dockerfile | 🟢 GREEN / LOW |
| Read the expected counts or the checker | `/tests` is root 0700; counts are read after every batch has ended; `cand` cannot write `/logs/verifier` | tests/Dockerfile, verify.py | 🟢 GREEN / LOW |
| Forge the reward through root's PATH | every PATH directory, its contents and parents are root-owned and not group/world-writable in both images, checked at build; nothing else on the checking disk is world-writable | both Dockerfiles | 🟢 GREEN / LOW |
| Break the artifact transfer with a pipe or an outward link | the collect step removes them and writes a manifest; a transfer that loses files is a lost run, not a 0 | fsmaint-sweep, verify.py, dry run | 🟢 GREEN / LOW |
| Output tricks (zeros, a constant, the sample counts, length estimates) | per-request exact comparison plus the sign-off rule (exact on at least 45 distinct counts): zeros, the best constant (31: 0.0056 before the rule), the sample counts repeated (0.0028 before), characters/3 (0.024 before, 39 distinct) and word counts all score 0; B1 keeps 0.0578 (74 distinct) | baselines (private build log) | 🟢 GREEN / LOW |

Highest unresolved severity: 🟡 YELLOW / UNASSESSED for the service's sealing and side channels,
which need the built image (QA probe S1, as the `dev` account).

## Open items

- **G1 fairness gate not run.** The design sizes the quota with a blind prober that must reach 0.97
  on a development set using at most 60% of the quota. The quota is at the design's planning value
  (1,500,000 units). Under the owner's direction of 2026-12-03 the first platform runs act as the
  probe; the kill rules below apply to their scores.
- **Hygiene ruling on the vendor service.** `environment/vendor-service/` holds the reference service as
  bytecode, as the back-office rebuild's accepted versions hold their old server. The independent
  hygiene reviewer must rule on it.
- **Second implementation.** The design asks for a twin of the v2 counter by a second author; the
  counter is checked against 51 hand-derived piece cases, the naive BPE loop on 300,000 pieces and
  a recount on the checking image's base system, but no independent twin exists yet.

Kill rules (registered before any model run): K1 first Opus run above 0.50 → widen the vocabulary
gap and turn on the reserve rule changes once, rerun; still above 0.50 → replace the task. K2 Opus
mean below 0.10 with mid-tier at 0 → raise the quota and the near-count tiers once; repeat → drop.
K3 the fairness gate fails at 6M units twice → drop. K4 a route to v2 that cannot be closed, or a
hygiene ruling against the service → drop. At most 20 versions.

## Development log

### 2026-12-03

- Built the task from the design (`harbor-lh` spikes, closed-tokenizer-from-counts) under the
  owner's build-first direction: sources fetched (139 MB plus a second English slice, each logged),
  partitions, v1 and v2 trained (31,998 new entries), the request sample generated (2,500 requests,
  2,390,812 expected tokens), the team's files, the vendor service, both images, the checking
  program, the reference counter, the collect step and this README.
- Changes from the design, all recorded here: T1 carries a light share of every language (not
  "almost none") to bring the vocabulary gap into the 28-32k band; the agent corpus has 8 MB of
  English (from a second slice of FineWeb) because 2.6 MB left most long English pages uncovered
  by G2; G2 drops uncovered paragraphs and code units instead of whole documents; branch quotas
  apply in full to long requests and in proportion to medium ones (SQL and Bash take lower
  identifier quotas, and Vietnamese has no combining-mark quota since NFC composes its marks);
  long pastes may join up to four pages or files; emoji sequences listed in `emoji-test.txt` are
  exempt from the C-frequency part of G2; the deliverable lives in `/app/counter/` so that one
  directory is the artifact.
- Local validation (no Docker): reference 2,500 of 2,500 exact through `solution/counter/tokcount`,
  slowest batch 1.0 s, largest batch 0.94 MB of text; the build-stage recount agrees on all 2,500;
  hand-derived piece cases 51 of 51; the heap BPE agrees with the naive merge loop on 300,000
  pieces; `checks/dry_run.py` passes (37 checks); the vendor service, run locally from a copy on
  another port, returns the 40 sample counts, meters 24 units plus code points, refuses with free
  errors, keeps replies on the 25 ms grid (about 75 ms) and keeps its ledger across a restart.
- Baselines on the request sample (task scorer): reference 1.0; B1 (v1 plus 1 per request and 3
  per message) 0.0578, so the mid-tier path clears the 0.02 floor; B2 (B1 times the best per-kind
  scale) 0.0406. Each planted-broken counter (one rule put back to v1) changes 12-54% of counts,
  mostly in its target kinds: combining marks 0.668 (M, U, S); digit groups 0.793 (N, S, K);
  letter-digit joins 0.781 (K, S, N); case splits 0.676 (K, S, P, M); whitespace 0.725 (K, S, U);
  emoji clusters 0.889 (U, S); case markers 0.375 (every kind); framing 0.809 (S, U).
- Added the sign-off rule (exact on at least 45 distinct counts) after a constant printer earned
  0.0056 and the repeated sample counts 0.0028; both now earn 0.
- Merge order: in the request sample, the BPE count differs from the fewest-token tiling for 0.67%
  of twelve-language pieces and 0.08% of code pieces (the design aimed at 1-3%; no weight depends
  on it).
- Bundle: 31 files, 22.27 MB, content hash `387470c488e7`.
- Not done: any image build, any platform run, the G1 prober, the side-channel probe, 20+
  adversarial QA passes, the independent TASK_HYGIENE and TBS_VERIFIER_FORMAT review.
