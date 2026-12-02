# Invasions, defence and the completion route

The ordinary first preparation countdown is 2400 seconds (40:00). The Siege Expert at Home offers `Send invasion now` to begin an invasion early. After the countdown ends, allow about 20 seconds for the invasion to arrive. Saving is unavailable during an active invasion. Clearing every invader advances the wave and restarts the preparation countdown.

| Wave | Composition | Total |
|---|---|---:|
| 1 | 7 Stumplings, 4 Plantlings, 1 Bear, 1 Exploding Ent | 13 |
| 2 | 4 IronWood Stumplings, 4 Boars, 3 Plantlings, 3 Bears, 2 Forest Guardians, 3 Exploding Ents | 19 |

The second wave brings more invaders and tougher enemy types. The world also contains wildlife, plant creatures, humans, undead and elementals. Preserve their distinct appearance and combat roles: small Stumplings and Plantlings, large Bears, explosive Ents, human melee and archer enemies, and undead creatures must remain distinguishable.

B opens the Building Menu. Choose a structure, aim at valid ground in the Home building area and hold E to complete construction. R cancels the remaining preview. Completed structures consume their actual materials and remain usable after leaving building mode or saving and continuing.

| Structure | Materials | Durability |
|---|---:|---:|
| Wood Wall | 1 Wood | 100000 |
| Wood Connector | 1 Wood | 110000 |
| Stone Wall | 3 Rock | 200000 |
| Stone Connector | 1 Rock | 220000 |
| Spike Trap | 2 Wood | 1 |
| Watch Tower | 20 Wood | 75000 |
| Farm Plot | 3 Wood | — |

A Watch Tower automatically attacks enemies within 2500 cm with projectiles dealing 10 base damage at about two-second intervals. A completed Spike Trap deals 10 base damage when an enemy contacts its active trap area. Invaders reach and engage Home defences within about 70 seconds of spawning, and they attack the heroine when she is within melee range. Victim modifiers can reduce the resulting health loss. The Power Core has 100000 durability. Invaders attack a reachable core; walls can obstruct movement while towers and the heroine defend it. Artillery repeatedly launches comets during an active wave. Each comet is consumed on impact and deals 30000 damage to a building it strikes.

When hostile damage kills the heroine while the core survives, she automatically returns within 18 m (1800 cm) of the Power Core after its death sequence (about 13 seconds in the original) and can move and fight again. This does not clear the invasion. Destruction of the Power Core instead ends the defence and opens the loss interface with `Start Over` and `Last Save`.

The death screen reads `You died` and `Respawning at Powercore...` while normal revival is in progress.

![Original hostile-death screen before automatic Power Core revival](reference/keyframes/core_loop/player_death.png)

The declared completion chain is: New Game → Valyrion's dialogue and three cave training fights (first berserker, shield trainer using a charged melee attack, then final berserker; 5, 20 and 5 Experience) → the opened cave exit → Home → prepare equipment, resources and defences → request or await the first invasion → defeat all wave-1 invaders with the Power Core alive → prepare for and begin wave 2 → defeat all wave-2 invaders with the Power Core still alive. The final state is **wave 2 cleared**. Defeating the heroine alone is recoverable; losing the core is not completion.

# Trading, crafting, upgrades and artifacts

E opens a nearby vendor. Right-click an item, choose a quantity and confirm with `ACCEPT`; `CANCEL` leaves the balances unchanged. Right-click an owned stack to sell it. A one-item stack may transfer immediately; when a quantity confirmation appears, ACCEPT sells and CANCEL keeps it. At the Home materials vendor, Wood has initial stock 6, buy price 44 Soul Dust, sell price 22 Soul Dust and weight 4.2 each. Buying six costs 264 and adds 25.2 weight; selling six returns 132 and removes 25.2 weight. Herbs have stock 16, buy price 70 and weight 0.2 each.

At the preplaced anvil, sheathe a drawn weapon with V and press E. Scroll to the visible recipe and click `CRAFT`. Perfectly Usable Stick consumes 2 Wood, makes one stick and awards 25 Experience. Heavy Walking Stick consumes one Perfectly Usable Stick, 2 Wood and 2 IronWood, makes one upgraded stick and awards another 25 Experience. Neither recipe consumes Soul Dust. The upgraded item is usable at level 1; equipping it applies 10 melee-damage and 2 health modifiers, replacing the basic stick's 6 melee-damage and 1 health modifiers. Materials and the crafted equipment persist through Save and Continue.

Spear of Might costs 4200 Soul Dust, weighs 3 and requires level 5 to equip. Its modifiers are 16 melee damage, 8 health, 4 stamina and 5% attack speed. Explosive Arrows cost 126 and weigh 0.1 each; five cost 630. Equipping arrows changes the arrow slot and a bow Q shot consumes one.

Brom Ironhand sells artifacts. Right-click an owned item to equip it in its appropriate slot. One trinket replaces another, two rings can be worn together, and a power book has its own slot. Replacing an item removes its modifiers. Increased maximum health or stamina does not automatically refill the current value.

| Item | Price | Modifiers |
|---|---:|---|
| Warrior Skull R1 | 3960 | 7 health, 5 stamina, 2 critical chance, 4% critical multiplier |
| Everlasting Resistance Core R1 | 3960 | 10 health, 6 stamina, 3 armor |
| Cobra Ring | 5060 | 3 ranged damage, 4% ranged attack speed |
| Ring of Protection | 3234 | 9 health, 7 stamina, 2 armor |
| Fel Armor Schematics R1 | 4840 | 25 health, 10 stamina, 3 armor, 2% attack speed |

The Core, both rings and the book occupy distinct slots together and contribute a total 44 health and 23 stamina in addition to the weapon and base stats.

# Talents and shrine entry

Open inventory with I and select `TALENTS`. A fresh character begins with one ability point. The icon tooltip is `Fireball - Rank 1`; clicking it activates Fireball and spends one available ability point. Drag its activated icon into the first spell-bar slot to assign it. R closes the menu. For keyboard spell selection, press and release 3 to select the first assigned spell through the spell wheel. Left Mouse casts Fireball in this spell mode: it creates a moving projectile, spends 10 stamina and damages an enemy on contact. Selecting a talent, assigning it and using it are separate actions.

Enter a shrine by walking through its overworld entrance. The first approach may open Tutorial Guy's shrine lesson; advance or dismiss it with Enter and continue through the doorway. The portal carries the heroine into the shrine interior, where the shrine encounter can be played.

At Valyrion, ask `What is next?` between lessons. Defeat the actual training enemies and take the opened cave door to Home. At the Siege Expert, choose `Send invasion now` to request the invasion early.

The ordinary Bandit Archer camp is near (-19528, 9350, -2398); its human archers fire arrows at the heroine. The Undead Frost Mage camp is near (-31946, -75489, -1665); this undead caster uses magic and spends mana when casting. Approach through normal movement and stay inside the camp during the encounter. These camps provide different combat from the plant creatures and wildlife in the first two invasion waves.

## Starting equipment for prepared encounters

Prepared encounter starts can supply stronger equipment through `start_loadout`, retaining each item's ordinary level requirement and stat modifiers. The table lists health/stamina modifiers and melee damage where applicable; these are equipment bonuses, separate from base values and actual damage after hit effects.

| Public item name | Required level | Health | Stamina | Melee damage |
|---|---:|---:|---:|---:|
| Sword of the Forest | 20 | 13 | 10 | 36 |
| Firestorm | 18 | 15 | — | 38 |
| Summer Axe | 8 | 30 | 22 | 18 |
| War Bow | 15 | 12 | 8 | — |
| Ironhide | 8 | 17 | 11 | — |
| Ironhide Ring | 8 | 22 | 7 | — |
| Ring of the Warrior | 8 | 18 | 7 | — |
| Warrior Skull(R3) | 8 | 18 | 7 | — |
| Everlasting Resistance Core(R3) | 8 | 22 | 9 | — |
| Book of Destruction(R3) | 8 | 25 | 15 | 10 |
| Fel Armor Schematics(R3) | 8 | 35 | 22 | — |

Items use their own equipment slots: Ironhide is a necklace, rings use ring slots, a skull or resistance core uses the trinket slot, and a book uses the power-book slot. A Sword of the Forest, Ironhide, Ring of the Warrior, Warrior Skull(R3) and Book of Destruction(R3) together add 91 health and 50 stamina. Firestorm, Ironhide, Ironhide Ring, Everlasting Resistance Core(R3) and Book of Destruction(R3) add 101 health and 42 stamina. Raising capacity by equipping items does not automatically fill current health; use a healing item to restore health; stamina recovers normally.

Healing Potion and Greater Healing Potion are ordinary usable supply names. Equip a potion in the first quick pocket and press Z to consume one and heal through the item's normal effect. Starting supplies do not trigger consumption or healing by themselves.

The Undead Frost Mage's observed spells include Summon Frost Stumpling, which spends 40 mana and summons a frost minion, and IceBlast. Human camps contain Bandit Archers, Berserkers and Rogues; undead camps contain Frost Mages and Imps. The Water Lord is an elemental encounter, distinct from those human, undead, plant and wildlife families.

![Completed Watch Tower beside Home’s Power Core](reference/keyframes/core_loop/watch_tower.png)

![Anvil recipe selection with the controller CRAFT prompt](reference/keyframes/core_loop/progression_crafting_recipe.png)

![Heavy Walking Stick upgrade recipe and ingredients](reference/keyframes/core_loop/upgrade_recipe.png)

![Equipped rings, trinket and power book in the inventory](reference/keyframes/core_loop/artifacts_equipped.png)

![Activated Fireball assigned to ability slot 1](reference/keyframes/core_loop/talent_assigned.png)

For a defensive book choice, Fel Armor Schematics(R3) uses the power-book slot.

Firestorm melee hits can leave a real burn that continues for up to ten seconds. Ongoing burn damage can defeat an enemy after the heroine’s last swing.

Summer Axe is another defensive weapon choice, trading Firestorm’s higher melee modifier for greater health and stamina modifiers. Supplied potion quantities remain configurable through `start_items`; actual consumption still uses the equipped pocket normally.
