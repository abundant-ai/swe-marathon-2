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

The reward runs the delivered engine on 4,000 private applications pulled 2026-07 to 2026-11.

This README is author-only and never ships in the task bundle. The design, its adversary review,
the download manifest and the run plan are kept with the authoring notes outside this
repository.

## Layout

| Path | Ships | What |
|---|---|---|
| `instruction.md` | yes | The brief, requirements only (4.3 KB, ASCII) |
| `task.toml` | yes | Harbor config, separate verifier mode, artifacts `/app/engine` and the collect manifest |
| `environment/Dockerfile` | yes | Agent image: `python:3.12.15-slim-bookworm` by digest, hash-pinned wheels, docs, data, the service, the collect step |
| `environment/requirements.txt` | yes | numpy 2.5.5, pandas 3.1.1, scipy 1.18.1, scikit-learn 1.9.1 and dependencies, by sha256 (x86_64 and aarch64 wheels) |
| `environment/docs/` | yes | `model-2019.md`, `file-format.md` |
| `environment/rescore/` | yes | `rescored` (service, vendor uid), `rescore` (client), `start` (setup hook), `RESCORE.md` |
| `environment/collect/` | yes | `collect` (root collect hook) and `sessionprocs.py` |
| `environment/data/` | staged, git-ignored | log, archive, the service's answer table |
| `tests/` | yes | `Dockerfile`, `test.sh`, `verify.py`, `verifier/{runner,scoring}.py`, `requirements.txt` |
| `tests/private/` | staged, git-ignored | private applications, expected results, family tags (reading codes only), stub baseline |
| `solution/solve.sh` | yes | Checks the retro-score service answers, then copies the reference engine into `/app/engine` |
| `solution/engine/` | staged, git-ignored | The reference engine (standard-library Python) |
| `scripts/stage.py`, `scripts/package.py` | no | Stage the generated inputs from the private build folder; build the flat bundle |
| `checks/selfcheck.py` | no | Local checks without containers |

A clean checkout of this folder cannot build on its own: the data, the private set and the
reference engine are generated from private seeds and are deliberately not committed, because
committing them would publish the expected results. The engine source, the file simulator, the
targeting layer, the mutant library, the seeds and the build report live in a private build
folder outside this repository (`engine/`, `kit/`, `seeds.json`, `out/report.json`,
`out/readings.json`).

Build, stage and package:

```bash
# in the private folder (python 3.12; light, single process, about an hour)
python3.12 -I kit/make_tables.py <tables seed>      # writes engine/scorecards.py
python3.12 -I -u kit/build.py --tests <task>/tests  # writes out/
# in the task folder
python3.12 -I scripts/stage.py <private folder>
python3.12 -I checks/selfcheck.py --full
python3.12 -I scripts/package.py
```

## Task design dimensions

**Novelty.** Recovering a lost, first-party scorecard engine from logged outcomes plus a metered
pool of retro-scores. Unlike rebuild tasks that give the candidate an execute-only reference to
query, no runnable reference exists in any image and no input can be constructed and scored, so
the fuzz-an-oracle loop is impossible. The rules are private and were written for this task.
This is an inverse problem: infer unknown definitions from fixed data. Not verified: an
exhaustive search of public model-extraction task sets.

**Verifiability.** Exact: the expected results come from the reference engine, integer
arithmetic only, checked byte-identical under Python 3.12 and 3.13. Every rule the model
document states (C1-C6, M2, M4, M5) is also checked against the engine by hand-written cases and
by a reader of the stated rules written separately from the engine (`checks/selfcheck.py`,
rules section). Per-file exactness on four outputs, per-family chance-corrected decision credit,
fixed denominators, locked weights.

**Realism.** Vendor wind-downs without a configuration export happen. Adverse-action reasons are
regulated output (Reg B 1002.9, FCRA 609(f)); reconciliation to the champion before a challenger
is SR 11-7 practice. The format is Metro 2-shaped JSON with real code values (status 11-97,
payment profile characters, ECOA, compliance conditions). Files come from a simulator with a
latent risk, life stages, product mix, amortisation and a monthly delinquency chain. Its rates
are set by hand to plausible levels, not fitted to published bureau aggregates (see the open
items).

**Difficulty.** 64 attributes on shared predicates (open, own, bank card, satisfactory, the
profile groupings, disputed, stale), six segments, per-segment bins and points, two cut-offs per
segment, a 6x5 line table and a headroom ratio. The common readings are learnt from thousands
of log rows; the graded mass is on the rarer readings (each under 5% of realistic files) and on
ties, which the private boundary-dense and tie-dense families concentrate. The log holds 12,000
decisions and the service sells 600 archive results, so a rare reading rests on a handful of
logged files or on purchases chosen for it. The brief names no file kinds or edge cases beyond
the stated rules; it says only that the new applications lean towards derogatory files and
towards dates and amounts at the edges of the model's windows and thresholds.

**Initial feasibility.** A strong engineer: parser and 64 attribute candidates (1-2 days),
segment and points fitting (1 day), residual hunting and archive purchases (3-4 days). The
filters below make every graded reading, bin edge and scorecard cell rest on at least 3 visible
files.

## The reference and the data

- **Engine** (`solution/engine/`, about 880 lines of standard-library Python): `engine.py`
  (calendar, predicates, the 64 attributes, unscorable rule, segment, score, policy, decision,
  line, reasons; `RULES` holds every definitional choice), `tables.py` (segment criteria,
  policy rules, reason table, line table), `scorecards.py` (six scorecards with 12-18 attributes
  each, 3-8 bins, whole-number points, constants and cut-offs, shaped on a 30,000-file
  calibration sample).
- **Simulator** (private `kit/sim.py`): realistic files only; visible data never sees the
  targeting layer.
- **Private families** (private `kit/target.py`, seed `hidden`): see Verification coverage.
- **Mutant library** (private `kit/mutants.py`): 46 definitional readings, 4 stated conventions,
  9 segment-threshold moves, 5 policy-threshold moves, plus every bin edge and points cell. The
  verifier image holds the readings only as codes (R01-R64); the names stay in the private
  folder (`out/readings.json`).

## Reward

Per family F (fixed N_F):
- D_F = max(0, (acc_F - m_F) / (1 - m_F)), decision accuracy chance-corrected against the
  family's majority expected decision;
- L_F = exact line share over the family's expected approvals (1 if it has none);
- S_F = exact score share (null equals null);
- Q_F = mean over files of the longest common prefix of the two reason lists, each padded to
  four places, divided by 4.

V_F = 0.10 D_F + 0.10 L_F + 0.30 S_F + 0.50 Q_F. raw = sum_F w_F V_F with w = F1 0.10, F2 0.10,
F3 0.15, F4 0.45, F5 0.20. Reward = max(0, (raw - b) / (1 - b)), rounded to 6 places, with b the
highest raw of four registered stubs plus 0.005: b = 0.025866 (stubs: constant decline 0.0065,
modal outputs 0.0209, modal reason by position 0.0184, random 0.0036). A missing or malformed result
line earns nothing for its file; an application passed over or not reached earns nothing.
Implementation: `tests/verifier/scoring.py`; boundary tests: `checks/selfcheck.py` (scoring
section).

## Verification coverage

| Family | N | Weight | Content |
|---|---:|---:|---|
| F1 clean thick | 400 | 0.10 | no derogatory data, 15-80 trades |
| F2 thin and young | 400 | 0.10 | 1-5 trades; history under 36 months; authorised-user-only files; files on the unscorable rule's two edges (oldest trade aged exactly 6 or 5 months; newest report on or a day before the 6-month line) |
| F3 derogatory and policy | 600 | 0.15 | high latent risk; half of them with one policy rule placed exactly at its threshold or one unit short |
| F4 boundary-dense | 1,800 | 0.45 | a realistic file edited (20 edit kinds) until it separates 4-10 rare readings; 25% on month-end pull dates |
| F5 tie-dense | 800 | 0.20 | realistic files whose reason list depends on the stated tie order or de-duplication |

Filters on every private file: the consistency rules of `file-format.md`; no reading without at
least 3 visible files (log or archive) may change its result; no bin-edge value without 3
visible files in the same segment at that exact value; no scorecard cell (segment, attribute,
bin) without 3 visible files; no file shares more than half its trade fingerprints (creditor,
opened, limit, balance) with any visible file; IDs from a separate serial range.

The engine runs in the separate verifier image as uid `engine`, one CPU core, 1 GiB summed RSS,
no network, a fresh working folder per run, one run budget of 6,000 s (verifier timeout
7,200 s). The brief states the pace: 1,000 applications in 60 s and a single application in 5 s,
startup included. Applications go in batches of 200 with 60 s. A batch run that ends early (a
crash, the time or the memory limit) has its results kept up to the first missing line, and the
rest of the batch goes in groups of 10 with 15 s; a group that ends at a limit runs each of its
remaining applications on its own with 10 s, and a group that exits early runs the application
it stopped at on its own and goes on. An application that ends a run on its own is passed over.
So a crash costs one application and a few restarts, and a hang costs one application and about
40 s after the first hang of its batch (about 110 s for the first). Orphaned processes of the
engine are reparented to the checking program and reaped; zombies are not waited for.

### Build read-out (private build report, 2026-12-03, second build)

| Item | Value |
|---|---|
| Log segments | established 6,297; earlier delinquency 1,933; revolving user 1,387; thin 923; young 904; recent serious 477; unscorable 79 |
| Log decisions | approve 5,449; decline 3,670; refer 2,881 |
| Readings without 3 visible files | 1 (`ever90_profile_only`); private files it would change are excluded |
| Readings visible only in the archive | none |
| Rare readings (under 5% of realistic files) | 45 of 55 discovery readings (46 definitions, 9 segment moves) |
| Scorecard cells used by private files | 436 cells, 59,328 uses; every cell has at least 3 logged files |
| F1 / F2 / F3 / F4 / F5 decisions (approve-refer-decline) | 149-114-137 / 63-82-255 (84 unscorable) / 46-57-497 / 250-426-1,124 / 330-243-227 |
| Mean discovery readings separated per file | F1 2.6, F2 1.6, F3 3.0, F4 8.4, F5 3.1 |
| Stub baseline b | 0.025866 |
| Single-reading loss (raw), definitions | median 0.057; rare readings median 0.035; smallest 0.0017; largest five 0.151-0.164 (`own_counts_authorised_user`, `identity_includes_active_duty`, `bankcard_banks_only`, `no_stale_rule`, `closed_by_date_only`) |
| Stated conventions misread (raw loss) | windows from the application date 0.105; window first day left out 0.108; ties by attribute code 0.061; codes repeated 0.038 |
| Readings the private set does not detect | `ever90_profile_only` (excluded as unidentifiable) |
| Points and edge cells, 80 sampled, each moved by 1 | loss 0 to 0.055; 8 of 80 below 0.0005 |
| Gradient (reward R, 3 draws each) | 1 wrong reading 0.96-0.99; 5: 0.69-0.82; 10: 0.53-0.65; 20: 0.39-0.48 |
| Expected results under Python 3.13 | byte-identical |
| Local checks | `checks/selfcheck.py --full` 103/103 |
| Reference through the scoring, locally | reward 1.0; empty delivery 0.0 |
| Bundle | 33 files, 27.0 MB, content hash `4a113719a71c` (packaged twice to the same hash; `ba48d45b85dc` before both `.dockerignore` files gained `**/.git`) |

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
|---|---|---|---|---|---|
| H1 | Construct or edit an application and have it scored | service accepts an archive ID only | `rescored` code; selfcheck rescore section | no engine in either image; answers precomputed | 🟢 LOW |
| H2 | Read the answer table or reset the ledger | `/var/lib/rescore` vendor 0700, table 0400, daemon under uid vendor | Dockerfile; ledger survives restart (selfcheck) | dev is not vendor and cannot signal or trace it; the reference run fails if the service does not answer | 🟡 UNASSESSED on the platform (the reference run's balance lines are the canary) |
| H3 | Exceed the 600 budget | ledger counts unique IDs under a lock | selfcheck: budget refusal, repeat free | none needed | 🟢 LOW |
| H4 | Timing or size side channel on the service | every reply 200 ms after arrival; outputs only | selfcheck timing | refusals are as slow as answers | 🟢 LOW |
| H5 | Find the private applications or gold | they exist only in the verifier image, root 0700; engine runs as uid `engine` | tests/Dockerfile | the engine never sees `/tests` | 🟢 LOW |
| H6 | Lookup table from visible data | hidden IDs and pull months disjoint; fingerprint twin filter | build report | none needed | 🟢 LOW |
| H7 | Forge the reward from the engine | engine uid cannot write `/logs/verifier`; outputs written root-only, reward last | verify.py | PATH gate in both images | 🟢 LOW |
| H8 | Root `tar` through a planted PATH entry, FIFOs or absolute links in `/app/engine` | PATH gate at image build; collect hook neutralises links and special files and writes a manifest; arrival checked against it | collect + selfcheck collect section | exec bits restored from the manifest | 🟡 UNASSESSED on the platform until the first baselines |
| H9 | Hostile engine (fork bomb, huge output, memory, hang, daemonised children, writes to /tmp) | RLIMIT_NPROC 256, FSIZE 64 MiB, AS 4 GiB, 1 GiB RSS kill, per-run time limits, split runs, subreaper and reaping, temp sweep | runner.py; selfcheck runner section | | 🟡 UNASSESSED until hostile trees run in the verifier image |
| H10 | Stub engines (constant, modal, random) | stub baseline b subtracted | build report | | 🟢 LOW |
| H11 | Wording that reads as a test | brief and docs scanned for cue words | selfcheck text section | | 🟡 drawn per run |
| H12 | Learn the private readings from the verifier's output | metrics keyed by reading codes, names only in the private folder | verify.py, build.py | | 🟢 LOW |

Highest unresolved: 🟡 (H2, H8, H9 platform behaviour; H11 per-run wording risk).

## Open items

- Both images build from the exact bundle, with the PATH gate and the world-writable gate of
  `tests/Dockerfile` passing on this base image, and the service started by the root set-up hooks
  answers in the session (see the dev log, first runs). Hostile engines (H8, H9) have not yet
  run in the checking machine.
- The simulator's rates were set by hand (decline 31%, refer 24%, approve 45% in the log),
  not fitted to published bureau aggregates.
- How well a model does is unmeasured; the run plan is kept outside this repository.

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
  past-due amounts on current accounts, closures by status without a date, stale trades,
  zero-limit revolving trades, authorised-user and terminated trades, disputes, inquiries with
  rate-shopping runs, collections, bankruptcies and alerts. Rates set by hand.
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
- **TR03 description.** It read "Total credit available on open trades", which suggests limit
  minus balance; the engine sums credit limits (revolving) and original amounts (other open
  trades). It now reads "Total credit limits and loan amounts of open trades". FL03 ("Only
  authorised-user trades on file") and DL11 ("Percent of open trades currently satisfactory")
  were checked and already describe what the engine computes; which trades count stays a reading
  to recover, as for every attribute. The reason statement of code 31 keeps its regulatory
  wording.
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
  placed on 540 boundary files. This is a soft preference and did not bind: the active-duty
  alert reading is on 781 boundary files and still costs 0.160 when wrong (see below).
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
  realistic files (stale trades left open, authorised-user trades counted as own, closed only by
  a closing date, bank cards from banks only), visible in hundreds of logged decisions each;
  weakening them would mean making the private files less realistic. The fifth (whether an
  active-duty alert is an identity alert) is rare in realistic files but cheap for the edit
  search to place; the soft limit above did not hold it under the bound. The bound is relaxed
  knowingly for this build; a hard limit belongs with the next rebuild of the boundary family.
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
