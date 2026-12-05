# 1. Foundation: boot, menus, the heroine, the starting cave, HUD, pause

## Boot and title (`/Game/Systems/StartScreen/StartScreenLevel`)
- The game boots into `StartScreenLevel` (keep it as `GameDefaultMap`). First a **title screen**: the LORNE logo over a blue sky
  backdrop with the text **`Press any key to continue`** (keyframe `title`).
- Any key (including **Enter**) shows the **main menu** within ~2 s.

## Main menu
- Backdrop: a night forest camp built in `StartScreenLevel` (campfire, the heroine standing in the clearing; keyframe `menu`).
- Buttons, right-aligned: **`New Game`**, **`Options`**, **`Exit`**; **`Credits`** bottom-left; a version label bottom-right.
- **`Continue`** is shown above New Game **only when a save exists** (milestone 2 adds saving; milestone 5 covers Continue).
- **New Game** starts a fresh game in `/Game/Maps/PersistentLevel`. If a save exists, it first asks
  **`Are you Sure?`** / `Starting a new game will overwrite previous savefiles, continue?` with **`Yes`** / **`No`**; Yes deletes the
  save and starts the new game, No returns to the menu.
- **Options** opens a settings window (graphics/controls/audio/UI tabs, Back). **Exit** quits.
- All buttons are clicked with the mouse (a click at the centre of the button's visible text must activate it).

## New game: the heroine in the starting cave
- `PersistentLevel` opens directly after New Game (no loading map). The player pawn spawns at the PlayerStart in the **starting cave**
  (contract/locations.md): a round stone hall with green glowing runes and a sealed round door (keyframes `spawn_hud`, `cave`).
- The heroine is a third-person character with a follow camera behind and above the shoulder, rendered as an animated **skeletal mesh**.
  Her look should match the reference keyframes (`char_front`, `char_side`, `char_drawn`, `spawn_hud`): a slim female ranger with blue hair
  tied up, layered blue armour with brown leather straps and plates, a spear and a bow carried on her back. Her weapon sits in her hands
  when drawn and her spear and bow sit on her back otherwise, as in the reference keyframes: never floating, rotated against the hand or
  clipping through the body. No character asset is provided: build or approximate her yourself (e.g. starting from the engine's
  template mannequin and its animations, re-shaped, re-coloured and dressed, with separately attached spear/bow meshes). She needs idle,
  walk/run cycles (arms and legs swing with speed), jump/fall/land, crouch and roll animation; feet and arms must animate with speed
  (no sliding or T-pose); standing still she plays an idle cycle in a natural pose (feet on the ground below the hips, knees not bent backwards, toes forward).
- **Loading:** in the original, World Partition streams around the player (streaming is optional in your build). Until ground is under the player the character is held in place
  (no falling); a `Loading...` label shows for the first seconds. Control is available ~15 s after the world opens.
- **Locomotion:** run at **400 cm/s** by default (W; measured on flat ground, 360-440 cm/s), walk with Caps Lock toggle (walking is well below the run speed: about 170 cm/s in the original, 100-250 cm/s; Caps Lock again
  returns to running), crouch toggle
  (Left Ctrl; standing again with Left Ctrl), jump (Space, ~110 cm high: the original's apex is 105-130 cm), gravity scale 1.2, air
  control. Movement is relative to the camera.
- Starting stats: **health 60** (max 60), **stamina 35** (max 35), mana 50, **level 1**, **0 experience**, **0 Souldust**,
  world tier 1. Health/stamina regenerate (stamina +1 per 0.05 s after a 2 s pause following any stamina spend).
- **Characters are solid.** The heroine collides with characters: she cannot walk through Valyrion, the Guard near Home
  (contract/locations.md), other NPCs or enemies — walking straight at one of them stops her against him (capsule against capsule).

## HUD (always visible in gameplay)
- Bottom-left: **`LEVEL`** with the level number; the arrow count (`x15` `Ranger Arrows`); pocket slots `Z` and `X` showing `Empty Slot`.
- Bottom-centre: the health bar with its text `current / max` (e.g. `60 / 60`); the hotbar with slots `1` (spear), `2` (bow),
  `3` (empty) and `Q` (quickfire).
- Top-right: the **invasion timer** `Wave 1 in:` with a countdown `mm:ss` starting at **40:00** and decreasing by one every second of
  game time (the first wave timer is 2400 s), a stamina bar, and **`World Tier: 1`**.
- The HUD numbers equal the reported state (`health`, `level`, `world_tier`, `wave_number`).

## Pause menu
- **Escape** pauses the game and shows the pause menu: **`Game Paused`**, **`Resume Game`**, **`Save`**, **`Options`**,
  **`Exit`**, **`Unstuck tool`**, **`Start Over`** (keyframe `pause`). While paused, world time stops: the invasion countdown
  (`Wave 1 in:` `mm:ss`) stands still, characters (enemies, NPCs, animals) stand still and the heroine does not move, even with movement keys held.
  Escape again (or Resume Game) unpauses and closes it, and the countdown continues from where it stopped.
- Report `paused` = 1 while paused.

## State reporting (milestone 1 keys)
Report `health`, `stamina`, `level`, `xp`, `souldust`, `world_tier`, `wave_number`, `paused`, `in_air`, `crouched` (contract/observe.md),
and honor the `start_x/start_y/start_z/start_yaw` scenario (contract/scenario.md) — later milestones' play starts there too.
