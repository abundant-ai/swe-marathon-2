# 4. Progression: harvesting, experience and levels, inventory window, talents, quests journal

## Harvesting resource nodes
- Resource nodes are placed all over the island (Water Crystals, rocks, iron, flowers/herbs, apples, trees, gems; contract/locations.md
  lists the Water Crystal near Home). Standing next to one and pressing **E** harvests it: the node's whole stock moves
  into the player's inventory, the harvest gives experience and a pickup pop-up shows the item and amount.
- **Water Crystal**: gives **5 Water Crystals** (pop-up **`Water Crystal`** **`x5`**), **+2.5 carried weight** (0.5 each) and
  **+30 experience** (pop-up **`+30`** **`Experience`**). A harvested node gives nothing more: pressing E at it again adds no items,
  weight or experience. With a full inventory nothing is taken
  and no experience is given.
- Other experience values: tree/rock/iron/dark iron/herbs/fire berry/frost shroom/moon root/iron root/wheat 30, apple 5,
  ruby/sapphire/emerald 120, iron wood 30/35, fishing catch 10.
- The first harvest shows a tutorial pop-up (`Tutorial Guy`, dismissed with Enter).

## Experience and levels
- The leveling table (the original's `DT_PlayerLeveling`; not provided, create it yourself) gives the experience needed per level
  (40 rows, level -> experience needed): 1 -> 300, 2 -> 500, 3 -> 700, 4 -> 1000, 5 -> 1400, 6 -> 1900, 7 -> 2500, 8 -> 3200, 9 -> 4000, 10 -> 4900, 11 -> 5900, 12 -> 7000, 13 -> 8200, 14 -> 9500, 15 -> 10900, 16 -> 12000, 17 -> 13000, 18 -> 14000, 19 -> 15000, 20 -> 16000, 21 -> 17000, 22 -> 18000, 23 -> 19000, 24 -> 20000, 25 -> 21000, 26 -> 22000, 27 -> 23000, 28 -> 24000, 29 -> 25000, 30 -> 26000, 31 -> 27000, 32 -> 28000, 33 -> 29000, 34 -> 30000, 35 -> 31000, 36 -> 32000, 37 -> 33000, 38 -> 34000, 39 -> 35000, 40 -> 36000. `xp_to_next` reports the current level's row.
- Gaining experience adds to `xp`; while `xp >= xp_to_next` the player levels up: `level += 1`, `xp -= xp_to_next` (the remainder
  carries over), and the next row is used. Several level-ups from one gain are possible (e.g. level 3 with 1690 experience + 30 ->
level 5 with 20 experience and 1400 to the next level).
- On each level-up: **+1 ability (talent) point**, **+3 attribute points** (`stat_points`, which start at 5), **max carry weight +20**
  (100 -> 120), health and stamina restored to full (the level-up stat bonuses raise them, e.g. health 60 -> 63, stamina 35 -> 36),
  and a banner **`YOU'VE REACHED`** with the new level is shown; the HUD `LEVEL` number updates. A reminder
  `You have points to spend` / `Press (I)` stays on screen while points are unspent.

## Inventory window (I)
- **I** opens the inventory window (game paused for input, cursor shown): tab bar **`INVENTORY`  `TALENTS`  `MAP`  `QUESTS`  `TECH TREE`**,
  the character preview, equipment slots, the item grid with tabs (weapons, bow, arrows, consumables, ...), sorting buttons
  (`TYPE`, `RARITY`, `VALUE`, `WEIGHT`), the Souldust counter and the attribute panel (Health, Damage, Armor, Attack Speed, Critical Chance,
  Critical Damage, ... with `Avaliable:` points). Clicking a tab title switches the page. **I** again closes it (keyframe `inventory`).
- **TALENTS** tab: opens the ability-tree window (it replaces the inventory window) with ranks (`Rank 1`, `Rank 2`, `Rank 3`),
  **`Ability Points`** available, `Activate Ability`, `Unequip Ability`, `Reset` and a **`Close Abilities`** button that closes it and
  returns control to the player (keyframe `talents`).
- Carried weight and its maximum are reported (`inventory_weight`, `inventory_weight_max`); the new game starts with 6.7 / 100.

## Tech tree page
- The **TECH TREE** tab lists the Souldust-bought upgrades (e.g. `Crafting Stations`, `Building Fortification`, `Combat Proficiency`,
  `Attribute Training`, `Alchemy Abundance`, `Bountiful Harvest`) with their ranks (`0/1`, `0/5`, `0/10`) and buy buttons.

## Quests journal (J)
- **J** opens the **QUESTS** tab of the same window: the header `QUESTS`, the bounty list on the left, the bounty details on the right
  with the buttons `Abandon bounty`, `Keep bounty` and **`Close`**, and the input hints **`Select / Confirm`**, **`Navigate`**,
  `Focus / Confirm`, `Close` at the bottom (keyframe `journal`). Bounties are accepted from the Bounty Master near Home.
  **J** again (or R) closes it.

## State reporting (milestone 4 keys)
`xp_to_next`, `inventory_weight`, `inventory_weight_max`, `ability_points`, `stat_points` (plus every earlier key);
honor the `start_xp` scenario.
