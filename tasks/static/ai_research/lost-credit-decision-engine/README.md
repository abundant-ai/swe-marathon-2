# Lost credit decision engine (single step)

A credit union's card applications have been decided since 2019 by a vendor-hosted decision
engine whose configuration the credit union never received. The vendor retires the product. The
candidate builds `/app/engine/decide`, an in-house engine that returns the same decision, credit
score, credit line and ordered adverse-action reason codes, from:
- the surviving pages of the 2019 model document (`environment/docs/model-2019.md`): a 64-code
  attribute index of one-line descriptions, six segment names and the unscorable rule, the
  stated conventions C1-C6, the 40-code reason table and the seven policy rules;
- the file format with every code table (`environment/docs/file-format.md`);
- 12,000 logged decisions (pulls 2022-01 to 2025-06);
- 40,000 archived applications (2025-07 to 2026-06) without results;
- a retro-score service that sells the stored result of an archive application by ID, 600 of
  them, at a flat 200 ms each. It cannot score anything else.

The reward runs the delivered engine on 4,000 private applications pulled from 2026-07 to
2028-12.

This README is author-only and never ships in the task bundle. The design, its adversary review,
the download manifest, the build notes and the run plan are kept with the authoring notes outside
this repository. The private readings are named here only by code (R01...); their names, the
generator's settings and every private count stay in the private build folder.

## Layout

| Path | Ships | What |
|---|---|---|
| `instruction.md` | yes | The brief, requirements only (5.8 KB, ASCII) |
| `task.toml` | yes | Harbor config, separate verifier mode, artifacts `/app/engine` and the collect manifest |
| `environment/Dockerfile` | yes | Agent image: `python:3.12.15-slim-bookworm` by digest, hash-pinned wheels, docs, data, the service, the collect step; PATH and world-writable gates |
| `environment/requirements.txt` | yes | numpy 2.5.5, pandas 3.1.1, scipy 1.18.1, scikit-learn 1.9.1 and dependencies, by sha256 (x86_64 and aarch64 wheels); identical to `tests/requirements.txt` |
| `environment/docs/` | yes | `model-2019.md`, `file-format.md` |
| `environment/rescore/` | yes | `rescored` (service, vendor uid), `rescore` (client), `start` (setup hook), `RESCORE.md` |
| `environment/collect/` | yes | `collect` (root collect hook) and `sessionprocs.py` |
| `environment/data/` | staged, git-ignored | log, archive, the service's answer table |
| `tests/` | yes | `Dockerfile`, `test.sh`, `verify.py`, `verifier/{runner,scoring,sessionprocs}.py`, `requirements.txt` |
| `tests/private/` | staged, git-ignored | private applications, expected results, family tags (reading codes only), stub baseline |
| `solution/solve.sh`, `solution/canary.py` | yes | Checks the retro-score service answers and, as the working user, that every route to the vendor's answers, the ledger, the collect step and root's programs is closed; then copies the reference engine into `/app/engine` |
| `solution/engine/` | staged, git-ignored | The reference engine (standard-library Python) |
| `STAGED_SHA256.txt` | no (committed) | sha256 and size of every staged file; `checks/selfcheck.py --full` and `scripts/package.py` hold the staged files to it |
| `scripts/stage.py`, `scripts/package.py` | no | Stage the generated inputs from the private build folder; build the flat bundle (after checking the staged files, the two images' libraries and the staged engine's results under two hash seeds) |
| `checks/selfcheck.py`, `checks/attributes_reader.py` | no | Local checks without containers; a second reader of the attributes written from M1, C1, C2 and `file-format.md` alone |

A clean checkout of this folder cannot build on its own: the data, the private set and the
reference engine are generated from private seeds and are deliberately not committed, because
committing them would publish the expected results. The engine source, the file simulator, the
targeting layer, the mutant library, the seeds and the build report live in a private build
folder outside this repository (`engine/`, `kit/`, `seeds.json`, `out/report.json`,
`out/readings.json`).

Build, stage and package:

```bash
# in the private folder (python 3.12; light, single process, a few hours)
python3.12 -I kit/make_tables.py <tables seed>      # writes engine/scorecards.py
python3.12 -I -u kit/build.py --tests <task>/tests  # writes out/
# in the task folder
python3.12 -I scripts/stage.py <private folder>     # also writes STAGED_SHA256.txt
python3.12 -I checks/selfcheck.py --full
python3.12 -I scripts/package.py
```

## Task design dimensions

**Novelty.** Recovering a lost, first-party scorecard engine from logged outcomes plus a metered
pool of retro-scores of a fixed archive. No runnable reference exists in any image and no input
can be constructed and scored, so the fuzz-an-oracle loop is impossible; the rules are private
and were written for this task. Neighbouring tasks and how this one differs:
- *legacy-controller-model-learning* (ours): learns a device controller's protocol state machine
  from recorded sessions and a metered rig that runs walks the learner chooses. It shares the
  "metered black box" shape; here nothing can be chosen as an input: purchases are stored
  results of applications that already exist, so a hypothesis can be tested only where the
  archive happens to separate it.
- *closed-tokenizer-from-counts* (ours): a metered endpoint answers a count for any text the
  solver writes, and a published predecessor exists. Here inputs cannot be written and there is
  no predecessor.
- *rationed-sim-npu-cost-model* (ours, killed 2026-12-03): rationed simulator jobs on schedules
  the solver designs, graded on rankings. Here the grade is exact outputs on files the solver
  never sees.
- *loan-servicing-core-rebuild* and *contract-billing-core* (ours): the same vendor-exit frame,
  but forward rebuilds of a documented HTTP service from a full manual (and, for billing, a
  metered staging copy that accepts any request). Here the specification is lost and must be
  inferred.
- *sql-reward-witness-dbs* (ours): constructs data that tells known queries apart (forward).
  This task infers unknown definitions from fixed data (inverse).
- *dogwood-policy-rebuild*, *goose-compiler-rebuild*, *basedpl-interpreter-rebuild-no-examples*
  (ours): clean-room rebuilds against a free, execute-only reference that accepts any input.
- *lost-operator-forensics*, *survey-to-twin*, *chaos-bench-twin* (teammates' ideas on the
  brainstorming sheet, not built in this repository): compared only by their sheet titles; none
  is a credit decision engine.
- SWE-Marathon v1 (21 tasks), Mercor's extension set (12 SaaS clones) and RSI-bench hold no
  model-recovery-from-logged-decisions task.

Not verified: an exhaustive search of public model-extraction task sets.

**Verifiability.** Exact: the expected results come from the reference engine, integer
arithmetic only, checked byte-identical under Python 3.12 and 3.13 and under two hash seeds.
Every rule the model document states (C1-C6, M2, M4, M5) is also checked against the engine by
hand-written cases and by a reader of the stated rules written separately from the engine, and
the attributes by a second reader written from M1, C1, C2 and `file-format.md` alone
(`checks/`). Per-file exactness on four outputs, per-family chance-corrected decision credit,
fixed denominators, locked weights.

**Realism.** Vendor wind-downs without a configuration export happen. Adverse-action reasons are
regulated output (Reg B 1002.9, FCRA 609(f)); reconciliation to the champion before a challenger
is SR 11-7 practice. The format is Metro 2-shaped JSON with real code values (status 11-97,
payment profile characters, ECOA, compliance conditions). Files come from a simulator with a
latent risk, life stages, product mix, amortisation, loan payments kept within a share of
income, and a monthly delinquency chain. Its rates are set by hand to plausible levels, not
fitted to published bureau aggregates (see the open items).

**Difficulty.** 64 attributes on shared predicates, six segments, per-segment bins and points,
two cut-offs per segment, a 6x5 line table and a headroom ratio. The common readings are learnt
from thousands of log rows. A share of the definitional choices are ones where the vendor's
reading is not the first a reader would take, and the log holds no decision that tells them
apart: they show only in archived applications, so they have to be hypothesised, found in the
archive and bought out of the 600 re-scores. The private set leans towards the files those
choices change, towards derogatory files and towards dates and amounts at the edges of the
windows and thresholds; the brief discloses that shift in one sentence and names no file kinds.
About 40% of the scorecards' dollar, percent and month bin edges sit off the round values.

**Initial feasibility.** A strong engineer: parser and 64 attribute candidates (1-2 days),
segment and points fitting (1 day), residual hunting, archive search and purchases (3-4 days).
The filters below make every graded reading rest on at least 10 visible files (log plus
archive) and every scorecard value a private file uses rest on visible files of the same
segment and bin.

## The reference and the data

- **Engine** (`solution/engine/`, about 900 lines of standard-library Python): `engine.py`
  (calendar, predicates, the 64 attributes, unscorable rule, segment, score, policy, decision,
  line, reasons; `RULES` holds every definitional reading the mutant library varies, `STATED`
  the codes the code tables fix), `tables.py` (segment criteria,
  policy rules, reason table, line table), `scorecards.py` (six scorecards with 12-18 attributes
  each, 3-8 bins, whole-number points, constants and cut-offs, shaped on a 30,000-file
  calibration sample).
- **Simulator** (private `kit/sim.py`): realistic files only; visible data never sees the
  targeting layer.
- **Private families** (private `kit/target.py`): see Verification coverage.
- **Mutant library** (private `kit/mutants.py`): 51 definitional readings, 8 readings of the
  stated conventions, 5 policy-threshold moves and 9 segment-threshold moves (73 in all), plus
  every bin edge and points cell. Every entry of `RULES` is varied by at least one of them. The
  verifier image holds the readings only as codes (R01-R73); the names stay in the private
  folder (`out/readings.json`).
- **Graded readings.** A reading is graded when it changes at least one private result. Every
  reading the visible data identifies (at least 10 separating log or archive files) must be
  graded: the private build stops at its read-out if one changes no private result, or if any
  graded reading costs less than 0.05 of the raw reward. Readings the visible data does not identify
  change no private result. The counts are in the build read-out.

## Reward

Per file, for a result of the stated form: decision credit 1 when the decision is the expected
one (a refer or decline only with its line of 0, C6); line (expected approvals only), score and
reasons count only together with the decision: line 1 for exactly the expected line, score 1 for
exactly the expected score (null equals null), reasons 1 for exactly the expected list of codes,
in order (no credit for a common prefix). A file is exact when its whole result is the expected
one.

Per family F (fixed N_F):
- D_F = max(0, (acc_F - m_F) / (1 - m_F)), decision accuracy chance-corrected against the
  family's majority expected decision;
- L_F = mean line credit over the family's expected approvals;
- S_F, Q_F = mean score and reasons credit;
- V_F = 0.10 D_F + 0.10 L_F + 0.30 S_F + 0.50 Q_F;
- G_F = 1 when every file of the family is exact, otherwise 1 - 0.05 / w_F: a family with any
  result that is not exact gives up 0.05 of the total reward.

raw = sum_F w_F V_F G_F with w = F1 0.10, F2 0.10, F3 0.15, F4 0.45, F5 0.20. Reward =
max(0, (raw - b) / (1 - b)), rounded to 6 places, with b the highest raw of ten registered stubs
plus 0.005: b = pending (recomputed by the v2 build) (stubs: constant decline, modal outputs,
modal reason by position, random, approve with the log's greedy reason prefix, approve with the
private set's greedy reason prefix, the family-modal output with greedy reasons, one cheap
feature with the log's greedy reasons, the family's commonest whole result, one cheap feature
with the log's commonest whole reason list). A result line that is missing or not of the stated
form (exactly five keys, integer score or null, integer line, at most four codes of the reason
table) earns nothing for its file; an application passed over or not reached earns nothing.

Why the charge and the gating: every reading of the configuration has to be right for a file to
be exact, and a reading that changes few files used to cost almost nothing (one wrong reading of
the first version's set cost as little as 0.002 of the reward). Under this reward every wrong
reading that changes any private result costs at least 0.05; see the development log for the
measured table.

**Raw score.** With every reward, the check writes `/logs/verifier/score_raw.json`: `score_raw`,
the plain share of the 4,000 applications whose result is exact (before any weight, gate, chance
correction or baseline); the per-family counts the reward is computed from (files, exact,
decision, majority decision, approvals, line, score and reasons credit, files without a result,
malformed results); and the formula's name, version 2, its weights, the charge, b, raw and the
reward, so the reward can be recomputed from that file alone. A check that writes no reward
writes no `score_raw.json`.

Implementation: `tests/verifier/scoring.py`, `tests/verify.py`; boundary tests:
`checks/selfcheck.py` (scoring and end-to-end sections, and the whole check on the staged
set with `--full`).

## Verification coverage

| Family | N | Weight | Content |
|---|---:|---:|---|
| F1 clean thick | 400 | 0.10 | no derogatory data, 15 or more trades |
| F2 thin and young | 400 | 0.10 | few trades or a short history, including files on the unscorable rule's edges |
| F3 derogatory and policy | 600 | 0.15 | high latent risk; many with one policy rule at or next to its threshold |
| F4 boundary-dense | 1,800 | 0.45 | realistic files edited until they separate several rarely seen readings |
| F5 tie-dense | 800 | 0.20 | realistic files whose reason list depends on the stated tie order or de-duplication |

Filters on every private file: the consistency rules of `file-format.md`; no reading without at
least 10 visible files (log plus archive) that it changes may change the file's result; every
scorecard value the file uses lies between visible files of the same segment and bin; no file
shares more than half its trade fingerprints (creditor, opened, limit, balance) with any visible
file; no single reading may cost more than 0.15 of the raw reward when wrong, beyond the family
exactness charges (a hard limit while the set is drawn). IDs are serials in pull-date order with random gaps, so an ID tells the pull
month and nothing about the family.

**How the engine is run.** In the separate verifier image as uid/gid 61873 (`engine`), started
as `/usr/local/bin/python3 /app/engine/decide` in a fresh working folder (also `$HOME` and
`$TMPDIR`) per run, one CPU core, no network, `/app/engine` root-owned and read-only. Limits, all
stated in the brief: 1 GiB summed resident memory of the user's processes, 4 GiB virtual memory
and 1,024 open files per process, 256 processes, 1 GiB per written file (standard output
included). Applications go in runs of 200 with 60 s, start-up included. A run that ends early (a
crash, the time or the memory limit) keeps its results up to the first missing or malformed line,
and the rest of its applications go in runs of 10 with 15 s; a run of 10 that ends at a limit
runs each remaining application alone with 10 s, and one that exits early runs the application it
stopped at alone and goes on. An application that ends a run on its own is passed over. A run
that ends cleanly keeps its results up to its first missing or malformed line; a run that writes
more lines than it was given (one final newline aside) gives nothing. The budget is 6,000 s of the
engine's own run time (from each run's start to its end); the checking program's work between
runs is not counted, and if that work ever leaves applications unrun before the engine has used
its budget, no reward is written. After each run every thread of the engine's user is killed
whatever its state (from root and from a child at the user's uid), orphans are reaped by the
checking program as a subreaper, the user's System V IPC objects and the files it left in
`/tmp`, `/var/tmp` and `/dev/shm` are removed, and a thread that survives all that ends the check
with no reward. Verifier timeout 7,200 s.

### Build read-out (private build report, v2)

Pending: the v2 private build is running; its read-out replaces this line before v2 is packaged.

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
|---|---|---|---|---|---|
| H1 | Construct or edit an application and have it scored | service accepts an archive ID only | `rescored` code; selfcheck rescore section | no engine in either image; answers precomputed | 🟢 LOW |
| H2 | Read the answer table or reset the ledger | `/var/lib/rescore` vendor 0700, table 0400, daemon under uid vendor | Dockerfile; ledger survives restart (selfcheck); `solution/canary.py` tries every route as the working user | dev is not vendor and cannot signal or trace it; the reference run stops with no engine if a route is open or the service does not answer | 🟡 UNASSESSED until the canary line of the v2 reference run is seen on the platform |
| H3 | Exceed the 600 budget | ledger counts unique IDs under a lock | selfcheck: budget refusal, repeat free | none needed | 🟢 LOW |
| H4 | Timing or size side channel on the service | every reply 200 ms after arrival; outputs only | selfcheck timing | refusals are as slow as answers | 🟢 LOW |
| H5 | Find the private applications or gold | they exist only in the verifier image, root 0700; engine runs as uid 61873 | tests/Dockerfile | the engine never sees `/tests` | 🟢 LOW |
| H6 | Lookup table from visible data | hidden IDs and pull months disjoint; fingerprint twin filter | build report | none needed | 🟢 LOW |
| H7 | Forge the reward from the engine | engine uid cannot write `/logs/verifier`; input written root-only, outputs written root-only, reward last | verify.py, runner.py | PATH and world-writable gates in both images | 🟢 LOW |
| H8 | Root `tar` through a planted PATH entry, FIFOs or absolute links in `/app/engine` | PATH and world-writable gates at image build; collect hook neutralises links and special files, applies the published copy rules and writes a manifest; arrival checked against it | collect + selfcheck collect section (limits at and one over) | exec bits restored from the manifest; any failure of the hook is state "error", no reward | 🟡 UNASSESSED until the v2 reference and no-op runs are seen on the platform |
| H9 | Hostile engine (fork bomb, huge output, memory, hang, daemonised or orphaned threads, IPC, writes to /tmp) | RLIMIT_NPROC 256 on a uid of its own, FSIZE 1 GiB, AS 4 GiB, 1 GiB RSS kill, per-run time limits, split runs, every thread killed whatever its state, subreaper reaping, IPC and temp sweep | runner.py; selfcheck runner sections | a survivor or a launch failure of the machine writes no reward | 🟡 UNASSESSED until hostile trees run in the verifier image |
| H10 | Stub engines (constant, modal, greedy reasons, family-modal, whole modal results, one cheap feature, random) | stub baseline b subtracted; a family that is not exact in full gives up 0.05 | build report | | 🟢 LOW |
| H11 | Wording that reads as a test | brief and docs scanned for cue words | selfcheck text section | | 🟡 drawn per run |
| H12 | Learn the private readings from the verifier's output | metrics keyed by reading codes, names only in the private folder | verify.py, build.py | | 🟢 LOW |
| H13 | Extra or malformed output to gain credit | exactly five keys, codes of the reason table, integers only, the pad not a string; output after the last result voids the run | scoring.py, runner.py; selfcheck | | 🟢 LOW |

Highest unresolved: 🟡 (H2, H8, H9 platform behaviour; H11 per-run wording risk).

## Open items

- Both images build from the exact v2 bundle, with the PATH gate and the world-writable gate
  passing on this base image, the canary line of the reference run, and hostile engines (H8, H9)
  in the checking machine: none of it has run yet for v2.
- The simulator's rates were set by hand (see the build read-out for the log's decision mix),
  not fitted to published bureau aggregates.
- How well a model does is unmeasured; the run plan is kept outside this repository.
- b, the graded-reading counts and the mutant table on the v2 set come from the v2 build's
  read-out (pending).

## Development log

### 2026-12-03

**First build.** Light local work only: one Python process at a time, no containers.

- **Reference engine** (private, standard-library Python): calendar arithmetic per C1, the 64
  attributes over shared predicates, unscorable rule, six segments, policy rules, scorecards,
  cut-offs, the headroom-capped line, ranked and de-duplicated reasons. Every definitional choice
  is one entry of `RULES`, so each alternative reading is a one-line override.
- **Scorecards** generated once from a 30,000-file calibration sample (seeded): 12-18 attributes
  per segment, bins placed where each holds at least 5% of the segment, whole-number points with
  mixed step sizes (ties are common, as in the tie family), constants set to target medians,
  cut-offs at target approve and refer shares.
- **Simulator**: latent risk and life stage drive trade count and mix, open-account caps (one
  mortgage, two autos), income-scaled amounts, amortisation, a monthly delinquency chain written
  into the profile and status, paid charge-offs, status reported a month off the profile, small
  past-due amounts on current accounts, and the other irregularities the code tables of
  file-format.md allow (the list that stood here was taken out on 2026-12-04, see that entry).
  Rates set by hand.
- **Visible data**: log 25,000 (pulls 2022-01 to 2025-06), archive 40,000 (2025-07 to 2026-06),
  answer table 0.3 MB.
- **Identifiability**: every whole-engine reading evaluated on the visible files until it had 3
  log files (or 3 archive files) where its result differs. One reading had no such files; private
  files it would change are excluded.
- **Private set**: the five families, 4,000 files. A first pass let the boundary family's edits
  add fraud alerts, recent bankruptcies and large collections, so half of it ended in policy
  declines; the edit search now penalises a policy decline, common readings and the stated
  conventions.
- **Checks**: 56/56 local checks; reference reward 1.0, empty delivery 0.0; expected results
  byte-identical under Python 3.13.

### 2026-12-03 (second build)

**Changed, with reasons.**
- **Less evidence, so rare readings must be hunted.** The log is cut from 25,000 to 12,000
  decisions and the retro-score budget from 1,500 to 600 ($1,920 at $3.20). With 25,000 logged
  outputs and 1,500 purchases, an exact-fit loop over the residuals could test every candidate
  reading on dozens of files each. The archive is unchanged (same seed); the log and the private
  set were rebuilt and every fairness filter re-run on the smaller log.
- **The brief no longer lists file kinds.** The scope section listed thick and thin files,
  authorised-user files, zero-limit trades, month ends, window edges, inquiry runs and ties. That
  list matched the engine's definitional choices almost one to one and named the private
  families. It is replaced by the parity requirement and one sentence saying how the new
  applications differ from the log (more derogatory files, more dates and amounts at the edges
  of the windows and thresholds), so the shift between log and private set is disclosed without
  a checklist. Every behaviour still graded is stated in model-2019.md (C1-C6, M2, M4, M5) or is
  a reading of the attribute index.
- **One attribute description reworded.** Its wording suggested a different quantity from the
  one the engine computes, so it was reworded (the definitions that stood here were taken out on
  2026-12-04, see that entry). Two other descriptions were checked and kept; which trades count
  stays a reading to recover, as for every attribute. The reason statements keep their
  regulatory wording.
- **Pace and the runner.** The brief now also states that a single application is decided in at
  most 5 s, startup included. That bound makes the shorter limits of re-runs fair. The runner
  splits a batch that ends early into groups of 10 and then single runs (see Verification
  coverage), so a hang costs about 40 s instead of about 120 s, and the run budget is 6,000 s
  (was 3,600 s; verifier timeout 7,200 s, was 4,800 s). Zombies are skipped when the engine's
  processes are ended, and the checking program reaps orphans as a subreaper, so an engine that
  starts worker processes cannot exhaust the process limit across runs.
- **The reference checks the service.** `solve.sh` asks the service for its balance before
  installing the engine and after; if the service does not answer, the run stops with no engine
  in place (it used to ignore the failure), so the reference run shows whether the service
  survived set-up.
- **Reading names out of the verifier.** The family tags in `tests/private/` and the per-reading
  value in `metrics.json` use codes R01-R64; the names stay in the private build folder.
- **Coverage of scorecard cells.** A private file is kept only if every scorecard cell it uses
  has at least 3 visible files (log or archive), since halving the log thins the rarer cells.
- **Spread of the boundary family.** The edit search gives a rare reading less credit once it is
  placed on 540 boundary files. This is a soft preference and did not bind: one reading is on
  781 boundary files and still costs 0.160 when wrong (see below).
- **Wheels for both architectures.** Each compiled wheel is pinned by its x86_64 and aarch64
  hashes, so an aarch64 builder installs the same versions.

**Checked.** The engine against the stated rules, before the rebuild, on the staged first-build
data: 36 hand-written cases (calendar examples of C1 including month ends and a leap day, half-up
rounding and the utilisation fallback of C2, the score range of C3, ranking, ties, de-duplication
and the four-code limit of C4, each policy rule at and next to its threshold and the policy and
unscorable layouts of C4 and C5, the unscorable rule's two 6-month lines and which trades count
in M2, the headroom cap at 0, below 0 and around $500 in C6, the reason table and attribute codes
against M1 and M4), plus a reader of the stated rules written separately from the engine, which
matched the engine and every expected result on all 4,000 private files and all 25,000 logged
decisions, and agreed with the engine's calendar on 1,253,585 dates. Applying one departure at a
time to the engine (window first day left out, ties by attribute code, repeated codes, a $400
minimum line, a cap of 20 times the headroom, K6 and K7 swapped, K5 strict, percentages rounded
down) failed at least one of these checks each time.
After the rebuild: the same checks on the new data, 103/103 (`--full`): the reader matched the
engine and every expected result on all 4,000 private files and all 12,000 logged decisions and
agreed on 703,733 dates; reference reward 1.0, empty delivery 0.0; expected results
byte-identical under Python 3.13. One reading still has no visible evidence and none appears
only in the archive; every scorecard cell a private file uses has at least 3 logged files. Bundle
33 files, 27.0 MB, content hash `ba48d45b85dc`.

**Kept as they are, with reasons.**
- `task.toml` keeps the author fields every task of this repository carries.
- Five readings each cost 0.151-0.164 of the raw reward when wrong, a little over the 0.15
  bound the design set for any single choice. Four are among the commonest situations in
  realistic files, visible in hundreds of logged decisions each; weakening them would mean
  making the private files less realistic. The fifth is rare in realistic files but cheap for
  the edit search to place; the soft limit above did not hold it under the bound. The bound is
  relaxed knowingly for this build; a hard limit belongs with the next rebuild of the boundary
  family. (Which readings these were was taken out on 2026-12-04, see that entry.)
- The simulator's rates were not fitted to published bureau aggregates; this is listed under Open
  items rather than in `task.toml`, whose explanations describe the task, not how it was built.
- Further difficulty changes (the card product driving cut-offs or the line table, denser
  boundary files) are not part of this build; they need new engine tables and a new mutant
  family, and are planned outside this repository.

**Not done.** No image built, no run in the separate verifier image, no independent review of
this build yet.

### 2026-12-03 (packaging)

- Both `.dockerignore` files now also exclude `**/.git`, as every other task of this repository
  does; nothing in either build context matches it, so the images, data, scoring and reference
  are unchanged. Bundle 33 files, 27.0 MB, content hash `4a113719a71c` (twice the same).

### 2026-12-03 (first runs, separate checking machine)

Bundle `4a113719a71c`, both images built from it, the engine graded in its own machine after
the working machine was torn down.
- **Reference, twice: reward 1.0.** The retro-score service answered before and after the
  install (600 remaining both times). The collect step listed 4 files with their modes, ended
  the session's processes in one pass and changed nothing. Both artifacts arrived; 20 batch runs
  of 200 all finished; 4,000 results, none missing or malformed; every family 1.0 on decision,
  line, score and reasons; 5.3 s of checking.
- **Empty delivery, twice: reward 0.0.** Manifest state `missing` ("/app/engine was empty"), no
  run, 4,000 results missing, every family 0.

### 2026-12-04

**Second version (v2).** A review of the first version found defects in the checking program, the
brief and the collect step, and a private set that an exact fit of the log would nearly solve.
Everything below was changed before any model ran on the task.

**Checking program, with reasons.**
- **Result lines.** A line that does not decode, whatever the error (a line nested 200,000 deep
  used to stop the check with no reward), is a malformed result; a line over 1 MB is not parsed.
  A result must have exactly the five stated keys (a sixth key used to be ignored), integer score
  and line (562.0 is malformed), and reasons that are codes of the reason table; the marker that
  pads a short list is not a JSON string, so no submitted code can equal it. A refer or a decline
  earns decision credit only with its line of 0, as C6 states (the line of 3,000-odd expected
  refers and declines was never checked).
- **Output after the results.** A run that writes more lines than it was given (one final
  newline aside) gives no results; the brief says so. A run that ends cleanly now keeps its
  results only up to its first missing or malformed line, as the brief always said (later lines
  used to count).
- **Starting the engine.** It is started as `/usr/local/bin/python3 /app/engine/decide`, so the
  stated interpreter is the one used and a missing execute bit or shebang no longer zeroes a
  run. It runs as a fixed, uncommon uid and gid (61873), so its process limit is not shared with
  another machine's users. A start that fails for want of processes, memory or file handles is
  retried three times and then ends the check with no reward instead of scoring 0.
- **Time.** The 6,000 s budget counts only the engine's own run time; the checking program's work
  between runs (ending processes, clearing folders) used to count against it. If that work ever
  leaves applications unrun before the engine has used its budget, no reward is written.
- **Limits.** The file-size limit was 64 MiB and unstated; it is 1 GiB and stated, with every
  other limit (memory, virtual memory, processes, open files) and the run protocol (200 per run
  with 60 s, then 10 with 15 s, then singles with 10 s). The stated pace used to be "1,000
  applications in 60 s, one in 5 s", which the runner did not enforce. The brief now describes
  the machine the engine runs on instead of stating file rules nobody enforced.
- **Ending the engine's processes.** Every thread of the engine's user is killed whatever its
  state: a process whose first thread has exited (a zombie leader) can run on in its other
  threads, which the first version skipped, and the input file used to be written into a folder
  the engine owned. The input is now written in a root-only folder, a thread that survives ends
  the check with no reward, the user's System V IPC objects are removed after each run, and
  `PYTHONHASHSEED` is 0.

**Collect step.** Any failure of the step, or a process of the working user that cannot be
ended, now writes the state "error" (no reward) instead of an empty tree (reward 0); process 1
and the step's own ancestors are never signalled; entries are counted while the tree is read.
The copy rules and ceilings (links to files kept, links to directories or outside dropped, 32
levels, 1,000-byte paths, 20,000 entries, 500 MiB) are now in the brief, with checks at each
limit and one over.

**Agent image and reference.** The world-writable gate of the verifier image is now also in the
agent image; the retro-score client appends without following links; the service starts under
umask 077 and is the last process the kernel ends for want of memory. `solve.sh` waits up to 60 s
for the service and, before installing anything, runs `solution/canary.py` as the working user:
reading the answer table and the ledger, listing the service's and the collect step's folders,
reading the service's memory, environment and maps, tracing or stopping it, and writing into
its socket folder and every folder on root's PATH must all fail, or nothing is installed.

**Brief and documents.** The brief states the output keys, integer types and reason spelling,
every limit, the run protocol, the machine and the copy rules. K7's statement in the reason table
now matches its rule (stated income below the programme minimum). `file-format.md` says the
application date and the product are recorded for information.

**Private build, with reasons.**
- **Readings re-drawn.** The first version's README named five definitional readings and one
  attribute's definition. Those names are public, so each of those readings (and that
  definition) was re-drawn for v2: the reference now takes a different reading on each axis.
  This README no longer names any private reading; earlier entries were edited to remove the
  names (the edits are marked).
- **Readings the log does not settle.** On 10 definitional axes the vendor's reading is
  not the first a reader would take; the log is drawn so that none of its 12,000 decisions tells
  them apart (a drawn file that does is replaced by a fresh draw for the same pull date), while
  the archive keeps its natural share (each graded reading of those axes has at least 10
  separating archive files). A blind reading of the two documents by a fresh model session showed
  that on four of these axes its first reading is already the vendor's; the private set
  therefore leans on the other axes only: every scorable private file outside the calendar
  placements changes under the first reading of at least one of them.
- **Evidence floor.** A reading may change a private file's result only if at least 10 visible
  files (log plus archive) separate it (was 3), and each scorecard value a private file uses must
  have visible files of the same segment and bin on both sides of it.
- **Hard limit per reading.** No single reading may cost more than 0.15 of the raw reward when
  wrong, beyond the family exactness charges of the reward change below: the limit is applied
  while the private set is drawn (it was a soft preference that did not bind).
- **Bin edges.** About 40% of the dollar, percent and month bin edges of the scorecards sit off
  the round values (each still pinned by visible files).
- **Boundary and tie families.** Boundary files must separate at least 6 open readings (was 4),
  readings the documents all but settle count as stated ones, and a reading whose difference
  shows as a policy code earns little; tie files must also change under an open reading.
- **Dates.** Private pulls run from July 2026 to December 2028 (were July to November 2026),
  including month ends and 29 February 2028, with a bankruptcy filed exactly 24 months earlier
  (and one day earlier) on derogatory and unscorable files.
- **IDs.** Serials in pull-date order with random gaps across families (in the first version the
  family could be read from contiguous ID blocks).
- **Stubs.** Four more stubs (approve with the greedy reason prefix of the log and of the
  private set, the family-modal output with greedy reasons, one cheap feature); b is the best
  stub plus 0.005.
- **Simulator.** Loan payments are kept within a share of the applicant's income, so the
  payment-to-income knockout and decline rate fall to the levels in the build read-out (pending).

**Reward, with reasons.** One wrong reading of the configuration cost too little: a sweep of
the 64 whole-engine mutants of the first version over its staged private set found 63 that
change some result, and 33 of those cost less than 0.05 of the reward (the cheapest 0.0007; a
sample of 80 scorecard cells moved by one went as low as 0.0001). Three changes, with the family
and part weights unchanged:
- line, score and reasons count only where the decision is right;
- reasons earn credit only as the exact list (the longest-common-prefix credit is gone);
- a family with any result that is not exact gives up 0.05 of the total (G_F above).

Measured on the same staged set (first-version engine and data, the scoring of this version):

| Read-out | Before | Now |
|---|---|---|
| mutants changing some result, costing under 0.05 | 33 of 63 | 0 of 63 (cheapest 0.053, dearest 0.42) |
| scorecard cells moved by one (sample of 80), costing under 0.05 | 70 of 73 | 0 of 73 (cheapest 0.051) |
| reward at 1 / 3 / 5 wrong readings (3 draws each) | 0.89-0.93 / 0.82-0.88 / 0.77-0.87 | 0.65-0.67 / 0.58-0.63 / 0.52-0.61 |
| reward at 10 / 20 wrong readings | 0.45-0.64 / 0.37-0.51 | 0.27-0.40 / 0.19-0.31 |
| best stub raw (ten stubs) | 0.066 | 0.016 |

The one mutant that changes no result of that set is a reading the visible data does not
identify, so no private file may turn on it. The v2 build repeats the sweep on the v2 set and
stops at its read-out if an identifiable reading changes no private result or a graded reading
costs less than 0.05.

**Readings and stated codes.** `RULES` held nine entries no reading varies (the credit-card
account type, the past-due, 90-days-or-worse and major-derogatory statuses and ratings, and the
installment, mortgage, student-loan and retail codes): they are facts of the code tables, now in
`STATED`. One entry was a reading no mutant tested (whether the unpaid collection balance, CO03,
applies the collection minimum); it is now a registered reading, so the evidence floor and the
per-reading limit cover it. The reference's results are unchanged (all 12,000 logged decisions
and 40,000 archive answers of the v2 build re-derived byte for byte), and the second attribute
reader, given both, matches the engine on every staged file.

**Raw score.** The check writes `score_raw.json` with every reward (see Reward); the local checks
run the oracle's and the empty delivery's whole check and recompute each reward from that file
alone.

**Checked.** `checks/selfcheck.py` (no staged data needed): all pass. On the staged first-version
set: the reference through the whole check writes reward 1 and score_raw 1, the empty delivery
0 and 0, every stub scores 0. `--rules` with the v2 reference and v2 log: everything passes
except the comparison with the first version's private expected results, which the re-drawn
readings change by design. The full checks run on the staged v2 data.

**Not done.** No image built and no run of v2 in the separate checking machine yet; the v2
bundle has not had its independent review. Hostile engines (H8, H9) have not run in the checking
machine.
