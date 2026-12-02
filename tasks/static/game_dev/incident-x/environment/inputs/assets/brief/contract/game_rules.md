# Additional game requirements

This page adds details to the rest of the brief. It does not replace any rule elsewhere in the brief. Where this page is more specific than another page, follow this page.

## Who causes AI damage (allies and hostiles)

- Allied soldiers (`Ally`) and hostile soldiers, heavies and arachnids (`Enemy`) apply their weapon and melee hits with Unreal's standard damage (`ApplyDamage` / `ApplyPointDamage` / `ApplyRadialDamage`). The **DamageCauser** is the attacking pawn itself: the character that carries the `Ally` or `Enemy` tag, not a separate weapon, projectile or controller actor. The original does this. Every AI hit it applies names the shooting character as causer and passes no EventInstigator. You may also pass the AI controller as EventInstigator, but that does not replace the causer.
- An enemy is killed by allies when a hit whose causer carries `Ally` reached it within the 5 s before its death. Deaths are reported as described in `contract/observe.md`.
- Hostile hits that use standard damage (on the player, allied soldiers, base defenders or anything else) likewise name the attacking hostile pawn as DamageCauser. A natural player death (GAME OVER after a low `start_health`, without the player's own fire) comes from hostile attacks: at least one such `Enemy`-caused standard damage event happens on that map before the player dies.

## Real-time limits

- The game is played in real time. It renders at 1280×720 with a fixed 30 fps simulation. Each play session runs under a wall-clock limit, and the limit includes engine start and map loads. A session that reaches its limit is stopped at that point.
- The continuous campaign of `05_integration.md` ("Campaign milestones") is about 32,000 to 37,000 simulated frames long. It runs NEW GAME through Map8, back to the main menu, then Continue, with 59-second mission timers and Map3 on its real timer. Its limit is **4,500 s**. The Map5 and Map8 rescue sessions are limited to **1,200 s** each.
- To fit, keep the campaign's average real frame time, map loads included, at or below about **130 ms** (4,500 s for up to about 35,000 frames); the original averages 50 to 76 ms per frame over the campaign. Short sessions also include engine start (the original's rescue sessions take about 280 to 300 s of their 1,200 s). These limits apply in addition to the 95th-percentile frame-time limit. All sessions share one overall time budget.

## Quest panel timing at mission start

- In the original, the quest panel (title, objectives, timer) becomes visible about 4 s after the mission timer starts: 3.7 to 4.2 s on Map_01, 3.9 to 4.3 s on Map3. On Map_01 it then stays fully readable for about 5 s, until 8.7 to 9.2 s after the timer started. On Map3 it stays until 6.3 to 7.8 s. Then it fades out. The "fades out about 5 s after spawn" of `01_foundation.md` refers to this visible period.
- At mission start the quest panel is readable without pressing Tab. After NEW GAME, keep the Map_01 quest panel fully readable from 4.5 s until at least 7.5 s after its mission timer starts (the original's start-of-mission view of Map_01 is 5 s after its timer starts). On a direct start of Map3, the start-of-mission view 7 s after the map loads falls near the end of the original's visible period. After that the panel fades as described.

## The campaign is one continuous run

- The campaign is played in order as one continuous run that starts with NEW GAME on Map_01. On each map the game must reach four steps:
  - **played**: the map is reached with the soldier alive and real play happens there (standard damage on most maps; on Map3, arrival at Area 98).
  - **won**: the mission is won by its rules.
  - **saved**: `data.sav` holds the listed `CompletedLevel`.
  - **advanced**: the transition level, then the next map, or the main menu after Map8.
- Every step depends on all earlier steps of the same run. The campaign ends at the first of the following, and nothing after it is reached:
  - a mission that is not won;
  - a save that is missing or holds the wrong value;
  - a missed transition;
  - a campaign that stops (crash, hang or time limit).
- Alongside the allied kills and the kaiju of the campaign, the player fights too: on Map_01 the player fires with the left mouse button and lands at least one standard-damage hit on an `Enemy` or the `Kaiju`.

## Rescue and street-life timing

- After the winning rescue on Map5 (`civilians_saved` reaches 500), the game saves and leaves Map5 for the transition level within about 5 s (the original takes 4.4 s). No captive group is in the world 10 s after that rescue.
- On Map8, the released group's actor is removed and the replacement group appears carrying `Captive` at the same moment. The original does both within a few frames; the replacement appears within 5 s of the removal.
- Civilians, road vehicles and flying turrets move continuously from the start of the map, wherever the player is. Within the first 30 to 60 s of play:
  - at least three civilians have each walked 20 m;
  - a vehicle has covered 50 m;
  - one turret has flown a 20 m path;
  - two turrets have each moved 3 m.
