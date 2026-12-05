# 5. Integration and polish: continue, building menu, invasion timer, the whole game

## Continue (load the quick save)
- When the `AutoSave` slot exists, the main menu shows **`Continue`** above `New Game`. Clicking it opens `PersistentLevel` and restores
  the saved game: the player's position (where P was pressed), level, experience, Souldust, carried items and weight, maximum weight,
  stats and discovered signposts. The world streams in under the player (no falling through), then control returns.
- New Game / Start Over delete the save (with the Yes/No confirmation of milestone 1).

## Building menu (B)
- **B** opens the **`Building Menu`** window: category icons (building parts, crafting stations, ...) and a grid of buildable objects with
  their icons, plus a materials panel listing the carried building materials (`x 0` counts for Wood, Rock, Iron Ore at the start).
  **B** again closes it (keyframe `build`).

## Invasion timer
- The `Wave 1 in: mm:ss` countdown of milestone 1 keeps running in every session (40:00 on a new game; the remaining time is part of the
  save; the `wave_seconds` start value of contract/scenario.md replaces the 2400 s period). Report `wave_number`.
- When the countdown reaches 0 an **invasion** starts: at least 3 invaders (enemy actors tagged `Enemy`) spawn around Home within
  about 30 s (the original spawns 13 near the invasion spawn manager about 20 s after the countdown ends) and head for the player's
  base. Saving is refused during the invasion. When every invader of the wave is dead, the wave number increases by 1 (`Wave 2 in:`)
  and the countdown restarts at the full period.

## Whole-game quality
- The full flow title -> menu -> New Game -> cave -> outside world -> save -> Continue works without restarting the game.
- **Playable in sequence from New Game:** without any scenario values (`contract/scenario.md`), console commands or restarts, a player
  using only the keyboard and mouse can play the opening in order: walk up to Valyrion and talk to him (E), advance his dialogue to
  the end with Enter, defeat the Training Berserker with the heroine's own attacks, walk over its Soul Dust to pick it up, close any
  tutorial pop-up with Enter and walk on. Every step must lead to the next (no dialogue that never ends, no enemy that never appears
  or cannot be hurt, no input left blocked).
- No crashes and no error spam in the log during play (a handful of first-run shader-compile messages are tolerated).
- Performance: rendered at 1280x720 the 95th-percentile frame time of a whole session (world streaming included) stays below 350 ms (the original: about 255-270 ms),
  and during play after the world has loaded (e.g. walking after Continue) the frame time of every half second stays below 250 ms at
  the 95th percentile.
- Screens and scenes match the reference screenshots (`reference/keyframes/`) in content and presentation quality: the title, the
  menu camp, the cave, the HUD, the pause menu, the home area, the roll and the glider, the world map, the fast-travel list and save
  notice, the swim, the dialogue, the fight (enemy, weapon swing, enemy health bar), the harvest and level-up feedback, the journal,
  inventory, talents and tech-tree pages, the building menu.
