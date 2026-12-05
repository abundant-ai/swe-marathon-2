# Controls contract (keyboard + mouse)

The game is played with exactly these keys and mouse clicks, delivered through the player controller
(`PlayerController::InputKey`, the same path `ue-playtest` input traces use). Legacy action/axis mappings or Enhanced Input both work. Support the controller bindings explicitly declared for workshop interaction and recipe navigation. Full gamepad support elsewhere is optional.
The project starts with no input mappings: set up your own bindings for the keys below.

## Title screen and menus
| Input | Action |
|---|---|
| any key (including **Enter**) | leave the title screen ("Press any key to continue") and show the main menu |
| Left mouse click on a button's text | activate it (`New Game`, `Options`, `Exit`, `Yes`, `No`, `Resume Game`, ...) |
| Escape | close the open menu / go back |

## On foot
| Key | Action |
|---|---|
| W / A / S / D | Move, relative to the camera |
| Mouse | Orbit the third-person camera (control rotation) |
| Space | Jump; pressed again while airborne (at least 0.2 s after leaving the ground): open / close the **glider** |
| Left Shift | hold while moving: sprint; tap: **dodge roll** (costs stamina) |
| Left Ctrl | Toggle crouch |
| Caps Lock | Toggle walk / run |
| E | Interact with what is in front of you: talk to an NPC, harvest a resource node, use a signpost, open a chest |
| Enter | Advance dialogue lines; dismiss tutorial pop-ups |
| V | Draw / sheathe the weapon (enter / leave combat stance) |
| 1 / 2 | 1: draw / select the melee weapon (spear); 2: switch to / draw the bow |
| Left Mouse | Attack (weapon drawn) |
| Tab | Toggle lock-on to the nearest enemy (the heroine and camera keep facing the target, also while strafing around it; attacks are aimed at it) |
| Right Mouse (held) | with the melee weapon drawn: parry (a short parry motion; report `combat_state` = 7 while parrying); with the bow drawn: aim (the heroine raises and draws the bow while held); release ends it |
| I | Open / close the inventory window (tabs INVENTORY, TALENTS, MAP, QUESTS, TECH TREE) |
| M | Open / close the world map (inventory window, MAP tab) |
| J | Open / close the quest (bounty) journal (inventory window, QUESTS tab) |
| B | Open / close the building menu |
| P | Quick save |
| Escape | Pause menu; Escape again resumes |

The `ue-playtest` navmesh autopilot (`goto` trace steps) aims the camera with the control rotation and holds W (plus A/D and Space to get unstuck);
your character must therefore move relative to the control rotation, like the original.

## Home preparation and abilities

- R closes vendor, inventory and talent windows; during construction it cancels the preview.
- Right-click an item to open its purchase/sale confirmation, or to equip a carried item in inventory. ACCEPT confirms the quoted transaction.
- In TALENTS, click Fireball rank 1 to spend its point and drag the unlocked icon into the first ability-bar slot. After assignment, press and release 3 to select the first spell; Left Mouse casts it.

- An alternative assignment flow uses the selected talent focus, controller X (`Gamepad_FaceButton_Left`) and controller A (`Gamepad_FaceButton_Bottom`). These identify controller buttons. Keyboard 3 selects the first assigned spell afterward.

- Z uses the item equipped in the first quick pocket. A supplied potion must be equipped before this key can consume it and apply its normal healing effect.

- Controller D-pad Left (`Gamepad_DPad_Left`) selects controller input mode without loading a save, changing items or performing a gameplay action.

- At a usable crafting station, E or controller A (`Gamepad_FaceButton_Bottom`) opens the station with weapons stowed.

- The crafting recipe list supports controller D-pad Down (`Gamepad_DPad_Down`): advance focus, scroll the focused recipe into view and select it. Controller A (`Gamepad_FaceButton_Bottom`) activates CRAFT for the focused recipe without moving the pointer. The established pointer recipe selection, scrolling and CRAFT button remain supported.

- Holding Left Mouse performs a charged melee attack, as used against Valyrion’s shield trainer. A full charge is reached within about 2 seconds of holding.

- In melee combat, Q activates the heroine’s whirlwind attack. It lasts about 5 seconds, striking nearby enemies about every 0.5 seconds, with a 20-second cooldown. The bow Q arrow action retains its equipment-dependent meaning.

## Item names and hold times

- Item names are readable on-screen text. Hovering any menu, shop, building-menu or inventory item icon shows, within about 1 second, a tooltip whose title (its first line) is the item's exact name, drawn as a UMG text widget (a native Slate tooltip alone, SetToolTipText, is not on-screen UMG text). Where an entry shows its exact name as visible text, clicking that text selects the item.
- A menu page whose items are identified by their tooltips shows at most about 60 item cells.
- Construction: one continuous hold of E completes a placement within 2.6 seconds; completing a placement never depends on adding up several shorter holds.
- Charged melee: holding Left Mouse reaches a full charged attack within about 2 seconds.

The numeric `combat_state` report is `0` while combat controls are neutral and ready for an ordinary weapon action; `7` denotes the parry state. `combat_type: 1` identifies melee weapon mode. These values describe the actual current action state.
