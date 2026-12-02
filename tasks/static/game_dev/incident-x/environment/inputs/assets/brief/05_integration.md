# 5. Integration and polish: the whole campaign

## Campaign flow (menu driven, like the original)
- Missions chain automatically: a won mission writes the save slot `data` and, after the transition level, opens the next
  chapter's map (03_missions_a.md "Completion"); the final mission (Map8) returns to the main menu. The campaign can also be resumed
  or replayed chapter by chapter from the main menu.
- **SELECT CHAPTER** opens the chapter list over the menu: eight buttons labelled with the mission titles, in order
  **It Comes…**, **Beast From Beast**, **Hot Feet**, **Firefight**, **Hero To All**, **Frontline Advance**, **Exterminate This!**,
  **Save The City**, plus **Back** (keyframe `chapters`). Chapters are unlocked by the save slot `data` (`CompletedLevel`); with no
  save only **It Comes…** is enabled: clicking it plays the chapter cutscene (as NEW GAME) and opens Map_01. Clicking a locked chapter
  does nothing (the list stays open). An unlocked chapter N opens its map directly. Provide the demo trace
  `Demos/select_chapter.json` (contract/demos.md).
- **CONTINUE** is disabled while no save game exists: clicking it does nothing (the menu stays). With a save whose `CompletedLevel` is 2 or 3 it opens Map2 or Map3 respectively; values 4–8 open Map4, matching the original menu's Continue behavior. Chapter select still opens each unlocked chapter directly.
- **NEW GAME** always starts at Map_01 (01_foundation.md).
- The game is playable in sequence from the main menu with keyboard and mouse alone and **no scenario values**: NEW GAME leads into
  Map_01, where the player's own weapon damages and kills enemies, the kill counter rises with every death, the rounds advance
  (round 7 after the first round is cleared) and a player who keeps fighting near the spawn survives at least the first 2.5 minutes
  (2000 health against the enemy damage of 02_combat.md).
- Every campaign map must also work when it is the first map loaded (`<game> /Game/Maps/MapN`), see contract/scenario.md.

## Quality bar
- No crashes, no in-play `Error` log lines from your code, no hangs during a 10-minute session on any map.
- Real frame time p95 ≤ 350 ms (whole session) on the target GPU at 1280×720 while waves are active.
- Every screen and scene matches the reference screenshots in `reference/keyframes/` in content and presentation quality:
  rainy purple dusk on Map_01, the distinct lighting and weather of each later map, armoured soldiers, allies, enemies and the
  kaiju in view, readable mission HUD and quest panel top-left, the styled main menu, dialogs and chapter list, `GAME OVER`.

## Campaign milestones
Starting NEW GAME with no save, play Map_01 → Map2 → Map3 → Map4 → Map5 → Map6 → Map7 → Map8 → main menu in one continuous campaign. Win each mission by its rules above, let the game write its own save, and continue through the transition. Map3 is completed by reaching Area 98. Combat uses the player's weapons and allied attacks; a mission's kills and rescues come from actual play. Map8's ending is the return to the main menu with save value 8; no credits map follows.

Contract menu actions have the visible text labels described in this brief. Shortened mission timers may be used for a campaign with the Map3 exception in `contract/scenario.md`; normal play without scenario values keeps the original timers. Saves use the values listed in 03_missions_a.md, including the Map4 value of 4.

After the final return to the main menu, CONTINUE remains available. Clicking it opens Map4 with a living playable soldier and the normal mission HUD, matching the completed-save Continue behavior above.
