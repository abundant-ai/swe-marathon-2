# 3. Missions Map_01–Map4 and mission completion

## Mission rules (all maps)
- One mission per campaign map: a title, objectives and a countdown timer shown in the quest panel (01_foundation.md).
  Report `mission_title`, `mission_time_left`, `objectives_completed`, `kills_required`.
- **Completion**: when the timer reaches `00 : 00''` (or the map's special win condition below is met) all objectives are completed:
  `objectives_completed` becomes the number of objectives (2, including Map8), the objective check boxes are ticked, the quest-complete
  sound plays and the quest panel is shown again with both boxes ticked (two entries on every map, Map8 too). About **3 s** later
  the game writes the save slot `data` (`CompletedLevel` = the next chapter's number: Map_01 → 2, Map2 → 3, Map3 → 4, **Map4 → 4**
  (as in the original, a Map4 win does not unlock chapter 5), Map5 → 6, Map6 → 7, Map7 → 8, Map8 → 8), then fades out and ~1.5 s later
  loads the transition level `/Game/Level_Transition/Maps/Transition/Level_Transition_Updated` (it shows "Press any key to skip"),
  which about 60 s later opens the next chapter's map (Map_01 → Map2 → … → Map7 → Map8). Map8 has no transition: the game pauses,
  writes the save (8) and opens the main menu about 7 s later. A mission is won by its timer reaching `00 : 00''` on every map
  except Map3, or by its special win condition below.
- **Failure**: player death → `GAME OVER` → the map restarts (02_combat.md). On a *safe-zone* map (Map3), running out of time before
  reaching the zone also shows `GAME OVER` and restarts the map.
- `kills_required` is 1500 unless stated (it only matters where a kill counter is shown).
- The scenario value `mission_seconds` replaces the starting timer (contract/scenario.md); everything else stays the same.
- For a shortened campaign, `map_overrides` may leave Map3 on its real mission timer; the declared Map3 exception is in `contract/scenario.md`.

## Map_01: It Comes…
- Objectives: **Engage The Kaiju**, **Secure the Extraction Point**. Timer **20 : 00''**. Rainy dusk (11:24), heavy rain.
- The kaiju is activated immediately (`MonsterActivateTime` 0) and returns to its lair after 240 s. 6 allies. Waves of shotgunners
  (33 spawn points). With 30 s or less left, a helicopter sound plays (the extraction arriving).
- Win: survive until the timer ends.

## Map2: Beast From Beast
- Objectives: **Push Back The Threat**, **Repel The Infestation**. Timer **20 : 00''**. Night (00:00) under an orange smog with sodium street lights (keyframe `map2`).
- Waves are **arachnid swarms** (57 spawn points; fast melee spiders, `Round  6 Started` …). 8 allies; a robot squad
  (five robots) stands at the positions in locations.json. Kaiju after 240 s.
- Win: survive until the timer ends.

## Map3: Hot Feet
- Objectives: **Reach Area 98**, **Evade The Bombardments**. Timer **20 : 00''**.
- **Safe-zone map**: Area 98 is at (10400, −16850, 190). When the player gets within about 5 m of it, the mission is completed
  immediately (`objectives_completed` = 2). A distance marker (metres, world-space widget) floats over the zone. On the way, a trigger
  box across the street at about (10640, −7250, 190) (half-extent ~410 × 1410 cm) spawns three shotgunners at (10810, −13100), (10400, −12970) and (9960, −13040) once,
  the moment the player enters it. If the timer reaches 0 first → `GAME OVER` and restart.
- Airstrikes: every 12 s a rocket falls on the airstrike target (14210, −23590, 2480) area. Ambushes: four trigger volumes across the
  streets (positions in contract/locations.md) each fire once, on the first actor of any kind that enters them (pedestrians, allies,
  enemies or the player), and spawn 3 shotgunners; so they normally all go off within the first ~30 s of the map. 14 allies.

- Automatic timed rocket strikes are not required on Map3. Keep the **Evade The Bombardments** objective label.

## Map4: Firefight
- Objectives: **Assault The Kaiju**, **Purge The Enemy Front**. Timer **30 : 00''** (the HUD shows `29 : 59''` after the first second).
- Kill counter shown under the quest panel as separate text pieces: **`Enemies Killed:`**, the current count (e.g. `34`), `/`, **`300`**
  (`kills_required` = 300, `enemies_killed` = the shown count); reaching 300 kills also completes the mission.
- 13 allies; kaiju after 240 s.
