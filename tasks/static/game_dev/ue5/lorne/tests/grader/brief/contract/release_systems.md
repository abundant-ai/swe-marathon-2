# Home equipment and ability observations

The following semantic tags and numeric observations describe actual gameplay state, in addition to `observe.md`. Report numeric values when gameplay begins and whenever they change. Inventory quantities count carried unequipped items; equipment bonuses represent currently equipped modifiers rather than current health or stamina.

| Tag | Meaning | Site (cm) |
|---|---|---|
| `ArtifactVendor` | Brom Ironhand's artifact supplier | (32492, -40589, -3141) |
| `AbilityProjectile` | A real cast ability projectile while it exists | Follows its actual moving projectile |

| Numeric key | Meaning |
|---|---|
| `resistance_core_carried` | Carried unequipped Everlasting Resistance Core R1 quantity |
| `equipment_health_bonus` | Total equipped-item bonus to maximum health |
| `equipment_stamina_bonus` | Total equipped-item bonus to maximum stamina |
| `vendor_open` | 1 while a vendor window is open, otherwise 0 |
| `talents_unlocked` | Count of actually unlocked talents |
| `talents_assigned` | Count of talents actually assigned to the ability bar |
| `combat_type` | Current weapon mode; 3 selects the spellbook |

Fireball rank 1 costs one ability point. The real activation changes `ability_points` and `talents_unlocked`; actual assignment changes `talents_assigned`. Selecting the first assigned spell by pressing and releasing 3 changes weapon mode. Left Mouse casts the projectile and spends 10 stamina. Its collision causes actual enemy damage. Hit damage can vary with hit location. The projectile is a moving world object with contact and lifetime, rather than only an updated number.

Brom's Everlasting Resistance Core R1 costs 3960 Soul Dust and occupies the Trinket slot, adding 10 maximum health, 6 maximum stamina and 3 armor. Open a vendor with E while weapons are stowed. I opens inventory; R closes inventory or vendor windows. Right-click and ACCEPT buy an item; right-click a carried item equips it. Equipment bonuses stay applied after the window closes and the heroine moves.

A nearby supplier start site is (32325, -40589, -3060), yaw 0. The field training arrival site is (34221, -34742, -3300), yaw 90; a hostile Plantling near (34221, -32242, -3446) carries `Enemy`. Optional position, level and Soul Dust values establish starting prerequisites. They do not purchase, equip, unlock, assign, cast or damage anything.

## Tutorial and revival

The actual heroine carries `Player`. Valyrion in the starting cave carries `TutorialValyrion` and `NPC`. Defeated tutorial enemies are destroyed or lose the living `Enemy` tag; living enemies retain it. The three lessons award 5, 20 and 5 Experience and open the cave's onward route through played dialogue and combat. `wave_active` is 1 when an invasion has been requested or is in progress and 0 after it clears.

Continue reporting actual `health` through death, including zero or negative health, and the positive health restored by revival. `Base` identifies the living completed Power Core, with its real `core_durability`. Hostile damage identifies the actual `Enemy` attacker. Death and revival are visible character actions, and walking responds after revival.

## Defences

`WatchTower`, `SpikeTrap` and `WoodWall` identify completed usable defences; construction previews do not carry those completed roles. `Building` is carried by both previews and completed buildings, as in the construction contract. `DefenceProjectile` identifies an actual projectile fired by a defence, `Invader` an invasion attacker, and `Arty` an artillery comet. Damage retains its real structure, projectile or enemy source and changes actual victim health or durability.

Report `tower_built`, `spike_built` and `wall_built` as 1 when the corresponding completed usable structure exists, otherwise 0. `building_mode` describes actual building mode, `placement_valid` describes the current valid preview feedback, and `wave_active` describes actual invasion state. Existing `build_mode` retains its construction-state meaning.

## Workshop

The existing usable anvil carries `Forge`. Opening the station starts on Weapons, with controller focus in that recipe list. Its arrival site is (32217, -41041, -3060), next to the anvil near (32067, -41042, -3229). The usable interaction point is about 75 cm above its root. Face it with a stowed weapon and press E or controller confirm/A (`Gamepad_FaceButton_Bottom`). Support both interaction bindings. R closes the station.

| Key | Type | Meaning |
|---|---|---|
| `craft_open` | number | 1 while the usable crafting window is open, otherwise 0 |
| `wood_count` | number | Actual carried Wood quantity |
| `ironwood_count` | number | Actual carried IronWood quantity |
| `basic_stick_carried` | number | Actual carried unequipped Perfectly Usable Stick quantity |
| `heavy_stick_carried` | number | Actual carried unequipped Heavy Walking Stick quantity |
| `selected_recipe` | string | Selected output item's name, rather than the hovered recipe |

The basic stick may be labeled `Perfectly Usable Stick` or `Perfectly Useable Stick` in the carried inventory. Recipe layout and order are free; the recipe list can scroll. CRAFT consumes the selected recipe's real inputs, creates its output and grants the stated experience.

For menu recovery, `w_inventory`, `w_loading` and `w_tutorial_popup` are 1 while the corresponding window or overlay is actually visible and 0 otherwise.

The first spell can also be assigned through the controller-key route: focus the selected Fireball icon, use `Gamepad_FaceButton_Left` (controller X) to open assignment, then `Gamepad_FaceButton_Bottom` (controller A) for the default first ability slot. These are controller button names, separate from keyboard letters. Support either this assignment flow or the mouse drag flow; pressing and releasing keyboard 3 then selects the assigned first spell and Left Mouse casts it.

## Enemy families and spellcasting

| Semantic tag | Family or role |
|---|---|
| `Stumpling` | Small Stumpling |
| `IronWoodStumpling` | IronWood Stumpling |
| `Plantling` | Plantling |
| `Bear` | Bear |
| `Boar` | Boar |
| `ForestGuardian` | Forest Guardian |
| `ExplodingEnt` | Exploding Ent |
| `RangedEnemy` | Ranged attacker, including the Bandit Archer |
| `MageEnemy` | Spellcaster, including the Undead Frost Mage |
| `EnemyProjectile` | Actual hostile arrow fired by a ranged attacker |

These family and attack roles supplement `Enemy`; invasion attackers also carry `Invader`. The Bandit Archer camp is near (-19528, 9350, -2398). The Undead Frost Mage camp is near (-31946, -75489, -1665). Walk into a camp to encounter its guardians and remain in the area while fighting.

Report `mage_mana` from the actual mage's current mana when one is present, and `mage_casting` as 1 while that mage is actually casting and 0 otherwise. Emit `mage_cast_started` when that mage actually begins casting, `mage_mana_spent` when its actual casting consumes mana, and `player_damaged` when actual hostile damage lowers the heroine's health. These events accompany the enacted animation, projectile or effect and real damage, rather than replacing them.

## Equipment lookup labels

The Core rank-1 item's public inventory lookup name is `Everlasting Resistance Core(R1)`; its display title can include spacing around the rank. It requires level 1. A start such as `{"start_items":{"Everlasting Resistance Core(R1)":1}}` adds one unequipped Core and applies no equipment bonus until the player actually equips it. `inventory_open` is 1 while the carried inventory window is open and 0 otherwise.

For `selected_recipe`, the canonical selected-item values are `Perfectly Useable Stick` and `Heavy walking Stick`. Display typography may use normal title capitalization and the spelling “Usable”. The report identifies the selected recipe rather than the hovered icon.

The Home Siege Expert at the Guard site (8434, 30556, -3859) carries `SiegeExpert` and `NPC`. The three cave lesson opponents carry `TutorialOpponent` and `Enemy`, distinguishing them from ordinary enemies outside the cave.

The crafting list supports focused D-pad Down (`Gamepad_DPad_Down`) navigation and controller A (`Gamepad_FaceButton_Bottom`) confirmation to CRAFT. Focus scrolls the selected recipe into view. Keep the visible ingredient/output preview and selected_recipe synchronized with focus and with ordinary pointer selection.

A Wood Wall is identifiable by the visible `Wood Wall` title and its ordinary wooden-wall tooltip; the original description is “A wall made from wood. Easy to make but can’t take as much damage”. The corresponding Wood Gate is a different structure with a different recipe.
