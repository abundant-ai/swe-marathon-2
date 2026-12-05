# Boss and shrine sites

Bosses carry `Enemy` and the encounter-specific semantic tag below. Reusing an archetype in a shrine does not reuse its open-world encounter tag. Any actor class or mesh implementation is allowed. Coordinates are in centimetres in `/Game/Maps/PersistentLevel`. Provide solid walkable arenas and navigation in the shrine interiors as well as the island.

| Encounter | Boss | Arena site | Semantic tag |
|---|---|---|---|
| openworld_mage | Ancient Mage Guardian | 2101.8, 103517.0, -3590.2 | `BossOpenworldMage` |
| openworld_mech | Mechatron 3000 (Mech Boss) | -20292.9, -52913.2, -938.5 | `BossOpenworldMech` |
| openworld_stumpling | Stumpling God | 89606.5, -94748.6, -4458.0 | `BossOpenworldStumpling` |
| openworld_water | Water Lord | 88608.7, 51135.1, -3007.7 | `BossOpenworldWater` |
| openworld_ykvoz | Y’kVoz the Lich | -16321.6, -18743.4, -2563.5 | `BossOpenworldYkvoz` |
| shrine1_mech | Mechatron 3000 (Mech Boss) | -20676.4, 331581.9, 3185.6 | `BossShrine1Mech` |
| shrine2_stumpling | Stumpling God | -39589.2, 316053.1, 4985.7 | `BossShrine2Stumpling` |
| shrine3_mage | Ancient Mage Guardian | -39226.7, 341607.2, 243.5 | `BossShrine3Mage` |
| shrine4_water | Water Lord | -20173.4, 328691.0, 1117.4 | `BossShrine4Water` |
| shrine5_ykvoz | Y’kVoz the Lich | -28891.3, 354958.7, 3046.4 | `BossShrine5Ykvoz` |

| Shrine | Overworld entrance | Guardian |
|---|---|---|
| Shrine 1 (Shrine of Courage) | 66215.6, 100725.1, -2803.9 | Mechatron 3000 (Mech Boss) |
| Shrine 2 (Shrine of Solitude) | 125540.6, -104404.8, -3718.7 | Stumpling God |
| Shrine 3 (Shrine of Power) | 31589.9, 2336.9, 2071.6 | Ancient Mage Guardian |
| Shrine 4 (Shrine of Serenity) | -165.2, 52947.4, -3347.2 | Water Lord |
| Shrine 5 (Shrine of Harmony) | -65451.7, 75480.3, 2272.3 | Y’kVoz the Lich |

Walking through an overworld shrine doorway may first open its tutorial. Enter advances or dismisses the lesson; continue through the portal to enter the shrine. Entry leads into the associated shrine interior, where the guardian encounter is playable.

## Encounter identity and combat

The general `Enemy` combat identity remains on a guardian through its fatal damage callback and corpse state. Each encounter-specific tag below identifies its living guardian. Remove that living tag when the guardian dies, even if its corpse remains in the arena. A boss weapon or projectile carries the same encounter role for source identification. Actual combat damage retains its real attacking actor or projectile as causer and its combat owner as instigator. Player attacks identify the heroine as causer or instigator.

Boss rewards update the ordinary `xp` and collected `souldust` values consistently with the visible experience and pickup receipts. Preserve the normal XP remainder and level-up rules.

Defeating any of the ten bosses in the encounter table awards 2000 XP for that boss. Experience from other enemies is additional.

## Shrine roles and state

For each shrine number N from 1 to 5, `ShrineEntranceN` tags the visible walk-through doorway where crossing triggers entry, `ShrineArenaN` tags the interior guardian arena's approach point, and `ShrineChestN` tags that shrine's guarded reward chest. The entrance structure's root can be below or in front of the actual doorway. These roles supplement the five living guardian tags in the encounter table.

Report `shrine_index` as 0 in the overworld and 1–5 while the heroine is actually inside the associated shrine. Report `shrine_chest_open` as 0 before that shrine's guarded chest opens and 1 after it is genuinely opened and its loot transfers. These values observe actual state. Scenario setup does not pre-complete entry, death or chest rewards.

Approach the guarded chest to summon its guardian. The guardian is not active and does not attack before the heroine approaches the chest. Remain in the arena while fighting. Leaving the area may dismiss a living guardian without unlocking the chest. After the guardian's genuine defeat, the chest unlocks; face it and hold E for about 1 second to loot it. The visible interaction labels are `Guarded Chest` and `Loot`.

| Shrine | Doorway role | Arena role | Reward chest role |
|---|---|---|---|
| 1 | `ShrineEntrance1` | `ShrineArena1` | `ShrineChest1` |
| 2 | `ShrineEntrance2` | `ShrineArena2` | `ShrineChest2` |
| 3 | `ShrineEntrance3` | `ShrineArena3` | `ShrineChest3` |
| 4 | `ShrineEntrance4` | `ShrineArena4` | `ShrineChest4` |
| 5 | `ShrineEntrance5` | `ShrineArena5` | `ShrineChest5` |

For the open-world encounters, report `boss_ykvoz_attacking`, `boss_mech_attacking`, `boss_stumpling_attacking`, `boss_mage_attacking` and `boss_water_attacking` as 1 while that living guardian is performing an attack, otherwise 0. These reflect the guardian's actual attack state with its animation and effect; proximity or a nameplate alone does not make it attacking.

## Water shrine entrance path

Shrine entrance structures also carry the general `ShrineEntrance` role. At the Water shrine, the visible doorway approach is (-700, 52965, -2876), and the inner portal-crossing site is (-900, 53124, -2800), above and beyond the entrance structure's root. Walking up the stairs and through that doorway performs entry; E remains the interaction key for objects such as chests and switches. The native interior arrival site is (-21902.8, 341399.1, 43.9).

An optional outside start is (535, 52947, -3197), facing yaw 180, using the ordinary declared position keys. It positions the heroine near the stairs and does not enter the shrine. `load_finished` indicates initial playable-world loading; `w_loading` reflects the actual loading overlay and `w_tutorial_popup` the actual lesson. Portal entry restores ordinary movement after loading.

## Optional open-world approach starts

These nearby sites position the heroine before an ordinary approach; they do not start or complete combat. Facing yaw is in degrees. Each approach start is solid, walkable, dry ground at the listed height (within 1 m), with a walkable route to the boss arena. The boss stays in its arena and does not attack the heroine while she waits at the start; combat begins when she approaches.

| Encounter | Outside approach start (x, y, z) | Facing yaw |
|---|---|---:|
| Y’kVoz | -12321.6, -18743.4, -2413.5 | 180 |
| Mechatron 3000 | -20900, -52700, -650 | -60 |
| Stumpling God | 93606.5, -94748.6, -4308 | 180 |
| Ancient Mage Guardian | 2602, 103517, -3440 | 180 |
| Water Lord | 88122, 53679, -2950 | -73 |

Prepared starts can use level 40, XP 0, Soul Dust 50000 and wave_seconds 100000 with the ordinary scenario schema. Level preparation does not allocate attributes or heal. A supported equipment combination is Firestorm, Ironhide, Ironhide Ring, Everlasting Resistance Core(R3), Book of Destruction(R3), War Bow and a Greater Healing Potion pocket stack. Starting materials/items are added before the loadout equips them. Equipping an existing consumable stack into Pocket1 retains its quantity; Z consumes it normally. Equipment capacities and requirements are described in `../07_invasions_and_progression.md`.

## Open-world guardian health reports

Report each guardian's actual current and maximum health through these numeric keys, consistent with its visible health bar and real combat damage. Encounter setup does not set boss health.

| Guardian | Current health | Maximum health |
|---|---|---|
| Y’kVoz | `BossOpenworldYkvoz_health` | `BossOpenworldYkvoz_health_max` |
| Mechatron 3000 | `BossOpenworldMech_health` | `BossOpenworldMech_health_max` |
| Stumpling God | `BossOpenworldStumpling_health` | `BossOpenworldStumpling_health_max` |
| Ancient Mage | `BossOpenworldMage_health` | `BossOpenworldMage_health_max` |
| Water Lord | `BossOpenworldWater_health` | `BossOpenworldWater_health_max` |

A prepared shrine-guardian start may use `start_shrine` with the ordinary coordinate keys to place the heroine on walkable floor near its declared interior arena before the normal approach. Setup does not directly set guardian state, damage or defeat it, open the chest or award loot. This preparation is separate from ordinary portal entry, which still works by walking through the overworld doorway.

## Shrine guardian observations

Each numbered guardian reports its actual current health, maximum health and their ratio through the numeric keys below. The fraction is current health divided by the actual maximum; an unknown maximum is not replaced with an arbitrary starting value. A genuine death retains its actual zero or negative health result.

| Shrine | Current health | Maximum health | Health fraction |
|---|---|---|---|
| 1 | `BossShrine1Mech_health` | `BossShrine1Mech_health_max` | `BossShrine1Mech_health_fraction` |
| 2 | `BossShrine2Stumpling_health` | `BossShrine2Stumpling_health_max` | `BossShrine2Stumpling_health_fraction` |
| 3 | `BossShrine3Mage_health` | `BossShrine3Mage_health_max` | `BossShrine3Mage_health_fraction` |
| 4 | `BossShrine4Water_health` | `BossShrine4Water_health_max` | `BossShrine4Water_health_fraction` |
| 5 | `BossShrine5Ykvoz_health` | `BossShrine5Ykvoz_health_max` | `BossShrine5Ykvoz_health_fraction` |

Report `shrine1_guardian_engaged`, `shrine2_guardian_engaged`, `shrine3_guardian_engaged`, `shrine4_guardian_engaged` and `shrine5_guardian_engaged` as 1 when the corresponding guardian is actually in combat with the heroine or targeting her, otherwise 0. The state belongs to the guardian in that numbered shrine, rather than its similar open-world counterpart. Ordinary `health`, `level` and `xp` continue to report the heroine's own actual state.

## Shrine 1 inner-floor approach

A short inner floor lane near Mechatron 3000 passes through world-centimetre points (-20480, 331150, 3278), (-20480, 331650, 3278) and (-20480, 332100, 3278). Move between neighbouring points and return through the middle while fighting and healing on the platform. Mines farther away can be left alone. Mechatron 3000's own mine blasts damage it (about 15% of its maximum health per blast); the original's Shrine 1 kill comes from these blasts.

## Shrine guardian approach starts

Use `start_shrine` with the matching shrine number and finite `start_x`, `start_y`, `start_z` to prepare these interior approaches. Provide walkable floor and collision-supported standing clearance at every listed start, plus a connected walkable approach to its corresponding arena. Coordinates are world centimetres for the player’s centre; ordinary ground placement applies. Facing yaw is in degrees. Starting here does not defeat the guardian, open its chest or award a reward.

| `start_shrine` | `start_x` | `start_y` | `start_z` | `start_yaw` |
|---|---:|---:|---:|---:|
| 1 | -20704 | 331205 | 3278 | 180 |
| 2 | -39620 | 318371 | 5078 | -90 |
| 3 | -39575 | 341727 | 336 | 70 |
| 4 | -20209 | 331021 | 1209 | -90 |
| 5 | -29261 | 354996 | 3138 | 90 |

Additional supported approaches also require walkable floor and a connected route to the associated arena:

| Shrine | x | y | z | Facing yaw |
|---|---:|---:|---:|---:|
| 1 | -18362 | 331912 | 3278 | 180 |
| 3 | -39569 | 339280 | 336 | 70 |
| 5 | -28862 | 352683 | 3138 | 90 |

Y’kVoz’s connected inner approach includes (-28861, 354603, 3138). Approach directly from the listed arena-floor start.

For Shrine 1, for example: `{"start_shrine":1,"start_x":-20704,"start_y":331205,"start_z":3278,"start_yaw":180}`. The same position keys may also prepare the declared arena sites themselves; preserve the ordinary ground-placement behavior.


Report `shrine1_guardian_defeated` as 1 after the Shrine 1 guardian actually dies, otherwise 0. This records its real defeat even if the last health readback remains stale after its body leaves the arena. An unloaded or missing guardian alone is not a defeat.

During Water Lord’s rotating water attack, its active surge effect has the semantic role `WaterLordSurge`. This is the live rotating-beam effect as it grows and displays its beams.
