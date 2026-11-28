# HarfBuzz forward-port: QA fix round 3

> **DRAFT, in progress.** Cells in angle brackets fill in as the work lands.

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
| R3-M7 | The pre-registration could not tell the sentence from the "note names the fix" rival, and said it could (04, 11) | Amendment 3, before any run: the false claim struck; the material-within-wording contrast registered (symptom-only B minus symptom-only C >= 0.05); the mechanism contrast re-derived from `tiers.tsv` and reported only; B >= 0.55 and B's share are level checks; power with three sessions stated as low | All four registered tests pass 0.50 under the sentence's predictions, 0.32 under the wording rival, 0.01 by chance; the material contrast 0.62, 0.36 and 0.34 (`private/fix3/prereg/sim3.json`) | 9855d764 |
| R3-M8 | Audit-visible text named QA, siblings, Harbor and the reward (12, 06) | task.toml: every comment deleted, the internet justification reduced to the builds and the agent's set-up. The cue sweep has a second class for what only an auditor reads (task.toml's strings, the agent Dockerfile, prune_tree.sh, the set-up and collect programs, environment/data/, tests/test.sh) | ⟨M8⟩ | 639b50a0 |
| R3-S15 | The reference ported out-of-scope, engine-readable files (15) | Decided: the reference keeps what the instruction leaves out as 14.3.0 has it: every work limit 14.3.0 defines keeps its value, and the 24-bit glyph tables stay off by default. Cubic `glyf` stays as 15.2.0's glyf code has it: 15.2.0 removed the switch, and no case reaches it | ⟨S15⟩ | 3a626ae7 |
| R3-S17 | The cue gate and the prune guard did not cover the shipped tree; licence gaps (06) | prune_tree.sh stops the image build unless the only files outside NEWS naming upstream's benchmark option are the three known ones; the gate scans the shipped tree in the agent image against a recorded baseline; OFL.txt's statement and every font's copyright string are checked; Microsoft's ms-use licence ships beside its files | ⟨S17⟩ | 639b50a0 |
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

⟨REST⟩
