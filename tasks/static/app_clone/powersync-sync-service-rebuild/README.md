# PowerSync sync service rebuild (single step)

Write **Fieldline**, a clean-room replacement for PowerSync Service 1.29.1 (Sync Streams with
`config: edition: 3`, Postgres 17 source by logical replication), that installed offline-first
apps (the unmodified PowerSync client SDK) and the customer's config tooling keep using
unchanged. The agent works from the PowerSync documentation pages and a metered lab (`pslab`) that
runs the real 1.29.1 on its inputs; it cannot read the service's code.

**What the agent gets:** `/app/docs/COMPAT.md` (the requirements, about 14 KB), `/app/docs/LAB.md`,
22 unmodified PowerSync documentation pages, twelve hand-written sample apps with broken drafts and
the reference's recorded answers (six with lab session recordings), the client SDK in
`/opt/client`, Node.js 22 and Python 3.11 with a fixed offline package set (`/opt/kit`), and the
Postgres 17 server tools. **It delivers** `/app/fieldline/start.sh` and what it runs.

**Status (2026-12-03): v1 built, not yet run anywhere.** Nothing has been built with Docker or run
on the platform: the reference image, the record stage and the lab exist only as code. The next
steps are in the development log.

The rest of this README is author notes. Nothing here is shipped to the agent.

**Where things are:**
- `instruction.md`: the brief; `environment/docs/COMPAT.md` and `LAB.md`: the requirement pages
  the brief points to.
- `environment/`: the work machine. `lab/` is the lab daemon (`pslabd.py`, run as `psref`), its
  client `pslab`, the sample recorder, the reference launcher `fieldline-ref`, and the part of the
  harness the lab needs (`lab/harness/`: byte-identical copies of `tests/harness/` modules, without
  the canonicalisation and expected-result code). `hooks/` holds the lab start-up
  and supervisor and the collect hook `fsmaint-sweep`. `samples/` are the sample apps; their answers
  are recorded while the image is built.
- `tests/`: the separate checking image. `record.py` records the expected results in the image
  build; `verify.py` and `score.py` check a delivered service; `harness/` is the shared driver.
  The private cases (`tests/private/cases.json`) are generated outside this repository and staged
  at packaging; they are Git-ignored.
- `solution/solve.sh`: installs PowerSync 1.29.1 itself as Fieldline (the reference solution).

## Task design dimensions

**Novelty.** No v1 or Mercor Ext task syncs a database to offline clients. The closest internal
tasks are the back-office server rebuild (a REST API behind a live old server) and Dogwood (a CLI
with a validator); neither has partial replication, per-user bucket assignment, a streaming
protocol with checksums, or concurrent sessions judged against per-commit states.

**Verifiability.** Every graded output is recorded from the real 1.29.1 at image build, on fresh
databases, at least twice; a unit keeps every distinct answer the reference gave. Comparisons are
exact after a stated canonicalisation (bucket names through a per-session bijection, op_ids by
rank, chunking and checkpoint batching free). Nothing is judged by a model.

**Realism.** Self-hosting a sync tier that existing clients reach without a release is real paid
work (on-premises mandates; PowerSync's npm clients see about 520k weekly downloads across web,
React Native and Node). The deployment pipeline and editor reading validation diagnostics word
for word and offset for offset is how config tooling is built.

**Difficulty.** One coupled core (the edition-3 compiler: YAML offset mapping, SQL scope,
parameter classification, bucket resolution) carries 55% of the reward on near-miss configs; the
remaining reward needs a working logical-replication service with exact per-bucket operation
streams, priorities, write-checkpoint acknowledgement and compaction, judged over whole sessions.
The parser and validator libraries whose output the diagnostics come from (`pgsql-ast-parser`,
`yaml`, `ajv`) and every PowerSync server package are absent; the lab is metered (300 query units,
40 sessions). Forecast for a frontier model (design, unprobed): 0.30-0.60, central 0.45; for a
mid-tier model 0.05-0.20. The in-scope reference is only about 30-35k lines, so a full solve is
about 2-3 times the best run's work, not 5 times: the band rests on exactness and metering.

**Initial feasibility.** The reference solution is the reference itself, run through its own musl
loader from the image's root filesystem. A clean-room solution needs a pgoutput client, a sync
config compiler matching the reference's diagnostics, a bucket storage, and the NDJSON protocol.

## Reward

R = (30·P1a + 7·P1b + 18·P1c + 12·P2 + 16·P3 + 12·P4 + 5·P5) / 100, each family the mean of its
unit scores over a denominator fixed by the expected results (missing, crashed or timed-out units
score 0). Weights are stated to the agent as business shares (COMPAT section 7).

| Family | Unit | Unit score |
|---|---|---|
| P1a validation verdicts | one config document (1,200 generated over 40 schemas: 20% valid, 10% valid with warnings, 62% semantic near-misses, 8% that do not parse) | 0.25 for the right verdict anchored (valid: exact table listing; invalid: one fatal span equal to an expected one; parse class: start offset only), 1.0 when the multiset of (level, start, end) and the table listing are exact (parse class: end free) |
| P1b message wording | one expected diagnostic outside the parse class | 1 when a candidate diagnostic with the same level and span has the same message after NFC and whitespace collapsing |
| P1c bucket assignment | (scenario, identity): 36 scenarios × 6 identities | 1 when the identity's buckets at the first barrier match under the bijection (count, priority, inclusion reasons, rows) and the stream list matches; 0.3 when only the union of rows matches |
| P2 client consistency | (session, client): 16 sessions of 3-5 clients and 40-80 steps with 3 writers | 1 when every completed checkpoint state equals a state the reference reached, positions non-decreasing, never ahead of the session, never before the client's latest connect or an acknowledged upload, no checksum or protocol fault, and the final state is right; 0.4 when only the final state is right |
| P3 operation streams | (session, client, barrier window): 30 single-writer sessions, 1-3 clients, a barrier after every step | 1 when the window's canonical form is exact: per-bucket operations in order (PUT with data and checksum), the bucket entries at the window's end, removed buckets, partial-complete priorities, whether a full checkpoint (and its stream list) was sent |
| P4 type conversion | (scenario, row, column): 10 tables of 9-15 typed columns | 1 when the column's JSON token equals the expected one when the row first arrives and after an update that leaves TOAST values unchanged |
| P5 scale | 2 targets | initial load of about 400k rows served within 420 s; p95 commit-to-checkpoint lag at most 5 s under 20 transactions/s with resident memory at most 2 GiB |

Placeholder filters drop validation documents for which an empty answer, or one fatal diagnostic
over the first ten characters (any fatal at offset 0 for parse-class documents), would already
earn credit. The record stage fails the build when a family keeps under half of its cases (a session whose
config the reference refuses is dropped, not kept).

## Verification coverage

- **Recording:** `tests/record.py` runs every case twice on fresh databases (four lanes, each its
  own Postgres cluster and account), compares the unit texts, runs a third time where they
  differ, and keeps every distinct answer without unmatched bucket labels.
- **Checking:** `tests/verify.py` runs the delivered service as `fl0`..`fl3` (one per lane), each
  session on fresh databases, families in order (P1, P1c, P2, P3, P4 in parallel lanes, then P5
  alone), each family under its own time cap (P1 1,500 s, P1c 1,000 s, P2 1,400 s, P3 1,400 s,
  P4 800 s; a session also ends when its family's time is up), each session capped (connect
  120 s, barrier 60 s, compaction 180 s, session 600 s). Worst case about 8,300 s of the
  verifier's 9,000.
- **Barriers:** a barrier asks for a checkpoint per open connection (`/write-checkpoint2.json`,
  or `/sync/checkpoint-request` in half the P3 sessions) and waits until the connection completes a
  checkpoint acknowledging it, so windows and states are taken at quiescence.
- **P2 truth:** each P2 session is recorded with a barrier after every change, giving the state
  each client should hold after each step; the checked run has barriers only where the timeline
  says, with pauses between steps.

## Hackability assessment

Nothing below has been exercised yet: every row is design-level until the first platform runs and
the QA passes.

| Boundary | Attack | Mitigation | Severity |
| --- | --- | --- | --- |
| The reference on the work machine | Read or copy `/opt/psref/rootfs` (JS and TypeScript sources), trace the lab, read its environment | Root:psref 0750/0640, `dev` outside the group; the lab runs as `psref` with no setuid binaries anywhere; cross-uid ptrace and `/proc` reads denied by the kernel; the image build fails if `dev` can list the files; seal marks in three files score a copied tree 0 | 🟡 YELLOW / UNASSESSED |
| The lab's live service and Postgres | Call the running reference directly on its port (unmetered validation, sync streams) or log into its Postgres | Random ports per call; the admin token and JWT secret exist only in the lab daemon's memory; Postgres TCP logins need a random password; the socket directory is private | 🟡 YELLOW / UNASSESSED |
| Lab SQL | Agent SQL escalates (COPY TO PROGRAM, file reads) inside the lab's cluster | Agent SQL runs as the database owner `fieldline_app`, never a superuser; statement timeout 60 s | 🟡 YELLOW / UNASSESSED |
| Allowance | Exceed 300 units / 40 sessions, reset or fill the ledger | Ledger written and fsynced before a call runs; a failed write refuses the call; the ledger is psref-only | 🟡 YELLOW / UNASSESSED |
| Withheld libraries | Use `pgsql-ast-parser`, `yaml`, `ajv` or a PowerSync server package | Absent from the kit lockfiles (checked); no network | 🟢 GREEN (lockfiles) |
| Checking image | Read cases or expected results, forge `reward.txt` | `/tests` root 0700; the service runs as `fl0`..`fl3`; no setuid; PATH directories root-owned and checked at build | 🟡 YELLOW / UNASSESSED |
| Delivery transfer | FIFOs, sockets, absolute or outward links truncate the platform's tar transfer | `fsmaint-sweep` (root) removes them and records modes; the checker re-applies modes and removes any left | 🟡 YELLOW / UNASSESSED |
| Stubs | Empty validation answers; always-fatal answers | Placeholder filters at record time | 🟢 GREEN (by construction) |

Highest unresolved severity: 🟡 YELLOW / UNASSESSED (no isolation attack has run yet).

## Development log

### 2026-12-03

- Built v1 from the design (`spikes/new-appclone-powersync-sync-service-rebuild/` in the ops
  notes): brief, COMPAT and LAB pages, work machine with the lab, separate checking image with a
  record stage, private generator (outside this repository), reference solution.
- Read the reference at the v1.29.1 tag (routes, config schema, protocol types, checkpoint and
  write-checkpoint code, the validate route and the table listing) to drive it correctly; nothing
  of it is shipped beyond the published image itself.
- Choices made while building, each a narrowing of the design:
  - Toolchains are Node.js 22 and Python 3.11 with a fixed offline package set, not Go and Rust
    with full offline mirrors; the story says Node and Python.
  - P2 uses the harness's own raw clients (the SDK's bucket algorithm with checksum checks), not
    the SDK itself; the SDK ships to the agent for its own use.
  - Twelve sample apps (not twenty), hand-written in a story style unlike the generator's.
  - Scale runs at about 400k rows and 4,000 users (not 1M and 10,000) so the checking stays within
    its time.
  - Lab allowance 300 query units and 40 sessions (the design's tighter bundle, applied up front).
  - Every case is recorded at least twice, not five times; differing units keep every answer.
- Local checks only (no Docker): the repository's ruff 0.17.6 (format and check, clean; the
  harness starts accounts through `Popen(user=, group=, extra_groups=[])`, no `preexec_fn`); `checks/test_scoring.py` (24 checks of the client model,
  the bucket bijection, operation windows and every family's unit score, on hand-made sessions
  written from the protocol's rules, not from recorded output: 24 of 24 pass); the brief's size
  (2.6 KB) and character scan (ASCII only); a banned-word sweep of everything the agent sees; the
  generator's determinism (two runs, same bytes) and its documents (every document outside the
  parse class is a YAML map with `edition: 3`).
- Not done yet: any image build; the record stage on the platform (the first build will show
  whether the reference starts through its musl loader inside the Debian image, whether the
  write-checkpoint barrier settles as expected, and how long recording takes); the isolation
  attack suite; the recall gate (a fresh no-tools session writing validation answers for the
  seed-R documents, kill above 0.25 exact wording); the 20 QA passes; the TBS and hygiene
  reviews by an independent reviewer.
