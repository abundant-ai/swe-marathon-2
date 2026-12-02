# Nine Floors manual

## The game

You start on the surface, a 48 by 48 board of grass, trees, water, sand and stone. Below it are eight more floors of the same size: the dungeon, the gnomish mines, the sewers, the vault, the troll mines, the fire realm, the ice realm and the graveyard. Each floor has a ladder down and a ladder up. A ladder down opens once enough of the floor's monsters are dead. The necromancer waits on the graveyard. It summons waves of monsters and can be struck only between waves. The game ends when the necromancer is beaten, when the player dies, or when time runs out.

The player has health, food, drink, energy and mana. Food, drink and energy drain with time. Eating, drinking and sleeping restore them, and going without costs health. Resting and sleeping also restore health. Days and nights pass on the surface, and nights are darker and more dangerous. Underground floors are dark except where the map or a torch lights them.

Trees give wood. Stone, coal, iron, diamond, sapphire and ruby need a good enough pickaxe. Pickaxes, swords, armour, arrows and torches are made from these materials, most of them beside a crafting table and some beside a furnace as well. Saplings come from grass, grow into plants when placed, and can be eaten once ripe. Chests hold loot. Books teach spells. Potions come in six colours, and what each colour does differs from game to game. Gems enchant a sword, a bow or armour at an enchantment table. Reaching a new floor earns experience, which raises dexterity, strength or intelligence.

Passive creatures can be eaten. Melee monsters chase and hit the player. Ranged monsters keep their distance and shoot. Each floor has its own species. Creatures appear over time and wander off when left far behind.

The reward of a turn reflects what the player achieved for the first time in that turn and how their health changed.

## Actions

Each turn takes one action. `ninefloors.ACTIONS` maps these names to their IDs.

| Group | Actions |
|---|---|
| Moving | `wait`, `left`, `right`, `up`, `down`, `descend`, `ascend` |
| Using the tile ahead | `interact` |
| Placing | `place_stone`, `place_table`, `place_furnace`, `place_plant`, `place_torch` |
| Making | `make_wood_pickaxe`, `make_stone_pickaxe`, `make_iron_pickaxe`, `make_diamond_pickaxe`, `make_wood_sword`, `make_stone_sword`, `make_iron_sword`, `make_diamond_sword`, `make_iron_armour`, `make_diamond_armour`, `make_arrow`, `make_torch` |
| Fighting at range | `shoot_arrow`, `cast_fireball`, `cast_iceball` |
| Recovering | `sleep`, `rest` |
| Potions and books | `drink_potion_red`, `drink_potion_green`, `drink_potion_blue`, `drink_potion_pink`, `drink_potion_cyan`, `drink_potion_yellow`, `read_book` |
| Enchanting | `enchant_sword`, `enchant_bow`, `enchant_armour` |
| Growing | `level_up_dexterity`, `level_up_strength`, `level_up_intelligence` |

## The picture

A frame is 208 pixels high and 176 wide. The top 144 rows show 9 by 11 tiles around the player at 16 pixels a tile. The bottom 64 rows show the player's vitals and belongings. The sprites in `/opt/ninefloors/art` are 16 by 16. The lower panel draws them at 12 by 12 and its digits at 6 by 6, both scaled with nearest-neighbour sampling.

## Chance

The game holds no random state. Every turn is given 52 rolls, each at least 0 and below 1, and uses them for whatever chance that turn involves: where creatures move, what appears, what a chest holds. The same level, actions and rolls always give the same game.

## Level files

A level is a complete position: a JSON object with the keys below. Every key is required. Positions are `[row, column]` from the top left, both from 0 to 47.

| Key | Value |
|---|---|
| `floor` | The floor the player is on, 0 (surface) to 8 (graveyard). |
| `clock` | Turns played so far. |
| `player` | An object, described below. |
| `inventory` | Counts of `wood`, `stone`, `coal`, `iron`, `diamond`, `sapling`, `arrows`, `torches`, `ruby`, `sapphire`, `books`; tiers of `pickaxe` and `sword` (0 none, then wood, stone, iron, diamond); `bow` (0 or 1); `armour`, four pieces each 0 (none), 1 (iron) or 2 (diamond); and `potions`, an object with a count for each of `red`, `green`, `blue`, `pink`, `cyan`, `yellow`. |
| `potion_effects` | Six different numbers from 0 to 5: the effect of each colour, in the order above. |
| `boss` | `hits`, the times the necromancer has been struck, and `wave_timer`, the turns left in the current wave. |
| `achievements` | Names from `ninefloors.ACHIEVEMENTS` already earned. |
| `plants` | Up to 10 growing plants on the surface, each `{"position", "age"}` or `null` for an unused slot. |
| `floors` | Exactly nine floors, surface first. |

The `player` object holds `position`; `facing` (`left`, `right`, `up` or `down`); `health` (a number); `food`, `drink`, `energy`, `mana`, `xp`, `dexterity`, `strength` and `intelligence` (whole numbers); `sleeping` and `resting` (true or false); the internal counters `hunger`, `thirst`, `fatigue`, `recover` and `mana_recover` (numbers); `spells`, a list drawn from `fireball` and `iceball`; and `sword_enchantment`, `bow_enchantment` and the four `armour_enchantments`, each `none`, `fire` or `ice`.

Each floor holds:

| Key | Value |
|---|---|
| `tiles` | 48 strings of 48 symbols. `ninefloors.TILES` names each symbol. |
| `items` | A list of `{"position", "item"}`, with `item` one of `torch`, `ladder_down`, `ladder_up`. |
| `light` | 48 rows of 48 numbers from 0 (dark) to 1 (lit). |
| `ladder_down`, `ladder_up` | Where the player arrives on this floor when coming from the floor above (`ladder_up`) or from the floor below (`ladder_down`). |
| `chest_opened` | Whether a chest has been opened on this floor. |
| `kills` | Monsters killed on this floor. |
| `creatures` | An object with lists `passive` (up to 3), `melee` (up to 3) and `ranged` (up to 2). Each entry is `{"species", "position", "health", "cooldown"}` or `null` for an unused slot. `ninefloors.SPECIES` names the species of each kind. |
| `projectiles` | An object with lists `player` and `creature`, up to 3 each. Each entry is `{"type", "position", "direction"}` or `null`. `direction` is a `[row, column]` step and `ninefloors.PROJECTILES` names the types. |

Slots matter: creatures and projectiles keep their place in these lists while they live.
