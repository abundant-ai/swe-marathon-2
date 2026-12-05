# Locations (world coordinates of the original maps, Unreal units, Z up)

The maps are not provided. Build each map at its path so that it contains these sites at these coordinates, with
**walkable, navmesh-covered ground** (streets) at the listed heights connecting the player spawn with every mission site, enemy spawn
point, ally/civilian position and trigger of that map (play sessions walk such routes with a navmesh autopilot, e.g. from the Map3 spawn to
Area 98). The original positions are listed here and in `contract/locations.json` (`[x, y, z, yaw]`; `enemy_spawn_point` = the map's `TargetPoint`s,
`ally_soldier` / `civilian` / `robot` / `flying_turret` = where the original placed them).

| Map | Player spawn (±150) | Mission sites |
|---|---|---|
| Map_01 | (21430, 35215, 364) yaw 0 | kaiju lair (11690, 9600, 600); extraction is the spawn street |
| Map2 | (8229, 22764, 64) | kaiju lair (26030, 70, 270); robot squad near (11850, 32600) and (11960, 27900) |
| Map3 | (−14680, 8890, 282) | **Area 98 safe zone** at (10400, −16850, 190) (completes within ~5 m); Area 98 trigger box at (10640, −7250, 190) (~±410 × ±1410) spawning 3 shotgunners at (10810, −13100), (10400, −12970), (9960, −13040); airstrike target (14210, −23590, 2480); ambush triggers (fire once on any actor) at (−4320, 3760), (−1640, 5870), (4520, 5870), (7980, −60); ambush spawn points (3 shotgunners per trigger): (−1740, 650), (−1320, 650), (−900, 650) (shared by two triggers), (11250, 650), (11040, −520), (10160, −1700) and (5220, 650), (4430, 650), (3670, 650) |
| Map4 | (90, −300, 262) | kaiju lair (−17180, −17000, 420) |
| Map5 | (0, 10260, 242) | **captives** at (730, −1190, 120) |
| Map6 | (−1660, 11740, 272) | **defended base** at (−1500, 5950, 230) |
| Map7 | (−1640, 14390, 152) | kaiju lair (11711, −10726, 399) |
| Map8 | (−1600, −9240, 262) | **defended base** at (−1430, −13940, 470); captives at (7860, −14150, 136) |

**Layout (heightmaps).** `contract/layout/<Map>.json` gives each map's layout as measured on the original: a 500 cm grid
(`x0`, `y0`, `cell_cm`, `nx`, `ny`) where `surface[j][i]` is the height (cm) of the first surface a standing character would rest on
at the cell centre `(x0 + i·cell_cm, y0 + j·cell_cm)`: street level, or the top of a building, wall or large obstacle (`null` = no
stable value, e.g. moving traffic). Build every map so that it follows its heightmap: streets at their listed height (within about 1 m)
and buildings/obstacles where the grid lists them, at least half as tall above street level as listed. Buildings, walls and
obstacles are solid: characters cannot walk or fall through them, they block shots and line of sight, and streets have solid ground.

Waves spawn one enemy per enemy spawn point of the map (`enemy_spawn_point`, e.g. `TargetPoint`s you place there). The kaiju waits hidden high above its lair
(Z ≈ 4400) until it is activated.
