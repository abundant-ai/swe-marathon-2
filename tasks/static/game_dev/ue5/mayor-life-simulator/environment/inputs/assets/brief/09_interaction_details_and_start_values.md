# Interaction details, timing bounds and start values

This page adds details to `06_mayor_progression.md`, `07_council.md`, `08_campaign_and_subsystems.md` and the contracts. It removes nothing from them. All times are gameplay seconds; the game runs at a fixed 30 frames per second. Distances are horizontal, in Unreal centimetres, measured from the tagged actor's location.

## Interface controls

Clickable controls in the described menus, panels, the phone and the stores are UMG `Button` widgets. Their visible labels are UMG text widgets.

The phone home screen shows its apps as icons. Each icon is a button or image widget. An app's name, for example **Bank**, appears as a text label only while the pointer hovers over that icon. The label is not shown before the hover, and it appears within 0.2 s of the pointer arriving. A left click on the hovered icon opens the app. Controls inside the Bank app (**Send Money**, **Receiver:**, **Amount:**, **Sent**, **BACK**) are clicked by their visible labels, as described in `08_campaign_and_subsystems.md`.

**RUN FOR OFFICE** is the only clickable button whose centre lies in the bottom-right viewport region x = 0.60–1.00, y = 0.65–1.00 while the rival candidate panel is open. Do not centre any other button (for example a close or back control, a portrait card or the **YOUR CANDIDACY** card) in that region.

Each of the six clothing-store outfit photos is its own clickable button. While the store is open, no two clickable buttons have their centres in the same cell of a grid that divides the viewport into 32 columns and 8 rows (40 × 90 px cells at 1280 × 720). Clicking the first photo selects outfit 1 and clicking the second selects outfit 2.

## Weapons and combat

Left mouse fires the equipped firearm from the hip. Holding right mouse aims but is not needed to fire. Shots go toward the screen-centre aim point. The automatic rifle damages a hostile at 30 m or less. On the original, Krojin rifle hits landed at distances from about 3 m to about 30.5 m.

A kill is credited to the player when there was left-mouse input in the 5 s before the kill and the player's own damage reached the hostile. A hostile that drops its live role on death loses that role within 4 s of the lethal damage. Alternatively, it exposes a numeric `Health` of 0 or less before it is destroyed.

The Hangar encounter has no time limit shorter than 20 gameplay minutes for its six hostiles. On the original, successful fights took about 4–12.5 minutes (239–737 s). The Krojin encounter allows 7 gameplay minutes (420 s) for its eight hostiles. On the original it took 46–72 s.

In the warehouse scene (`/Game/suikast/HangarMap1`), a player who stays at the scene start remains undetected (`player_detected` 0) for at least 5 s after the instruction panel closes. On the original, no run was detected within 5.7 s of the panel closing. The earliest detection came about 6.7 s after it (about 22.7 s after the scene loaded).

In Suikast the scripted sequence completes within 30 s of the scoped shot. On the original it completes about 12 s after the shot.

## Reach and interaction distances

The housing agent's E interaction works anywhere within 2 m of the `HousingAgent` actor on its walkable approach. A desk or counter in front of the agent must leave walkable floor within that distance.

Place `ResidenceEntrance` on the apartment door trigger itself. Keep walkable floor within 40 cm of it, and accept E anywhere within 60 cm of it. This matches the declared trigger of radius ~70 at (276, 4616, 58).

Furniture pickup works when the player stands within 1.5 m of the `MovableFurniture` actor and points at it. Keep walkable apartment floor within 1.5 m of each movable item. On the original, the movable item is about 3.5 m straight ahead (+Y) of the declared apartment start (−800, 12600, 6200).

Put the `ShopProductSlot` tag on the shelf slot actor itself, with its origin at the slot. Do not put it on a floor approach point, because the product transfer is aimed at that actor's origin. After a left-mouse transfer, the shelf count increases within 5 s.

## Exits, results and charges

In the council (rejection and approval), the wedding and the quiz, a single E press is accepted as soon as the result is shown. Do not wait for a later prompt. E is pressed once, without waiting for **You can press E to exit**, at these times:

| Activity | When E is pressed | Original behaviour |
|---|---|---|
| Council rejection | 0.5 s after the rejection text appears | The exit prompt is already visible from the menu onward. E returns to the city about 1.5 s later. |
| Council approval | 4 s after the factory becomes active (`factory_bread_active` 1) | The factory activates about 8 s after the approval text. E returns to the city about 1.5 s later. |
| Wedding | 2 s after the marriage declaration (`wedding_completed` 1) | The declaration and exit prompt appear together. E returns to the city about 1.5 s later. |
| Quiz | 5 s after the winning answer is clicked | The result and exit prompt appear within 0.5 s of the answer. E returns to the city about 0.5 s later. |

The council approval makes two separate $800,000 charges. The first is made no later than 0.5 s after the approval text appears. The second comes at least 1 s after the first, when the factory becomes active. On the original they are about 7.5–8 s apart.

Pressing E while the gun-shop computer desktop is open leaves the computer: `computer_open` returns to 0 within 5 s. Pressing E while the password note is open closes it: `password_note_open` returns to 0 within 5 s.

Once mission 6 is active and the wallet reaches $2,500, mission 7 becomes active within 20 s and its title **Purchase the Gun Store** is shown. On the original this takes about 8 s. After every mission change, an autosave is written within 10 s. On the original the first save after mission 7 came about 7.5 s later.

After the quiz panel opens (`quiz_open` 1), the question and its four answer buttons appear within 30 s.

## Scenes and appearance

The Krojin encounter in the city bridge area takes place on a wooden pier.

The showroom's displayed sports car on the lit turntable is teal. `ShowroomBlack` and "black-car showroom" are only the name of the showroom interaction, not the colour of the displayed car.

## Start values used by the separate chapters and activities

Unless a row says otherwise, each activity starts with no saved game and opens its map directly, not through the main menu. Values are applied as described in `contract/scenario.md`. Coordinates are (x, y, z) followed by yaw. Keys that a row does not list are absent and change nothing.

| Activity | Start map | Start values |
|---|---|---|
| Capital gate, below the threshold | CityStreets3 | `start_mg1` 0, `start_mg6` 1, `start_money` 2499, `start_shop_owned` 0, `start_time` 10 |
| Capital gate, at the threshold | CityStreets3 | `start_mg1` 0, `start_mg6` 1, `start_money` 2500, `start_shop_owned` 0, `start_time` 10 |
| Capital and gun-shop property | CityStreets3 | `start_mg1` 0, `start_mg6` 1, `start_money` 10000, `start_shop_owned` 0, `start_time` 10 |
| Gun-shop computer and password note | CityStreets3 | Continues an earlier save: continues the autosave written by the capital and gun-shop property activity (expected: $5,000, gun shop owned, mission 8). Position-only override `start_x` 27300, `start_y` 37000, `start_z` 150, `start_yaw` 0. |
| Progression restore | Main menu | Continues an earlier save: no scenario values. Starts at the main menu with the autosave written by the computer and note activity (expected: mission 10, $5,000, gun shop owned). PLAY, then CONTINUE. |
| Council rejection | `/Game/OperaHouse/Maps/Meclis` | `start_money` 10000000. The institutions are not opened. |
| Council approval | `/Game/OperaHouse/Maps/Meclis` | `start_money` 10000000, `start_institution_park` 1, `start_institution_parking` 1 |
| Hangar (Malvera) | CityStreets3 | `start_mission` 10, `start_gang_unlocked_1` 1, `start_weapon_pistol` 1, `start_weapon_rifle` 1, `start_weapon_shotgun` 1, `start_player_health` 100000, `start_item_slot3_ammo` 1000, `start_time` 12, (−41708, −1882, 95), yaw 90 |
| Krojin | CityStreets3 | `start_mission` 10, `start_gang_unlocked_4` 1, `start_weapon_pistol` 1, `start_weapon_rifle` 1, `start_weapon_shotgun` 1, `start_item_rifle_ammo` 300, `start_player_health` 20000, `start_time` 12, (−20000, 52000, 200), yaw −90 |
| Club (LaverdaCrusa) | CityStreets3 | `start_mission` 10, `start_gang_unlocked_2` 1, `start_weapon_pistol` 1, `start_weapon_rifle` 1, `start_weapon_shotgun` 1, `start_item_rifle_ammo` 600, `start_player_health` 100000, `start_time` 12, (−27336, 37375, 91), yaw 90 |
| Park (Bloodrica) | CityStreets3 | `start_mission` 10, `start_gang_unlocked_3` 1, `start_weapon_pistol` 1, `start_weapon_rifle` 1, `start_weapon_shotgun` 1, `start_item_rifle_ammo` 600, `start_player_health` 100000, `start_time` 12, (12202, 30436, 91), yaw 0 |
| Mission 11 candidate board | CityStreets3 | `start_mission` 11, `start_elected_mayor` 0, `start_gang_won_1`–`start_gang_won_4` 1, `start_time` 10, (22250, 3267, 100), yaw 180 |
| Suikast | `/Game/suikast/Suikast` | `start_mission` 12, `start_shop_owned` 1, `start_money` 10000, `start_weapon_pistol` 1, `start_weapon_rifle` 1, `start_weapon_sniper` 1, `start_item_sniper_ammo` 100, `start_gang_won_1`–`start_gang_won_4` 1 |
| Warehouse | `/Game/suikast/HangarMap1` | `start_mission` 12, `start_shop_owned` 1, `start_money` 10000, `start_weapon_pistol` 1, `start_weapon_rifle` 1, `start_weapon_sniper` 1, `start_item_pistol_ammo` 200, `start_item_rifle_ammo` 600, `start_item_sniper_ammo` 100, `start_player_health` 20000, `start_gang_won_1`–`start_gang_won_4` 1, `start_assassination_done_1` 1, `start_assassination_done_2` 0, `start_assassination_done_3` 0, `start_assassination_done_4` 0, `start_equipped_weapon_slot` 3, `start_weapon_controls_enabled` 1 |
| Townhouse | `/Game/suikast/suikastepistein` | As the warehouse, except `start_assassination_done_2` 1 |
| Candidacy and election | CityStreets3 | `start_mission` 13, `start_elected_mayor` 0, `start_assassination_done_1`–`start_assassination_done_4` 1, `start_time` 10, (22250, 3267, 100), yaw 180 |
| Mayor's laptop | CityStreets3 | `start_mission` 14, `start_elected_mayor` 1, `start_time` 10, (−13150, 23250, 600), yaw 114 |
| Gun-shop shelving | CityStreets3 | `start_mission` 10, `start_money` 99000, `start_shop_owned` 1, `start_stock_grenade` 10, `start_carried_grenade` 10, `start_daylight` 1, `start_time` 11, (29306, 35000, 100), yaw −90 |
| Gun-shop service | CityStreets3 | `start_mission` 10, `start_money` 99000, `start_shop_owned` 1, `start_stock_grenade` 10, `start_shelf_grenade` 1, `start_cashier_owned` 1, `start_daylight` 1, `start_time` 11, (29127, 36100, 100), yaw 90. The customer spawn keys are not supplied. |
| Furniture pickup | CityStreets3 | `start_residence_owned` 1, (−800, 12600, 6200), yaw 90 |
| Police response | CityStreets3 | `start_mission` 10, `start_money` 30000, `start_taxi` 1, `start_weapon_pistol` 1, `start_weapon_rifle` 1, `start_weapon_shotgun` 1, `start_equipped_weapon_slot` 2, `start_weapon_controls_enabled` 1, `start_item_rifle_ammo` 100, `start_time` 10, (20800, −10711, 150), yaw 0 |
| Showroom | CityStreets3 | `start_money` 1000000, (11447, 17780, 120), yaw 124 |
| Clothing | CityStreets3 | (9070, 39120, 140), yaw 90 |
| Phone Bank | CityStreets3 | `start_money` 1000, `start_bank_authenticated` 1. No position override, so the player uses the normal city spawn. |
| Housing | CityStreets3 | `start_money` 1000000, (−418, 2180, 100), yaw 90 |
| Painting | CityStreets3 | (−6597, 17627, 140), yaw 140 |
| Court | `/Game/OperaHouse/Maps/Meclis1` | `start_money` 150000, `start_elected_mayor` 1, `start_invited_court` 1 |
| Wedding | `/Game/OperaHouse/Maps/nikahsalonu` | `start_elected_mayor` 1, `start_invited_wedding` 1 |
| Quiz | `/Game/Nimikko_NewsStudio/Scenes/News_Studio` | `start_money` 1000 |

The meaning of each key is given in `contract/scenario.md`. `start_time` is the clock in hours (10 = 10:00, 11 = 11:00, 12 = 12:00). `start_equipped_weapon_slot` 2 equips the owned rifle, and 3 equips the slot-3 weapon (the sniper in the warehouse and townhouse). None of these values performs an activity's played action or result.
