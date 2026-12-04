# Scenario overrides

The game can be launched with start overrides, `-GameScenario=<file.json>`, e.g. `{"start_x": 9374.56, "start_y": 32017.06, "start_z": -3800, "start_yaw": 0}`.
Read numeric values with `UGameObserveSubsystem::GetScenarioNumber(Key, Default)`; keys that are absent return the default.
Apply them **when a new game starts in `PersistentLevel`** (after New Game), within about 10 seconds of the world opening and
before the player gets control. Any other valid value works the same way (any walkable location on the island or in a declared shrine interior, any experience
amount); the examples are not special cases.

| Key | Meaning | How the original applies it |
|---|---|---|
| `start_x`, `start_y`, `start_z`, `start_yaw` | Place the player here instead of the cave spawn (all three of x/y/z must be present). | Teleport, then the load-gravity guard: movement is suspended until World Partition has streamed ground under the player (trace down capsule half-height + 555 cm every 1 s), then walking resumes. The player must end up standing on the ground below the given point. |
| `start_level` | Start at this level, from 1 through 40 (applied before `start_xp`). | `level` = value and `xp_to_next` = that level's row of the leveling table; no level-up rewards are granted for the skipped levels; the HUD `LEVEL` shows it. |
| `start_xp` | Set the experience collected toward the next level (level unchanged). | `xp` = value (it may exceed `xp_to_next`); the next experience gain applies the normal level-up rules, repeatedly while `xp >= xp_to_next`. |
| `wave_seconds` | Invasion wave period in seconds (replaces 2400). | The countdown starts at this value (e.g. `00:25`) instead of `40:00` and restarts at it after each cleared wave. |
| `start_souldust` | Set the starting Soul Dust wallet when explicitly supplied. | Applied only when New Game starts, alongside the other start values; absent means the ordinary starting wallet. Continue restores the saved wallet. It does not create items, equipment or completed buildings. |


## Optional starting supplies and equipment

These optional keys apply once to the first gameplay start of a process (New Game or Continue), after the player pawn is ready and before gameplay input. Omitted or explicitly null keys preserve the ordinary starting or restored state. Starting supplies do not unlock talents, cast spells, attack enemies, award kills, or complete waves.

Read numeric values with the public `GetScenarioNumber` helper. For `start_items`, `start_loadout`, and `start_defences`, read the JSON file named by the public `-GameScenario` command-line argument; these values are objects or arrays, and the numeric helper does not decode them. A present `map_overrides[<current map name>][<key>]` replaces the root value for that key as a whole; null opts out.

| Key | Type | Meaning |
|---|---|---|
| `start_shrine` | Integer, 1–5, paired with finite `start_x`, `start_y`, `start_z` | Select and load that shrine before placing the heroine at the supplied position. Preserve saved visit and completion progress. Absent/null retains ordinary coordinate-based preparation. |
| `start_skill_points` | Integer, 0–100000 | Set available talent/ability points. Existing unlocked abilities and assignments are unchanged. |
| `start_stat_points` | Integer, 0–100000 | Set unspent character-attribute points. This does not allocate attributes or grant talent points. |
| `start_items` | Object mapping public item names to integer quantities, 0–100000 | Add the requested quantities to the starting inventory. Zero adds nothing. Items retain their ordinary weight and use effects. Names are the names shown to the player, such as Wood, Iron Wood, Water Crystal and Herbs. |
| `start_loadout` | Object of labelled public equipment names | Provide and equip the requested starting gear through the ordinary equipment rules. Example: `{"weapon":"Spear of Might"}`. Labels identify entries and do not select or override equipment slots. Each item uses its ordinary equipment slot, level requirement and effects. Use one item per native slot; normal replacement applies to competing items. |
| `start_defences` | Array of completed starting structures | At most 64 entries. Each entry declares `name`, `x`, `y`, `z`, and optional `yaw` (degrees, default 0). Names: Watch Tower, Spike Trap, Wood Wall. Coordinates are world centimetres. These are starting structures, with their normal durability and behaviour; no materials are charged. |

After applying each present key, emit `ReportEvent` named `scenario_applied` with JSON fields `key`, `requested`, `before`, `after`, `ok`, and an `error` when application fails. Values in `before` and `after` describe actual game state. Keep the ordinary inventory, equipment, ability-point and structure observations consistent with that state. Invalid requests must report failure instead of pretending to apply them. No receipt is emitted for an absent key.

Examples:

```json
{"start_level":5,"start_skill_points":3,"start_stat_points":10,"start_items":{"Wood":20,"Iron Wood":4,"Water Crystal":5,"Herbs":2},"start_loadout":{"weapon":"Spear of Might"}}
```

Supported starting supply names include Wood, Iron Wood, Water Crystal, Herbs, Explosive Arrows, Healing Potion and Greater Healing Potion. Supported equipment names include Spear of Might (requires level 5), Sword of the Forest (level 20), Ironhide, Ring of the Warrior, Warrior Skull(R3), and Book of Destruction(R3) (the latter four require level 8). The ordinary character level range is 1–40. Starting levels do not award skipped-level attribute or talent points; supply those explicitly with the appropriate keys if needed. Equipment retains its ordinary modifiers and does not automatically fill newly increased health capacity.

The available talent points are reported as `ability_points`; unspent character-attribute points are reported as `stat_points`. Applying their setup keys preserves already unlocked or assigned abilities and does not allocate attributes.

Prepared equipment names, required levels and health/stamina modifiers are listed in `../07_invasions_and_progression.md`. Equipment replacement returns the replaced item to carried inventory. Starting supplies and defences are prerequisites: they do not change boss health, earn an encounter reward, unlock a guarded chest, repair a damaged core during play, or perform the ordinary portal walk-through interaction.

## Explicit shrine preparation

Apply `start_shrine` once at the first ready gameplay start of a process, before player input. Wait for the selected shrine to finish loading and for normal ground placement. This selects the intended interior even where shrine regions overlap. Use a fresh start for a fresh encounter: the key preserves saved shrine progress and does not reset or complete a visit, puzzle, guardian, chest or reward. It does not set guardian health, AI or combat outcomes.

These example positions are interior arrival sites, rather than claims that an arena or puzzle has already been completed. Coordinates are centimetres; other valid walkable positions in the selected shrine are supported.

| `start_shrine` | Example `start_x`, `start_y`, `start_z` |
|---|---|
| 1 | -21744.3, 332748.2, 147.1 |
| 2 | -39620, 318371, 5090 |
| 3 | -43167, 329491.8, -286 |
| 4 | -21902.84, 341399.06, 77.74 |
| 5 | -29068.5, 330537.4, 211.9 |

For example: `{"start_shrine":2,"start_x":-39620,"start_y":318371,"start_z":5090}`. This is prepared placement; normal portal entry remains available as a separate journey.

## Quest-key supply names

Ordinary supply names also include `Old Rusty Key` and `Treasure Key`. A qualified name selects a particular inventory item without changing its displayed title: `Old Rusty Key [Key01]` and `Dwarven Key [YkVozDoor1]`. Another item also displays Dwarven Key, so use the qualified name when preparing that particular key. The optional `[ID]` suffix disambiguates the real authored inventory identity. Supplying a key does not use it, open a door or complete a shrine.
