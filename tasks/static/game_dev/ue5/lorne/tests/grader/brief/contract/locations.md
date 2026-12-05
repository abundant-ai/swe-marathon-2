# Locations contract (world coordinates, cm, in `/Game/Maps/PersistentLevel`)

All coordinates are the original placements. The map is not provided: you create `/Game/Maps/PersistentLevel`
yourself and must put every listed site at its coordinates. The player reaches these points on foot (also with the `ue-playtest` navmesh autopilot) or can
start there with the `start_x/start_y/start_z` scenario (contract/scenario.md). Names in backticks are the original's
actor labels, for reference only; use any classes and names you like.

## Ground
- The original island covers roughly X -80,000..145,000 and Y -121,000..107,000 (shrine interiors lie far north at Y >= 290,000; see `bosses.md`). Your world must provide **continuous walkable ground (with navigation) across the island**, at or slightly below the listed
  Z of every site below (the listed Z values are the original ground/actor heights, e.g. about -3,880 in the starting cave and about
  -3,860 to -3,950 around Home). Scenario starts (contract/scenario.md) may place the player anywhere on the island's walkable ground,
  usually 0-5 m above it, and the player must land on ground below that point and be able to walk and roam freely from there.
- **The island's shape:** `reference/world/world_surface_25m.csv` lists, every 25 m over X -80,000..145,000 and Y -121,000..107,000, whether
  the original has land or sea there and, for land, the height (cm) of the topmost solid surface (terrain, rock, building). Build your
  terrain and large solid objects to follow it: at any land point the topmost solid surface should be within about 5 m of the height the
  grid gives (interpolate between grid points). Sea points are inside a swimmable water volume (the original's sea surface is at
  z = -5,514, its pond 3 as listed under Water).
- **Navigation:** the navmesh connects the home safe point with the Water Crystal, the Home signpost, the Guard, the vendor at
  (7645, 38697) and the starting cave's PlayerStart, along routes of roughly the original's length (walking roads, not straight lines
  through obstacles).
- Zone volumes (below) must cover at least a 50 m horizontal radius around their listed centre and the whole height range of the
  ground there.

## Player start and the starting cave
| What | Where |
|---|---|
| New-game spawn (PlayerStart) | (17457, 45085, -3882); the pawn stands at (17457, 45085, -3882) facing yaw -124 |
| Valyrion, tutorial master in the cave | (16880, 43882, -3885) |
| Training arena (where the Training Berserker appears) | around (16800, 43600, -3882) |
| Starting cave hall | a round hall centred near (17000, 44300); its solid walls stand about 10-16 m from that centre |

## Home area (first area outside the cave)
| What | Where |
|---|---|
| Post-tutorial safe point / quick-start spot | (9374.56, 32017.06, -3857.28) |
| Water Crystal node near Home (`BP_WaterCrystalNode5`) | (11314, 28674, -3947) |
| Home signpost (fast travel) | (8879, 32397, -3952) |
| Guard (quest giver near Home) | (8434, 30556, -3859) |
| Power Core at Home (`Base`) | (9763, 34976, -3958); ground around the core is usable for construction |

## Signposts (fast-travel destinations; E opens the travel list)
| Name | Location |
|---|---|
| Northshire | (62586, 76352, -3834) |
| Silkfire Fort | (-44247, 72619, -2796) |
| Home | (8879, 32397, -3952) |
| Frostroad | (-31864, -19788, -1969) |
| Whispering Bamboo Reach | (-12602, 39078, -3992) |
| Lightstone | (31712, -39255, -3415) |
| Mirefall | (121219, -65329, -4533) |
| Skarvik | (-49994, -68017, -1606) |
| Fenshore | (61687, -98118, -4818) |
| Shrine Of Solitude | (119274, -100466, -4714) |
| The Orchard | (36170, -16777, -3643) |
| Trading Post | (84768, -65158, -3970) |
| Summer Valley | (49735, 24660, -4203) |

## Water
| What | Where |
|---|---|
| Pond 3 (`BP_EasyWaterVolume3`, swimmable) | centre (66617, 66901, -4327), half-extent (17348, 8144, 292); swim entry point (66831, 66890, -3900) |

## Shrine entrances (instanced dungeons, far north at Y >= 290000)
| Entrance | Location |
|---|---|
| ShrineEntrance | (-65452, 75480, 2272) |
| ShrineEntrance2 | (66216, 100725, -2804) |
| ShrineEntrance3 | (31590, 2337, 2072) |
| ShrineEntrance4 | (-165, 52947, -3347) |
| ShrineEntrance5 | (125541, -104405, -3719) |

## Zones (zone-name banner volumes, `ZonePresentation_BP`)
| Zone | Centre |
|---|---|
| Northshire | (61669, 77877, -3826) |
| Shrine of Power | (31824, 5236, 3089) |
| Rotfen Deep | (100200, -83626, 0) |
| Fenshore | (65882, -100281, -2905) |
| Shrine of Solitude | (125939, -105022, -2905) |
| Mirefall | (125767, -68833, -2905) |
| The Withering | (-6417, -16769, -130) |
| Celestia Bay | (96499, 70006, -3709) |
| Shrine of Serenity | (-852, 54139, -2356) |
| Shrine of Harmony | (-65916, 75267, 1418) |
| Barak\'s Basecamp | (130354, -46656, -2424) |
| Shrine of Courage | (9849, 94570, -5230) |
| Shrine of Courage | (66309, 99891, -2121) |
| Skarvik | (-50326, -72601, -1548) |
| Frostroad | (-32396, -20260, -344) |
| Summer Valley | (46848, 29267, -2902) |
| Whispering Bamboo Reach | (-41361, 79140, -3826) |
| Silkfire Fort | (-61216, 73221, -2121) |
| City of The Crimson Banner | (-3008, 97005, -5230) |
| The Orchard | (18949, -32332, -3826) |
| Lightstone | (39128, -45555, 0) |
| Valor\'s Rise | (47463, -51695, 0) |

## NPCs and animals near Home (tags `NPC` / `Animal`; animated, see 00_overview.md)
| What | Where |
|---|---|
| Valyrion (outside the cave) | (2307, 22790, -3426) |
| Guard | (8433, 30556, -3857) |
| Vendors | (7645, 38697, -3857), (10550, 28878, -3857), (2237, 32049, -3853), (-2895, 31287, -3858) |
| Chickens | around (9640, 28790, -3876) |
| Sheep | around (3550, 35500, -3845) |

## Other
| What | Where |
|---|---|
| Invasion spawn manager (`BP_WS_SpawnManager`) | (12556, 6445, -527) |
| Blacksmith vendor | (32492, -40589, -3141) |

## Home economy sites

| What | Where |
|---|---|
| Three-Wood harvestable tree | (7050,37369,-3947) |
| Materials vendor | (2237,32049,-3853) |
| Mixed weapons vendor | (-34974,53124,-2550) |
| Preplaced anvil | (32067,-41041,-3229) |

## Boss arenas and shrine interiors

The ten encounter arenas, their semantic roles and shrine entrance associations are declared in `bosses.md`. These shrine interiors are required playable areas.
