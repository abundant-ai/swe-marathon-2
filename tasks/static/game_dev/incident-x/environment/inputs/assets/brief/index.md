# Incident X brief: index

- `00_overview.md`: the game, milestones, contracts
- `01_foundation.md`: boot (Intro 12 s), main menu, NEW GAME, player, mission HUD, pause
- `02_combat.md`: waves, enemies, allies, damage, death/GAME OVER/reload, kaiju, player weapons (fire, aim, grenade, melee, switch, reload)
- `03_missions_a.md`: mission rules; Map_01 It Comes…, Map2 Beast From Beast, Map3 Hot Feet, Map4 Firefight
- `04_missions_b.md`: Map5 Hero To All, Map6 Frontline Advance, Map7 Exterminate This!, Map8 Save The City
- `05_integration.md`: chapter select, continue, quality bar
- `contract/controls.md`, `contract/observe.md`, `contract/scenario.md`, `contract/locations.md` (+ `locations.json`, `layout/<Map>.json` heightmaps), `contract/demos.md`
- `reference/keyframes/`: menu, quit_dialog, chapters, pause, hud, aim, gameover, combat_allies, kaiju, map2, map3, map3_area98, map4, map4_quest, map5, map6, map7, map8, map8_quest, char_side_idle, char_front, char_side_aim, char_side_fire, death_ragdoll (original game, 1280×720; described in `reference/keyframes/index.md`)
- `traces/quick_start.json`: the trace `tools/build-and-run.sh` plays (boot → NEW GAME → Map_01)

- `06_visual_systems.md`: original visual examples of playable missions and systems.

- `reference/systems/`: original subsystem illustrations, including alternative frames and documented crops.
- `reference/scenes/`: further original screenshots at fixed moments of play, grouped by scene (menus, Map_01 HUD and combat, weapons, animation, each mission map); listed in `reference/scenes/index.md`
- `contract/game_rules.md`: additional game requirements (who causes AI damage, real-time limits, quest panel timing at mission start, the campaign as one continuous run, rescue and street-life timing)
