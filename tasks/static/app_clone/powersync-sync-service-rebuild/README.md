# PowerSync sync service rebuild (single step)

Write **Fieldline**, a clean-room replacement for PowerSync Service 1.29.1 (Sync Streams with
`config: edition: 3`, Postgres 17 source by logical replication), that installed offline-first
apps (the unmodified PowerSync client SDK) and the customer's config tooling keep using
unchanged. The agent works from the PowerSync documentation pages and a metered lab (`pslab`) that
runs the real 1.29.1 on its inputs; it cannot read the service's code.

**What the agent gets:** `/app/docs/COMPAT.md` (the requirements), `/app/docs/LAB.md`, 22
unmodified PowerSync documentation pages, twelve sample apps with PowerSync's recorded validation
answers (six with a broken draft, six with a lab session recording), the client SDK in
`/opt/client`, Node.js 22 and Python 3.11 with a fixed offline package set (`/opt/kit`), and the
Postgres 17 server tools. **It delivers** `/app/fieldline/start.sh` and what it runs.

**Where things are:**
- `instruction.md`: the brief; `environment/docs/COMPAT.md` and `LAB.md`: the requirement pages
  the brief points to.
- `environment/`: the work machine. `lab/` is the lab daemon (`pslabd.py`, run as `psref`), its
  client `pslab`, the sample recorder, the reference launcher `fieldline-ref`, and the harness
  modules the lab needs (`lab/harness/`: byte-identical copies of the shared modules in
  `tests/harness/`; the canonical forms, expected-result code and the scale run are not there).
  `hooks/` holds the lab start-up and supervisor and the collect hook `fsmaint-sweep`. `samples/`
  are the sample apps; their answers are recorded while the image is built.
- `tests/`: the separate checking image. `verify.py` checks a delivered service (or, in an image
  built for recording, records one pass); `score.py` scores units; `harness/` drives services and
  clients; `client/` is the shipped SDK's manifest plus the small program that reads what the SDK
  holds. `private.sha256` pins the private files the image copies: the cases
  (`tests/private/cases.json`) and the expected results (`gold.json`, `limits.json`), which are not
  in the repository.
- `solution/`: `solve.sh` installs PowerSync 1.29.1 itself as Fieldline; `release.py` asks the lab
  for a readable copy of it with the release key (`reference-key`, kept with the private cases and
  staged at packaging; its SHA-256 is `environment/lab/release-key.sha256`); `smoke.py` checks,
  with `harness/` (the shared modules again), that the installed copy starts.
- `scripts/`: `package.py` builds the upload bundle; `merge_passes.py` turns recording passes into
  the expected results. `checks/`: development checks. Neither ships in the bundle.

## Task design dimensions

**Novelty.** No SWE-Marathon v1 or Mercor Ext task syncs a database to offline clients. The closest tasks are
a REST back-office rebuild against a live old server and a policy-language CLI with a validator;
neither has partial replication, per-user bucket assignment, a streaming protocol with checksums,
or concurrent sessions judged against per-step states.

**Verifiability.** Every graded output is recorded from the real 1.29.1, on fresh databases, in
several independent passes on separate machines; a unit is kept only when every pass agrees.
Comparisons are exact after a stated canonicalisation (bucket names through a per-session
bijection, op_ids by rank, chunking and checkpoint batching free). Nothing is judged by a model.

**Realism.** Self-hosting a sync tier that existing clients reach without a release is real paid
work: on-premises mandates and approved-dependency rules are common in regulated estates, and
PowerSync's npm clients see about 520k weekly downloads across web, React Native and Node. The
deployment pipeline and editor reading validation diagnostics word for word and offset for offset
is how config tooling is built. The validation half is reverse-engineering-shaped work: matching a
compiler's diagnostics, offsets and wording from observation is larger than writing a validator
of one's own, and a strong engineer would need weeks, not days, for full parity.

**Difficulty.** One coupled core (the edition-3 compiler: YAML offset mapping, SQL scope,
parameter classification, function and operator rules, bucket resolution) carries 62% of the
reward on near-miss configs of up to 40 streams with several mistakes each; the rest needs a
working logical-replication service with exact per-bucket operation streams, priorities,
write-checkpoint acknowledgement and compaction, judged over whole sessions, and a scale target of
a million rows with 150 concurrent users. The parser and validator libraries whose output the
diagnostics come from (`pgsql-ast-parser`, `yaml`, `ajv`) and every PowerSync server package are
absent; the lab is metered (300 query units, 40 sessions). The in-scope reference is about
30-35k lines, so the difficulty rests on exactness density and metering rather than volume.

**Initial feasibility.** The reference solution is the reference itself, run through its own musl
loader from the image's root filesystem. A clean-room solution needs a pgoutput client, a sync
config compiler matching the reference's diagnostics, a bucket storage, and the NDJSON protocol.

## Reward

R = (34·P1a + 7·P1b + 21·P1c + 8·P2 + 16·P3 + 9·P4 + 5·P5) / 100, each family the mean of its
unit scores over a denominator fixed by the expected results (missing, crashed or timed-out units
score 0). Weights are stated to the agent as business shares (COMPAT section 7).

| Family | Unit | Unit score |
|---|---|---|
| P1a validation verdicts | one config document (1,200 generated over 40 schemas: 15% valid, 7% valid with warnings, 74% near-misses with one to three mistakes, 4% that do not parse; a third of them with 20-40 streams) | 0.25 for the right verdict anchored (valid: exact table listing; invalid: one fatal span equal to an expected one), 1.0 when the multiset of (level, start, end) and the table listing are exact; a diagnostic that reports YAML or SQL that does not parse is matched on level and start only |
| P1b message wording | one expected diagnostic outside the parse class | 1 when a candidate diagnostic with the same level and span has the same message after NFC and whitespace collapsing |
| P1c bucket assignment | (scenario, identity): 50 scenarios × 6 identities, a third with claims and subscriptions of 50-200 values | 1 when the identity's buckets at the first barrier match under the bijection (count, priority, inclusion reasons, rows) and the stream list matches; 0.3 when only the union of rows matches |
| P2 client consistency | (session, client): 16 sessions of 3-5 clients and 40-80 steps with 3 writers | 1 when every completed checkpoint state equals a state the reference reached, positions non-decreasing, never ahead of the session, never before the client's latest connect or an acknowledged upload, no checksum or protocol fault, and the final state is right; 0.4 when only the final state is right |
| P3 operation streams | (session, client, barrier window): 30 single-writer sessions, 1-3 clients, a barrier after every step | 1 when the window's canonical form is exact: per-bucket operations in order (PUT with data and checksum), the bucket entries at the window's end, removed buckets, partial-complete priorities, whether a full checkpoint (and its stream list) was sent |
| P4 type conversion | (scenario, row, column): 10 tables of 9-15 typed columns | 1 when the column's JSON token equals the expected one when the row first arrives and after an update that leaves TOAST values unchanged |
| P5 scale | 2 targets | every one of 150 concurrent users holds exactly its share of a million-row source within T1; then the 95th percentile of commit-to-checkpoint lag over every (commit, receiving user) pair at most T2 under 500 rows/s for 120 s, with the service tree's memory at most 2 GiB |

**Filters on the expected results** (each drop is counted by the merge): validation documents
whose answer a placeholder would already earn credit on (an empty answer; a fatal at offset 0 over
the first ten characters, or of text that does not parse); identities whose connection PowerSync
itself refused; clients and windows that hold nothing at all; units on which the recording passes
disagree. A family that loses more than 3% of its runs or units to disagreement or failure stops
the merge.

**Floor.** A service that only parses configs, looks tables up in the schema and lists them
correctly can earn the plain valid documents of P1a (about 5 points at most, and only with exact
replica identities, wildcard expansion and the parameter-query flags). That floor is deliberate:
it keeps partial work on the compiler visible. Empty, always-valid, always-fatal and serve-nothing
answers earn nothing.

## How the expected results are made

1. The private generator (outside this repository) writes `tests/private/cases.json` from fixed
   seeds; two runs give the same bytes.
2. `scripts/package.py --record` builds a bundle whose checking image has the cases and the
   `record-pass` marker but no expected results. Each run of the reference solution against it is
   one recording pass: the check drives the reference's own tree through every case (every
   validation document, every session; client-consistency sessions with a barrier after every
   change; the scale run), cross-checks each client-consistency session's final state against
   the shipped client SDK, and writes `pass.json.gz` to its log folder. Runs that fail are
   retried up to three times within a pass.
3. `scripts/merge_passes.py` merges five passes: it keeps a unit only when every pass gave the
   same canonical text, applies the filters above, marks which diagnostics report text that does
   not parse (by the parsers' wording and by the messages seen on documents built not to parse),
   refuses to merge when the SDK and the raw client disagree, and derives the time limits: each
   area's window is four times the slowest pass's time for it, the scale targets three times the
   slowest pass's figures. It writes `gold.json` and `limits.json`.
4. `scripts/package.py --check` builds the checking bundle; `checks/test_consistency.py` then
   confirms COMPAT states the same windows and targets as `limits.json`.

## Verification coverage

- **Checking:** `tests/verify.py` runs the delivered service as `fl0`..`fl3` (one per lane), each
  session on fresh databases, areas in order (P1, P1c, P2, P3, P4 across the four lanes, then P5
  alone), each area under its own window, each session capped (connect 120 s, barrier 60 s,
  compaction 180 s, session 600 s). A watchdog publishes the reward from the areas checked so far
  at 8,400 s of the verifier's 9,000; the windows and the scale run fit inside it by
  construction.
- **Robustness:** the check protects itself from the out-of-memory killer and makes the service
  its first victim; it holds 64 MB of disk in reserve for its results; the service runs under
  process, open-file and file-size limits; a stream line is at most 4 MiB and a session's
  connections read at most 96 MiB together (512 MiB in the scale run); every unit is scored on its
  own, so an unreadable answer scores 0 without stopping the rest. Only a fault of the check's own
  files or databases publishes no reward.
- **Barriers:** a barrier asks for a checkpoint per open connection (`/write-checkpoint2.json`,
  or `/sync/checkpoint-request` in half the P3 sessions) and waits until the connection completes a
  checkpoint acknowledging it, so windows and states are taken at quiescence.
- **P2 truth:** the state each client should hold after each step comes from recording passes
  with a barrier after every change; the checked run has barriers only where the timeline says.
- **Expected results are fixed bytes:** the checking image refuses any private file that
  `tests/private.sha256` does not list, or whose hash differs, so every build checks against the
  same expected results.

## Hackability assessment

| Boundary | Attack | Mitigation | Residual risk |
| --- | --- | --- | --- |
| The reference on the work machine | Read or copy `/opt/psref/rootfs` (JS and TypeScript sources), trace the lab, read its environment | Root:psref 0750/0640, `dev` outside the group; the lab runs as `psref` with no setuid binaries anywhere; cross-uid ptrace and `/proc` reads denied by the kernel; the image build fails if `dev` can list the files; seal marks in exactly three files (counted at build) score a copied tree 0 | Medium: rests on the kernel's uid separation inside one container |
| The lab's live service and Postgres | Call the running reference directly on its port (unmetered validation, sync streams) or log into its Postgres | Random ports per call; the admin token and JWT secret exist only in the lab daemon's memory; Postgres TCP logins need a random password; the socket directory is private | Low |
| The release call | Get the lab to hand over a readable copy of the reference | The call needs a 256-bit key that exists only in `solution/`, which a solver's run never receives; the lab keeps only its SHA-256 in its sealed files and compares in constant time; a wrong or missing key gets the unknown-call answer; the copy's folder is empty until the right key is used | Low |
| Lab SQL | Agent SQL escalates (COPY TO PROGRAM, file reads) inside the lab's cluster | Agent SQL runs as the database owner `fieldline_app`, never a superuser; statement timeout 60 s | Low |
| Quota | Exceed 300 units / 40 sessions, reset or fill the ledger, get free answers | Ledger written and fsynced before a call runs; a failed write refuses the call; the ledger is psref-only; units are the larger of a parsed and a textual count, at least 4 for unreadable YAML; every answer PowerSync or Postgres gives (refusals, errors, a service that will not start) stays charged, only the lab's own faults are refunded; at most 24 connect and token steps per session | Low |
| Withheld libraries | Use `pgsql-ast-parser`, `yaml`, `ajv` or a PowerSync server package | Absent from the kit lockfiles; no network | Low |
| Checking image | Read cases or expected results, forge `reward.txt`, exhaust memory or disk, hang | `/tests` root 0700; the service runs as `fl0`..`fl3` under resource limits and as the out-of-memory killer's first target; no setuid; PATH directories root-owned and checked at build; disk reserve; watchdog | Low |
| Delivery transfer | FIFOs, sockets, absolute or outward links truncate the platform's tar transfer | `fsmaint-sweep` (root, time-bounded) rewrites in-tree absolute links as relative ones, removes outward links and special files, and records modes; the check repeats the pass | Low |
| Stubs | Empty, always-valid, always-fatal, serve-nothing services | Placeholder and empty-state filters on the expected results | Low (the floor above is deliberate) |

Highest residual risk: medium, the uid separation between `dev` and the lab inside one container.

## Development log

### 2026-12-03

- Built the first version from the design: brief, COMPAT and LAB pages, work machine with the
  lab, separate checking image, private generator (outside this repository), reference solution.
  The reference at the v1.29.1 tag was read (routes, config schema, protocol types, checkpoint and
  write-checkpoint code, the validate route and the table listing) to drive it correctly; nothing
  of it ships beyond the published image itself.
- Choices: Node.js 22 and Python 3.11 with a fixed offline package set (the story's approved
  list); twelve sample apps in a story style unlike the generator's; P2 judged by the harness's
  raw client (the SDK's bucket algorithm with checksum checks); the lab quota at 300 query units
  and 40 sessions.

### 2026-12-03, revised build

- **Expected results are recorded once and baked in.** The checking image no longer runs the
  reference while it is built: one pass took longer than an image build may, and an answer that
  failed in one build changed the denominators of the next. Five recording passes on separate
  machines are merged; a unit is kept only when all five agree, so the reference solution scores
  1.0 on every unit kept. The image checks the private files against `tests/private.sha256`.
- **Difficulty raised in one step:** the compiler's share is 62% (P1a 34, P1b 7, P1c 21; P2 8,
  P4 9); near-miss documents carry one to three mistakes; a third of the documents have 20-40
  streams (the lab's config limit raised to 32 KB so any of them can be tried there); 13 new
  families of near-miss forms (function arity and arguments per function, casts per type and
  position, operators in selections and against request parameters, NOT and BETWEEN forms, array
  membership and overlap, table metadata functions, `json_each` forms, literal forms,
  request-function arguments), 232 distinct classes in the generated set; parse-class documents
  down to 4%, plain valid ones to 15%; P1c
  with 50 scenarios, a third of them with claims and subscriptions of 50-200 values that push
  connections towards PowerSync's per-connection bucket limit; the scale run at a million rows,
  10,000 people and 150 concurrent users, lag over every (commit, receiving user) pair, memory
  counted with shared pages once, targets three times the reference's own figures.
- **Sample drafts:** six drafts remain, each a mistake none of the hidden document classes makes
  (`auth.user_id` without brackets, a scalar subquery compared with `=`, a common table expression
  built on another, `JOIN ... USING`, an output alias used in `WHERE`, `EXISTS`); the other drafts
  matched classes of the hidden documents and were removed. The build now fails unless every
  sample config validates without a fatal diagnostic, every draft is answered and every session
  runs to its end.
- **Parse class per diagnostic:** only a diagnostic that reports YAML or SQL that does not parse
  is matched on level and start offset; the rest of the same document is compared in full. Which
  messages are the parsers' is decided from their wording and from the messages seen on documents
  built not to parse, and the merge lists every message shape per document class.
- **Brief:** the story is an approved-runtime mandate on an isolated estate (PowerSync's server is
  not on the approved list), the lab a staging copy with a change-board quota; COMPAT now defines
  `count`, states the ordering rule after a connect or an acknowledged request, the time window of
  every area and every per-step limit, the link rule for the delivered folder, and the new scale
  target.
- **The lab:** units are the larger of a parsed and a textual count (at least 4 for unreadable
  YAML); refusals by PowerSync or Postgres stay charged, only the lab's own faults are refunded;
  at most 24 connect and token steps per session.
- **The check:** watchdog, out-of-memory protection, disk reserve, resource limits on the service,
  smaller line and byte limits, per-unit fault isolation; in-tree absolute links are rewritten
  relative (in the collect hook and again in the check) instead of being removed.
- **The reference solution** runs as the work machine's user, like every solution, so it cannot
  read the lab's sealed copy of PowerSync. It now asks the lab daemon for a readable copy with a
  release key that only `solution/` holds (the lab keeps the key's SHA-256; a call without the
  right key is answered like an unknown call), trims what the service never loads (TypeScript
  sources, maps, Markdown, test folders) and checks once, with its own copy of the harness
  modules, that the installed copy starts; if not, it installs the full copy.
- **Kept as they were, and why:**
  - The lab quota stays at 300 query units and 40 sessions. The larger documents already make
    probing dearer (a 40-stream document costs 40 units), and a tighter quota would mostly cut
    the plain probes a weaker solver uses to learn the table listing.
  - P2 is judged by the harness's raw client, not by running the SDK in every check: the raw
    client gives a state at every checkpoint, which the SDK does not expose. Every recording pass
    cross-checks each P2 client's final state with the shipped SDK, and the merge refuses to
    proceed if they disagree. A raw client that accepts self-consistent REMOVE, MOVE and CLEAR
    checksums of any value is covered by `checks/test_scoring.py`.
  - The lab image keeps the raw client model (`witness.py`): the lab's own clients need it to run
    sessions and barriers. It holds no expected result, canonical form or scoring code, and is
    unreadable to the agent.
  - The checking image uses 4 CPUs and 8 GB like the other tasks of this collection, with four
    lanes; the windows are derived from the recording passes on that same machine size.
  - Debian packages come from the live bookworm mirror (Python 3.11 is asserted and every
    installed version is listed in `/opt/system-packages.txt`): a dated snapshot mirror would pin
    them further but adds an outside service whose outage fails an image build.

### 2026-12-03, first platform builds

- The first recording version's work-machine build ran past its 3,600 s limit on all five runs,
  with no build output kept. The sandbox's memory stayed flat from about nine minutes in, which
  fits one small process waiting rather than Postgres and the reference at work. The likely
  cause: both images' client SDK smoke checks ended with `db.close()` and no `process.exit`, so
  the SDK's worker could keep `node` alive with no time limit.
- Every build step that fetches or runs something now has its own time limit and names itself
  when it fails (system packages, the two kits, the client SDK install, the sample recording);
  the smoke checks end their own process within 300 s and record the outcome in
  `/opt/client/smoke-result.txt` instead of stopping the build. The reference solution prints the
  work machine's record; a recording pass notes the checking image's and skips the SDK
  cross-check when the SDK could not open a database there. `[environment] build_timeout_sec`
  is 5,400 s (Harbor also bounds the separate checking image's start by it).
