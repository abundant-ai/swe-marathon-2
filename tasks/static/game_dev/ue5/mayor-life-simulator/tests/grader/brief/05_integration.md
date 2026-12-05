# 5. Integration and polish

The last milestone brings the whole game together. Nothing new is added beyond what milestones 1–4 describe; play now spans
longer sessions that cross systems.

## Cross-system play (one wallet)
- Money from one system pays for another in the same session: e.g. start with `start_money` 6600, buy the gun-shop property (−5000),
  then buy the taxi (−1499): the wallet ends at **101** and the HUD shows it.
- Ownership persists for the rest of the session: once bought, the taxi stays at the stand and the shop barrier stays gone.

## Playable from start to finish
- The game must be playable in sequence as a **new game** with keyboard and mouse only, **without any scenario values**: the city map
  opened with no save starts a new game (wallet 450, `Day:1`, 9:00, mission 1, nothing owned). From there, in this order: at the
  real-estate sign the purchase dialog appears and **Yes** is refused with 450 (wallet unchanged, nothing owned); the player walks home
  through the apartment street door into the rooftop apartment (mission 1 done, mission 2 starts), presses **H** to open the guide
  (mission 3 starts), leaves the apartment through its door (E at the door trigger inside the apartment brings the player back to the
  street, contract/locations.md), walks to the fish stall, buys 2 Crab and the rod there (wallet −26, mission 4 starts), catches a
  fish on the pier and sells it at the stall (the wallet rises by the TOTAL PRICE shown), walks home and sleeps in the bed from 21:00
  through to **Day 2** at **9:00**.
- The mission chain continues from there in the same way: once the wallet holds 1500 or more while mission 4 is active, mission 5
  "Buy a Taxi" starts, and buying the taxi at the kiosk computer completes it (04_city_life.md, "Missions"). This part is also played
  from a new game, with a wallet start value just above 1500 (`start_money`) so that the purchases at the stall leave just under 1500
  and one sale completes mission 4.

## Autosave
- The original saves the game state (wallet, ownership, clothes, shop status, ...) automatically every ~5 s while in the city, with
  Unreal's SaveGame system (save files in the project's `Saved/SaveGames/` folder); the first save is written within ~10 s of the city
  loading.
- **Restoring the autosave**: whenever `/Game/CityStreets/Maps/CityStreets3` is opened and a save exists, the city restores it about
  **3 s after the map loads**, whether the map was opened directly or through **CONTINUE** in the main menu (01_foundation.md): the
  saved wallet and what the player owns come back: the taxi (parked at the taxi stand
  again, `taxi_owned` 1, about 10 s after load), the gun-shop property (`shop_owned` 1, barrier gone), the fishing rod (`rod_owned` 1)
  and the mission progress (`mission`). With no save the city starts a new game (wallet 450, `Day:1`, 9:00, mission 1, nothing owned).
  Scenario overrides, when given, are applied after the restore and win over the saved values (contract/scenario.md).

## Presentation and stability
- The screenshots in `reference/keyframes/` (listed in `reference/keyframes/index.md`) show the original game at the places and
  moments this brief describes: the main menu and PLAY sub-menu, the player character, the HUD stack top right and the controls
  panel, the city streets with traffic and pedestrians, the kiosk computer and its taxi app, the taxi at its stand and the taxi HUD
  while driving, the real-estate sign and purchase dialog, the gun shop front and interior, the rooftop apartment and the sleep
  screen, the fish stall and its panel. Your game's screens and scenes at the same places are expected to match these reference
  screenshots in content and presentation quality (comparable elements, layout, detail, materials, lighting and readability); the
  exact art assets, fonts and colours may differ. They must be real rendered scenes with the HUD.
- No crash, hang or error output during play; the game keeps a playable frame rate: on an NVIDIA A10G at 1280x720, 95% of frames over a session of play take at most 400 ms of real time.
- HUD, dialog, toast and panel texts use a font size of at least 10.
