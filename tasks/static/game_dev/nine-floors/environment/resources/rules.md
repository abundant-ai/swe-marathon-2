# Rules of play

## The board and the turn

A world has nine 48 × 48 floors. Coordinates are (row, column), starting at the top left. The floors in descent order are the overworld, dungeon, gnomish mines, sewers, vault, troll mines, fire realm, ice realm and graveyard. The supplied generator builds them all on reset. Keep their maps, loose items, light levels, return ladders, creatures and kills when the player leaves. The surface starts with 10 recorded kills to open its ladder. Each other floor starts at zero. The player starts on the surface at (24, 24), facing up, with empty hands, 9 in every vital, all three attributes at 1 and an episode-specific permutation of the six potion effects.

The camera follows the player. It shows 9 × 11 tiles and four rows of inventory and status below them. The supplied renderer draws terrain, ladders, mobile creatures, projectiles, directional player sprites, darkness and HUD from the state. The symbolic observation reads the same state. For the shapes and array types of the state, see `expedition.state` and the result of `jax.tree.map(lambda x: (x.shape, x.dtype), reset(key))`. The driver supplies valid action IDs. Accept new worlds, resumed games and hand-composed encounters using the same state schema. A saved encounter may start beside a boss or at the map edge, with supplied inventory, counters, and achievement flags. Read these values from the checkpoint. Process floor entry and XP after resolving travel as described under Descent and victory. A keypress takes one turn, including an unsuccessful attempt. While sleeping or resting the keyboard automatically issues wait actions.

Resolve one turn in this order. Save initial health and achievements. Replace the input with wait if the player started asleep or resting. Change floor, craft, interact, place an object, shoot, cast, drink a potion, read, enchant, update the boss, assign XP, then move the player. Update existing creatures and projectiles on the active floor, spawn creatures, grow surface plants, and update the player’s vitals. Cap inventory and vitals, record achievements, and compute reward. Increment the clock, update daylight, and save the next visual noise key. Check for game over after these updates.

The IDs and exact keyboard bindings are in `expedition.constants.Action` and `expedition.controls.KEY_MAPPING`.

| IDs | Keys in ID order | Actions in ID order |
|---|---|---|
| 0–6 | Q, A, D, W, S, Space, Tab | Wait, left, right, up, down, interact, sleep |
| 7–10 | R, T, F, P | Place stone, crafting table, furnace, plant |
| 11–16 | 1, 2, 3, 5, 6, 7 | Make wood, stone, iron pickaxe, then wood, stone, iron sword |
| 17–23 | E, period, comma, 4, 8, Y, U | Rest, descend, ascend, diamond pickaxe, diamond sword, iron armour, diamond armour |
| 24–28 | I, O, G, H, J | Shoot, make arrows, cast fire, cast ice, place torch |
| 29–34 | Z, X, C, V, B, N | Drink red, green, blue, pink, cyan, yellow |
| 35–42 | M, K, L, left bracket, right bracket, minus, equals, semicolon | Read book, enchant sword, enchant armour, make torches, raise dexterity, raise strength, raise intelligence, enchant bow |

## Facing, harvesting and building

Walking changes facing even when a wall stops the player. Move exactly one cardinal tile if it is in bounds, clear of creatures and solid blocks, and outside water and lava. Other actions retain facing. Interact and place target the tile one step ahead. Use the supplied solid mask literally, including terrain such as ice shrub that can be walked on. A creature in front takes the melee hit. For an unoccupied target use this table.

| Target | Minimum pickaxe tier | Result |
|---|---:|---|
| Tree, fire tree, ice shrub | 0 | Gain 1 wood. Leave grass, fire grass or ice grass respectively. |
| Stone, stalagmite | 1 | Gain 1 stone and leave path. |
| Coal, iron, diamond | 1, 2, 3 respectively | Gain 1 of that ore and leave path. |
| Ruby, sapphire | 4 | Gain 1 of that gem and leave path. |
| Grass | 0 | Gain 1 sapling with probability 0.1. The grass remains. |
| Water, fountain | 0 | Gain 1 drink up to capacity, reset thirst, record COLLECT_DRINK. |
| Ripe plant | 0 | Gain 4 food up to capacity, reset hunger, turn it back to a plant and reset its growth age. Record EAT_PLANT. |
| Workbench, furnace | 0 | Remove it and leave path. These yield no material. |
| Chest | 0 | Open it once, replace it with path, record OPEN_CHEST and the floor’s opened flag. Draw the contents below. |
| Necromancer | 0 | On the last floor, a vulnerable boss takes one hit as described below. |

Place a crafting table for 2 wood, or a furnace for 1 stone, on a non-solid block with no item. Place a block of stone for 1 stone under the same conditions, or on water. Planting costs 1 sapling and needs an empty item layer on grass. Register its position in the first free one of ten surface growing slots, at age zero. When all slots are full the planted tile still appears but has no growth slot. Each tick increments the age of every active slot, including the planting turn and time spent below ground. Set inactive ages to zero. At age 600 or above write RIPE_PLANT at the registered surface coordinate. Harvest resets the first slot with matching coordinates. A harvest, followed by the growth phase on the same turn, leaves age 1.

A torch costs one torch and needs an empty item layer on grass, sand, path, fire grass or ice grass. Set the item to TORCH. Add the supplied 9 × 9 TORCH_LIGHT_MAP centered on it to the floor light map, clipped to the board and capped at 1. Positions outside the board and tiles occupied by creatures reject placement. Record the corresponding PLACE achievement on success.

## Workshop

A station counts in any of the eight neighboring tiles. Iron recipes require simultaneous access to both the bench and the furnace. Crafting debits ingredients only when the recipe succeeds. Sword and pickaxe tiers are 0 (none), 1 (wood), 2 (stone), 3 (iron), 4 (diamond). A recipe may skip tiers. It must improve the current tool.

| Product | Ingredients per action | Station |
|---|---|---|
| Wooden pickaxe or sword | 1 wood | Bench |
| Stone pickaxe or sword | 1 wood, 1 stone | Bench |
| Iron pickaxe or sword | 1 each of wood, stone, iron, coal | Bench and furnace |
| Diamond pickaxe | 1 wood, 3 diamonds | Bench |
| Diamond sword | 1 wood, 2 diamonds | Bench |
| One iron armour piece | 3 iron, 3 coal | Bench and furnace |
| One diamond armour piece | 3 diamonds | Bench |
| 2 arrows | 1 wood, 1 stone | Bench |
| 4 torches | 1 wood, 1 coal | Bench |

Armour uses slots in index order. Upgrade the first piece below the requested tier (iron 1, diamond 2). Producing a piece records the corresponding MAKE achievement. If the arrow or torch stack is already 99, decline the recipe. At 98, allow it and clip the result to 99. Apply the same upper cap to every inventory leaf after each turn.

## Chests, books and magic

Chest draws are independent across these groups. One chest can produce several groups. Awards from special floors are in addition to the random contents.

| Group | Chance | Contents |
|---|---:|---|
| Torches | 60% | Uniform integer from 4 through 7 |
| Ore | 60% | Choose coal, iron, diamond, sapphire, ruby with weights .30, .30, .15, .125, .125. Coal yields 1–3, iron 1–2, each gem 1. |
| Potion | 50% | One of six equally likely colors, 1–2 bottles |
| Arrows | 25% | 1–4 |
| Tool | 20% | Pickaxe or sword with equal probability. Tiers 1–4 have weights .4, .3, .2, .1. Keep the better of held and drawn tier. |

The first chest opened on floor 1 gives the bow. The first chest on each of floors 3 and 4 gives one book. A book is consumed when read and chooses an unlearned spell uniformly, fire at index 0 or ice at 1. Learned flags persist. The colour action consumes one matching potion when available. Index by colour into the episode’s potion mapping. Effect indices 0–5 mean +8 health, −3 health, +8 mana, −3 mana, +8 energy and −3 energy respectively. Record DRINK_POTION even if the subsequent cap absorbs the change.

Shooting costs one arrow, requires a bow and creates ARROW2. Casting costs two mana and requires the selected spell. Both need a free player projectile slot on the active floor. Start the projectile on the player, pointing in the facing direction. It moves during this turn. Set FIRE_BOW or the matching CAST achievement on success.

Face the enchantment table directly. Fire consumes one ruby, ice one sapphire. Each costs 9 mana. The requested sword or bow must exist. Armour requires at least one equipped piece. For armour, sample uniformly from all slots with enchantment zero first (including unequipped slots), or from slots with the opposite enchantment when none are empty. A matching enchantment on every slot still spends the cost and repeats the chosen enchantment. Set element 1 for fire or 2 for ice. Record ENCHANT_SWORD or ENCHANT_ARMOUR on success. The game has no corresponding bow enchantment achievement.

## Health, sleep and rest

Maximum health is 8 + strength. Food, drink and energy each max out at 7 + 2 × dexterity. Maximum mana is 6 + 3 × intelligence. Clip each vital between zero and its current maximum after every turn. Positive health can be fractional. A hit can wake the player before this turn’s natural recovery.

* Start sleep if energy is below maximum. Wake when the sleep phase sees energy already at maximum, recording WAKE_UP. Start rest if health is below maximum. End rest if health is full, food is zero or drink is zero. Rest otherwise uses awake rates.
* Let d = 1 − .125 × (dexterity − 1). Add d to hunger and thirst each turn, half as much during sleep. At hunger strictly above 25 or thirst strictly above 20, reset that counter to zero and remove one food or drink, floored at zero.
* Awake fatigue gains d. Sleeping fatigue becomes min(fatigue − 1, 0). Above 30, lose one energy and reset the counter. Below −10, regain one energy up to capacity and reset it.
* Healthy recovery requires positive food and drink and either positive energy or sleep. Add 1 to the health recovery counter when healthy (2 while asleep). Otherwise subtract 1 (.5 while asleep). Above 25, gain one health and reset. Below −15, lose one health and reset.
* Set the mana recovery counter to (old counter + 1 awake or + 2 asleep) × (1 + .25 × (intelligence − 1)). Above 30 restore one mana and reset it. On the graveyard floor, continue the clocks but suppress food, drink and energy depletion and the negative health recovery increment.
* With one available XP, the matching level-up action spends one to increase dexterity, strength or intelligence by one. At level 5 that attribute rejects further spending. Increasing a capacity does not fill it.

## Descent and victory

Stand on the actual down-ladder item and issue DESCEND with at least eight hostile kills on that floor. The eighth kill opens the appearance of the ladder. Arrive at the next floor's up-ladder. Ascending requires an up-ladder and returns to the previous down-ladder. The first and last floors bound travel. After processing this turn’s travel, check the resulting floor. If it is below the surface and its flag in LEVEL_ACHIEVEMENT_MAP is clear, set the flag and grant one XP. This applies on an ordinary turn after restoring a checkpoint as well. Keep that achievement after returning so the player cannot collect XP twice.

The graveyard starts with a seven-tick spawn countdown. Each graveyard turn decrements the countdown, which can become negative. During a wave, enemies emerge from graves. The boss becomes vulnerable when the countdown is at most zero and neither a living melee nor a living ranged creature remains on that floor. Interacting with the adjacent necromancer at that moment adds one boss progress, records DAMAGE_NECROMANCER and resets the countdown to seven before the turn’s decrement. Summons use species for the new progress. The eighth successful hit records DEFEAT_NECROMANCER and ends the game.

Achievement flags are permanent. Set the event flags described here and in the creature tables. At the end of each turn positive stocks of wood, stone, coal, iron, diamond, ruby, sapphire and sapling set their COLLECT flags. A bow, arrows or torches set FIND_BOW, MAKE_ARROW or MAKE_TORCH. Each acquired tool tier sets all its lower MAKE flags as well, including tools found in chests. The 67 indices and their reward weights are in Achievement and ACHIEVEMENT_REWARD_MAP. Reward is the sum of weights for newly set flags, plus 0.1 × (final health − starting health). Death at health ≤ 0, boss progress ≥ 8, or reaching tick 100000 makes done true. Return the state that produced this result. At new time t, daylight is 1 − |cos(π × ((t/300 mod 1) + .3))|³.
