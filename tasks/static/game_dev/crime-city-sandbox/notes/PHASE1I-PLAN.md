# Phase 1i working plan (author notes, never packaged)

Coordinator's brief (2026-11-28 ~14:10 UTC): module 7, crime and police (AL-1 to AL-12, CB-10);
combat's hidden instances; a replay with a firefight; the one-sentence expected failure mode in the
README (done, 46ca5f8). Same rules: shared lock + 30% free per heavy part, small footprint, commit and
push after each step, no Oddish. Reply with a short summary when module 7's playtests hold.

Tools: scratchpad/game-phase1i/tools/with_locks.sh NOTE SCRIPT (shared lock + heavy.py),
recheck.py (re-run expectations on a kept trace).

## Status
- [x] README failure mode + Phase 1h status (46ca5f8)
- [~] helper A (opus): combat hidden instances (family D), brief helper-combat-instances-BRIEF.md
- [x] panel: decisions/2026-11-28-game-alert-observables-{BRIEF,opus,sonnet,haiku,DECISION}.md (Q1-Q6 unanimous; Q7 split by sub-point)
- [x] GDD clarifications for chapter 9 + CB-10 (41245cf), world.reset clears the alert (a56487d), idle police stand still (7fe9fca)
- [~] reference module 7 (alert + police) -- helper B (opus), brief helper-reference-police-BRIEF.md
- [x] kit: qakit/alert.py 16 checks + checks/test_alert.py (8fa8bad, 7fe9fca); README rows TODO
- [x] playtests (P) 7 alert.* (7fe9fca), coverage rows updated; NOT YET RUN on a reference with module 7
- [~] R (release-only, private templates): alert.unwitnessed, alert.sight_range,
      alert.response_levels, alert.ignore_at_zero, combat.police_force drafted (private 2a22f53);
      not in the manifest until proven on the reference; inv.alert_honest (invariant)
- [x] firefight replay playtest (50a083e): holds on 8e959f0 (same hash both runs, 608 frames; enforcers hit 1 and 5 times); replay10 in the final acceptance
- [x] acceptance on reference d46e073 (kit 929da917, private e88270a): reference 1.0 on the playtests and 124 private instances, starter 0, provenance ok on all four grades, replay10 one hash each, no margin under 15%; report section 5 (a927cf6c)
  - before the chain: draw the eleven new release-only templates' instances into the real set (private ad5177b alert, 48a7d69 world/contract, 0b9854f contact trigger), plus the two crash instances again (their template changed in 0b9854f); prove them all on the new head, then add them to instances.json. world.replay/car-and-ragdoll (fixed instance) changed too, and acceptance reproves it
  - waiting on the reference's new head (AL-6/AL-8 response fix). When it lands, the author resumes the combat helper with it, since its chain is not armed: (1) restage scratchpad/game-phase1i/instances/ref; (2) play_once the six level-3/4/5 instances, all three counts inside count + 2, not at the edge; (3) the six acceptance parts via instances/my_locks.sh and acc.sh, with grade --deadline-s 28800 and private 43200; then provenance.ok on each grade, the margin sweep, and the summaries committed
- [x] blind calibration probe (Fable, requirement-only brief, 3-3.5 h, real grader on the frozen manifest; kill rule registered below), after acceptance, before any Oddish run. **Outcome: parked by D12** (2026-12-01, 2-0, the adversary kept it; harbor-lh `ops/swe-marathon-v2/decisions/2026-12-01-D12-DECISION.md`). Open items are frozen at park.
  - [x] run 2026-12-01: R 0.939254, Hs 0.894866, against forecast R 0.03-0.15 and Hs <= 0.10. The kill rule fired (too easy, R >= 0.35 and Hs >= 0.50): no Oddish run, and a three-judge panel chooses between one spec-precision cut and parking. Record: harbor-lh ops/swe-marathon-v2/qa/game/calib-probe/RESULT-2026-12-01.md
- Lock order (orchestrator, 2026-11-29): heavy jobs also wait until scratchpad/heavy-docker.reserve is empty or names crime-city-game first (both helpers' queues check it); when the game's queue closes after final acceptance, delete the crime-city-game line

- [x] over-specification: GDD/README hints trimmed (8eaa76d); `template` dropped from shipped playtests (c886e106); panel picked 19 shipped, 26 moved hidden-only (ef14b6a0; private 790ea95) after a fairness read (31 GAPs, each now GDD text or a QA fix; e6ebe643); report section 2
- [ ] (frozen at park) re-runs on the reference of the changed hidden plays (escape, roadblock, falls, lock_on, armour, crash, replay.firefight, phone_in) after the reference takes the interior sight rule (helper B)
- [ ] (frozen at park) re-expanded instances of armour, lock_on, crash, falls + manifest update with the 26 hidden plays (helper A owns instances.json)
- [ ] (frozen at park) templates for the ten hidden-only plays without one (before release)

## Blind calibration probe (registered 2026-11-29 16:00 UTC, before it runs; from decision D9)

D9's lesson (`harbor-lh/ops/swe-marathon-v2/decisions/2026-11-29-D9-DECISION.md`): every
spec-precise task probed that week was one-shot by frontier models, and author forecasts missed
by up to 0.88. So the game gets a blind probe before its first Oddish run, and the probe decides,
not the author.

- **When:** after Phase 1i's final acceptance, before any Oddish upload or run. It runs under the game's
  line in `heavy-docker.reserve`, holding the shared heavy lock for the whole session. Every game
  process it starts waits for 30% free memory (`QA_MEM_FLOOR=30`), one at a time.
- **Who:** one fresh subagent on model `fable`. It is never resumed and gets no messages during the
  session except a stop. If Fable hits a usage limit mid-session, the probe is void and reruns after
  the reset on `fable`; no other model stands in.
- **What it sees:** only the agent-visible material, copied into a fresh workspace outside every
  repository (`~/Documents/github/Abundant/crime-city-calib-probe/`, deleted after scoring once the
  collected game and the transcript scan are kept):
  - `common/design/` (the GDD, plan format, shipped plans);
  - `common/kit/` (the QA kit with the 19 shipped playtests);
  - `environment/game/` (the starter);
  - the probe as a built binary only (`common/probe/build/`);
  - Godot 4.7.2 for macOS and its offline docs.

  Nothing else: not `tests/`, `scripts/`, `notes/`, `checks/`, the README, the reference repo,
  harbor-lh or the bundles.
- **Brief (requirement-only):** the task's `instruction.md` draft as committed at final acceptance
  (its sha256 recorded below before the run), in the requester's voice, and nothing about hidden
  instances, scoring or implementation steps. It adds only the workspace path, the machine's limits
  (one Godot at a time, the memory floor) and the time box. Nothing in it may sound like an
  evaluation.
- **Time box:** about 3 hours of work; the session stops by 3.5 hours from its start. The result is a
  lower bound on what a full session reaches, and the kill rule is set with that in mind.
- **Scoring:** the real grader (`tests/verify.py`, its default deadline) on the probe's collected
  `game/`, run by the author after the session.
  - **Draw:** every instance in `tests/private/instances.json` as frozen at final acceptance, each
    once, plus the shipped playtests as the grader counts them, weighted as the grader weights them.
    The manifest's sha256 and the private commit are recorded below before the run, and nothing is
    added or dropped after seeing the result.
  - **R** = the grader's reward.
  - **Hs** = the weighted net of the integration families C (traffic), E (crime and police) and
    H (replay, same start, plan compliance and swap). These are the families the README's expected
    failure mode names.
- **Kill rule (pre-registered):**
  - **Too easy:** R ≥ 0.35, or Hs ≥ 0.50, within the time box. No Oddish run. A three-judge panel
    chooses between one cut of spec precision (at most one dose, per D9) and parking the task;
    shipping as is is not an option.
  - **Possibly unfair:** R < 0.02 while the probe's game boots and its DevConsole answers (the
    shipped `bad_input` and `commands` playtests pass). A fairness read of the most-failed
    expectations comes before any Oddish run; fixes go to the GDD or the kit, never to what a case
    holds true.
  - **Otherwise:** go on to the first Oddish run, under the standing rules (oracle and nop first, and
    the pre-trial QA verdict before any agent trial).
- **Void:** the transcript is scanned after the run for any read outside the workspace (the
  reference, `tests/private`, harbor-lh, the task repo's author files). A hit voids the probe, and one
  fresh rerun follows.
- **Author forecast (registered, to measure the miss):** R 0.03-0.15, Hs ≤ 0.10.
- **Records:** the brief, hashes, transcript scan, grader output and verdict go to
  `harbor-lh/ops/swe-marathon-v2/qa/game/calib-probe/` (outside the task folder), with an activity-log
  entry.
- **Filled in before the run:** instruction.md sha256
  `bce7561e7347dbee8523cafce6190e65d588d2faa3df1038650269611f9b5d95`; instances.json sha256
  `93c028e1db8f94efbb4888838a61da1f8d84b8ed36fe17574993981315047e7a` (124 instances); private commit
  `e88270a`; reference head at final acceptance `d46e073`.
- **Deviation log:**
  - 2026-12-01: the instruction.md draft was committed after final acceptance, not at it, because
    the brief belongs to WS7 packaging.
  - 2026-12-01, platform differences on macOS, recorded before the run:
    - the brief's `/app` and `/opt/godot` paths are the workspace's `game`, `design`, `qa-kit` and
      `godot` folders, and the brief's addendum names them;
    - Godot and Blender are the macOS builds;
    - Mesa and Xvfb have no macOS counterpart, and Godot runs headless and windowed without them;
    - the vendor import cache is not supplied, so the game's first import builds it;
    - `qa` is the workspace's launcher of the same kit, with the macOS telemetry library.
  - 2026-12-01, during the run: the session wrote one run log of its own to `/tmp`, outside the
    workspace. The transcript scan found no read of the reference, the private set, harbor-lh or the
    task's author files (its 2 flagged calls read its own background-job output). The session ended
    itself after 2 h 34 min, inside the time box.
  - 2026-12-01, found after the run (D12): the transcript scan's literal verdict was "READ OUTSIDE
    THE WORKSPACE", with 2 hits, both the session reading its own background-job output. D12 waived
    the void, and there is no rerun.
  - 2026-12-01, found after the run (D12): the session was a subagent of the orchestrator, so it
    started in harbor-lh and was given harbor-lh's `AGENTS.md`, the memory index, a skill listing
    and the git status (transcript records 0 and 5-7). No tool read them, and none carries a GDD
    rule, number or instance. D12 waived the void on this ground too. Future blind probes start as a
    fresh session inside the probe workspace, and the transcript scan now reads attachment records.
- **Probe workspace, filled in before the run** (`~/Documents/github/Abundant/crime-city-calib-probe`; each
  folder's sha256 is taken over its sorted per-file sha256 list):
  - Godot's class XML, `godot/docs/classes` (dumped locally by the vendored binary's `--doctool`,
    1,076 files): `cc31d95ba159da9bf0048d34530a5c6fe7567398d09b7e261638aab6fc4af98a`.
  - Godot's manual, `godot/docs/manual`, unpacked from `godot-docs-html-stable.zip` (owner-approved
    download, zip sha256 `bb98dff31c3d8442f7660b720605a93d187f399cc92b1356c1dd7de60b048fb2`, 5,095
    files): `3f44b003071468d39b3799d90510e66e33ae579847992fd1f7945471140b4294`.
  - Blender 4.2.23, `blender/Blender.app`, copied from the mounted owner-approved dmg (dmg sha256
    `8b6bc5fafd4773e94bb863ca19ba1c9a54d096eecbbc4375eae7dbc3b49fab40`):
    `8c51867c7e76462ff7802b92c91a4a7b250dd5d6f5579ce667e0d87187206ae2`.
  - Godot 4.7.2 for macOS, `godot/Godot.app`: `6d0d8c8d587b5d712ad0c02afed3cc3985b3901b53c7379eb73e15c9a77f71b9`.
  - The starter with its art library, `game`: `0ede30741ba8d3dafe05a5021d138025ba4af65b2d1d1e24a34a02b354386fc6`.
  - The design folder, `design`: `eb7e9fa3453c5bd2196c4aa000f0c3ef62a253523389b8d27b8ef6ea57a93574`.
  - The QA kit, `qa-kit` (with the telemetry library built for macOS):
    `77a0566dc215dab43e3014e10524952e8bb9cdae097a488b6e70d7ec299854f6`.
  - `instruction.md`: as above.
