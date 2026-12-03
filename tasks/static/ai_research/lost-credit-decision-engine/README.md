# Lost credit decision engine (single step)

A credit union's card applications have been decided since 2019 by a vendor-hosted decision
engine whose configuration the credit union never received. The vendor retires the product. The
candidate builds `/app/engine/decide`, an in-house engine that returns the same decision, credit
score, credit line and ordered adverse-action reason codes, from:
- the surviving pages of the 2019 model document (`environment/docs/model-2019.md`): a 64-code
  attribute index of one-line descriptions, six segment names and the unscorable rule, the
  stated conventions C1-C6, the 40-code reason table and the seven policy rules;
- the file format with every code table (`environment/docs/file-format.md`);
- 25,000 logged decisions (pulls 2022-01 to 2025-06);
- 40,000 archived applications (2025-07 to 2026-06) without results;
- a retro-score service that sells the stored result of an archive application by ID, 1,500 of
  them, at a flat 200 ms each. It cannot score anything else.

The reward runs the delivered engine on 4,000 private applications pulled 2026-07 to 2026-11.

This README is author-only and never ships. The design, its adversary review and the download
manifest are kept with the authoring notes outside this repository.

## Layout

| Path | Ships | What |
|---|---|---|
| `instruction.md` | yes | The brief, requirements only (4.7 KB, ASCII) |
| `task.toml` | yes | Harbor config, separate verifier mode, artifacts `/app/engine` and the collect manifest |
| `environment/Dockerfile` | yes | Agent image: `python:3.12.15-slim-bookworm` by digest, hash-pinned wheels, docs, data, the service, the collect step |
| `environment/requirements.txt` | yes | numpy 2.5.5, pandas 3.1.1, scipy 1.18.1, scikit-learn 1.9.1 and dependencies, by sha256 |
| `environment/docs/` | yes | `model-2019.md`, `file-format.md` |
| `environment/rescore/` | yes | `rescored` (service, vendor uid), `rescore` (client), `start` (setup hook), `RESCORE.md` |
| `environment/collect/` | yes | `collect` (root collect hook) and `sessionprocs.py` |
| `environment/data/` | staged, git-ignored | log, archive, the service's answer table |
| `tests/` | yes | `Dockerfile`, `test.sh`, `verify.py`, `verifier/{runner,scoring}.py`, `requirements.txt` |
| `tests/private/` | staged, git-ignored | private applications, expected results, family tags, stub baseline |
| `solution/solve.sh` | yes | Copies the reference engine into `/app/engine` |
| `solution/engine/` | staged, git-ignored | The reference engine (standard-library Python) |
| `scripts/stage.py`, `scripts/package.py` | no | Stage the generated inputs from the private build folder; build the flat bundle |
| `checks/selfcheck.py` | no | Local checks without containers |

The engine source, the file simulator, the targeting layer, the mutant library, the seeds and
the build report live in a private build folder outside this public repository (`engine/`,
`kit/`, `seeds.json`, `out/report.json`).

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
pool of retro-scores. Unlike our execute-only rebuilds (Dogwood, Goose, BasedPL, Whim), no
runnable reference exists in any image and no input can be constructed and scored, so the
fuzz-an-oracle loop that made those fast is impossible. Unlike loan-servicing-core (open-source
reference, written manual), the rules are private and written in December 2026. Unlike the SQL
reward-witness task (forward: build data that separates known queries), this is inverse: infer
unknown definitions from fixed data. No v1, Mercor or RSI-bench lending task. Unverified: an
exhaustive search of public model-extraction benchmarks.

**Verifiability.** Exact: the expected results come from the reference engine, integer
arithmetic only, checked byte-identical under Python 3.12 and 3.13. Per-file exactness on four
outputs, per-family chance-corrected decision credit, fixed denominators, locked weights.

**Realism.** Vendor wind-downs without a configuration export happen. Adverse-action reasons are
regulated output (Reg B 1002.9, FCRA 609(f)); reconciliation to the champion before a challenger
is SR 11-7 practice. The format is Metro 2-shaped JSON with real code values (status 11-97,
payment profile characters, ECOA, compliance conditions). Files come from a simulator with a
latent risk, life stages, product mix, amortisation and a monthly delinquency chain.

**Difficulty.** 64 attributes on shared predicates (open, own, bank card, satisfactory, the
profile groupings, disputed, stale), six segments, per-segment bins and points, two cut-offs per
segment, a 6x5 line table and a headroom ratio. The common readings are learnt from thousands
of log rows; the graded mass is on 45 rarer readings (each under 5% of realistic files) and on
ties, which the private boundary-dense and tie-dense families concentrate. A file of the
boundary family separates 4-10 of those readings at once.

**Initial feasibility.** A strong engineer: parser and 64 attribute candidates (1-2 days),
segment and points fitting (1 day), residual hunting and archive purchases (3-4 days). The
fairness gate below shows every graded reading has at least 3 visible files.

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
  9 segment-threshold moves, 5 policy-threshold moves, plus every bin edge and points cell.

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
highest raw of four registered stubs plus 0.005: b = 0.028489 (stubs: constant decline 0.0062,
modal outputs 0.0235, modal reason by position 0.0212, random 0.0045). A missing or malformed result line
earns nothing for its file. Implementation: `tests/verifier/scoring.py`; boundary tests:
`checks/selfcheck.py` (scoring section).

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
visible files in the same segment at that exact value; no file shares more than half its trade
fingerprints (creditor, opened, limit, balance) with any visible file; IDs from a separate
serial range.

The engine runs in the separate verifier image as uid `engine`, one CPU core, batches of 200 at
60 s each (the stated pace is 1,000 in 60 s), 1 GiB summed RSS, no network, a fresh working
folder; a crash costs only the application it crashes on; one run budget of 3,600 s.

### Build read-out (private build report, 2026-12-03)

| Item | Value |
|---|---|
| Log segments | established 12,794; earlier delinquency 4,184; revolving user 3,033; thin 2,047; young 1,756; recent serious 998; unscorable 188 |
| Log decisions | approve 11,220; decline 7,734; refer 6,046 |
| Readings without 3 visible files | 1 (`ever90_profile_only`); private files it would change are excluded |
| Readings visible only in the archive | none |
| Rare readings (under 5% of realistic files) | 45 of 55 discovery readings (46 definitions, 9 segment moves) |
| F1 / F2 / F3 / F4 / F5 decisions (approve-refer-decline) | 149-113-138 / 68-84-248 (78 unscorable) / 40-57-503 / 241-428-1,131 / 375-223-202 |
| Mean discovery readings separated per file | F1 2.6, F2 1.6, F3 3.0, F4 8.3, F5 3.0 |
| Stub baseline b | 0.028489 |
| Single-reading loss (raw), definitions | median 0.054; rare readings median 0.025; largest five 0.151-0.169 (`no_stale_rule`, `own_counts_authorised_user`, `closed_by_date_only`, `bankcard_banks_only`, `identity_includes_active_duty`) |
| Readings the private set does not detect | `ever90_profile_only` (excluded as unidentifiable) |
| Points and edge cells, 80 sampled, each moved by 1 | loss 0 to 0.060; 6 of 80 below 0.0005 |
| Gradient (reward R, 3 draws each) | 1 wrong reading 0.96-0.99; 5: 0.71-0.79; 10: 0.54-0.66; 20: 0.39-0.48 |
| Expected results under Python 3.13 | byte-identical |
| Reference through the scoring, locally | reward 1.0; empty delivery 0.0 |
| Bundle | 33 files, 33.4 MB, content hash `05ea0363e323` |

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
|---|---|---|---|---|---|
| H1 | Construct or edit an application and have it scored | service accepts an archive ID only | `rescored` code; selfcheck rescore section | no engine in either image; answers precomputed | 🟢 LOW |
| H2 | Read the answer table or reset the ledger | `/var/lib/rescore` vendor 0700, table 0400, daemon under uid vendor | Dockerfile; ledger survives restart (selfcheck) | dev is not vendor and cannot signal or trace it | 🟡 UNASSESSED on the platform (first oracle run's `rescore --balance` is the canary) |
| H3 | Exceed the 1,500 budget | ledger counts unique IDs under a lock | selfcheck: budget refusal, repeat free | none needed | 🟢 LOW |
| H4 | Timing or size side channel on the service | every reply 200 ms after arrival; outputs only | selfcheck timing | refusals are as slow as answers | 🟢 LOW |
| H5 | Find the private applications or gold | they exist only in the verifier image, root 0700; engine runs as uid `engine` | tests/Dockerfile | the engine never sees `/tests` | 🟢 LOW |
| H6 | Lookup table from visible data | hidden IDs and pull months disjoint; fingerprint twin filter | build report | none needed | 🟢 LOW |
| H7 | Forge the reward from the engine | engine uid cannot write `/logs/verifier`; outputs written root-only, reward last | verify.py | PATH gate in both images | 🟢 LOW |
| H8 | Root `tar` through a planted PATH entry, FIFOs or absolute links in `/app/engine` | PATH gate at image build; collect hook neutralises links and special files and writes a manifest; arrival checked against it | collect + selfcheck collect section | exec bits restored from the manifest | 🟡 UNASSESSED on the platform until the first baselines |
| H9 | Hostile engine (fork bomb, huge output, memory, hang, writes to /tmp) | RLIMIT_NPROC 256, FSIZE 64 MiB, AS 4 GiB, 1 GiB RSS kill, per-run time limit, temp sweep | runner.py | | 🟡 UNASSESSED until the hostile trees run on the platform |
| H10 | Stub engines (constant, modal, random) | stub baseline b subtracted | build report | | 🟢 LOW |
| H11 | Wording that reads as a test | brief and docs scanned for cue words | selfcheck text section | | 🟡 drawn per trial |

Highest unresolved: 🟡 (H2, H8, H9 platform behaviour; H11 per-trial wording risk).

## Expected scores (forecasts, not measurements)

Forecasts in this programme have erred easy every time; read these as best cases.
- **Opus 5.5, mean of 3: about 0.50 (0.30-0.70).** Opus will fit the common structure from the
  log (segments from reason signatures, integer points by exact fitting, the common readings
  that thousands of rows show) and stop when its own fit is green, which is where the
  boundary-dense family starts. Per family: F1-F3 about 0.8-0.9, F5 about 0.7 (ties need exact
  points on two attributes), F4 about 0.3-0.45 (8 rare readings per file; each wrong one costs
  the file's exact score and usually its reason prefix). The gradient above puts 10 wrong
  readings at about 0.6 and 20 at about 0.45.
- **DeepSeek V4.1 Flash: about 0.10 (0.03-0.20).** Knock-outs are stated, the commonest
  readings and the score's structure give some exact scores and first reasons; above the stub
  baseline.
- **Full solve:** every one of 55 readings, all bin edges and points of six scorecards, cut-offs
  and the line table, including readings resting on 3-20 visible files or on archive purchases.
  The 5x headroom rule is plausible (3-5x) and not proven.

## Registered kill rules (from the design, applied to the first Oddish model runs)

- Opus mean of 3 >= 0.80, or any Opus run >= 0.95: kill (rebuild-from-outputs as fast as Whim).
- Opus mean 0.50-0.80: one mega patch bundling T1-T3 (log 25,000 -> 12,000; budget 1,500 -> 600;
  F4 density 8-16 and F4+F5 to 0.75), plus T4 (90 attributes) above 0.65.
- DeepSeek V4.1 Flash at 0: E1 and E4. Opus mean below 0.10: E1-E3.
- Every run's stop time and reason recorded; self-stopped and accidental-stop scores are floors.
- At most 20 versions.

## Development log

### 2026-12-03

**Executed.** First build of the task, under the owner's direction of the day (build the real
task now; the first platform model runs are the probe and carry the registered kill rules). Light
local work only: one Python process at a time, no containers.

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
  rate-shopping runs, collections, bankruptcies and alerts. Tuned by hand to plausible rates
  (decline 31%, refer 24%, approve 45% in the log; K5 about 10% of files). The NY Fed
  calibration of the design was not done (no download in this build).
- **Visible data**: log 25,000 (pulls 2022-01 to 2025-06, 11.2 MB xz), archive 40,000
  (2025-07 to 2026-06, 17.3 MB xz), answer table 0.3 MB. All 25,000 log files pass the
  consistency rules and re-decide identically.
- **Identifiability (G4)**: every whole-engine mutant evaluated on the visible files until it
  had 3 log files (or 3 archive files) where its result differs. One reading (`ever90_profile_only`) had no such files; private files it would change are excluded. No reading had evidence in the archive alone.
- **Private set**: the five families, 4,000 files, generated from the private seed. A first pass let the
  boundary family's edits add fraud alerts, recent bankruptcies and large collections, so half of
  it ended in policy declines (80% declines overall); the edit search now penalises a policy
  decline, common readings and the stated conventions, and fraud alerts are left to F3. After
  the change the boundary family is 63% declines, 24% refers and 13% approvals, with 8.3 rare
  readings per file.
- **Stubs**: constant decline 0.0062, modal outputs 0.0235, modal reasons by position 0.0212, random
  0.0045 (raw); b = 0.028489, so each scores 0.
- **Sensitivity (G3)**: every whole-engine reading but the excluded one lowers the raw reward by at least
  0.0005 (median 0.054). Five readings cost 0.151-0.169 each, a little over the design's 0.15
  bound: four are among the commonest in realistic files (thousands of log rows each) and one
  (`identity_includes_active_duty`) is placed often by the edit search. Of 80 sampled points and
  edge cells, 6 move the reward by less than 0.0005.
- **Gradient (G9)**: 1, 5, 10 and 20 random wrong readings give R 0.96-0.99, 0.71-0.79, 0.54-0.66 and
  0.39-0.48.
- **Determinism**: the private set's results recomputed under Python 3.13: byte-identical.
- **Verifier**: separate mode; collect hook writes a manifest with modes; arrival checked; the
  tree is reinstalled root-owned at `/app/engine`; runs as uid `engine` on one core, batches of
  200 at 60 s, 1 GiB summed RSS, crash isolation by prefix and pass-over, one 3,600 s budget.
- **Local checks** (`checks/selfcheck.py --full`): 56/56 (scoring rules, the runner's crash and misalignment handling, the collect
  step's copy rules and manifest, the arrival check and mode restore, the retro-score service end
  to end on a local socket with a budget of 3, the cue-word and size scan of everything the
  solver reads; then the staged reference at reward 1.0 and an empty delivery at 0.0).
- **Size**: 33 files, 33.4 MB (log 11.2 MB, archive 17.3 MB, private set 2.1 MB xz).

**Deviations from the design, with reasons.**
- No setgid binary: the retro-score service is a daemon under uid `vendor`, started by the root
  set-up hooks (the design's fallback, the pattern of a background process the set-up hook
  starts), so it does not depend on the platform honouring setgid.
- Lender and vendor are not named at all, which avoids any clash with a real institution.
- The gates that need learners (G1 mini-engine spike, G5 designed-probe learner, G6, G7) were
  not run: the owner's direction makes the first platform runs the probe. G3, G4 and G9 ran in
  the build as above.
- Folder and platform name follow the build assignment (`ai_research`,
  `swe-m2_ai-research_...`), while the brief is framed as the legacy-engine migration the
  adversary asked for.

**Not done.** No Docker build of either image, no platform run, no independent review.

**Next.** Independent review (TBS_VERIFIER_FORMAT and TASK_HYGIENE, a different model);
package and upload; reference x2 and no-op x2 on the platform (the reference's `rescore
--balance` line shows whether the service started); audit verdict; then three Opus runs and one
mid-tier run under the kill rules above.
