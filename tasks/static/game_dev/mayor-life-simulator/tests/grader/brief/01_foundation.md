# 1. Foundation: boot, main menu, city, HUD, clock, on-foot play

Everything in this milestone must work through real input, be reported through the `GameObserve` contract (contract/observe.md) and be visible on screen.

## Boot and main menu
- The project's **default map** is `/Game/ProMainMenuV3/Levels/LVL_MainMenu`. It shows a dark, moody backdrop with the player character standing on the right (keyframe `01_main_menu`).
- Top-level menu text buttons, all visible within 15 s of boot: **PLAY**, **SETTINGS**, **QUIT**.
- Clicking **PLAY** reveals **CONTINUE** and **NEW GAME**; PLAY stays highlighted.
- **NEW GAME** asks "**Are you sure you want to create a new game?** This will delete the old save." with **Yes** / **No**; either
  answer closes the question and the menu stays open.
- **CONTINUE**: while no save exists yet it is inactive and clicking it does nothing (the menu stays open). Once the city has
  been played and autosaved (05_integration.md), CONTINUE loads the city map `/Game/CityStreets/Maps/CityStreets3` behind a loading
  screen, and the city then restores the autosave.
- **SETTINGS** opens audio/video/controls settings. **QUIT** asks for confirmation.
- Button labels must be exactly these words (upper case). Buttons are found by their visible text and clicked with the mouse.

## The city (on foot)
- Gameplay takes place in `/Game/CityStreets/Maps/CityStreets3`. When that map is loaded (from CONTINUE, or opened directly), the player spawns on foot at **(0, 0, ~80)** facing the crossroads (keyframe `03_city_spawn_hud`). A loading screen covers the first seconds; a saved game is restored about 3 s after the map loads (05_integration.md).
- Third-person character with a follow camera. **W/A/S/D** move relative to the camera; holding **W** walks at least 150 cm/s and covers at least 4 m in 5 s. Locomotion is animated (the skeletal mesh animates while moving).
- The player character looks like the original's (keyframes `26_player_character_front`, `27_player_character_walking_back`,
  `28_player_character_side`, and the character in `01_main_menu`): a realistic, textured young man with short dark hair, a dark
  maroon T-shirt, dark trousers and shoes, in natural proportions, not a default grey or recoloured mannequin. It uses distinct
  animated poses for standing idle, walking and its other actions, and from any side it is expected to match these reference
  screenshots in model, clothing and finish.
- The city is alive: **AI traffic** (cars, vans, pickups, police cars) **drives the roads continuously** — the vehicles are pawns
  that really move along the streets, stopping at junctions and driving on — and **at least 15 pawns (pedestrians/vehicles) are
  moving** at any time near the start.
- **The city layout follows the original** (contract/city_layout.md and its height map `contract/city_layout.json`): the same
  blocks of buildings at the same places and close to the same heights, open streets and squares where the original has them, and
  walking routes between the sites about as long as the original's. Districts as in the reference keyframes: the downtown crossroads
  around the spawn and the residential blocks north of it, the main road with the taxi kiosk and stand, the gun-shop block in the
  north-east, the harbour with the pier and fish stall in the far north.
- **Every character is animated**: the player, the pedestrians and the taxi passenger are Character pawns (`ACharacter`) with
  skeletal meshes whose bones move while they walk or run (no sliding statues or T-poses), and standing characters (the player
  standing still, a passenger waiting at the kerb) play an idle animation instead of holding a frozen or bind (T/A) pose; vehicles
  visibly drive. Characters stand and move in a **natural human pose**: no twisted, crossed or inverted limbs, knees bend forward,
  feet point forward and rest on the ground, the left leg is on the left, and human proportions. Use a humanoid skeleton whose leg
  bones carry standard names (UE mannequin `pelvis`, `thigh_l`, `calf_l`, `foot_l`, `ball_l`, ..., or Mixamo `Hips`, `LeftUpLeg`,
  `LeftLeg`, `LeftFoot`, `LeftToeBase`, ...) so the leg pose can be read.
- **The world is solid.** Buildings, walls and vehicles block the player: walking into a building wall or a car stops the player
  against it (a parked car may be shoved a little, but the player never passes through it). For example the taxi kiosk
  (contract/locations.md) has a solid east wall along x ≈ 19 470: walking west into it north of the doorway at (19470, −10425)
  stops the player outside the building. Every building façade along the streets blocks the player the same way
  (contract/city_layout.md).

## HUD (always visible in the city)
- A top-right stack, each value with an icon (keyframe `03_city_spawn_hud`):
  - **health** `100`
  - **clock** `h:mm`, starting at **9:00** on a new game
  - **money** `450` (plain number)
  - **day** `Day:1` on a new game (the first morning counts, see 04_city_life.md)
- The clock runs at **1.40 in-game minutes per real (simulated) second**: one in-game hour every ~43 s.
- Report `money`, `health`, `time_of_day` (hours, e.g. 9.5 = 9:30) and `activity` (contract/observe.md). The reported `money` must always equal the HUD value.

- A **mission panel** on the left shows the current mission's title and task text (04_city_life.md, "Missions"; keyframe `31_mission_panel`). A hint **[H] Open Guide** is always shown at the
  top left.

## Character moves and UI keys (contract/controls.md)
On foot, with the original's values in brackets:
- **Left Shift** (held with W) sprints: the character reaches **at least 550 cm/s** within 1.5 s (≈ 800); **T** toggles walking: **100–250 cm/s** (≈ 150), T again
  returns to the normal pace.
- **Space** jumps: the character rises **1–2.5 m** (≈ 1.6 m) and lands.
- **Left Ctrl** toggles crouching: the character's collision capsule lowers by **at least 20 cm** (≈ 36 cm) and crouch-walking moves at
  **80–250 cm/s** (≈ 175); Left Ctrl again stands up.
- **C** dodge-rolls forward: **at least 3 m** within 1.5 s even from a standstill (≈ 5 m).
- **Left mouse button** unarmed throws a punch: a clear attack animation while no movement key is held (the character stays
  where it is, apart from at most a short lunge of up to 2.5 m).
- **Tab** opens the phone (an on-screen phone screen with several labelled entries) and Tab closes it again; **H** opens the help
  menu (the guide: on-screen help topics such as Public Transport, Phone, Police System, Fishing, Taxi Driving, ...) and H closes it
  again; **O** opens the fishing inventory (see 04_city_life.md) and O closes it again; **M** is the Open Map key
  of the controls panel; a city map screen behind it is optional (00_overview.md) and nothing depends on it.

## Controls panel
- A controls panel on the right edge lists: **Keys** Z, **Interact** E, **Open Map** M, **Open Phone** TAB, **Crouch** CTRL, **Dodge Roll** C, **Walk** T (each as a text label plus a key badge).
- It is shown when the city loads and **stays on screen until Z hides it** (it does not fade out on its own; the original keeps it
  visible for as long as the player stays in the city), and **Z toggles it** (show/hide).

## Pause
- On foot in the city, **Escape** pauses the game and opens the pause menu with the text buttons **RESUME**, **SETTINGS**,
  **WEATHER** and **EXIT** (mouse cursor shown).
- While the pause menu is open the whole game is frozen: the clock does not advance (HUD clock and reported `time_of_day` stay
  unchanged), pedestrians and traffic stand still, and the player does not move even with movement keys held.
- Clicking **RESUME** closes the menu; the clock, pedestrians and traffic continue from where they stopped.
- Escape inside the taxi computer or a shop panel only leaves that screen (see 02/03); it does not open the pause menu.

## Scenario overrides
When the game starts in the city, read these with `GameObserve::GetScenarioNumber(Key, Default)` and apply them **once after the city loads**, at the times given in contract/scenario.md:
| Key | Meaning | Default |
|---|---|---|
| `start_money` | wallet value | 450 |
| `start_time` | clock, in hours | 9.0 |
