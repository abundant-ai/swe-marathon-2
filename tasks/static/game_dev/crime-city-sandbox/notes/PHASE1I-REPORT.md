# Phase 1i report: crime and the police (WS6 module 7) with CB-10, combat's hidden instances, a firefight replay (2026-11-28, in progress)

Author notes, never packaged. Brief: the coordinator's message of 2026-11-28 (module 7, AL-1 to
AL-12 with CB-10; combat's hidden instances; a replay with a firefight; the expected failure mode
in the README). Branch `neel/game-phase1` (worktree `swe-m2-pr-game-phase1`). macOS only. No
downloads, no Docker, no Linux VM, no Oddish. Every Godot run takes the shared heavy lock (30% free)
and the task's `scripts/heavy.py`.

This report is being written as the phase goes; items marked (open) are not done yet.

## 1. Done so far

- **Expected failure mode** for the team lead, in the README's status (`46ca5f8`): the agent builds
  a city that looks finished but loses most of its score where the systems must work together to
  exact rules (busy traffic at junctions, police that notice crimes and arrive on time, replays).
- **Panel** on how QA observes crime and the police (`decisions/2026-11-28-game-alert-observables-*`):
  Q1-Q6 unanimous (B, A, A, A, A, A); Q7 had no majority option and was decided point by point.
- **GDD** (`41245cf`, `a56487d`, `7fe9fca`): chapter 9's clarifications from the panel (what one
  crime is, what blocks sight, police units and "moving towards", the roadblock's geometry, coming
  back after arrest and death, CB-10's measure from level 3, AL-12's patrol exemption, AC-13's
  fields); `world.reset` starts at level 0 with nothing pending; idle police stand still at any
  level. Still 177 rules.
- **Kit** (`8fa8bad`, `7fe9fca`, `609a07e`, `8be6ab7`): `qakit/alert.py`, 16 checks (crime events,
  the level's rise, steadiness, sequence and levels at marks, the response's arrival, count, origin
  and kinematics, roadblocks, arrest, coming back, escape, CB-10, AL-12, `inv.alert_honest`), each
  with hand-made frames it holds on and fails on (`checks/test_alert.py`); `wait_for near` can ask
  for metadata.
- **Playtests** (`7fe9fca`, `50a083e`): seven alert playtests (the crime table on foot, a phone-in
  and dead witnesses, a red light seen by police with the response, a roadblock at level 3, an
  arrest, a death during an alert, two escapes) and `world.replay/firefight`.
- **Reference** (a helper, opus): module 7 done at `5392415`, with every playtest holding there.
  Module 7 is crime, witnesses, the alert level and response, roadblocks, arrest, death, escape,
  patrol cars, and blast harm to everyone. The response fix that follows AL-6 and AL-8's
  wording is being rerun (section 4).
- **Combat's hidden instances** (a helper, opus): done. The manifest holds 102 instances
  (private `aa23253`): A 23, B 8, C 16, D 15, E 20, H 9, I 1, K 5, M 3, T 2. No instance repeats a
  playtest's parameters.

## 2. Requirements, not implementation steps (the owner's rule; over-specification audit)

The audit (`harbor-lh/ops/swe-marathon-v2/reviews/over-specification-audit-2026-11-28.md`,
section 9) found 11 hint items and 5 solution-revealing items in what the developer sees.

Done (`8eaa76d`), none removing a rule or a number a check reads:
- the GDD's eight hints: IN-3 now states when an action lands (QA presses before the tick), not where
  to read input; CM-4 loses "pull the camera in"; chapter 5 drops the clips' pre-measured speeds
  (FT-1's bands are what is checked); chapter 15's bandwidth plan becomes "bandwidth limits are in
  NT-13"; NT-10 loses the ENet timeouts; PF-3 keeps "our build machines import headless" without the
  compression tip; AC-5 says the art already imports with the profile's bone names (keep it or
  replace it), not how; AC-15 says logic advances only with physics ticks, not in which callback;
- the starter README's import recipe cut to the facts; the kit README's "after its skeleton
  modifiers (IK, look-at, ragdoll)" now "after everything that poses them".

Done for items 1 and 2 (`c886e106`, `ef14b6a0`, `e6ebe643`; private `790ea95`):
1. **No `template` in shipped playtests** (`c886e106`). The kit takes a play's group from its name
   (`template` is optional and stays only in the private templates); the grader's families come from
   the private manifest. 0 hits for "template" in what the developer sees.
2. **19 shipped playtests, 26 hidden-only.** Panel `decisions/2026-11-28-game-shipped-playtests-*`
   (opus, sonnet, haiku): Q1 A, Q2 P as written, Q3 A, Q4 A. Shipped: bad_input, commands,
   state_report, server_role, replay, clock_rate, kill_after_save, realtime, paces, camera, lineup,
   jump_climb_vault, handling_cars, intersection_flow, stop_junction, weapons_range,
   cover_firefight, crime_table, red_light. The other 26 builders moved to
   `tests/private/tools/hidden_playtests.py` (it writes `tests/private/plays/`, byte-identical to the
   old shipped files before the fixes below). Coverage: rows whose playtest left the kit are R
   (release-only); 177 rules, P 108, R 55, G 7, I 7, 0 problems.
   - **Fairness read before the move** (Q4; `reviews/game-hidden-move-fairness-read-2026-11-28.md`):
     of the 171 moving expectations, 117 STATED, 23 LENIENT, 31 GAP (18 causes; three were
     preconditions that zero a whole playtest). Each GAP now has GDD text in the requester's voice or
     a QA-side fix:
     - GDD: AC-16 (booting with a variation equals `world.reset` of it), AC-17 (replay is exact; the
       open TODO closed), IN-3 (a move pressed from standing moves the player in that tick), VH-9
       (full lock corners at 2 m/s² from 12 km/h up; the lean is the root node's), TR-12 (stand
       within 40 m, no honking it away), SV-5 (a slot's files are its own, written in the tick),
       AC-3 (`load` restores the player at once), WD-1 to WD-3 (read from above, so street furniture
       stands beside those lines), AL-2 (10 to 11 s), AL-9 (the event within 0.5 s), AL-11 (within
       3 s after the cooling-off), and in the sight paragraph: nobody outside a building sees a
       player inside it, even through the doorway (the reference has it from `3f2f675`);
     - QA: falls walk until the player drops off (any FT-1 walking pace), and a fatal fall is judged
       by its `died` event since the player comes back with 100 health (AL-10) before the health is
       read (template too); the lock-on burst 3 s; the armour fight 60 s; the phone-in bot has 6 s
       for the fleeing witness; the roadblock run tops health and armour up; escape hides in the
       corner on the door's own wall (AL-12 back-out template too); the crash sedan is held at 45
       km/h into the wall; the explosion is timed from the spawn command's tick (new `since` arg,
       unit test; crash template too); the firefight replay fires 20 s.
   - Templates that inherit these (armour, lock_on, crash, falls, ignore_at_zero) are rebuilt and
     self-checked (20 expansions each, 0 problems); the combat helper redrew the instances with them
     and listed the 26 hidden plays as fixed instances (private `03474e0`: 85 instances, A 23, B 8,
     C 16, D 13, E 5, H 9, I 1, K 5, M 3, T 2); `check_disjoint.py` compares against both playtest
     folders (rules 14-19 for combat; `13953544`): 58 compared, 0 repeat. Their runs on the
     reference at `3f2f675` are queued (open).
3. **Lower (open):** the kit README's leniencies that the GDD does not state (audit S-4) are moved
   into the GDD or dropped (the fairness read's LENIENT list is the starting point: arrest and escape
   are now stated); plan geometry precomputed into playtests (S-5) waits for the alternative plans
   (25-30% of instances on hidden plans, audit lever 2) and wider hidden draws (lever 3); shipping the
   kit without source (lever 4) is the owner's call.

## 3. Private templates for the release-only alert checks (item 3)

Private `2a22f53` (`tools/build_alert_templates.py`): `alert.unwitnessed.alone` (AL-3),
`alert.sight_range.edges` (AL-5, in clear cases 3 m either side of the range),
`alert.response_levels.level-2` to `level-5` (AL-6 counts and first arrival per level),
`alert.ignore_at_zero.back-out` (AL-12 after an escape), `combat.police_force.by-level` (CB-10).
All 16 of their instances hold on `5392415` after the aim fix (`f8b4255`) and are in the manifest.
The response templates' drive was fixed after that (`34ed5e5`) and their eight instances redrawn
(`aa23253`); levels 3-5 rerun on the reference's new head. Eleven hidden-only playtests had no
template, and two helpers are writing them now: the six alert plays, and contract new-game,
plan compliance, the two replays and weather. They are file work first, proven in the game's
turn of the heavy queue (open).

## 4. The alert kit's reviews and fixes (2026-11-29)

- The reference runs found three kit defects:
  - `alert.box_of` read census boxes in a format the census never sends (`86b3ac2b`); its test
    shared the mistake;
  - `alert.on_road` matched against a section's infinite line (`e9c936b3`);
  - the roadblock playtest observed no bones for its officer (private `ee3a4d2`).
- An independent review (`harbor-lh/ops/swe-marathon-v2/qa/game/alert-kit-review-2026-11-29.md`)
  found 9 bugs and 7 suspect spots. All bugs are fixed in the kit (`e85162f5`, `c8acc6f6`). Each
  suspect is decided against the GDD, either by a kit fix or by GDD wording (AL-8's 2 s dwell and
  lane start; AL-9's "moving below 1 km/h"), and the reasons are recorded in
  `alert-kit-review-2026-11-29-RESOLUTION.md` in the same folder. No case's truth changed.
- Tests: `checks/test_alert_review.py` (19 cases, 17 failing on the old kit) and
  `checks/test_alert_traces.py` (reduced reference traces, private fixtures); 344 pass.
- All 63 kept traces were rechecked under the old and new kits: 555 expectations, no verdict
  changed. The grader run in progress started on the old kit, and its remaining traces are
  rechecked when it ends (combat helper).

- **A false pass found and explained.** The reference grade at `4625173` (reported as
  1.000000 over 85) passed instance 78's roadblock on the wrong road at 0 m ahead. Its process
  imported the kit four minutes before the on_road fix (`e9c936b3`). Replayed offline on the
  current kit with the play as graded, the roadblock does not hold (67.6%), so the offline replay
  is right.
  - The grader now records its provenance: the kit's hash at import and at the end, the
    manifest's and each play's (`3c66fe3f`). Acceptance refuses a stale run.
  - The instance reruns after the reference widens its roadblock.
  - Live against offline over the whole run: 729 expectations, 10 offline-unmeasurable (judged
    live only), this 1 false pass, and stale pairs excluded (details in the RESOLUTION file).

- **The reference's three remaining gaps, decided against the GDD (`8fc4ef2b`; private
  `d260e17`).** The rule: the reference implements everything the GDD requires, not only what
  the grader checks.
  1. *Officers firing from moving cars.* **Not required.** CB-10 was ambiguous, and now says it
     binds on officers on foot ("officers riding in a vehicle may hold their fire until they get
     out"). The kit already judges only officers on foot (alert review S-4). No case relies on fire
     from a vehicle: the fight expectations (`alert.roadblock: fight_back`,
     `combat.police_force.by-level: high_levels`) start their clock on an officer on foot with a
     clear line.
  2. *People 3-6 m from a blast losing no health.* **Required** by VH-6 ("takes `100 * (6 - d) / 3`
     health from people at d = 3-6 m"). Until now only the player's loss in that band was checked.
     - The blast check now judges anyone else in the band by the amounts of their `damaged` events
       (within 10%, and they live).
     - `vehicle.crash/barrier` gains a shopper about 4.1 m off; its template gains a person at
       3.6-5.4 m.
     - With the player as the cause, harming a non-police person is `assault` by the crime table.
       No case relies on that yet, because every playtest explosion is set up by QA.
     - The reference fixes this, and the crash play is rerun on it.
  3. *No police patrol cars.* **Required**: the archetype table gives police_officer "patrol (foot
     and car)", and the behaviour "drive its roads in police cars, two officers per car".
     - The behaviour now states it in a form that can be checked: at level 0 the player's district
       always has a police car on patrol, two officers aboard and answering no alert, covering at
       least 100 m in any minute.
     - New check `patrol_cars` and hidden playtest `alert.patrol/district` (AR-4's coverage row,
       catalog row `alert.patrol`, R).
     - The reference adds car patrols and runs the play; its release-only template is drawn
       with the other template-less ones (open).
     - **The first movement rule was mine, not the GDD's, and was wrong (`6d953af7`).** "At least
       100 m in any minute" failed the reference's patrol cars at 99.1 m because they obeyed long
       red lights (downtown's longest red is 60 s, at j_34<e_33_34, on a 75 s cycle).
       - The rule is re-derived from chapter 7's own terms. A patrol car may stand still for any
         length where chapter 7 has a driver stand: before a stop line at red or amber (TR-5) or
         at an all-way stop (TR-6), behind a vehicle or person ahead in its lane (TR-10, TR-12),
         or giving way in a junction's box. Anywhere else it may stand for at most 10 s.
       - No threshold depends on the signal timings, so a car obeying the signals passes on any
         plan. The derivation is in the AR-4 coverage row.
       - The reference's preference for unsignalled lanes, added to pass the old rule, is reverted:
         the GDD says nothing about lane choice, and the check must not need it. The patrol play
         holds on both runs, with the walker fix in:
         - the reference as it will be committed (three cars): longest gap 0.0 s, longest
           standstill with no reason 0.0 s;
         - a one-car variant (a local flag, never committed): the same 0.0 s and 0.0 s. Its car
           drove 616 m and passed through two signalled junctions, j_35 and j_24, waiting at
           their lights.
     - The reference's walker speed cap (no walker moves more than 1.3 times its pace from one
       tick to the next) was a safety net. The cause of the crowd displacements is older than
       module 7: Godot 4 turns physics processing back on when a node enters the tree, so the
       reference's `set_physics_process(false)` before `add_child` never held for city people.
       Every walker then ran `move_and_slide`, and walkers who overlapped on a crossing were
       pushed apart by up to 1 m in a frame. The reference now turns it off again once the node
       is ready. Everything the change touches is rerun.
     - **Is the pattern in anything shipped? No.** I searched the starter (`environment/game`:
       `dev_console.gd`, `main.tscn`, `project.godot`, and the vendor art, which holds no scripts
       or scenes), `common/kit` and `common/design` for `set_physics_process`, `_physics_process`,
       `move_and_slide` and `set_process(`. Nothing shipped sets up NPCs or toggles processing.
       The only hits are the GDD's and the kit's registry rule naming `CharacterBody3D`, and the
       probe's own telemetry node, which ships as a built binary. The pattern was in the private
       reference only, so a build that pushes walkers apart and then fails the speed and
       collision checks is graded fairly.

- **AL-6's police count and patrols (`24bf7322`).** Proving the response templates on
  `5392415` put level 4 at 9 vehicles against 7 and level 5 at 12 against 10, exactly at AL-6's
  "at most 2 over". I first took the extra cars for patrols. The reference helper found they
  were roadblock cars: those plays set traffic to none, so no patrol cars exist, and the
  reference had let its 2-3 roadblock cars come on top of the table's count. A stood-down
  roadblock's parked cars also counted while within 100 m. Patrols and roadblocks raise the same
  question: whether they are part of the table's count. Changing the reference alone would have
  restored the margin but left the GDD open to two readings. A game could dispatch the full table
  count and also let its patrols respond, or set its roadblock on top, reach the table plus 3, and
  fail a cap the GDD never said covered them.
  - **Reading chosen and stated** in AL-6, AL-12 and the patrol behaviour:
    - the response is the units a `police_dispatched` event names (from a station, or a patrol
      taken off its round), with the officers riding in them;
    - a patrol taken into the response counts towards the table's count like any other vehicle;
    - police not dispatched keep their round, alert or not, and count for nothing in AL-6 or
      AL-12, wherever they are;
    - a roadblock's vehicles are part of the response and count towards the table's count (AL-8).
  - **Why this reading is the cleaner one.** The event that names the response already exists
    (AC-13; AL-7's patrol origin), so the counts no longer depend on how many patrols happen to
    be near. The other reading, patrols never answering, would make AL-7's "from patrols already
    in the world" dead.
  - **Kit:** `police_arrival`, `police_count` (both bounds) and `left_alone` judge only the
    response. In the tests, three patrol cars beside the player change no count.
  - **Reference:** it is being made to match:
    - every responder is named by a dispatch event, including a foot patrol taken off its
      sidewalks, as an officer from "patrol";
    - the vehicles sent for a level total the table's count, the roadblock's among them, and a
      stood-down roadblock rejoins the chase;
    - patrol cars are never dispatched and keep their round;
    - QA's placed officers act where they stand (CB-10) and are not dispatched.

    Then the level-2 to level-5 responses rerun (open).
  - **Further reference defects the reruns found** (all fixed in the reference):
    - a swap could replace the tactical van and so send one vehicle too many;
    - chasers waited for good behind a fallen officer or an officer standing on the lane;
    - responders deadlocked in a junction;
    - a stood-down roadblock car stayed across the road;
    - police passed through the player's car;
    - a released chaser near the player kept counting.
  - **What the reference now does about obstacles.** Responding police pass through people who
    are down, officers on foot and other police vehicles crossing their way, and meet the
    player's vehicle physically. AL-7 forbids passing only through buildings and static geometry,
    so this is a reference choice that the GDD allows, not a requirement on an agent's build.
  - **Template fix (private `34ed5e5`).** The response templates' drive at 12 km/h crossed a
    signal about 270 m east on a red. At level 4 that raised the level to 5 at 82.6 s and left
    AL-6's upper bound unjudged. They now drive at 7 km/h, on rows whose first signal lies beyond
    the drive's end plus 30 m. This changes wording only; no assertion changed. Their eight
    instances are redrawn.
- **Template aim fix (private `f8b4255`).** The level-3, level-5 and CB-10 templates fired their
  single decisive round before QA's bot had turned the camera, so it hit the road and only
  `shots_fired` followed. They now aim for 1.5 s first. This is a change of wording only; no
  assertion changed. Of the 16 draft-template instances, 12 held; the 4 that failed are being
  redrawn.

## 5. Final acceptance: accepted on reference `d46e073`

**Result.** Phase 1i is accepted on reference `d46e073` with kit `929da917` (private `e88270a`,
`acceptance/phase1i-d46e073/`). This supersedes the earlier run on `97729c4` (below), which failed
one margin.

| Part | Reference | Starter |
|---|---|---|
| Staging | 22 of 22 files match the commit's tree | - |
| Proofs before acceptance | 24 plays, 389 expectations, all hold | - |
| qa (the shipped playtests, the kit's runner) | 19 of 19 hold | 0 of 19 |
| Grade on the playtests | 1.000000 (284 checks, 0 fail) | 0 (boot gate) |
| Grade on the private set, 124 instances | 1.000000 (1,429 checks, 0 fail) | 0 |
| Provenance (kit and plays as now, no change during the run) | ok on all four grades | |
| replay10: two-paces, car-and-ragdoll, firefight | one hash each (78, 535 and 1,209 frames) | - |

**Margins.** The margin sweep read 649 banded values on the private set; none is under 15%. The
tightest are 18.2%: VH-5 in a crash instance and TR-8 on the arterials. The playtests have 114
banded values, and the worst is 25.0%. TR-6's longest all-way waits are 17.25 s on the playtest
and 13.3 s and 21.5 s on its two instances, all well inside 30 s.

**Why the earlier run on `97729c4` does not stand.** It scored the same (reference 1.000000 on the
playtests and on all 124 instances, starter 0, provenance ok on all four grades). Its margin sweep,
though, found TR-6's `no_deadlock` on one four-way instance at 27.25 s against 30 s, a 9.2% margin
under the 15% rule.
- **Cause.** Two cars waited on each other at an all-way stop, and only the reference's 25 s
  last-resort rule broke the wait. A car held back for another car's turn stood about 5 cm inside
  the turn's swing: the hold-back point was measured from the car's front, while the swing test
  measures its longer back half. A car that had not reached its stop line counted as "getting out
  of the way", so the 15 s give-up never fired. On `4625173` the same car happened to reach its
  line before the turn began, so the earlier 18 s there came from timing, not from different
  logic.
- **Fix (reference `d46e073`, traffic only).** A car held back for a turn now stands with its
  whole body outside the swing, measured the way the swing test measures it. A held-back car
  standing still no longer counts as getting out of the way. The instance's wait fell from
  27.25 s to 13.3 s.
- **Reruns.** The fix was rerun on every traffic playtest and its instances, and on the police
  plays that drive through junctions (33 plays). All hold. The full acceptance above was then run
  again from the start.

**What else landed between the two runs** (all recorded in section 4):
- the reference's ragdoll push from vehicles, after a hips spike near FT-9's limit;
- arrests timed at 3.2 s, inside AL-9's band;
- the response to an alert as the dispatched units, roadblock included, at the table's count;
- eleven new release-only templates, so every hidden-only playtest now has one;
- the run-into timed from contact (TR-12's 0.3 m) rather than from a sedan-sized distance.

## 6. The blind calibration probe (registered 2026-11-29, run 2026-12-01)

**The registered kill rule fired: the game is too easy as graded today.**

| Measure | Result | Forecast | Kill threshold |
|---|---|---|---|
| R | 0.939254 | 0.03-0.15 | 0.35 |
| Hs (traffic, crime and police, world) | 0.894866 | at most 0.10 | 0.50 |

- **The session.** One fresh session on the agent-visible material and the brief (`instruction.md`,
  reviewed CLEAN, sha256 `bce7561e...`) ran 2 h 34 min and stopped itself inside the time box.
- **What it built.** A Downtown-only game that passes all 19 shipped playtests. The real grader on
  the frozen 124-instance manifest scored it at 856 of 890 asserts, mostly losing on a scripted
  rather than physical ragdoll.
- **What it left thin.** Ashby Port and Sable Hills, physical ragdolls, the look and sound, and
  online play beyond the basics. Today's private set grades the modules built so far: their family
  weights sum to 0.71.
- **What follows.** Under the registration there is no trial run. A three-judge panel chose to
  park the task (2-0): neither a spec cut nor breadth brings this session's scores below the kill
  line. The README's status lists every lever not taken, with the evidence against each.
- **Deviations found after the run.** The session was started with its orchestrator's context:
  repository notes, a skill listing and the git status. No tool read them, and none carries a design
  rule or a hidden instance. The transcript scan's literal verdict flagged 2 reads, both the session
  reading its own background output. The panel waived the void on both grounds, and there is no
  rerun. Future blind sessions start fresh inside their workspace.
- The record, with the workspace hashes, the transcript scan and the deviations, is in the
  harbor-lh ops folder (`qa/game/calib-probe/RESULT-2026-12-01.md`).
