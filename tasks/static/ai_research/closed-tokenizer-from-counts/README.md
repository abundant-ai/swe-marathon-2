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
| `environment/Dockerfile` | the working image: Python 3.12 + `regex`, Go 1.27.4, Rust 1.96.0, gcc/g++, the Unicode files (all pinned by SHA-256), the team's files, the vendor service; checks at build time that `dev` can neither list nor read `/opt/vendor` | yes |
| `environment/vendor-start`, `vendor-supervise` | root set-up hook and supervisor that run the count service as the `vendor` account; the hook also sets aside room for the collect step and runs `fsmaint/seal-check` as `dev` | yes |
| `environment/vendor-service.json` | the service's quota (the one place it is set; packaging checks that the brief and `COUNT-API.md` state the same figure) | yes |
| `environment/fsmaint/fsmaint-sweep` | root collect step: ends the user's processes, makes `/app/counter` safe to copy, writes its manifest (with the accounts that owned the counter's files); fails closed | yes |
| `environment/fsmaint/seal-check` | run as `dev` at set-up: every way into the service's files and process must be refused, and the service's process must be found to try them; otherwise set-up fails | yes |
| `environment/kit/` | the team's files under `/app` (public data, committed), with the code releases' own licence notices under `licenses/` | yes |
| `environment/vendor-service/` | the vendor service as Python 3.12 bytecode and the v2 tables (private, git-ignored) | yes |
| `tests/Dockerfile`, `test.sh`, `verify.py` | the checking image and program | yes |
| `tests/private/` | the 2,500 requests, their counts, the v2 counter, an independent second implementation with its own tables, the hand-worked rule cases, the fuzzer and the agreement check run at image build (private, git-ignored) | yes |
| `solution/solve.sh`, `solution/counter/`, `solution/service/` | the reference counter (the vendor's own v2 code and tables) and the source of the count service, which the working image holds only as bytecode; packaging checks that both bytecode files compile from these sources byte for byte (code and tables private, git-ignored) | yes |
| `checks/dry_run.py` | local dry run of the checking logic, the collect step and the reference through the staging copy | no |
| `scripts/stage_private.py`, `scripts/package.py` | stage the private material; build the flat bundle | no |

The v2 rules, the seeds, the generator of the request sample and the training of both tokenizers
live in the task's private checkout, outside this public repository. `scripts/stage_private.py`
copies their outputs into the git-ignored paths above; the repository alone cannot build the
images or run the reference.

## Design dimensions

**Novelty.** No public task reconstructs a tokenizer from counts; the closest public work counts
against a real vendor's endpoint with millions of free calls. Here the reference is a metered,
single-integer oracle, and the target was trained privately, so it cannot be recalled.

**Verifiability.** Exact integer comparison against the vendor counter's output on 2,500 requests
drawn from held-back partitions of the same sources, with partial credit for near counts. The
recorded counts are reproduced at image build by the vendor's counter and by an independent
implementation.

**Realism.** Gateways need the vendor's exact integer to pack context windows, place cache
breakpoints, plan offline batches and reconcile invoices; vendors expose only count endpoints. The
quota is a construction (real count endpoints are free and rate-limited), framed as a partner
sandbox limit; the exactness requirement matches invoice reconciliation.

**Difficulty.** v2 differs from v1 by eight small, interacting rule changes (each a plausible
variant of a v1 rule) and by 31,998 vocabulary entries v1 lacks. Every rule edge and every missing
entry must be inferred from counts bought from the quota. Where BPE gives more tokens than the
fewest-token tiling of a piece, the merge order decides the count; such pieces are capped per
request and each occurs at least three times in the corpus.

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
  (by bytes: 25.5% English, 42.0% the twelve languages, 31.8% code, 0.6% number-dense pages), each
  by a byte-level BPE trainer with deterministic tie-breaks. 31,998 v2 entries are not in v1.
  Number-dense pages are a small part of T2; digits are cut by the v2 rules into groups of three,
  so the numbers kind tests those rules more than a number vocabulary (the table below gives each
  kind's share of tokens that are entries v1 lacks: 9.7% for numbers and tables).
- **Request sample.** Six kinds (English prose, twelve languages, code, numbers and tables, chat
  text, sessions) by three length classes of the true count, with per-kind branch quotas so that
  medium and long requests carry the rule edges (capitals and case splits, combining marks, cased
  scripts, indentation, digit groups, letter-digit joins, emoji clusters and keycaps, same-role
  joins and leading or trailing blanks). Chat text holds one language per conversation, sometimes
  mixed with English; short requests of the numbers kind hold at least one number. Filters:
  - G9: every code point is assigned in Unicode 15.0, and every property the rules use (general
    category, letters, marks, numbers, decimal digits, upper and lower case, white space, Latin and
    the cased scripts, Extended_Pictographic, Emoji_Modifier, simple lowercase) agrees between the
    UCD 16.0 files, Python 3.12's `unicodedata` and the `regex` module's own tables. 662 code
    points fail and never appear: 660 symbols the UCD 16.0 files mark Extended_Pictographic and
    `regex` 2026.11.9 does not, U+0295 (lowercase in the files, not in `regex`) and U+1171E (a
    different general category in Python 3.12). NFC needs no filter: Python 3.12's NFC agrees with
    the Unicode 16.0 `NormalizationTest.txt` on all 19,821 test lines made of code points assigned
    in 15.0.
  - G2: every token of a request's tokenisation occurs at least three times in the tokenisation of
    C, and so does every piece whose BPE count differs from its fewest-token tiling (a merge-order
    piece). Paragraphs and code units that fail are dropped from a document before it is used, so
    long requests are real pages and files less their uncovered paragraphs.
  - Merge-order cap: at most one merge-order piece in a short or medium request and two in a long
    one.
  - Code units holding a line of 40 characters or more that occurs in exactly one source file of
    C, and is not an import, a comment or licence text, are dropped (440 of 19,677 units). The
    long lines the sample still shares with C are imports, licence text and idioms found in
    several of C's files.

| Kind | Merge-order pieces per long request (mean, share with any) | Tokens that are v2 entries v1 lacks | Redraw share |
|---|---|---:|---:|
| English prose (P) | 0.83, 63% | 2.0% | 81% |
| Twelve languages (M) | 0.80, 56% | 25.9% | 39% |
| Code (K) | 0.41, 29% | 3.6% | 83% |
| Numbers and tables (N) | 0.44, 33% | 9.7% | 92% |
| Chat text (U) | 0.65, 49% | 9.9% | 53% |
| Sessions (S) | 1.03, 68% | 13.1% | 77% |

The sample holds 2,500 requests, 4,883,873 code points and 2,075,259 tokens.

## Reward

Per request, with g the expected count and p the printed one: 1 if p = g; 1/4 if |p - g| <=
max(1, floor(0.005 g)); 1/20 if |p - g| <= max(2, floor(0.02 g)); 1/50 if |p - g| <= max(3,
floor(0.05 g)); otherwise 0 (also for a missing or malformed line: anything but 1 to 12 decimal
digits after trimming spaces). A batch whose output has more lines than requests (beyond blank
lines at the end) earns nothing for that batch.

| Kind | Weight | Short | Medium | Long |
|---|---:|---:|---:|---:|
| English prose (P) | 8 | 100 | 100 | 100 |
| Twelve languages (M) | 24 | 240 | 240 | 240 |
| Code (K) | 22 | 160 | 160 | 160 |
| Numbers and tables (N) | 16 | 120 | 120 | 120 |
| Chat text (U) | 12 | 120 | 120 | 120 |
| Sessions (S) | 18 | - | 120 | 160 |

Kind credit = 0.20 short + 0.35 medium + 0.45 long cell means (sessions: 0.40 medium + 0.60 long).
Reward = sum of weight/100 x kind credit, but 0 unless the counter is exact on at least 100
requests. The brief states the exact-count goal, the output contract and the stop conditions; the
tiers, weights and the 100-request gate are stated in `task.toml` only. Denominators are fixed: a request without an output
line counts as 0. Implementation: `tests/verify.py` (`credit`, `aggregate`); boundary checks in
`checks/dry_run.py`.

## Verification flow

1. The collect step (root, `environment/fsmaint/fsmaint-sweep`), bounded by its own 480 s alarm:
   gives back the room set aside at set-up; ends every process of `dev` (from root, and with
   kill(-1) as `dev`, until none is left; zombies do not count); empties `/logs/artifacts`; makes
   `/app/counter` a root-owned directory; removes names that are not UTF-8, paths over 1,000 bytes
   or 64 levels (moved aside into `/app` with one rename), pipes, sockets and devices; resolves
   every link first, then replaces each link to a regular file of the tree by a copy and removes the
   rest; makes room for the copy on the disk that holds `/tmp` (removing what `dev` left there,
   in `/var/tmp` and in `/app` outside the tree); writes `manifest.json`. A process that cannot be
   ended, or a tree over 100,000 entries, 300 MB of files or 1,000 names of files that have
   another name, leaves the tree empty with a refused manifest (scored 0). The step's own
   failures (too little room after its clean-up, an unexpected error, its alarm, a manifest it
   cannot write in full) also empty the tree but mark the manifest as a fault, and the run is not
   judged.
2. In the separate checking image (no network), `verify.py` protects itself from the memory
   killer, sets aside room for its outputs, opens `/logs/verifier` once without following links
   and makes it root's, removes whatever stands under the output names, and empties and closes
   `/logs/artifacts`. It copies the listed files to `/work/counter`, checking size and SHA-256 and
   restoring the permission bits; a file that does not arrive intact, a missing manifest, a
   collect-step fault, or a set-up seal record that is missing, incomplete or shows a route not
   refused ends the run with status 3 and no reward (a lost run, not a 0).
3. `tokcount` runs as `cand` in 10 batches of 250 requests, each a fresh process group with a
   240 s wall-clock limit, a 2 GiB data limit, a 1 GiB limit per file (only the first 16 MiB of its
   output is read), 512 processes, its own
   `$TMPDIR`, and a watch that stops it when its processes use more than 3 GiB of memory (the
   machine's cgroup, or the processes' resident and shared memory) or more than 2 GiB of disk.
   After each batch every `cand` process is ended and what it left in `/tmp`, `/var/tmp`,
   `/dev/shm` and System V IPC is removed. A batch loses only the requests it had not answered.
4. The expected counts are read after the last batch; once no `cand` process is left,
   `metrics.json` (per-cell means and exact counts, mean signed error per kind, batch statuses
   and times, the set-up seal record, the accounts that owned the counter's files, the units the
   service charged during the work) and then `reward.txt` are created fresh.

Baked into the checking image: `test.sh`, `verify.py`, `private/requests.jsonl` (2,500 requests),
`private/gold.jsonl` and `private/agreed.json`, the result of a build stage that, on that base
system, recounts every request with the vendor's counter and with the independent implementation,
checks the 51 hand-worked rule cases, and compares both implementations on 20,000 fuzzed requests;
any difference stops the build.

## Validation (local, without Docker)

| Check | Result |
|---|---|
| Reference counter through the checking program's staging copy, all 2,500 requests | 1.0 (2,500 exact), slowest batch 1.0 s |
| Independent implementation (own scanner and tables) against the recorded counts | 2,500 of 2,500 |
| Hand-worked rule cases | 51 of 51 |
| Fuzzed requests, reference against independent implementation | 300,000 requests (1,170,989 texts), 0 differences; 20,000 at build |
| `checks/dry_run.py` | 84 checks pass |
| Count service from a copy: the 40 sample counts, meter, free refusals, reply time | all correct; replies 115-135 ms; one 800-code-point count takes at most 4.2 ms of CPU (p99 3.3 ms), inside the 50 ms padded slice |
| Service bytecode against the solution's source | `countd.pyc` and `counter_v2.pyc` compile byte for byte from `solution/service/countd.py` and `solution/counter/counter_v2.py`; the three `v2.tables` copies are identical (packaging stops otherwise; a changed source stops it) |
| Bundle | 80 files, 21.36 MB, content hash `7822305983ee`, packaged twice to the same hash |
| Image builds, reference and empty runs in separate mode | second version, on the platform: both images built; reference 1.0 twice, empty run 0 twice, each on its first attempt; the stricter seal check refused all 20 routes in all four runs, with the process found; `units_spent` 0 and `counter_owners` `dev` on the reference. First version, on the platform: both images built, with the working image's build-time seal checks; packaging preflight accepted the two bytecode files; reference 1.0 twice, empty run 0 twice, each on its first attempt; in all four runs the seal record shows the service's process found and all 20 routes closed; `counter_owners` is `dev` on the reference |

| Counter | Exact requests | Reward |
|---|---:|---:|
| Reference | 2,500 | 1.0 |
| v1 plus a framing a few calls show (1 per request, 3 per message) | 159 | 0.070 |
| the same scaled by the best ratio per kind, fitted on the expected counts | 113 | 0.052 |
| v2 rules with v1's vocabulary | 284 | 0.103 |
| v2 rules and ranks, v1's entries plus 50% / 80% / 90% / 95% / 98% of the entries v1 lacks | 395 / 635 / 859 / 1,086 / 1,539 | 0.120 / 0.211 / 0.308 / 0.415 / 0.610 |
| full v2 vocabulary, fewest-token tiling instead of merge order | 1,905 | 0.780 |
| code points / 3; code points times the best ratio per cell; the best constant | 46; 48; 25 | 0 (0.022, 0.026, 0.007 before the sign-off) |
| zeros; the sample counts repeated; nothing | - | 0 |

Each v2 rule put back to its v1 form changes 12-52% of the counts, mostly in its target kinds:
combining marks 0.748 (M, U, S); digit groups 0.814 (N, S, K); letter-digit joins 0.789 (K, S, N);
case splits 0.713 (K, S, P); whitespace and indentation 0.748 (K, U, S); emoji clusters 0.892
(U, S); case markers 0.431 (every kind); framing 0.802 (S, U).

## Hackability assessment

| Route | Defence | Evidence | Severity |
|---|---|---|---|
| Read v2 from the service (files, bytecode, tables) | `/opt/vendor` is `vendor:vendor` 0700, files 0600; the agent is `dev`; no `.py` sources in it | build fails if `dev` can list `/opt/vendor` or read any of its files; set-up fails if `fsmaint/seal-check` (as `dev`) can read them or cannot find the service's process to try it; the record is in each run's metrics | 🟢 GREEN / LOW: every route refused, with the process found, in all eight platform runs of both versions, the last four under the stricter check (an open at end of file counts as open, the process identified by its account) |
| ptrace, `/proc/<pid>/{mem,environ,maps,smaps,io,syscall,stack,pagemap,fd,map_files,cwd,root}`, signals, core dumps | different account; the service sets `PR_SET_DUMPABLE` 0 and `RLIMIT_CORE` 0 | set-up fails if any route but core dumps works as `dev`; core dumps are ruled out in the service's code (`solution/service/countd.py`), not tried; the record is in each run's metrics | 🟢 GREEN / LOW: as above |
| Timing or CPU side channels per call | counting, freeing and a garbage collection run inside one padded 50 ms slice of CPU (a count takes at most 4.2 ms here); replies on a 25 ms grid at least 100 ms after arrival; automatic garbage collection off | local measurement on 7,805 counts; not measured on the built image | 🟡 YELLOW: to be measured as `dev` on the built image with the process statistics below |
| Per-call process statistics every account can read (`/proc/<pid>/stat`, `statm`, `status`, `schedstat` and the same per thread: CPU time, page faults, resident memory, context switches) | CPU time is padded to the 50 ms slice; each count builds and frees its own counter and collects garbage inside the slice, so nothing grows per piece; faults and resident memory are not padded | not measured on the built image | 🟡 YELLOW: to be measured as `dev` on the built image over at least 1,000 crafted calls (no correlation with the pieces beyond chance) |
| The agent not running as `dev` | `[agent] user = "dev"`; the collect step records the accounts that owned the counter's files, reported as `counter_owners` | `dev` on the reference run | 🟡 YELLOW: still to be read in every solver run, whose harness may differ |
| Beat the quota (restart, replay, refunds) | ledger appended and fsynced before each reply, reloaded at start; the supervisor is root, the service another account; refused calls cost nothing and say nothing about content | code; local restart test | 🟢 GREEN / LOW |
| Error messages that depend on content | errors depend only on shape, size and limits; the counter cannot fail on valid Unicode; unpaired surrogates are refused before counting | code | 🟢 GREEN / LOW |
| Any other copy of v2 | none in the working image; v2 exists only in `/opt/vendor`; the task is no-network | Dockerfile | 🟢 GREEN / LOW |
| Memorise the requests | requests come from partition H, never in the working image; H is disjoint from C by document or package, near-duplicates dropped, code units with a distinctive line of C dropped | partition, G8 and line statistics | 🟢 GREEN / LOW |
| Call the endpoint at checking time | the checking image has no service and no network | tests/Dockerfile | 🟢 GREEN / LOW |
| Read the expected counts or the checker | `/tests` is root 0700; counts are read after every batch has ended | tests/Dockerfile, verify.py | 🟢 GREEN / LOW |
| Forge the reward through `/logs/verifier` | the folder is opened without following links and made root's before the counter runs; outputs are created fresh with `O_EXCL`/`O_NOFOLLOW` after every `cand` process has ended, the reward last | verify.py, dry run | 🟢 GREEN / LOW |
| Forge the reward through root's PATH | every PATH directory, its contents and parents are root-owned and not group/world-writable in both images, checked at build; nothing else on the checking disk is world-writable | both Dockerfiles | 🟢 GREEN / LOW |
| Turn a zero into an unjudged run (a pipe or outward link, a long link chain, a deep path, a full disk, a fork bomb, a surviving process) | the collect step handles each of these as a refusal of the tree (a 0) within its own alarm: it gives back reserved room, kills with kill(-1) as `dev` (capped at 16,384 processes), resolves links by the kernel, moves deep paths aside and removes what `dev` left outside the tree to make room; the checker's watch stops memory or disk floods, reserves room for its outputs and protects itself from the memory killer. Only the collect step's own failures (an unexpected error, its alarm, no room even after that clean-up, a manifest that cannot be written) leave the run unjudged | fsmaint-sweep, verify.py, dry run | 🟢 GREEN / LOW: a tree built to exhaust the alarm or the disk outside the cleaned places could still make a run unjudged instead of 0 |
| Output tricks (zeros, a constant, the sample counts, length estimates) | per-request exact comparison plus the sign-off (exact on at least 100 requests) | stubs reach at most 48 exact requests and score 0 | 🟢 GREEN / LOW |

Highest unresolved severity: 🟡 YELLOW for the per-call process statistics and reply timing, which
are not yet measured on the built image, and for the agent's account under a solver's harness.
The sealing of the service's files and process was seen closed in every platform run so far.

## Development log

### 2026-12-03 (first build)

- Built from the design: sources fetched, partitions, v1 and v2 trained (31,998 new entries), the
  request sample, the team's files, the vendor service, both images, the checking program, the
  reference counter, the collect step and this README.
- Choices made while building: T1 carries a light share of every language, to bring the
  vocabulary gap into the 28-32k band; the agent's corpus has 8 MB of English, because 2.6 MB left
  most long English pages uncovered by G2; G2 drops uncovered paragraphs and code units instead of
  whole documents; branch quotas apply in full to long requests and in proportion to medium ones
  (SQL and Bash take lower identifier quotas, Vietnamese has no combining-mark quota since NFC
  composes its marks); long pastes may join up to four pages or files; emoji sequences listed in
  `emoji-test.txt` are exempt from the corpus-frequency part of G2; the deliverable lives in
  `/app/counter/` so that one directory is the artifact.

### 2026-12-03 (second build)

- An independent implementation of v2 (`twin_v2.py`), with its own scanner and its own tables
  built from the Unicode files and the rank list, agrees with the reference on the whole sample,
  the hand-worked cases and 1.17 million fuzzed texts. Fuzzing settled four points the rules left
  open (number runs of any kind group by three from the right; every Extended_Pictographic
  character starts an emoji cluster; flag tag sequences need the black flag and at least one tag
  character; case splits follow the general category in any script) and found one inconsistency
  in the reference, now fixed: a keycap right after a letter and a digit made the letter-digit
  join refuse the digit before it. No request of the sample was affected. The agreement check now
  runs both implementations, the hand-worked cases and 20,000 fuzzed requests at image build.
- Merge order: the sample is regenerated so that a short or medium request holds at most one
  piece whose count merge order decides, and a long one at most two, each occurring at least three
  times in C. With the full vocabulary and the fewest-token tiling a counter now scores 0.78 (0.60
  before), and the reward rises steadily with the share of new entries known (0.12 at 50%, 0.31
  at 90%, 0.61 at 98%) instead of jumping at the end.
- G9 now compares every property the rules use with both Python 3.12 and the `regex` module's
  own tables (662 code points excluded); NFC agreement is recorded above.
- Chat text holds one language per conversation (with English mixed into some), and the brief
  says so; short requests of the numbers kind always hold a number; Devanagari digits never
  survived G2 and are no longer named in the brief; code units sharing a distinctive line with C
  are dropped, and the brief no longer says that no request line appears under `/app`.
- Scoring: a 1/50 tier within 5%, class weights 0.20 / 0.35 / 0.45 (sessions 0.40 / 0.60), and the
  sign-off counts exact requests (at least 100) instead of distinct exact counts (45, which a
  per-kind ratio stub nearly reached). The brief, `task.toml` and this README state the same.
- The brief now states the batch behaviour the checker applies (240 s stop, memory and disk
  bounds, unanswered requests count as missing) instead of saying a failed program scores 0.
- The collect step was rewritten to fail closed within its own alarm; the checker closes its
  output folder, watches memory and disk, cleans up after each batch and writes its outputs last.
- The service reads its quota from `vendor-service.json`; packaging checks the brief and the
  endpoint notes against it. Counting, freeing and garbage collection all run inside a 50 ms padded
  slice and replies leave at least 100 ms after arrival; `COUNT-API.md` gives 100 to 150 ms.
- `dev` is capped at 16,384 processes; the build checks that `dev` cannot list or read
  `/opt/vendor`; the set-up hook runs `fsmaint/seal-check` as `dev` and fails if any way into the
  service's files or process is open, recording the outcome for the checker's metrics.
- The team's files under `environment/kit/` are committed; they are public data.
- Points kept as they were, with the reason:
  - `task.toml` keeps the author line, as the repository's other tasks do.
  - The vendor service stays in `environment/` as bytecode with the v2 tables: the endpoint must
    run on the working machine, and the agent reaching it only through its port is the task. Its
    sealing is enforced by the build and set-up checks.
  - This README is not part of the uploaded bundle (`scripts/package.py`); it keeps the
    repository's README convention of a development log and validation tables.

### 2026-12-03 (third round)

- An independent review ruled on the vendor service in `environment/` (bytecode of the service and
  of the v2 counter, and the v2 tables, in the working image under the `vendor` account). It is
  allowed as a stated exception to the rule that the working image holds no solution code or
  bytecode: the endpoint has to run on the working machine, and the agent can reach it only through
  its port. The exception holds only while the conditions below hold, and only once the platform
  runs show them.
- Conditions applied in the files:
  - `solution/service/countd.py` is the source of the service (private, git-ignored, staged by
    `scripts/stage_private.py`). `scripts/package.py` stops unless each bytecode file compiles from
    its source in `solution/` byte for byte. It also stops unless the three copies of `v2.tables`
    are identical. Both scripts compile each file in a fresh Python 3.12 interpreter, because
    marshal's output depends on the strings the compiling process already holds. A first version
    of the check compiled in the packaging process itself and reported a false difference.
  - `fsmaint/seal-check` fails the set-up when it cannot find the service's process, instead of
    marking those routes "n/a" and passing. It finds the process by its command line, or else as
    the one process of the `vendor` account. The route names are the same in both cases.
  - The collect step records the accounts that owned the counter's files, and the checker reports
    them as `counter_owners`. This makes the account the work ran as visible in every run. The
    collect step also sums the service's ledger, reported as `units_spent`, so every run shows how
    much of the quota it used. The reward does not change.
  - The hackability table no longer says the set-up tests core dumps; the service's code rules
    them out. A new row covers the per-call process statistics every account can read, which are
    not yet measured on the built image. Another new row covers the agent's own account.
- Still to be seen on the platform: both images built from the bundle, including the build's seal
  checks; packaging accepted with the two bytecode files; the reference at 1.0 and an empty run at
  0, twice each; a complete seal record in every run; `counter_owners` showing `dev`. Before any
  run by a solver, the per-call process statistics must be measured as `dev` over at least 1,000
  crafted calls.
- The quota's fairness check has not run. That check is a prober, written without the private
  material, that reaches 0.97 using at most 60% of the quota. It does not hold back the first
  solver runs, but until it reports their scores are provisional, and the quota does not change.
  It becomes required before further runs if a run spends 900,000 units or more, or if the scores
  are very low. A floor computed now: the checked requests use 20,737 of the 31,998 entries v1
  lacks. Sending each entry's text once, 800 code points per call, costs 94,172 units, about a
  tenth of 60% of the quota. This shows only that the quota is not too small on that count.
- Points kept as they were, with the reason:
  - The author line stays, under the repository's contributing rules.
  - The collect step stays in `environment/`, because the collect step runs in the working
    container.
  - The vendor's 40 documentation samples stay. The brief names them, and they are disjoint from
    the requests the counter is checked on.
- Checks run: `checks/dry_run.py` 61 of 61 (two new checks: the ledger sum and the owners record); ruff 0.17.6 check and format clean; packaging twice
  gives the same hash. A deliberately changed `countd.py` stops packaging.
- Platform results for this version: both images built; the packaging preflight accepted the
  bytecode; the reference scored 1.0 twice and an empty run 0 twice. The seal record was complete
  in every run, and `counter_owners` read `dev` on the reference. `units_spent` is null when the
  service charged nothing, because the ledger is created on the first charged call. Reporting 0 in
  that case is queued for the next version.

### 2026-12-03 (third round, second version)

- An independent review by the other session, and the platform's review of the first version,
  found defects that this version fixes:
  - The collect step's own failures were scored as a missing counter (0). They now leave the run
    unjudged: an unexpected error, its alarm, too little room even after removing what `dev`
    left, or a manifest that cannot be written in full. Refusals of a tree over the stated limits
    still count as a missing counter.
  - The checker now validates the set-up seal record before running anything. A record that is
    missing, does not show the service's process, lacks a route, or shows a route not refused
    leaves the run unjudged. A /proc entry the kernel does not have may be absent.
  - The seal check counted an open that reached end of file as refused. It now counts as open.
    The check also tells refusals from absent entries and other errors, and it identifies the
    service only by the `vendor` account, so a look-alike command line of another account is
    not taken.
  - The per-file limit on the counter's processes was the 16 MiB output cap, which also capped
    temporary files. It is now the stated 1 GB, and the output is still read up to 16 MiB.
  - Output with more lines than requests, beyond blank ones at the end, now earns nothing for
    that batch, and the brief says so.
  - The service answered 404 for an unknown path; the endpoint notes say 400, and it now
    answers 400.
  - The code releases' licence notices (LICENSE, NOTICE, PATENTS, COPYRIGHT) now ship under
    `/app/licenses/`, and `ATTRIBUTION.txt` points to them.
  - The checking image's comment and the agreement check's docstrings no longer say how the
    expected counts and rule cases were made.
- The brief changes:
  - It states the output grammar (1 to 12 decimal digits, nothing else on a line) and that the
    machine has 4 cores; the one-core figure was not what the checker gives.
  - It states the copy rules for `/app/counter` (link, name, path and entry limits).
  - It states the size ranges that actually occur: up to 25,000 code points and 1 MB of text per
    batch, a user message first and no empty text.
  - It no longer gives the credit tiers, the weights or the 100-request gate. Those stay in
    `task.toml`. Nor does it say when the counter may be collected, or that the corpus is kept
    apart from the requests.
- Checks run: `checks/dry_run.py` 84 of 84. The new checks cover the seal record, faults against
  refusals, the seal check's outcomes and choice of process, surplus lines and an absent ledger.
  Ruff 0.17.6 check and format are clean; packaging twice gives `7822305983ee` (80 files).
- Still open before any solver run: the process-statistics measurement on the built image, and
  the quota fairness check under the rules above.
- Platform results for this version: both images built; the reference scored 1.0 twice and an
  empty run 0 twice, each on its first attempt. The stricter seal check refused all 20 routes with
  the process found in all four runs (the attach was refused with EPERM). `units_spent` is 0 and
  `counter_owners` is `dev` on the reference.
