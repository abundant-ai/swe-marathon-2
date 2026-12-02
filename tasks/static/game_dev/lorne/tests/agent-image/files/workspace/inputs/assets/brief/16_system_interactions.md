# Additional system interaction requirements

These requirements supplement the numbered gameplay pages and contracts.

<!-- Additional requirements retained from 00_overview.md -->

## Home defence and encounters

The full release also includes `06_home_economy.md`, `07_invasions_and_progression.md` and `10_bosses.md`. The played completion objective is wave 2 cleared with the Power Core alive. Boss arenas and the five playable shrine interiors are declared in `contract/bosses.md`.

<!-- Additional requirements retained from 04_progression.md -->

A fresh New Game begins with 1 ability point. Fireball rank 1 costs 1 point. Open I, select TALENTS, discover the visible Fireball - Rank1 tooltip and click its icon to activate it. Assign it by dragging the icon to the visible ability-bar label 1. Keep a genuine mouse assignment path available. Optional controller support may focus the selected ability and use X (Gamepad_FaceButton_Left) followed by A (Gamepad_FaceButton_Bottom) for assignment; this is an alternative to mouse input. Close the menu with R; press and release 3 to select the first assigned spell, then LMB casts it. Each genuine Fireball creates an AbilityProjectile actor and spends 10 stamina; casting remains repeatable after recovery. Required numeric reports are ability_points, talents_unlocked (count), talents_assigned (count), combat_type (3 for spellbook) and stamina. These reports corroborate actual UI and projectile events. No point, assignment, spell or item grants may substitute for activation and casting. Enter dismisses tutorial popups.

<!-- Additional requirements retained from 05_integration.md -->

# Material trading

The Home region has a material trader tagged `MaterialVendor` near the declared Home material-trader site (2237,32049,-3853 cm); the actor class and menu layout may vary. Keep balances, stack quantities and quote numbers in readable separate text fields: plain decimal numbers without thousands grouping, with their labels beside them. The shop uses the visible header `VENDOR INVENTORY`, separate numeric stack-quantity fields, and a quantity confirmation with `Weight`, `Value`, `ACCEPT` and `CANCEL`. A player can approach and press E to trade, inspect item tooltips, right-click Wood, choose a quantity in the buy dialog and press ACCEPT. The dialog initially selects the full available stack. Home stock initially has six Wood, at 44 Soul Dust and 4.2 inventory weight each. The standard new-game starter loadout weighs 6.7 before bought materials. The initial Wood stack has total weight 25.2 and costs 264 Soul Dust. Selling Wood returns 22 Soul Dust each, so the owned six-Wood stack has sell value 132. Canceling a sell quote keeps the items and currency. The buy operation transfers the actual quantity into the player inventory, debits the corresponding Soul Dust and changes vendor stock; closing/reopening the menu preserves that transaction.

The standard optional scenario keys remain outside a fresh-start completion run: Home start position, `start_souldust=2000` and `wave_seconds=1800`. No material, completed structure or damage is granted. Report current `souldust` and `inventory_weight`, and set `vendor_open` to 1 while the shop is open and 0 after it closes. Your implementation may lay out trading/building menus freely; item names/tooltips and visible confirmation labels are discoverable text, not prescribed icon coordinates.


# Player construction

B opens the `Building Menu`. The existing Home safe point (9374.56,32017.06,-3800 cm) has accessible terrain for construction. The Spike Trap entry exposes the visible tooltip label `Spike Trap` when hovered. Select that entry (the selected prompt reads `Build Spike Trap`), aim its preview at valid terrain and hold E to finish construction; R cancels a preview. A Spike Trap consumes two actual Wood. A valid preview is distinct from a completed structure. Completed player construction carries `LornePlayerBuilt`, and carry `Building` on both previews and structures. Completed, visible Spike Traps with positive durability also carry `SpikeTrap`; previews do not. `LornePlayerBuilt` applies only after completion or restoration of a genuinely saved completed structure. A completed building has positive native durability; canceling a preview cannot create a completed building or consume its full material cost. Keep the reported balances and building state synchronized with the visible inventory and actual actors.

A reconstruction may choose its world/menu layout; keep at least one navigable valid building site in the Home region. Ground placement may use native mouse axes and actual placement-valid feedback. No original icon-grid or fixed placement route is part of this contract.


Report `building_mode` and `placement_valid` from actual build mode and preview validity. Report `spike_built` as 0 for a preview and 1 once a completed Spike Trap exists.



## Farming interaction contract

Use ordinary movement, including S to step backward, and real menu/key input. B opens construction; the Farm Plot/FarmPlot entry identifies the farming bed. Hold E at valid placement, R cancels the remaining preview, E interacts with the completed plot, Enter dismisses an initial Tutorial Guy lesson, and P writes the ordinary game save. Continue loads the current build's own game-written checkpoint. Herbs is the crop-selector label.

FarmPlot identifies a completed, visible, usable plot; previews are excluded. WaterCrystalNode identifies an available Water Crystal resource node; depleted nodes are excluded. An ordinary node provides 5 Water Crystals and 30 XP. Existing Base,Building,Enemy,WoodNode roles are unchanged. Completed player structures carry Building and the compatibility role LornePlayerBuilt; that role alone is not proof that a structure was newly constructed.

Report actual semantic values: farm_built is 1 for a completed plot; farm_planted is 1 after a crop is planted; farm_growth is its growth progress; farm_ready is 1 when mature; farm_selector_open is 1 while the visible crop selector is open. wood_count,water_crystal_count and herb_count are actual carried quantities; xp is current experience. build_mode describes active construction and placement_valid its real valid-placement state. load_finished is 1 once the loaded world is ready for input; loading_open is 1 while blocking loading UI is visible. A visible Loading screen must close before ordinary play. These names do not require any original class, property, SaveGame schema, component or item identifier.
