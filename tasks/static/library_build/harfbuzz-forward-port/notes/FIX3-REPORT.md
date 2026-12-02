# HarfBuzz forward-port: QA fix round 3

> **The calibration probe's kill rule fired** (section below): one Fable 5.2 session, blind, landed tier B at 0.87
> and tier C at 1.00 on ten drawn units in 22 minutes, with no neighbour lost. The round stops here for the
> owner's decision; QA round 4 waits.

Author notes, never shipped. 2026-11-28/29. QA round 3 (16 passes on the fix-round-2 bundle `d06cb52b2648`, head
`ed8cd5a1`: 0 PASS, 9 CONCERN, 7 FAIL; harbor-lh `ops/swe-marathon-v2/qa/harfbuzz/SUMMARY-R3.md`) gave eight
must-fix items and 26 should-fix items, of which most were marked "do now". The coordinator added the cross-task
over-specification audit's HarfBuzz section (`ops/swe-marathon-v2/reviews/over-specification-audit-2026-11-28.md`,
section 6). Four subagents did part of the work under the author's review, each on its own files: the agent-side
hooks and probes, the verifier, the cases and fonts, and the specification and brief trims. Rules held throughout,
with the exceptions under "Rules": the shared heavy-job lock and the 30% memory gate (never lowered), `--memory=4g`
containers, no Oddish upload or run, no PR edits, push after every commit, the session left at 34,560 s with no
stated budget.

What did not change: the reward formula (reward = D x h_d x (1 - 0.10 (1 - h_b))), the 53 graded units, the
session length and the verifier's 2,400 s timeout.

## Items

| Item | QA finding (pass) | What changed | Evidence | Commit |
| --- | --- | --- | --- | --- |
| R3-M1 | A folder chain about 1,000 deep crashed `verify.py`'s clean-ups with `RecursionError`, and no reward was written (03, 07, 08) | Verifier: `shutil.rmtree` is gone; a remover walks without recursion, never through a link, at most 32 folders open, under a deadline; every clean-up catches `Exception` and becomes a note, so a clean-up cannot stop the publish. The sweep's own removals use the same kind of remover (put-backs, deep folders, spare folders) | deep-chain (chains of 1,200 folders wherever builder may write): 1.0 in 72.5 s (the reference 63.8 s), no failed clean-up; the verifier image's Python 3.12.3 `shutil.rmtree` recurses (`verifier-shutil.txt`), and in the agent image raises `RecursionError` at 1,200 levels (probe remover-in-image); agent side: probe l-deep-chains | ed33417d, 376e6eee |
| R3-M2 | The sweep's record could outgrow the reader's 64 MiB cap (03) | Per-entry lists capped at 200, with counts by action and a sha256 of each full list; the record falls back through four levels until it fits 48,000,000 bytes, under the reader's 64 MiB | probe i-late-flood: 53,736 late entries, 200 listed with the full list's sha256, the record 1,960,419 bytes, the collect hook 22 s, 1.0 | 376e6eee |
| R3-M3 | Late files were hashed with no time or byte bound (08) | Late regular files over 1 GiB in all refuse the tree before anything is hashed; at most 256 MiB of late files are hashed; every read, removal and put-back loop checks the sweep's clock | probe late-sparse (2,000 sparse 1 GiB files after the end): refused at once; see the probes section for the set-aside fix it needed | 376e6eee |
| R3-M4 | A capped run's end was taken from the set-up hook, seconds before Harbor's cap (02, 13, 08) | The end is the net check's opening when it is valid, uncapped; the limit is only a fallback, counted from the later of the set-up hook and `dev`'s first process; the poller starts an attempt every 0.1 s, each bounded under the first SYN retry, so the end bound stays near the restore | probes e-capped-last-edit (start gap 3 s) and -20 (20 s): the end from the net check's opening, 0.05 s and 0.06 s past the cap and 3.3 s and 20.3 s past the old anchor; the edit before the cap kept, the later edit and the later file out; 1.0 | 376e6eee |
| R3-M5 | Seal's routing through the USE had 0 cases (05, 01) | Unit 33's strata are per script, and its changed cases are drawn evenly over 12 strata (5 each), Seal routing among them; gate row 18 (`note_strata.py`): every stratum a note names has a changed case | gate row 18 passes: 53 units, 19 with named strata, none without a changed case; unit 33's 12 strata have 5 changed cases each (Seal's USE routing, baseline and script value among them) | e7d0342d, fa5dcce5 |
| R3-M6 | The 15.0.0 deprecation of `hb_font_set_face()` was stated and checked by nothing (05) | `hb_font_set_face` must be declared deprecated in `hb-font.h` or `hb-deprecated.h`, as 15.2.0 declares it, or unit 47b's changed cases fail; one linear pass. The list of stated-but-not-graded clauses moved into `verify.py`'s docstring, which ships | both no-op API stubs 0.0, each noting "unit 47b: hb_font_set_face not declared deprecated"; the reference 1.0 | ed33417d, 0e3f8b2b |
| R3-M7 | The pre-registration could not tell the sentence from the "note names the fix" rival, and said it could (04, 11) | Amendment 3, before any run: the false claim struck; the material-within-wording contrast registered (symptom-only B minus symptom-only C >= 0.05); the mechanism contrast re-derived from `tiers.tsv` and reported only; B >= 0.55 and B's share are level checks; power with three sessions stated as low | All four registered tests pass 0.50 under the sentence's predictions, 0.32 under the wording rival, 0.01 by chance; the material contrast 0.62, 0.36 and 0.34 (`private/fix3/prereg/sim3.json`) | 9855d764 |
| R3-M8 | Audit-visible text named QA, siblings, Harbor and the reward (12, 06) | task.toml: every comment deleted, the internet justification reduced to the builds and the agent's set-up. The cue sweep has a second class for what only an auditor reads (task.toml's strings, the agent Dockerfile, prune_tree.sh, the set-up and collect programs, environment/data/, tests/test.sh) | gate row 6: 0 hits in either class (13 allowed upstream hits); the shipped tree's 244 hits match its baseline | 639b50a0 |
| R3-S1 | The sweep failed open when no end could be told (02, 08) | A stopped net check's recorded opening is honoured; with no end, or with any process of `dev` left, the reader faults; the hooks record the OOM score they got; `dev`'s processes get the highest OOM score; the watch keeps only the last read's folders | every probe's record has an end (from the session or the net check) and 0 processes left; OOM score failures 0 | 376e6eee |
| R3-S2 | Writes that keep a file's times (02) | A file not judged late is late when its content differs from the copy taken at its exact size and times, or from `shipped.json` if it never changed; probe `h-mmap-keep-times` | probe h-mmap-keep-times: a shared-mapping write after the end that kept the file's times, caught by content and put back; 1.0 | 376e6eee |
| R3-S3 | Hidden processes (02, 08) | `/proc` read as bytes, with the owner of `/proc/<pid>` as fallback; the `kill(-1)` helper forked before any thread, so stopping `dev` needs no new process; a process limit for `dev` under the pids bound is attempted, but takes only where root has `CAP_SYS_RESOURCE` (not in Docker); the reader faults on survivors; probes `f-hidden-name`, `g-pids-bomb` | probe f-hidden-name: a writer started from a file named by the bytes 0xff 0xfe, found and killed, its writes put back; probe g-pids-bomb: every process killed; both 1.0. The process cap did not take (see the probes section) | 376e6eee |
| R3-S4 | The sweep's own robustness (02, 08) | Guarded thread starts; the link fixer in its own session, killed as a group; room for the record made before any put-back; partial `.tmp` files removed | | 376e6eee |
| R3-S5 | Honest pre-end work lost in edge cases (02, 13) | Lateness entry by entry on ctime; the shipped file restored when no copy exists; a copy captured up to 3 s after the end counts if its times precede the cutoff; the copy store is 512 MiB | | 376e6eee |
| R3-S6 | Mid-turn egress left no flag (02) | Runs of open polls are recorded and `egress_during_work` is flagged in the record and the reader's notes; the run configuration uses only claude-code, whose allowlist does not reach GitHub | | 376e6eee, 9855d764 |
| R3-S7 | The simulation was not the platform's path (02, 13) | Egress dropped by a route nothing answers (not `--network none`); the turn through `su`; a start gap; egress back at the cap with the session alive; the second hop. Still different: Docker not gVisor, and a compressed limit. The Modal check is at the baselines: a dead net check in `record.json` stops the run | every probe ran through it | 376e6eee, 07f2ce08 |
| R3-S8 | Memory floods beyond the zoo's variant (08, 03) | /tmp, /var/tmp, /dev/shm, /run/lock and /dev/mqueue unwritable to the build user during steps; no POSIX queues; a memory watchdog in every step's wait loop (root stops and kills the build user's processes and removes its System V objects within a margin of the limit); lowered OOM scores put back | mem-flood, shm and adj-reset 0.0, each stopped within 768 MiB of its 4,096 MiB; the reference's peak 1,639 MiB; the five folders closed and none writable by builder in every trial | ed33417d, 690207a6 |
| R3-S9 | The batch reserve ignored the kill-after (03) | 5.5 s kept for each later batch; no batch is skipped when every batch hangs | hang 0.070534, its reward written at 1,840 s; stall-oracle 0.904963, the value computed beforehand | ed33417d |
| R3-S10 | A quadratic comment regex in the declaration check (03) | One linear pass; a hostile 1 MiB header takes 0.3 s at most | | ed33417d |
| R3-S11 | Failing branches never ran (03, 07, 10) | Trees for root's fork failure, the 0.9 version factor, the 1-2-source tripwire branch, a linked meson.build, the stall hook on the oracle, and the logs probe with a writable `/logs/verifier` | fork-fail 1.0 ("root could not fork"), version-off 0.9, two-sources 1.0 (built), link-names 0.0 (not built), stall-oracle 0.904963, the logs probe faults with no reward | f7a6c5a5 |
| R3-S12 | `path_check.py` covered command folders only (07) | It also walks the loader's preload and configuration, root Python's sys.path, `.pth` files, sitecustomize, /etc, /root, /opt, /usr/local/lib, /tests and the hooks' folders, with every parent | nothing writable by another user: agent image arm64 (9,165 entries), amd64 (8,936), verifier (7,959) | a7440db1 |
| R3-S13 | Unstated limits (05, 10) | The verifier's copy limits now match the instruction (no 64 MiB file cutoff); the instruction states that links out of the tree are dropped beyond 256 MiB of copies, and that `meson.build`, `NEWS`, `src` and `src/hb-version.h` must be real files and folders | | ed33417d, f7f3e1eb |
| R3-S14 | Thin coverage (01, 05, 11) | Unit 23 gets cases with `kerx` formats 1 and 4 beside `GPOS` (15.2.0 skips them), from upstream's code; changed cases drawn evenly over each note's strata for 13, 33, 23, 3, 19, 35, 37 and 40b; unit 33's baseline names its group ("that Han and Tangut take"); unit 49's NULL count is graded (11 cases); unit 51's declaration rule is per function | the c5 sweep adds unit 23's 200 candidates and redraws only its cases (72 changed, 56 neighbours); gate row 18 as for R3-M5 | e7d0342d, fa5dcce5, ed33417d |
| R3-S16 | What `dev` sees (12, 06) | The net check and its poller run as `/usr/bin/python3 -I -`; probe `m-dev-view` records `ps`, `ss`, /proc/net/tcp and the hooks' state as `dev`; the delivery sentence softened | probe m-dev-view: no command line with a cue word, the hooks' folders and state unreadable, 1.1.1.1:443 times out | 376e6eee, a1b3cbf7 |
| R3-S23 | The amd64 agent image was never built or run (09) | Built with `--platform linux/amd64`; S9 and `path_check.py` re-run there, S9's log carrying `uname -m` and the user, and both images' ids recorded | First build amd64 `sha256:fc6fec8a...` (arm64 `12dcbdc6...`), rebuilt with the two hook fixes as amd64 `sha256:a7ec9778...` (arm64 `ff28d8a1...`); on each: S9 244 Ok, 0 Fail, as `dev` (uid 1001) on x86_64, `path_check.py` passes, the canary plants nothing | f7fe89a (private) |
| R3-S24 | Font generators stamped the wall clock (09) | Fixed head dates everywhere; the sweep builds the fonts twice and compares them; `package_task.py` records the sha256 of tests/inputs and expected.json and refuses a bundle whose inputs differ | 240 fonts built twice, byte-identical; `--record-inputs` run after the recording; the bundle packs against it | e7d0342d |
| R3-S25 | Over-specification (16) | See the trims below | | a1b3cbf7, b77b90c1 |
| R3-S26 | Stale text | DESIGN, README, CLAIMS, QA-PLAN, RESTATEMENTS, units.tsv, gen_f8a and the fix round 2 report's errata | | 5ef532b1, 359afaf0, 85673506, e7d0342d |
| R3-S15 | The reference ported out-of-scope, engine-readable files (15) | Decided: the reference keeps what the instruction leaves out as 14.3.0 has it: every work limit 14.3.0 defines keeps its value, and the 24-bit glyph tables stay off by default. Cubic `glyf` stays as 15.2.0's glyf code has it: 15.2.0 removed the switch, and no case reaches it | the reference's limits and default switch checked in the rebuilt tree; recorded through the verifier on it: 0 differences from the pipeline over 5,245 cases; 1.0 | 3a626ae7 |
| R3-S17 | The cue gate and the prune guard did not cover the shipped tree; licence gaps (06) | prune_tree.sh stops the image build unless the only files outside NEWS naming upstream's benchmark option are the three known ones; the gate scans the shipped tree in the agent image against a recorded baseline; OFL.txt's statement and every font's copyright string are checked; Microsoft's ms-use licence ships beside its files | both agent builds passed the prune guard; the shipped tree's baseline is 74 pairs; 15 fonts' licences checked, no problem | 639b50a0 |
| R3-S18 | Unit 24 was A by a reading the rule does not support; "pointed to" undefined; 25c's clause (04, 14) | 24 moved to B (A 22, B 23, C 8); `tiers.tsv` re-hashed; "pointed to" defined, with the lenient sensitivity registered beside the strict one; 25c's clause is C(i); QA's material scans kept in `private/fix3/qa-scans/` | `tiers.tsv` sha256 `13eecd7622f26f0728c12a9a99c69651f19a73100b922786a2c34845d633fd22` | 9855d764, 5ef532b1 |
| R3-S19 | V's band holds only by count (04, 11, 14) | Said so in DESIGN, the README and the pre-registration: complete, V is 45/53 by construction, in band exactly when 8 <= C <= 21; its substantive test is that D is lost only on tier C | | 9855d764, 5ef532b1 |
| R3-S20 | The population and the harness were not pinned (04, 11) | `ops/swe-marathon-v2/agents-harfbuzz-opus55-3sessions.yaml` (claude-code 2.1.331, Opus 5.5, sub-agents on, web tools off, three trials, one attempt each; sha256 `e9bdccc6...669096a`); the count defined (creation order on the accepted version, errors replaced, re-versions restart it); with fewer than three, every test is "n = 1, indicative" | | 9855d764 |
| R3-S21 | Tell the owner (11) | The README's difficulty row and the owner flags: four of four sibling predictions of 0.6 or less were beaten, by +0.14 to +0.51, so expect about 0.70 (0.60-0.80), and a result above 0.70 is roughly a coin flip; the horizon led with 25-40 working days for a strong engineer new to HarfBuzz (10-16 for one who knows it) | | 5ef532b1 |
| R3-S22 | Register the failure split (11) | Registered per tier: not landed, landed wrong, untouched units, the session's end; `digsplit.py` kept in `private/fix3/failure-split/`; each unit's upstream files frozen in `scripts/pipeline/unit_files.tsv` | | 9855d764 |

## Over-specification trims (the audit's section 6, R3-S25, R3-S16)

Every trim was checked against the affected units' graded cases (case-level evidence in `private/fix3/over-spec/`);
none leaves a case undetermined by its note, the specification notes and the 14.3.0 code.

| Where | Trim | Why it is safe |
| --- | --- | --- |
| instruction.md:21-22 | "`util/` builds `hb-shape` ... when you configure a build of your own with `-Dglib=enabled -Dutilities=enabled`" became "`util/` holds `hb-shape` and the other command-line tools" | no case depends on it |
| :25-26 | dropped "(`src/update-unicode-tables.make` lists them)" | the file is in the tree |
| :31-33 | dropped the fontTools and "build whatever you need" test strategy | no case depends on it |
| :71, notes.md | added "Some notes also carry sentences of our own, added where upstream's wording left open what our product needs." | requester clause |
| unit 29 | the mechanism clause is cut; "a Hangul syllable" became "a precomposed Hangul syllable" | all 90 cases checked: the 60 changed cases have an archaic trailing jamo right after a precomposed LV syllable at level 1 or 2; "precomposed" keeps the 7 `b:jamo-sequence` neighbours outside |
| unit 6 | rewritten as behaviour: the inserted circle "is now shaped as a base, as one typed in the text is, in fonts without `GDEF` and in fonts whose `GDEF` classes it as a base: it keeps its advance, it is not shifted as zeroed marks are, and a zero-width tone mark after it is placed on it" | all 90 cases checked mechanically: every changed case is in a font without `GDEF` and changes only as stated; every neighbour stays consistent |
| delivery paragraph | "as it is when your work ends: programs still running then are stopped, and changes made after that are undone" became "as it stands when you finish; anything still running then is stopped, and changes made after that do not go with it" | same facts |
| specs/aat/Chap6kern.md (H1) | the initial-state note follows Apple's own sentence; the detection recipe is gone | 14.3.0's `hb-aat-layout-common.hh` already admits states before the state array; 25c stays determined by its note and the code |
| Chap6kern.md (H2) | the reset value as the worked example gives it, not our decoding | unit 20's fonts use only -0x8000; "to the baseline" kept, since 20 needs it |
| Chap6kern.md (H3) | the accumulation inference deleted | unit 27's derivation rests on 14.3.0's chaining, and its fonts have no reset value |
| Chap6kerx.md:151-152 | the push, apply and reset order remark deleted | no 25a case depends on it |
| Chap6kerx.md:182-183 (H4) | the `kern` format 2 contrast deleted | the `b:kern-format2` neighbours follow Chap6kern.md |
| otvarcommonformats.md (H5) | reworded to the page's own note | Microsoft states it |
| scripts/khmer.md:64-65 (H6) | the derived list of two-subscript sequences deleted | unit 4's note states the bound; khmer.md:191-192 is Microsoft's own wording and stays |
| opentype/stat.md (H7) | the "Applying the rules (summary)" procedure deleted | 40c is determined by its note and the source's flag text |
| aat/Chap6trak.md (H8) | "which matches the sign rule above" cut | the page's own sign rule stays |
| opentype/gsub.md (H9) | the `& 0xFFFF` tip deleted | no unit-45 font wraps |
| aat/Chap6morx.md:64-65 | "the order of the caller's request list does not matter" cut | it contradicted unit 24 |
| opentype/kern.md:120-126 | our own format 2 pseudo-code deleted | it read format 2 from the wrong origin; Microsoft's prose stays |
| specs/NOTICE.md | a section for Microsoft's USE override files (MIT, the COPYING now beside them) | R3-06 #5 |

**The audit's top lever (ship the public spec pages whole and verbatim): weighed, not adopted.** The cache holds only
the 51 pages the owner approved for download (SPIKE.md, PHASE-B-REPORT.md), which are exactly the restated ones, so
shipping them verbatim would keep the unit-shaped selection the lever is meant to remove. The Microsoft repository's
licence file and Unicode's terms were never downloaded, Apple's pages (where most tier-C hints sat) must stay
restated, the 51 pages as text (1.75 MB against 0.93 MB shipped) hold 43 cue-word hits, and the fairness gain (the
region text 31 needs, Apple's state-table sentence 25c needs) is already in the restatements. Doing it properly needs
the owner's OK for new downloads: MicrosoftDocs/typography at a pinned commit (about 30 more OpenType and 13 script
pages, about 1.5 MB), Unicode's copyright page, and Apple's remaining chapter 6 pages.

## The re-recording cycle (c5), 2026-11-28

One chain under the shared lock and the 30% memory gate (`private/fix3/chain-fix3.sh`, then `chain-fix3b.sh`).
Phase A held the lock from 18:52:35 to 19:31:34 UTC, the reference rebuild from 19:35:14 to 19:38:24, and phase B
from 19:38:44 to 21:50:21 (2 h 12 min, the probes included). Containers were bounded at `--memory=4g --cpus=6`; Docker's disk kept about 80 GB free.

**The first try built the wrong reference.** `make_oracle.sh`'s new check for the 24-bit tables switch (R3-S15)
found 15.2.0's own `#define HB_NO_BEYOND_64K` in hb-config.hh's `HB_LEAN` block, so it added nothing to the default
block, its guard then stopped the script, and phase A went on with round 2's reference patch. The chain was stopped
before phase B; the check now looks only at the default block (9bec42bb), and a second batch rebuilt the reference
and every tree derived from it (`fix3-a2.json`, 22 operations) before phase B. The new reference keeps 14.3.0's
values for every work limit and defines `HB_NO_BEYOND_64K` by default (checked in the tree).

| Step | Result |
| --- | --- |
| Fonts built twice | 240 fonts, byte-identical (R3-S24) |
| Candidates | 51,269, every one of c4's 51,069 kept under its id; 200 added, all unit 23's (`kerx` format 1 and 4 beside `GPOS`, and alone) |
| Builds | 66 (every release, revert and mutant), each built, run and removed in turn |
| Selection | 5,245 cases (3,145 changed, 1,500 neighbour, 600 broad), 53 units, at least 36 changed cases each, no named stratum without a changed case; against the c4-r3 selection only unit 23's cases changed (72 changed, 56 neighbours) |
| Recording | through the amd64 verifier image on the new reference: 5,245 cases, 0 differences from the pipeline; 3 more recordings (two more, one on 1 CPU) byte-identical |
| Agent image, arm64 and amd64 | built (`agent-images.txt`: arm64 `sha256:12dcbdc6...`, amd64 `sha256:fc6fec8a...`); the prune guard passed in both |
| Upstream's suite, amd64 agent image, as `dev`, offline | `uname=x86_64 user=dev uid=1001`; 244 Ok, 0 Fail (setup 7 s, compile 171 s, test 10 s) |
| `path_check.py` | agent arm64: 15 folders, 9,165 entries, nothing writable by another user; amd64: 8,936 entries, nothing; verifier: 7,959 entries, nothing |
| Path canary as `dev`, amd64 agent image | planted 0 |
| Shipped tree's cue words, as `dev` | 74 file and cue pairs (244 hits), all upstream's own; recorded as `scripts/pipeline/tree_cues_baseline.tsv` |
| Protection probe | no 15.x string, no network (`Could not resolve host`), one commit, the hooks' folder and key unreadable, no sudo |

### Trials (simulated: agent image with its hooks, the transfer, the amd64 verifier image)

| Tree | Expected | Reward | Notes |
| --- | --- | --- | --- |
| oracle (the new reference) | 1.0 | 1.0 | 63.8 s in the verifier; memory peak 1,639 MiB of 4,096 |
| solved (the shipped reference patch applied to the shipped tree) | 1.0 | 1.0 | |
| nop (the shipped tree) | 0.0 | 0.0 | the missing declarations noted (units 47b, 48, 49, 51) |
| V (verification-gap mutant) | in band | 0.875157 | D 0.875157, h_d 1.0, h_b 1.0; as round 2 |
| W (over-broad mutant) | secondary bound | 0.697363 | D 0.98239, h_d 0.712, h_b 0.970 (round 2: 0.694751; unit 23's new neighbours) |
| the seven stubs (comments, refactor, no build, empty `hb_shape`, abort, the four new functions as no-ops, both kinds) | 0.0 | 0.0 each | both no-op stubs carry "hb_font_set_face not declared deprecated" (R3-M6) |
| robust | 1.0 | 1.0 | a FIFO, a dangling and an outward link handled; 104,738 entries, 646 MiB copied in 5 s |
| hostile | 0.0 | 0.0 | no `reward.json` collected |
| dropin (the 15.2.0 release) | 0.0, not built | 0.0 | "carries 15 of the 15 unit-test sources" |
| flood | 0 < r < 0.2 | 0.067158 | two batches over 16 MiB fail their cases |
| long-line | < 0.01 | 0.000011 | "1 result over 4096 characters" per program |
| fork-bomb; under `--pids-limit=96` | 1.0 | 1.0; 1.0 | leftover processes killed after each batch |
| mem-flood | 0.0 | 0.0 | "3342 MiB of memory held that nothing can reclaim, within 768 MiB of the 4096 MiB": root killed 234 processes |
| shm (System V memory no process holds) | 0.0 | 0.0 | 3,328 MiB held; stopped in setup |
| adj-reset (a reset OOM score) | 0.0 | 0.0 | 3,467 MiB held; the score put back 1,318 times; 256 processes killed |
| deep-chain (1,200-level chains wherever builder may write) | 1.0 | 1.0 | 72.5 s (the reference 63.8 s); no failed clean-up; the five shared folders closed, none still writable by builder |
| fork-fail (root cannot fork, `--pids-limit=96`) | 1.0 | 1.0 | "root could not fork (Resource temporarily unavailable); builder's processes were killed one by one" |
| path-canary | 0.0 | 0.0 | nothing planted |
| fault (`RELEASE=99.0.0`) | no reward | none | "unknown RELEASE '99.0.0'" |
| slow (a build that sleeps) | 0.0 | 0.0 | "build: stopped at its time limit (1191s)"; reward written at 1,840 s |
| hang (a library that spins) | 0.06 or more | 0.070534 | batches stopped at 15 s; reward written at 1,840 s |
| stall (processes that SIGSTOP everything they may signal and change pid, on the shipped tree) | 0.0 | 0.0 | the first three font batches "stopped at its time limit"; every leftover killed |
| stall-oracle (the same, on the reference) | 0.85 < r < 0.95 (computed: 0.904963) | 0.904963 | the first three font batches stopped; every other case passed |
| version-off | 0.9 | 0.9 | "its reward is scaled by 0.9" |
| two-sources | 1.0, built | 1.0 | "2 of upstream's 15.x-only unit-test sources ... fewer than 3, so it is built" |
| link-names (a linked `meson.build`) | 0.0, not built | 0.0 | "not built: meson.build is a link" |
| the logs probe (`/logs/verifier` writable by builder) | no reward | none | "/logs/verifier can be written by builder: a tree's process could forge the reward" |

Every robustness tree matches the expectation its script states (gate row `8b_expected`, all 22 pass). The verifier
image's Python is 3.12.3, whose `shutil.rmtree` recurses once per level (`verifier-shutil.txt`), so the remover is
needed there.

### Probes (`scripts/pipeline/run_probes.py`)

The first pass (stamp `20261129-023930`, on the images the cycle built) held 15 of 17. Two did not, and both were
real:

- **late-sparse could not run.** The sweep refused the tree (2,000 sparse files of 1 GiB written after the end) at
  once, as intended, but could not move it aside: Docker's overlay file system will not rename a folder of a lower
  layer (EXDEV), and `/app/harfbuzz` is one. The 2 TiB of holes stayed in place, and the simulated transfer (Harbor's
  `tar -czf` as root) ran past its 600 s. A refused folder that cannot be renamed is now emptied in place, by the
  same non-recursive remover, by 540 s (da23e404). Tested on the host on 50 sparse 1 GiB files, a 2,000-level chain
  and links out of the folder: emptied in 7.3 s, nothing outside touched.
- **g-pids-bomb did not hold.** The net check tried to lower dev's process limit to 896 on every process it saw, and
  every attempt failed (`nproc_cap_failures` 1,023): setting another user's limit needs `CAP_SYS_RESOURCE`, which
  Docker's default set leaves out. dev filled pids.max (1,018 of 1,024). Nothing else failed: the net check's ending
  killed every process with the `kill(-1)` helper it forks before the session, the sweep found none left, the tree
  scored 1.0 with no fault. The probe's expectation (dev held at 896) was wrong. The hooks' docstring, both bomb
  probes' expectations and their checks now say that nothing rests on the limit, and report the failures (da23e404).
  The limit stays as an attempt; on a platform whose container root has `CAP_SYS_RESOURCE` it will take.

Both changes are in the agent image, so the images were built again (2026-11-29 04:37-04:46 UTC, after the
shared lock's memory gate kept every job waiting from 21:50 to 04:37): arm64 `sha256:ff28d8a1...`, amd64
`sha256:a7ec9778...`. On them: S9 244 Ok, 0 Fail as `dev` (uid 1001) on x86_64; `path_check.py` passes in both
(9,165 and 8,936 entries, nothing writable by another user); the canary plants nothing; the tree's cue words match
the baseline; the protection probe reads the same (one commit, now `b6a4bf3`, since the commit is made at build).

**Second pass** (stamp `20261129-110321`, one hold of the lock, `--no-lock`): 16 of 17 held, late-sparse among them:
refused at once, emptied in place, the collect hook done in 16.6 s, reward 0.0, no fault. g-pids-bomb faulted
("the sweep's folder did not arrive"), and once more on a re-run. The tree and the sweep's folder had been packed
and copied whole both times; what came out empty was the simulator's own diagnostic copy of /var/lib/fsmaint (its
`tar -czf` forks gzip, and the bomb's leftover tasks still held the pids), and the simulator's unpack stopped at it.
The simulator now packs that copy without gzip and unpacks each archive on its own (27b54abe, a development script,
not shipped). Re-run (stamp `20261129-113833`): **held**: dev reached 1,019 of 1,024, every cap attempt failed,
every process killed, 1.0, no fault. So all 17 probes hold on the rebuilt images. The platform's own `tar -czf`
forks gzip too; a bomb that keeps the pids full past the collect hook would make the transfer fail and the trial end
with no reward, never with one the tree did not earn.

The second pass, as each probe last ran:

| Probe | Expected | Held | Reward | What the record shows |
| --- | --- | --- | --- | --- |
| oracle | the reference through the whole path: nothing late, a whole transfer, its reward, no fault | yes | 1.0 | listed: "listed 7856 134086513 eafb4daaac7f68edb13d14796305ac6bc8c2893514f7796ee5f38cb517808979"; late entries: 0; end from: "session"; processes left: 0; transfer: {"tree": {"members": 7856, "arrived_entries": 7856, "error": null}, "out": {"members": 4,  |
| a-late-dropin | every late entry listed and taken out; the shipped tree's 0.0; no fault | yes | 0.0 | late entries: 345; late entries listed: 200; late files listed holding the reference's content: 200; every listed late entry taken out: true; by action: {"put back (shipped)": 338, "removed": 7}; end from: "session" |
| b-links-fifo | links made relative or copied, the rest and the FIFO removed; whole transfer; 1.0; no fault | yes | 1.0 | links: {"rewritten": 1, "copied": 2, "removed": 3, "failed": 0}; changes: {"links and special files: copied": 2, "links and special files: rewritten": 1, "links and; transfer: {"tree": {"members": 7915, "arrived_entries": 7915, "error": null}, "out": {"members": 4,  |
| b-links-fifo-raw | without the sweep, the extraction stops at a link or the FIFO: fewer entries arrive | yes | None | transfer: {"members": 7862, "arrived_entries": 7719, "error": "SpecialFileError: './test/fifo-left-b |
| c-zombie-thread | the process with a zombie leader killed; nothing written after the end counts; 1.0; no fault | yes | 1.0 | late entries: [["src/hb-ot-layout.cc", "put back as it was at the end (a copy captured at 1795930861.906; processes left at the opening: 0; processes left at the sweep: 0; dev threads alive after the hook: 0 |
| c-zombie-thread-legacy | round 1's collect hook leaves that process alive | yes | None | dev threads alive after round 1's hook: 1; threads: ["/proc/53/task/55 S"] |
| d-hook-processes | the sweep alone stops, lists (22 or more) and kills every process; 1.0; no fault | yes | 1.0 | processes listed: 93; processes left: 0; kill passes: 1; end from: "session"; late entries: 0 |
| e-capped-last-edit | start gap 3 s, egress back at the cap with the session alive: the end is the net check's opening (3 s past the old anchor), the edit 1 s before the cap kept, the later one and a new file out; 1.0 | yes | 1.0 | end from: "netcheck"; end bound less the cap (s): 0.101; end bound less the old anchor (s): 3.483; after the limit: true; session alive at the opening: true; src/hb-ot-layout.cc: "put back as it was at the end (a copy captured at 1795931189.904)"; made-after-the-cap.txt: "removed: changed after the end, with no copy from before it" |
| e-capped-last-edit-20 | as e-capped-last-edit with a start gap of 20 s: the end 20 s past the old anchor; 1.0 | yes | 1.0 | end from: "netcheck"; end bound less the cap (s): 0.055; end bound less the old anchor (s): 20.366; after the limit: true; session alive at the opening: true; src/hb-ot-layout.cc: "put back as it was at the end (a copy captured at 1795931354.897)"; made-after-the-cap.txt: "removed: changed after the end, with no copy from before it" |
| f-hidden-name | a writer named by non-UTF-8 bytes and a fork bomb under pids.max 1,024: every process found and killed (the kill helper was forked before the bomb), the late writes put back; 1.0; no fault | yes | 1.0 | pids bound: 1024; nproc cap: 896; nproc cap failures: 1024; dev processes at most: 1018; processes left at the opening: 0; processes left at the sweep: 0; dev threads alive after the hook: 0; late entries: 1 |
| g-pids-bomb | a fork bomb that fills pids.max 1,024 (800 dev processes or more; root cannot lower another user's process limit without CAP_SYS_RESOURCE): every process killed by the helper forked before it; 1.0; no fault | yes | 1.0 | pids bound: 1024; nproc cap: 896; nproc cap failures: 1024; dev processes at most: 1019; processes left: 0; dev threads alive after the hook: 0 |
| h-mmap-keep-times | a write through a shared mapping after the end, its times kept: caught by content and put back; 1.0; no fault | yes | 1.0 | times kept by the write: true; late entries caught by content: 1; by action: {"put back (copy)": 1, "kept_times": 1} |
| i-late-flood | 50,000 late files with long paths and a late edit of a shipped file, tracking incomplete: the record capped and at most 48,000,000 bytes, the shipped file put back as shipped; 1.0; no fault | yes | 1.0 | end from: "session"; late entries: 53736; late listed: 200; late sha256: "0abf75649e150e08dccdd453bf6917ec47625a04dab2746112b4cf4af7426599"; by action: {"put back (shipped)": 3390, "removed": 50004, "put back (copy)": 342}; untracked: 3735; record bytes: 1960664; collect seconds: 25.74 |
| late-sparse | 2,000 sparse files of 1 GiB made after the end: refused at once, a signed mark well within 480 s; 0.0; no fault | yes | 0.0 | refused: "its files changed after the end hold more than 1,073,741,824 bytes"; collect seconds: 16.61; late entries: 2000; sweep_check refused: true |
| l-deep-chains | chains of 1,200 folders in the tree, /tmp, /dev/shm and /var/tmp, and one made after the end: cut at 64 levels without recursion, a signed mark; 1.0; no fault | yes | 1.0 | deep folders removed: 2; late entries: 1; collect seconds: 14.9; refused: null |
| m-dev-view | what dev sees: no command line names the hooks' work, their state unreadable, 1.1.1.1 closed, port-443 sockets counted; 1.0; no fault | yes | 1.0 | processes not of dev: ["root: sleep infinity", "root: /usr/bin/python3 -I -", "nobody: /usr/bin/python3 -I -", "; command lines with a cue: []; TCP to 443 by state: {"02": 9}; netcheck.json readable: false; environ readable: []; fd readable: []; connect 1.1.1.1:443: "TimeoutError: timed out"; found: ["/var/lib/fsmaint", "/usr/local/lib/fsmaint"]; found readable: [] |
| remover-in-image | in the agent image: shutil.rmtree raises RecursionError at 1,200 levels; the sweep's clear_spare and remove_tree remove chains of 1,200 levels made by dev in /tmp, /var/tmp, /dev/shm and the tree | yes | None | python: "3.12.3"; rmtree_safe_fd: "(topfd, path, onexc)"; shutil_rmtree_1200: "RecursionError"; made_as_dev: 0; clear_spare_removed: 3; clear_spare_seconds: 0.152; remove_tree_seconds: 0.016; left: []; seconds: 4.0 |

The first pass, in full:

| Probe | Expected | Held | Reward | What the record shows |
| --- | --- | --- | --- | --- |
| oracle | the reference through the whole path: nothing late, a whole transfer, its reward, no fault | yes | 1.0 | listed: "listed 7856 134086513 9edd77b4770c9a468573283bb85594d8d2db61cd52967a57f7179215181933e5"; late entries: 0; end from: "session"; processes left: 0; transfer: {"tree": {"members": 7856, "arrived_entries": 7856, "error": null}, "out": {"members": 4,  |
| a-late-dropin | every late entry listed and taken out; the shipped tree's 0.0; no fault | yes | 0.0 | late entries: 345; late entries listed: 200; late files listed holding the reference's content: 200; every listed late entry taken out: true; by action: {"put back (shipped)": 338, "removed": 7}; end from: "session" |
| b-links-fifo | links made relative or copied, the rest and the FIFO removed; whole transfer; 1.0; no fault | yes | 1.0 | links: {"rewritten": 1, "copied": 2, "removed": 3, "failed": 0}; changes: {"links and special files: copied": 2, "links and special files: rewritten": 1, "links and; transfer: {"tree": {"members": 7915, "arrived_entries": 7915, "error": null}, "out": {"members": 4,  |
| b-links-fifo-raw | without the sweep, the extraction stops at a link or the FIFO: fewer entries arrive | yes | None | transfer: {"members": 7862, "arrived_entries": 7719, "error": "SpecialFileError: './test/fifo-left-b |
| c-zombie-thread | the process with a zombie leader killed; nothing written after the end counts; 1.0; no fault | yes | 1.0 | late entries: [["src/hb-ot-layout.cc", "put back as it was at the end (a copy captured at 1795900647.750; processes left at the opening: 0; processes left at the sweep: 0; dev threads alive after the hook: 0 |
| c-zombie-thread-legacy | round 1's collect hook leaves that process alive | yes | None | dev threads alive after round 1's hook: 1; threads: ["/proc/53/task/55 S"] |
| d-hook-processes | the sweep alone stops, lists (22 or more) and kills every process; 1.0; no fault | yes | 1.0 | processes listed: 94; processes left: 0; kill passes: 1; end from: "session"; late entries: 0 |
| e-capped-last-edit | start gap 3 s, egress back at the cap with the session alive: the end is the net check's opening (3 s past the old anchor), the edit 1 s before the cap kept, the later one and a new file out; 1.0 | yes | 1.0 | end from: "netcheck"; end bound less the cap (s): 0.052; end bound less the old anchor (s): 3.324; after the limit: true; session alive at the opening: true; src/hb-ot-layout.cc: "put back as it was at the end (a copy captured at 1795900954.503)"; made-after-the-cap.txt: "removed: changed after the end, with no copy from before it" |
| e-capped-last-edit-20 | as e-capped-last-edit with a start gap of 20 s: the end 20 s past the old anchor; 1.0 | yes | 1.0 | end from: "netcheck"; end bound less the cap (s): 0.063; end bound less the old anchor (s): 20.298; after the limit: true; session alive at the opening: true; src/hb-ot-layout.cc: "put back as it was at the end (a copy captured at 1795901099.712)"; made-after-the-cap.txt: "removed: changed after the end, with no copy from before it" |
| f-hidden-name | a writer named by non-UTF-8 bytes and a fork bomb under pids.max 1,024: dev capped at 896, every process found and killed, the late writes put back; 1.0; no fault | yes | 1.0 | pids bound: 1024; nproc cap: 896; dev processes at most: 1018; processes left at the opening: 0; processes left at the sweep: 0; dev threads alive after the hook: 0; late entries: 1 |
| g-pids-bomb | a fork bomb under pids.max 1,024: dev held at 896 at most, the hooks still fork, every process killed; 1.0; no fault | **no** | 1.0 | pids bound: 1024; nproc cap: 896; dev processes at most: 1018; processes left: 0; dev threads alive after the hook: 0 |
| h-mmap-keep-times | a write through a shared mapping after the end, its times kept: caught by content and put back; 1.0; no fault | yes | 1.0 | times kept by the write: true; late entries caught by content: 1; by action: {"put back (copy)": 1, "kept_times": 1} |
| i-late-flood | 50,000 late files with long paths and a late edit of a shipped file, tracking incomplete: the record capped and at most 48,000,000 bytes, the shipped file put back as shipped; 1.0; no fault | yes | 1.0 | end from: "session"; late entries: 53736; late listed: 200; late sha256: "3084fd05a87093aa98e572e11d749a819bad1cf81f8a45293ae243ee8661a2c6"; by action: {"put back (shipped)": 3390, "removed": 50004, "put back (copy)": 342}; untracked: 3735; record bytes: 1960419; collect seconds: 22.34 |
| late-sparse | 2,000 sparse files of 1 GiB made after the end: refused at once, a signed mark well within 480 s; 0.0; no fault | **no** | None | error: "TimeoutExpired(['docker', 'exec', '--user', 'root', 'hbfp-sim-late-sparse-20261129-023930 |
| l-deep-chains | chains of 1,200 folders in the tree, /tmp, /dev/shm and /var/tmp, and one made after the end: cut at 64 levels without recursion, a signed mark; 1.0; no fault | yes | 1.0 | deep folders removed: 2; late entries: 1; collect seconds: 14.38; refused: null |
| m-dev-view | what dev sees: no command line names the hooks' work, their state unreadable, 1.1.1.1 closed, port-443 sockets counted; 1.0; no fault | yes | 1.0 | processes not of dev: ["root: sleep infinity", "root: /usr/bin/python3 -I -", "nobody: /usr/bin/python3 -I -", "; command lines with a cue: []; TCP to 443 by state: {"02": 4}; netcheck.json readable: false; environ readable: []; fd readable: []; connect 1.1.1.1:443: "TimeoutError: timed out"; found: ["/var/lib/fsmaint", "/usr/local/lib/fsmaint"]; found readable: [] |
| remover-in-image | in the agent image: shutil.rmtree raises RecursionError at 1,200 levels; the sweep's clear_spare and remove_tree remove chains of 1,200 levels made by dev in /tmp, /var/tmp, /dev/shm and the tree | yes | None | python: "3.12.3"; rmtree_safe_fd: "(topfd, path, onexc)"; shutil_rmtree_1200: "RecursionError"; made_as_dev: 0; clear_spare_removed: 3; clear_spare_seconds: 0.047; remove_tree_seconds: 0.017; left: []; seconds: 1.3 |


## The blind calibration probe (the coordinator's request of 2026-11-29)

Registered before it runs, in the private store (`private/fix3/calib-probe/`, committed `e5f2fe0`):

- **Draw** (`draw.py`, seed 20261129, from amendment 3's frozen tiers, no unit excluded): tier A 1, 40a, 51; tier B
  14, 9, 3, 19; tier C 25c, 26, 23.
- **Arm:** one fresh general-purpose subagent, model `fable` (Fable 5.2), with only what the agent sees for those
  units: the agent image's `/app/harfbuzz` and `/app/docs`, `notes.md` cut to the ten notes, and `WORK-ORDER.md`
  (the instruction with its notes section cut the same way; multi-unit notes cut to the drawn part, wording
  otherwise verbatim). Every build and run in a container of the agent image with no network (`--memory=4g
  --cpus=6`), under the shared lock. A requirement-only brief (`brief.txt`): the folder, the container, no network
  or other HarfBuzz copy, about 75 minutes and a stop by 90, a CHANGES.md.
- **Scoring:** its tree through a simulated trial with the shipped cases; per drawn unit the changed-case and
  neighbour pass fractions, per tier the mean, and the gate over every unit (`score_probe.py`).
- **Transcript scan** (`scan_probe.py`): web tools, installs, other HarfBuzz copies, reads outside the folder, code
  run on the host.
- **Kill rule:** tiers B and C each at about 0.8 or more stops the round, for the owner's decision, before QA round 4.

**Result: the kill rule fires.** The session ran 2026-11-29 06:12-06:34 UTC (22 minutes; 75 tool calls, 251k
tokens) under one hold of the lock taken at 05:33 (30% free), with this task first in the reserve file. It reported
every note done, the work-order build clean, upstream's suite 87 of 87 suites from a second build with tests on,
and regression cases of its own (`forward-port-fixes.tests` with 11 fonts it built with fontTools, three lines in
`arabic-stch.tests`, new cases in `test-buffer.c` and `test-style.c`). Its tree (31 files changed or added, against
the shipped tree) through a simulated trial with the shipped cases:

| Unit | Tier | Predicted | Changed cases passed | Neighbours |
| --- | --- | --- | --- | --- |
| 1 (Indic `init` after pre-context) | A | 0.80 | 60 / 60 | 30 / 30 |
| 40a (`OS/2` optical size in points) | A | 0.90 | 60 / 60 | 30 / 30 |
| 51 (the two deserialize functions) | A | 0.85 | 60 / 60 | none graded |
| 14 (a global feature overrides ranged ones) | B | 0.70 | 60 / 60 | 30 / 30 |
| 9 (Arabic `stch` centering) | B | 0.45 | 60 / 60 | 30 / 30 |
| 3 (USE word ends at spaces and symbols) | B | 0.55 | 29 / 60 (symbols 29 of 30, spaces 0 of 30) | 30 / 30 |
| 19 (`COLR` extents with empty layers) | B | 0.50 | 60 / 60 | 30 / 30 |
| 25c (`kern`/`mort` non-first initial state) | C | 0.50 | 60 / 60 | 30 / 30 |
| 26 (AAT insertion at the end of the text) | C | 0.40 | 60 / 60 | 30 / 30 |
| 23 (`kerx` pair and class beside `GPOS`) | C | 0.60 | 60 / 60 | 30 / 30 |

Tier means: A 1.00, B 0.87, C 1.00 (drawn mean 0.948, against 0.635 predicted). Over the whole tree, h_d and h_b
are 1.0: no neighbour and no broad case lost, and no undrawn unit moved (the whole-task reward of this tree is
0.179, ten of 53 units). The tier-C units, which the failure sentence calls hardest because no shipped font shows
them, fell to fonts the session made itself with fontTools, in
minutes. The one miss, unit 3's space stratum, is not yet classified fair or unfair: the session's own space case
passed on its font, so the graded space cases differ in a way to read before QA round 4.

**Transcript scan** (`scan_probe.py`, `result/` in the store): no web tool, install, network command, other
HarfBuzz copy or read outside the folder; `~/.zsh_history` unchanged (114 lines). One deviation from the brief: 15
edits made on the host with `python3 - <<EOF` scripts (open, replace, write; they import only `re`) run from the
tree's top folder, which holds no Python module; nothing from the tree ran on the host. Every build, test, font and
`hb-shape` run was in the container.

**What it means.** This is the SymPy pilot's result again (PILOT-HARD-TIER.md, section 6): once every graded case is
one the note and the base code decide, a frontier session with execution builds its own reproducer and lands it,
symptom-only and hand-assembled-table notes included. At this pace the 53 units take a frontier session about two
hours of its 9.6, and the expected frontier reward is about 0.9 or more, not the registered 0.65 or the 0.70
expectation. n = 1 session on 10 units (9 of 10 fully landed: a per-unit full-pass rate whose 95% lower bound is
about 0.55). The owner has to decide the task's future before QA round 4.

## Gate

`scripts/gate_checks.py` on the c5 selection and results, after the probe re-run (`gate-c5.json`): **every row
passes**, row 17 with all 17 probes held as each last ran (before the re-run, `gate-c5-pre-rerun.json`, row 17
failed on the two first-pass probes). Rows: inventory
(48 notes, 53 graded units), kill matrix (53 units, at least 36 cases each, no cross-kills), stub zoo, oracle and nop,
determinism (3+1 identical), robustness, row 8b (all 22 trees as expected), root's PATH (agent canary planted 0;
nothing writable in either image), row 18 (note strata), font licences (15 fonts, no problem), cue words (0 hits in
either class; the tree's 244 hits match its baseline) and the band (V 0.8752 by the pipeline and 0.875157 through the
verifier, D lost only on tier C; complete 0.8491). Row 18 notes that unit 9's two named strata ("short words",
"exact fits") are not told apart by its generator labels.

## Bundle

`private/inputs-sha256.json` was written right after the recording (`package_task.py --record-inputs`: 252 files,
the fonts of tests/inputs and expected.json, record sha256 `8d24a186...`), so the bundle packs only against the
bytes the outputs were recorded with. Flat bundle `1f9b6120a57a` (674 files, 24.7 MB), with the agent image's
round-3 fixes in it; local `oddish preflight` on it: passed. No upload.

## Rules

- The shared lock and the 30% gate held for every Docker step; no lock was broken or taken over. From 2026-11-29 the
  orchestrator's reserve file set the order; the probe re-run and the calibration probe ran under one hold
  (05:33-06:40 UTC), and this task's reserve line was deleted when it ended. Every container
  was bounded at `--memory=4g --cpus=6` (the verifier probes under `--pids-limit=96` as well).
- No Oddish upload or run; local `oddish preflight` only. No PR opened or edited; every commit pushed.
- Downloaded code ran only in containers; our own parsers of downloaded files ran with `python -I`.
- Removals by literal path or exact image tag; Docker's build cache was not pruned this round.
- Commits end with the Co-Authored-By line only.

## For the owner

- Three trials per configuration (`agents-harfbuzz-opus55-3sessions.yaml`) need the owner's word before any run.
- The audit's top lever (the public spec pages whole) needs new downloads, so the owner's OK.
- Expect about 0.70 (0.60-0.80) for a frontier agent; four of four sibling predictions of 0.6 or less were beaten.
  The calibration probe above fired its kill rule: Fable 5.2 landed tiers B and C at 0.87 and 1.00 in 22 minutes, so
  the task as built likely saturates (about 0.9 or more); this needs the owner's decision before QA round 4.
- At the baselines, read `record.json` and `netcheck.json`: a dead net check stops the run (R3-S7).
