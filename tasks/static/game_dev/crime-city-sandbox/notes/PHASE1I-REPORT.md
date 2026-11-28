# Phase 1i report: crime and the police (WS6 module 7) with CB-10, combat's hidden instances, a firefight replay (2026-11-28, in progress)

Author notes, never packaged. Brief: the coordinator's message of 2026-11-28 (module 7, AL-1 to
AL-12 with CB-10; combat's hidden instances; a replay with a firefight; the expected failure mode
in the README). Branch `neel/game-phase1` (worktree `swe-m2-pr-game-phase1`). macOS only. No
downloads, no Docker, no Linux VM, no Oddish. Every Godot run takes the shared heavy lock (30% free)
and the task's `scripts/heavy.py`.

This report is being written as the phase goes; sections marked (open) are not done yet.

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
- **Reference** (a helper, opus): module 7 in progress; `f5f4443` holds the crime-table playtest.
- **Combat's hidden instances** (a helper, opus): in progress.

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

Planned once the two helpers finish (both build on the shipped playtests now) (open):
1. **No `template` in shipped playtests.** The kit derives a play's family from its name; the field
   stays only in the private templates. The grader's families come from the private manifest.
2. **One or two shipped playtests per GDD chapter, not a twin of every hidden template.** Most
   templates move to release-only (no shipped twin), drawn on stated rules; the shipped ones keep
   each chapter's measurements visible. Every row moving from P to R is audited against its GDD text
   ("measured how" complete), and the choice of which playtests stay is put to a three-judge panel.
3. **Lower:** the kit README's leniencies that the GDD does not state (audit S-4) are moved into the
   GDD or dropped; plan geometry precomputed into playtests (S-5) waits for the alternative plans
   (25-30% of instances on hidden plans, audit lever 2) and wider hidden draws (lever 3); shipping
   the kit without source (lever 4) is the owner's call.
