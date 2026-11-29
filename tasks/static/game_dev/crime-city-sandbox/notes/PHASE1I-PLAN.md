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
- [ ] acceptance (qa, grade, private, replay10 x3), sweep, report PHASE1I-REPORT.md, bundles, log
- Lock order (orchestrator, 2026-11-29): heavy jobs also wait until scratchpad/heavy-docker.reserve is empty or names crime-city-game first (both helpers' queues check it); when the game's queue closes after final acceptance, delete the crime-city-game line

- [x] over-specification: GDD/README hints trimmed (8eaa76d); `template` dropped from shipped playtests (c886e106); panel picked 19 shipped, 26 moved hidden-only (ef14b6a0; private 790ea95) after a fairness read (31 GAPs, each now GDD text or a QA fix; e6ebe643); report section 2
- [ ] re-runs on the reference of the changed hidden plays (escape, roadblock, falls, lock_on, armour, crash, replay.firefight, phone_in) after the reference takes the interior sight rule (helper B)
- [ ] re-expanded instances of armour, lock_on, crash, falls + manifest update with the 26 hidden plays (helper A owns instances.json)
- [ ] templates for the ten hidden-only plays without one (before release)
