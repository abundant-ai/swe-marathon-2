# 6. Home economy: trade, build, farm and equip

Home is a place to prepare for invasions. Materials acquired through harvesting and trade are real inventory items: they can be spent on completed buildings and recipes, and the results persist through Save and Continue. Menus and placement previews alone do not complete these actions.

## Wood and trade

The harvestable tree near (7050,37369,-3947) requires facing its trunk and **holding E for about 3 seconds**. Its whole stock is 3 Wood; the harvest awards 35 Experience and 12.6 carried weight, shows Wood/x3 and the experience pickup, and visibly cuts/falls. A depleted tree yields nothing more until it becomes harvestable again. Other variants retain their own values. Enter dismisses the first-harvest Tutorial Guy lesson.

At the materials vendor near (2237,32049,-3853), E opens the vendor window. Right-click an item, choose a quantity and click ACCEPT to buy. Right-click an owned item and confirm to sell it. Stock, inventory and Soul Dust change consistently. The initial Wood stock is 6: one Wood costs 44 Soul Dust to buy, sells for 22 and weighs 4.2. Buying 6 costs 264; selling 6 gives 132. Herbs cost 70 each and weigh 0.2; the initial stock is 16. Stock is finite. A rejected or cancelled transaction transfers nothing.

## Completed buildings

B opens building selection. Select a buildable, aim at valid ground within the Power Core building area and hold E to complete it. Holding E continuously completes a placement within 2.6 seconds; completing a placement never depends on adding up several shorter holds. R cancels a placement preview. Completed construction consumes materials and leaves a usable structure after leaving building mode. A preview does not consume its recipe. Insufficient materials refuse construction. Clear landscape can support walls; an invalid obstructed position is not a valid placement.

| Building | Wood cost |
|---|---:|
| Wood Wall |1|
| Wood Connector |1|
| Spike Trap |2|
| Watch Tower |20|
| Farm Plot |3|

A completed Watch Tower has 75000 durability, targets enemies within 2500cm and fires projectiles at about 2 second intervals. Its projectiles deal 10 damage. Enemy attacks can damage it. The Power Core has 100000 durability. Invaders prefer a reachable core; a free-standing wall is not inherently a decoy. Walls can obstruct routes, while towers and the heroine defend the core. Artillery comets deal 30000 building damage per impact. If the heroine dies while the core lives, she respawns at it; destruction of the core instead leads to the loss interface described earlier.

Saving preserves completed structures and the actual remaining resources. Continue preserves the played countdown as well; it does not grant a fresh preparation period.

## Farming

A completed Farm Plot costs 3 Wood. Face it and press E. Dismiss the first farming lesson with Enter, then E on the empty plot opens the crop selector. Choose Herbs: planting consumes 1 Water Crystal upfront, not a separate herb seed. The plot begins with 100 water. The original crop rows have 0 water drain, so this cycle does not require repeated watering.

Herbs mature after about 60 seconds. Press E on the mature plot to harvest directly; no separate Harvest button is required. It gives 1 Herb and 30 Experience, resets the planted/readiness state and leaves the plot available for another crop. E while the crop is unfinished does not harvest it. Inventory items and the plot remain real game state through Save and Continue. See the farming reference sequence: empty selector, planted crop, mature crop, harvest and the resulting Resources inventory.

## Crafting at the preplaced anvil

The preplaced anvil near (32067,-41041,-3229) can be used independently of purchasing a new-station unlock. Sheathe the weapon with V if drawn; E opens its Weapons/Artifacts crafting window. Scroll the recipe list to the visible Perfectly Usable Stick recipe, select it and click CRAFT. It consumes 2 Wood, creates 1 stick in inventory and awards 25 Experience. Repeating the recipe consumes another 2 Wood and creates another stick; it does not consume Soul Dust. The selected recipe's requirements and available materials must agree with the craft result (reference `core_loop/craft_recipe.png` and `core_loop/craft_result.png`).

## Upgrading a weapon

At the preplaced anvil, select Heavy Walking Stick. Its recipe consumes 1 Perfectly Usable Stick, 2 Wood and 2 IronWood and creates 1 Heavy Walking Stick. Starting with 4 Wood and 2 IronWood, first craft the stick for 2 Wood, then upgrade it with the remaining materials. The crafted input is consumed, not duplicated. Equip the upgraded weapon through inventory; its item modifiers are 10 melee damage and 2 health, replacing the starting stick's 6 melee damage and 1 health. The upgrade is available at level 1 and awards 25 Experience, following the normal leveling rules.

## Purchased equipment

The mixed weapons vendor near (-34974,53124,-2550) sells Spear of Might for 4200 Soul Dust. It weighs 3 and requires level 5. Equipping at level 1 is refused. At level 5, equipping moves it into the melee equipment slot, returns the previous stick to inventory and changes the visible weapon. The item modifiers are 16 melee damage, 8 health, 4 stamina and 5% attack speed; these are modifiers, distinct from base stat values. Keep the equipment panel and actual equipped data consistent.

Explosive Arrows cost 126 each and weigh 0.1. Buying 5 costs 630 and adds 0.5 weight. Equipping them changes the actual arrow slot; Q fires and consumes one arrow. Saving/Continue preserves purchased and equipped items.

These systems complement the existing tutorial, combat, talents, progression and world requirements. The game objective is to prepare Home and survive invasions with a living Power Core; the completion objective ends after wave 2 is cleared.

## Trinkets, rings and power books

Brom Ironhand near the preplaced anvil sells equippable artifacts. Items occupy their actual equipment slot: one trinket replaces the previous trinket, while two rings can be worn together and a power book occupies its own slot. Buying moves an item into inventory; equipping applies its item modifiers and updates the equipment panel. Replacing an item removes its modifiers. Raising maximum health or stamina does not automatically refill the current value.

| Item | Buy price | Item modifiers |
|---|---:|---|
| Everlasting Resistance Core R1 |3960|10 health, 6 stamina, 3 armor|
| Cobra Ring |5060|3 ranged damage, 4% ranged attack speed|
| Ring of Protection |3234|9 health, 7 stamina, 2 armor|
| Fel Armor Schematics R1 |4840|25 health, 10 stamina, 3 armor, 2% attack speed|

These four items can occupy their distinct slots together. Their combined health/stamina modifiers are 44/23; base stats and the equipped weapon's modifiers remain separate. Effective maximum values are the base plus the currently equipped modifiers. Save and Continue preserve the actual items and equipment state.


The mixed weapons supplier at the declared site carries the WeaponVendor observer role. E opens its VENDOR shop. Discover weapons through their visible item tooltip; right-click Spear of Might to buy it, accepting a quantity quote if one is presented. In the carried inventory, right-click its tooltip-discovered icon to equip it. The physical equipped weapon carries EquippedWeapon and remains attached while the character moves. Required read-only numeric reports are vendor_open (shop open), souldust (wallet), inventory_weight, spear_of_might_carried (positive carried stack quantity), equipment_health_bonus and equipment_stamina_bonus (current equipment modifiers, distinct from current health and stamina). Spear of Might contributes 8 health and 4 stamina. The bounded supplier scenario may start with 6000 SoulDust and level 5 at the declared public supplier site; it grants no items, equipment, ability points, or allocated stats. All purchases and equipment changes still require ordinary input. For bounded menu recovery also report w_loading (loading overlay open), w_tutorial_popup (tutorial popup open), and w_inventory (inventory menu open), each 1 when open and 0 when closed. Existing load_finished and in_combat reports retain their documented meanings.



## Ordinary farming cycle

Build a Farm Plot for 3 Wood using B, choose Farm Plot, hold E at a valid ground placement, then R to cancel the preview. The completed plot is visible and usable. E at an empty plot opens a crop selector; dismiss an initial tutorial with Enter and interact again when necessary. Herbs is one visible crop choice, costing 1 WaterCrystal. The initially prepared bed can look nearly bare. Over 60 seconds it reaches mature flowering Herbs. E at maturity harvests 1 Herbs and 30 XP, leaves the bed empty and displays a readable Herbs resource pickup receipt. The plot can be planted again.

Farm Plots and Spike Traps do not block the heroine: she can walk onto and stand on them. Semantic FarmPlot denotes only completed usable plots. The keys farm_built,farm_planted,farm_growth,farm_ready and farm_selector_open reflect its actual lifecycle and visible crop selector; wood_count,water_crystal_count and herb_count reflect carried resource quantities. placement_valid and build_mode reflect native construction state. The Home well/resource site is approximately (11314,28674,-3947) and the Home safe building area approximately (9374.56,32017.06,-3855); these are navigation anchors, while actual ground placement still follows valid-placement feedback. The ordinary vendor purchase, Spike Trap placement and farming activities can each begin independently at the declared Home safe building site. A prepared placement start may carry 6 Wood; a prepared farming start may carry 3 Wood and 1 WaterCrystal. These are unequipped carried materials, not completed structures or crops. Placement, planting, growth and harvest still require normal play. No activity depends on the material trader or another activity having succeeded.
