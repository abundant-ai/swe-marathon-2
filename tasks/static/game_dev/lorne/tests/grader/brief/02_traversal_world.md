# 2. Traversal and the open world: roll, glide, swim, world map, signposts, zones, quick save

## Dodge roll
- Tap **Left Shift** on the ground: the heroine rolls forward (roll montage) and spends **10 stamina** (35 -> 25). The roll is a quick
  forward burst: in the original it carries her about 5 m in under a second, peaking far above the run speed (over 1000 cm/s).
  Rolling needs at least 1 stamina. Stamina then regenerates back to its maximum (+1 per 0.05 s after a 2 s pause).

## Glider (paraglider)
- Jump (Space), then press **Space again while airborne at least 0.2 s after leaving the ground**: the glider opens
  (paraglider mesh above the heroine, glide animation). Opening costs **10 stamina** once (refused, with no glide, if stamina is below 10).
- While gliding: gravity off, the descent eases into a sink of at most **350 cm/s** (the original opens near the jump apex and sinks
  at about 230 cm/s one second later; it never falls faster than 350 cm/s while the glider is open), glides forward at up to
  **600 cm/s** with 0.9 air control;
  the weapon is holstered. Space again or landing closes the glider. Report `gliding` = 1 while open; `in_air` stays 1.

## Swimming
- Water volumes (e.g. pond 3, contract/locations.md) are swimmable. Entering the water switches the heroine to swimming
  (swim animation, flying movement mode), speed **320 cm/s** with W relative to the camera, and the swimming state is reported (`swimming` = 1).
- The first time the player swims, a tutorial pop-up appears (see "Tutorial pop-ups").

## World map (M)
- **M** opens the world map inside the inventory window: tab bar **`INVENTORY`  `TALENTS`  `MAP`  `QUESTS`  `TECH TREE`** with MAP
  selected, the title **`WORLD MAP`**, the painted island map with markers for the 13 signposts and 5 shrines, and the hints
  `Inspect`, `Navigate`, `Close Map` (keyframe `worldmap`). Movement is blocked while it is open. **M** again (or Escape/R) closes it.

## Signposts and fast travel
- 13 signposts stand at the named places of contract/locations.md. **E** at a signpost (within ~2 m) opens the fast-travel
  list with all 13 destination names: `Home`, `Lightstone`, `Frostroad`, `Silkfire Fort`, `Northshire`, `Summer Valley`, `The Orchard`,
  `Whispering Bamboo Reach`, `Skarvik`, `Fenshore`, `Mirefall`, `Shrine Of Solitude`, `Trading Post` (keyframe `fasttravel`).
  Destinations not yet discovered are disabled; using a signpost discovers it; `Home` is discovered from the start. Clicking an
  enabled destination teleports the heroine to it at once: she arrives within 10 m of that destination's signpost (Home lands at the
  home safe point of contract/locations.md).
- The first use of a signpost first shows a tutorial pop-up; the travel list opens once it is dismissed with Enter.

## Tutorial pop-ups
- First-time events (first harvest, first swim, first signpost, ...) show a tutorial pop-up titled **`Tutorial Guy`** with a short text.
  While it is shown the player cannot move; **Enter** dismisses it.

## Zones
- 22 named zones (contract/locations.md, e.g. `The Withering`, `Northshire`, `Fenshore`). Entering a zone shows its name as a large
  banner in the upper middle of the screen for a few seconds. The same zone does not show again within 60 s.

## Quick save
- **P** saves the game (slot `AutoSave`, written to a file under `Saved/SaveGames/`) and shows **`Game has been Saved`** for a few
  seconds. Saving is refused with **`You cannot Save now.`** while airborne or during an invasion, and then no save file is written.
- The save holds the player transform, level, experience, Souldust, inventory, stats and discovered signposts (milestone 5 loads it).

## State reporting (milestone 2 keys)
`gliding`, `swimming` (plus every milestone-1 key).

## Regional appearance
The regional screenshots in `reference/keyframes/` show the island beyond Home. Preserve the distinct terrain, vegetation and settlement styles:
- **The Withering** (`withering.jpg`): a dry, bare basin enclosed by tall grey rock walls, cracked brown ground, sparse scrub and leafless trees. Green grass and living trees border the basin.
- **Skarvik** (`skarvik_b.jpg`): a snowy coastal settlement with a raised wooden platform and stairs, tall log palisades and pointed watchtowers, snow-covered conifers and falling snow.
- **Northshire** (`northshire_a.jpg`, `northshire_b.jpg`): a grassy village with pale plaster and timber houses, red tiled roofs, stone foundations, cobbled paths, barrels, villagers and leafy trees below rock cliffs.
- **Silkfire Fort region** (`silkfire_a.jpg`, `silkfire_b.jpg`): a bright grassy landscape with winding dirt paths, wooden fences, bamboo, tall layered rock formations and orange/pink trees on the higher ridges.
