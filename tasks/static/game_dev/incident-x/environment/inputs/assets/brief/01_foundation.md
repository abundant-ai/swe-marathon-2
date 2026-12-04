# 1. Foundation: boot flow, main menu, player, camera, mission HUD, pause

## Boot
- The project boots into `/Game/Maps/Intro` (keep `GameDefaultMap`). The original intro plays a studio logo movie,
  which cannot play on Linux, so its screen stays black (a black screen, or your own logo, is fine).
  After **12 seconds** the game opens the main menu level `/Game/ProMainMenuV3_Blue/Levels/LVL_MainMenu`. Any key skips the intro,
  but only once the 12 s have passed (so in practice the intro always lasts ~12 s).
- Main menu (keyframe `menu`): the INCIDENT X logo top-left, the hero character on the right, sparks; two tabs **PLAY** and **SETTINGS**.
  The PLAY tab lists **CONTINUE**, **NEW GAME**, **SELECT CHAPTER**; **QUIT** bottom-left; the legal line
  `Incident X is a trademark of Hammerbuck Games...` at the bottom. Buttons are clicked with the mouse (UMG text exactly as written, upper case).
  - **NEW GAME**: fades out, plays the chapter-1 cutscene (black screen with the text **Press any key to skip**; the original takes 30–60 s of game time
    before the map opens), then opens `/Game/Maps/Map_01`. Map_01 must be loaded within 90 s of the click.
  - **CONTINUE**: see 05_integration.md (save slot `data`). While no save game exists it is disabled: clicking it does nothing and the menu stays.
  - **SELECT CHAPTER**: chapter list opening `Map_01`, `Map2` … `Map8` directly (milestone 5).
  - **QUIT**: dialog titled **REQUEST** with the text **Are you sure to quit the game?** and confirm / cancel buttons; confirm quits.
  - **SETTINGS**: General, Controls, Input, Video, Audio and Credits pages.

## Player
- GameMode on every campaign map: your own; the player pawn is the armored soldier (original: a helmeted cyber-soldier on a
  mannequin skeleton; build or approximate it, e.g. from the engine's template mannequin and its animations, with separately attached
  weapon meshes), holding the SMG (slot 3 equipped at spawn; slot 1 revolver, slot 2 automatic rifle).
- Spawns at the map's spawn point (contract/locations.md). Third-person follow camera behind the right shoulder.
- Walk with W/A/S/D (~380 units/s), sprint with Left Shift, jump with Space (the soldier leaves the ground and rises about 1 m:
  apex 60–150 cm above the take-off height), crouch with Left Ctrl (while crouched it moves at roughly half walking speed, at most
  250 units/s; toggle or hold); locomotion is animated (no T-pose, no sliding).
- **Health 2000** (max 2000). Report `health` / `health_max`.

## Mission HUD (every campaign map)
- About 4 s after the map starts, the quest panel appears top-left (keyframe `hud`): the mission **title**, the two objectives (with
  check boxes) and the mission **timer** in the format `MM : SS''` (two digits, space-colon-space, two apostrophes), e.g. `19 : 55''`.
- The timer counts down by one every second (game time; it stops while paused). Map_01 starts at **20 : 00''** (other maps:
  MISSIONS in 03/04). Report `mission_title`, `mission_time_left` (seconds) and `level`.
- Map_01 title / objectives: **It Comes…** / **Engage The Kaiju** / **Secure the Extraction Point** (the title ends with the single
  ellipsis character U+2026).
- The quest panel fades out about 5 s after spawn and is then fully invisible (not merely dimmed); pressing Tab at any time on a
  campaign map re-shows it, fully visible with the current title, objectives and timer, for about 1.5 s.

## Pause
- Escape (or P) pauses the game (timer and enemies freeze, mouse cursor shown) and shows the pause menu with **RESUME**,
  **SETTINGS**, **MAP OVERVIEW**, **EXIT** (keyframe `pause`). RESUME closes the menu and EXIT leaves to the main menu.
- While paused the whole game is frozen: the mission timer does not change and no character moves — enemies, allied soldiers,
  civilians, flying turrets and the kaiju all stand still until the game is resumed.

## Environment
- Map_01 is a rainy, dusky cyberpunk downtown (rain particles, wet roads and ambient
  traffic in the original; build or approximate them). Civilians walk the streets (milestone 2).
