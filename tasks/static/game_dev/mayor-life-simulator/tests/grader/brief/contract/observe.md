# State reporting contract (GameObserve)

The project contains the read-only plugin **GameObserve**. Your game must report its state through it whenever a value changes, from Blueprint or C++:

- `ReportNumber(Key, Value)`: numeric state
- `ReportString(Key, Value)`: text state
- `ReportEvent(Name, PayloadJson)`: optional, for your own debugging

Reporting is necessary but **not sufficient**. Your game is also observed independently (the pawn the player controls and what it
possesses, vehicles and other pawns and their movement, actors carrying the tags below, collisions, actors spawned and destroyed,
navigation paths on the city's navmesh, attached actors, on-screen text, animation, audio, save files) and reported values must agree
with what is visible and physically true. A value must be shown or enacted, not only reported.

The plugin is read-only: do not modify it.

## Keys
| Key | Type | Meaning | Milestone |
|---|---|---|---|
| `money` | number | Wallet balance in dollars (same number as the HUD) | 1 |
| `day` | number | Current in-game day (the number in the HUD `Day:N`) | 1 |
| `time_of_day` | number | In-game clock in hours, 0–24 (HUD `h:mm`; 9.5 = 9:30) | 1 |
| `health` | number | Player health, 0–100 (HUD) | 1 |
| `taxi_owned` | number | 1 once the player owns the taxi, else 0 | 2 |
| `in_vehicle` | number | 1 while the player is inside a vehicle (driving it), else 0 | 2 |
| `fuel` | number | Taxi fuel, 0–1 (1 = full) | 2 |
| `taxi_passengers` | number | Passengers waiting for pickup (0 or 1) | 2 |
| `taxi_on_duty` | number | 1 while a passenger is aboard the taxi, else 0 | 2 |
| `taxi_fare` | number | Fare of the current ride in dollars (0 when none) | 2 |
| `shop_owned` | number | 1 once the player owns the gun-shop property, else 0 | 3 |
| `shop_open` | number | 1 while the gun shop is open for customers, else 0 | 3 |
| `rod_owned` | number | 1 once the player has bought a fishing rod, else 0 | 4 |
| `rod_equipped` | number | 1 while the fishing rod is in the player's hands, else 0 | 4 |
| `fish_count` | number | Fish currently in the fishing inventory | 4 |
| `bait_worm`, `bait_crab`, `bait_mussel`, `bait_sardine`, `bait_squid`, `bait_small_lure`, `bait_large_lure`, `bait_red_bait`, `bait_galjoen` | number | Baits of that kind owned (the count shown in Bait Selection) | 4 |
| `fish_state` | number | 0 no line out, 1 line in the water (waiting), 2 a fish bites, 3 a fish is hooked (reel minigame) | 4 |
| `line_state` | number | while a fish is hooked: 1 slack, 2 tension; else 0 | 4 |
| `qte_key` | number | the key prompt shown in the reel minigame: 1 = Q, 2 = E, 0 = none | 4 |
| `mission` | number | number of the active mission (1-5 as in 04_city_life.md; 1 on a new game) | 4 |

Report each key at least once after the city loads, and again every time it changes.

## Actor tags
Give these actors the Unreal actor tag (AActor `Tags`) named below, from the moment they exist in the world:

| Tag | Actor | Exists |
|---|---|---|
| `Taxi` | the player's taxi (the vehicle pawn the player drives) | while the taxi is owned (parked at the stand after buying it, after `start_taxi` and after the city restored a save that owns it) |
| `Passenger` | the taxi passenger character waiting for pickup and walking to the taxi | from its appearance until it gets in |
| `TaxiDestination` | the destination marker of the current ride | from the moment the passenger gets in until the ride ends (delivered or timed out) |
| `FishingRod` | the fishing rod in the player's hands | while the rod is equipped (spawned or shown when F equips it; removed or hidden when it is put away) |
| `HookedFish` | the fish on the line during the reel minigame | from the hook until it is landed (pulled up to the pier) or lost |
| `Bobber` | the float of the cast fishing line | from the cast until a biting fish is hooked (the float is then replaced by the `HookedFish`) or the line is reeled back in |

Physical contacts use Unreal's standard collision: vehicles and characters block each other and the world (the car is a physics
body, characters use a capsule), so contacts between them are ordinary engine hits.

## Gun-shop progression state

Continue reporting the existing `money` and `shop_owned` values. Add these numeric keys, initially and whenever they change:

| Key | Meaning |
|---|---|
| `mission` | The currently active mayor mission number, from 1 through 14 (0 when no main objective remains). If several mission flags overlap, report the highest active mission number. It must agree with the visible mission panel. |
| `computer_open` | 1 while the player is actually using the gun-shop computer in its focused desktop view; 0 after leaving it. |
| `password_note_open` | 1 while the readable gun-shop password note is actually visible; 0 after closing it. |

Report the state produced by real gameplay. Entering the computer must visibly focus its desktop, and opening the note must display its readable content. A reported value does not replace those interactions. Autosave and Continue must restore the player's actual wallet, property ownership, mission progress and saved position.

### Malvera encounter observation

GangEntrance1 identifies the city entrance. GangEnemy1 identifies a living hostile in the Hangar encounter; remove the live role on death. Report gang_unlocked_1 from actual prerequisite access, gang_completed_1 from Malvera completion, enemy_kills from the current encounter count, and w_Malvera_C as the actual result-overlay visibility. Report actual weapon ownership/equipped state, aiming, slot3 clip/reserve, player_hp from active health and player_dead when any death path is active. Real player-attributed damage and death remain observable. A conforming hostile may instead expose a numeric property named `Health` on the hostile actor reaching zero before its destruction; removing an actor alone is insufficient.

### Krojin observation

GangEnemy4 identifies a living Krojin hostile in the city; death removes its live role or produces terminal `Health` before destruction. Report gang_unlocked_4, gang_completed_4 and w_Krojin_C from actual access/completion/result state. Report real rifle clip/reserve for slot2, weapon ownership, equipped state and slot, aiming, and player health/death. No completion or kill counter is seeded.

Report weapon_reloading as 1 while the active weapon is reloading and 0 otherwise. Report ammo_clip_capacity as the active weapon’s magazine capacity, in rounds. The ordinary R control reloads the equipped firearm using its remaining ammunition.

Report `ammo_reserve_slot3` as the nonnegative number of spare shotgun rounds outside its loaded magazine. Ordinary firing consumes loaded rounds; R transfers available spare rounds into the magazine up to its capacity.

### Candidate-board interaction

The later chapters extend `mission` to the full 1–14 main mayor chain. Report the highest active mission and keep it consistent with the visible objective.

Tag the actual accessible Election Office interaction `TownHallCandidacy`. E opens the rival candidate panel when its prerequisites are met. Report `candidate_panel_open` as 1 only while that real panel is visible, otherwise 0. Report `mg11` and `mg12` as the corresponding active mission flags (not completed-history flags), and `mission` as the highest active mayor mission. The visit clears `mg11`, sets `mg12`, and shows **Clear the Path to Victory**. Declared starts do not open the panel or perform this transition.

### First assassination scripted outcome

Report aiming, fpp_camera, assassination_sequence and assassination_completed_1 from actual state. In Suikast, hold right mouse to aim, use E to enter the intended first-person scope, then press left mouse to trigger the original scripted Shoot sequence. Its own completion flag and normal save/City return are the outcome. No target hit or kill is required for this scripted first scene. Earlier prerequisite flags never count as separately played later scenes.

### Election acceptance and handoff

Use the existing `TownHallCandidacy` tag for the real Election Office interaction. Report `candidate_panel_open` from actual rival-candidate panel visibility. Report `elected_mayor` from the real elected/office-access state: it starts at 0 and becomes 1 when Run for Office is accepted. That acceptance precedes the delayed mission handoff. Report `mg13` and `mg14` as active flags, and `mission` as the highest active mayor mission. At the handoff the panel closes, `mg13` clears and `mg14` activates. Show the actual Congratulations feedback and ensuing Manage the City objective; do not report acceptance merely because the panel was opened.

### Mayor's office laptop

Tag the actual accessible office computer `MayorLaptop`. Pressing E nearby enters
the real city-management desktop. Report `laptop_open` as 0 before entry and 1
while the desktop is entered. Report `laptop_ready` as 1 before entry and 0 while
entered. Report `mg14` as the active mission14 flag, not a completed-history flag.
Using the laptop clears `mg14`; `mission`, the highest active main mission,
becomes 0 when none remains. Keep these reports consistent with the visible
interface. Start overrides must not open the laptop or clear mission14.

### Weapon use and terminal enemy evidence

Report actual weapon_equipped, weapon_slot(0 holstered;1–3 equipped), weapon_owned_rifle, ammo_clip_slot2 and enemy_kills. Tag live city encounter hostiles GangEnemy4. A lethal death may remove the live role without destroying a retained corpse, or destroy the actor with a terminal numeric `Health` value at most zero. Expose that numeric `Health` property on the hostile actor for the destruction route. Both routes require actual recent left-mouse input and player-attributed damage; despawn or a reported counter alone does not count. A conforming terminal Destroy path is accepted rather than forcing retained-corpse/tag-loss behavior.

Expose the MovableFurniture role for actual movable furniture. Report furniture_holding as 0 when no furniture is held and 1 while an actual object is held. furniture_held_actor is an opaque identifier for that object, or an empty value when none is held.

Police reports expose `wanted_level`, the current wanted-star level, and `police_chasing`, the actual chasing-police-car count. The role `PoliceCar` identifies actual police vehicles with their current locations; the existing `Taxi` role identifies the supported owned vehicle. These reports describe the current world and its response to player actions. Initial equipment does not supply police response state.

### Showroom observation

ShowroomBlack identifies the usable black-car showroom entrance. OwnedCar identifies the actual spawned purchased sports car; display meshes do not count. Report car_owned from actual vehicle ownership and showroom_popup_open from the real confirmation interface. money is the actual wallet and agrees with its visible display. Purchase, debit, ownership and spawning result from the normal confirmation input; none is a declared start outcome.

### Clothing observation

ClothingStore identifies the usable store entrance. Report clothing_open from the actual photo-selection interface, outfit as the selected outfit index1 through6, and outfit_mesh as the actual visible character mesh identity. Emit outfit_changed only when that real visible mesh changes. Initial loading or an outfit flag alone is not a visible clothes change. Selection is free; money remains the real wallet.

### Phone Bank state

Report `phone_open` as actual phone visibility, `bank_authenticated` as the account-access prerequisite, and `bank_page` as1 for the account page or2 for the transfer page. Report `bank_receiver` and `bank_amount` from the actual editable values; the demonstrated game formats the latter as `10$`. Report `bank_transactions` as the number of transactions. Use existing `money` for the wallet. A real transfer to fictional account99999 for10 changes wallet1000→990, transaction count0→1, and displays Transfer Succes. The account page shows the new transaction and balance. Declared authenticated access changes none of those played outcomes.

### Housing

Tag the accessible housing agent `HousingAgent` and the usable residence entry `ResidenceEntrance`. E near the agent opens the purchase confirmation; Yes or Evet accepts it. E at the entrance after purchase takes the player inside.

Report `housing_open` as 1 while the confirmation is open and 0 when closed. Report `residence_owned` as 0 before purchase and 1 after purchase. Keep `money` consistent with the actual wallet and displayed balance. Report `residence_height` as the pawn's world height in centimetres; the upper apartment is about 6,197 cm high. Reports reflect the real transaction and location. Start values must not grant ownership, perform the debit, or place the player inside.

### Painting observation

PaintingEasel identifies a usable easel and PaintingCanvas identifies each actual created static canvas actor. Report painting_open from the drawing interface and painting_checksum from the actual canvas pixels. The checksum may use any consistent numeric fingerprint: changing painted pixels changes it; opening a UI or assigning a requested start value does not. Emit painting_changed when those actual pixels change. Keep the created canvas in the world when the drawing view closes.

### Council factory state

Report `factory_bread_active` as 0 before the flour and bread factory is built and 1 once it is active. Council approval charges the wallet through `money`; the active factory persists after returning to the city. These are played outcomes and are not declared start values.

### Wedding ceremony

Report `wedding_open` as 1 while the ceremony panel is visible, otherwise 0. Report `wedding_completed` as 0 before the response and 1 once the invitation is resolved during the ceremony. It is a ceremony result, not a persistent career counter; no completed ceremony is supplied as a starting value.

### Quiz round

Report `quiz_open` as 1 while the quiz panel is present and 0 otherwise. Report `quiz_prize` as 0 before the answer and 50000 after a winning answer. The winning answer also increases `money` by 50000 during the round; a start wallet never includes that prize.


### Current mission, health and damage meanings

For the later chapters, `mission` ranges from 1 through 14 and is 0 once no main objective remains. This extends the earlier opening-only range; it always reports the highest active objective. `player_hp` is remaining player health in gameplay hit points, and `player_dead` is 1 only after the player dies. `health` retains its existing HUD 0–100 scale: with a larger declared health capacity, display the corresponding percentage. Damage and death use the same coherent player health state.

Each hostile actor exposes a numeric property named `Health` in hit points. It decreases from positive health through damage and is at most zero at lethal death. The numeric `Health` property is observable on the hostile before destruction. Use Unreal Engine's `TakeDamage`/`ApplyDamage` mechanism for weapon damage, with the player controller as event instigator and the firing player pawn as damage causer, so damage and deaths can be attributed to that player. A pawn-valued gameplay instigator must resolve to the same player's controller. Destroying an actor or changing a reported kill count alone is not player damage.

`traffic_violations` counts earlier red-light violations in whole crossings, from 0 to 26. While driving a supported vehicle, entering an active red-light stop zone increments the count; crossing from 24 to 25 calls police and the count caps at 26. A real shot damaging a traffic vehicle calls police independently of this counter. `wanted_level` is the actual 0–5 wanted-star count, and `police_chasing` is the current number of pursuing police vehicles. The response starts unwanted and without a pursuer even when earlier violations are supplied.

## Gun-shop merchandise and service reporting

Report these numeric values once the shop and its restored inventory are ready and whenever they change. Counts are nonnegative whole product/person counts; flags are 0 or 1. Report each completed transfer or sale together with its resulting quantities, rather than waiting for a later unrelated interaction. They describe the actual inventory, attached crate, staff and transactions, not desired interface text.

| Key | Meaning and units |
|---|---|
| `shop_stock_grenade` | Total currently owned unsold grenade merchandise, in individual products. Shelved, carried and stored products are subsets of this total, not extra stock. Checkout reduces the total. |
| `shop_shelf_grenade` | Individual grenade products currently available in retail slots. Placing one raises this count and lowers the held crate count; a customer taking it lowers the shelf count even before checkout. |
| `held_crate_count` | Individual products remaining in the crate actually carried by the player; 0 when no stocked crate is held. It agrees with the held crate's attachment and its physical contents. |
| `cashier_hired` | 1 when the shop already employs a cashier and its cashier actor is available to serve the checkout; otherwise 0. |
| `sales_grenade` | Cumulative individual grenade products paid for by customers. It increases only when checkout succeeds, not on ordering, shelving, opening, customer arrival or unpaid removal from a shelf. |

Continue reporting the existing `shop_open` flag for the actual open/closed service state and `money` in wallet dollars. A paid customer's sale count and wallet payment must describe the same completed checkout. An automatic cashier payment remains the result of a real customer's selection, walk and checkout.

## Additional encounter access, detection and outcome state

Report these numeric keys after the encounter and restored state are initialized, and again whenever their actual values change. A flag is 0 or 1. Starts supply only the prerequisites already described in the scenario contract; these reports describe gameplay rather than echoing requested start values.

| Key | Meaning |
|---|---|
| `gang_unlocked_1` … `gang_unlocked_4` | Whether that gang's access prerequisites are satisfied: 1 Malvera, 2 LaverdaCrusa, 3 Bloodrica, 4 Krojin. This does not indicate a win. |
| `gang_completed_1` … `gang_completed_4` | Whether that gang has been won through its encounter result. Loading the map, equipping or firing does not set completion. |
| `assassination_completed_1` … `assassination_completed_4` | Result of each completed assignment in the order Suikast, HangarMap1, suikastepistein, Kartel. Earlier results may supply prerequisites for a later assignment; the current assignment starts incomplete. |
| `player_detected` | 0 while the player has not been detected by the current encounter's enemies; 1 when they have detected the player. In the warehouse and townhouse scenes, detection can invoke the scene's failure/return behavior. It is neither player death nor a successful assassination. |
| `weapon_owned_shotgun` | 1 if the player actually owns the slot-3 shotgun alternative; otherwise 0. This describes ownership, not equip-key input, a loaded magazine or a shot. |

`GangEnemy2` and `GangEnemy3` identify the actual live hostile characters in ClubMission and ParkGoldenZ respectively, just as the existing `GangEnemy1` and `GangEnemy4` roles identify their encounters. `GangEntrance2` and `GangEntrance3` are the city interaction roles in the locations contract. `ClubDoorApproach` and `ClubCombatEntry` are the two club navigation roles described there. Keep each role attached to its actual actor or colocated walkable target; a detached marker must not replace an enemy or an entrance interaction.

`TrafficLightCheck` identifies an actual active traffic-light crossing check/stop-zone actor in the city. It participates in the ordinary red-light crossing behavior already described; it is not itself a reported wanted-state value or a police trigger supplied by setup.

## Key index (all chapters)

Every key below is a **number** reported through `ReportNumber`. Flags are 0 or 1; counts are whole numbers. Report each key once
after its map has loaded and again whenever it changes. This index collects in one place keys whose full meaning is given above or in
the page named in the last column; where both describe a key, they agree.

| Key | Type | Meaning | Described in |
|---|---|---|---|
| `money` | number | wallet balance in dollars, the same number the HUD shows | this page, Keys |
| `day` | number | current in-game day (HUD `Day:N`) | this page, Keys |
| `time_of_day` | number | in-game clock in hours, 0–24 (9.5 = 9:30) | this page, Keys |
| `health` | number | player health on the HUD scale 0–100 (the percentage of a larger declared capacity) | this page, Keys; Current mission, health and damage meanings |
| `taxi_owned` | flag | 1 once the player owns the taxi | this page, Keys |
| `in_vehicle` | flag | 1 while the player is inside a vehicle, driving it | this page, Keys |
| `fuel` | number | taxi fuel, 0–1 (1 = full) | this page, Keys |
| `taxi_passengers` | number | passengers waiting for pickup (0 or 1) | this page, Keys |
| `taxi_on_duty` | flag | 1 while a passenger is aboard the taxi | this page, Keys |
| `taxi_fare` | number | fare of the current ride in dollars (0 when none) | this page, Keys |
| `shop_owned` | flag | 1 once the player owns the gun-shop property | this page, Keys |
| `shop_open` | flag | 1 while the gun shop is open for customers | this page, Keys |
| `rod_owned` | flag | 1 once the player has bought a fishing rod | this page, Keys |
| `rod_equipped` | flag | 1 while the fishing rod is in the player's hands | this page, Keys |
| `fish_count` | number | fish currently in the fishing inventory | this page, Keys |
| `bait_crab` (and the other `bait_*` keys) | number | baits of that kind owned, as shown in Bait Selection | this page, Keys |
| `fish_state` | number | 0 no line out, 1 line in the water, 2 a fish bites, 3 a fish is hooked | this page, Keys |
| `line_state` | number | while a fish is hooked: 1 slack, 2 tension; otherwise 0 | this page, Keys |
| `qte_key` | number | key prompt shown in the reel minigame: 1 = Q, 2 = E, 0 = none | this page, Keys |
| `mission` | number | highest active main mission, 1–14; 0 once no main objective remains; agrees with the visible mission panel | this page, Gun-shop progression state; Current mission, health and damage meanings |
| `computer_open` | flag | 1 while the player is using the gun-shop computer in its focused desktop view | this page, Gun-shop progression state |
| `password_note_open` | flag | 1 while the readable gun-shop password note is visible | this page, Gun-shop progression state |
| `mg11`, `mg12`, `mg13`, `mg14` | flag | 1 while that mayor mission is active (not a completed-history flag) | this page, Candidate-board interaction; Election acceptance and handoff; Mayor's office laptop |
| `candidate_panel_open` | flag | 1 only while the rival-candidate panel of the Election Office is visible | this page, Candidate-board interaction |
| `elected_mayor` | flag | 0 until Run for Office is accepted, then 1 | this page, Election acceptance and handoff |
| `laptop_open` | flag | 0 before entering the mayor's office laptop, 1 while its desktop is entered | this page, Mayor's office laptop |
| `laptop_ready` | flag | 1 before entering the laptop desktop, 0 while it is entered | this page, Mayor's office laptop |
| `gang_unlocked_1` … `gang_unlocked_4` | flag | that gang's access prerequisites are satisfied (1 Malvera, 2 LaverdaCrusa, 3 Bloodrica, 4 Krojin); not a win | this page, Additional encounter access, detection and outcome state |
| `gang_completed_1` … `gang_completed_4` | flag | that gang has been won through its encounter result | this page, Additional encounter access, detection and outcome state |
| `assassination_completed_1` … `assassination_completed_4` | flag | that assignment is complete (order: Suikast, HangarMap1, suikastepistein, Kartel) | this page, Additional encounter access, detection and outcome state |
| `player_detected` | flag | 1 once the current encounter's enemies have detected the player | this page, Additional encounter access, detection and outcome state |
| `enemy_kills` | number | hostiles killed by the player in the current encounter | this page, Malvera encounter observation; Weapon use and terminal enemy evidence |
| `player_hp` | number | remaining player health in gameplay hit points | this page, Current mission, health and damage meanings |
| `player_dead` | flag | 1 only after the player has died | this page, Current mission, health and damage meanings |
| `aiming` | flag | 1 while the player is aiming (right mouse held) | this page, Malvera encounter observation; First assassination scripted outcome |
| `fpp_camera` | flag | 1 while the first-person scope view entered with E during aiming is active | this page, First assassination scripted outcome; 08_campaign_and_subsystems.md |
| `weapon_equipped` | flag | 1 while a weapon is equipped (in the player's hands) | this page, Weapon use and terminal enemy evidence |
| `weapon_slot` | number | 0 holstered; 1–3 the equipped weapon slot | this page, Weapon use and terminal enemy evidence |
| `weapon_owned_rifle` | flag | 1 if the player actually owns the rifle | this page, Weapon use and terminal enemy evidence |
| `weapon_owned_shotgun` | flag | 1 if the player actually owns the slot-3 shotgun alternative | this page, Additional encounter access, detection and outcome state |
| `weapon_reloading` | flag | 1 while the active weapon is reloading | this page, Krojin observation |
| `ammo_clip_capacity` | number | magazine capacity of the active weapon, in rounds | this page, Krojin observation |
| `ammo_clip_slot2`, `ammo_clip_slot3` | number | rounds loaded in the slot-2 (rifle) / slot-3 (shotgun) magazine; real firing lowers it | this page, Krojin observation; 08_campaign_and_subsystems.md |
| `ammo_reserve_slot2`, `ammo_reserve_slot3` | number | spare rounds of that slot outside its loaded magazine; R moves them into the magazine | this page, Krojin observation; 08_campaign_and_subsystems.md |
| `wanted_level` | number | current wanted-star level, 0–5 | this page, Weapon use and terminal enemy evidence; Current mission, health and damage meanings |
| `police_chasing` | number | number of police vehicles currently pursuing the player | this page, Weapon use and terminal enemy evidence |
| `furniture_holding` | flag | 1 while an actual movable furniture object is held | this page, Weapon use and terminal enemy evidence |
| `car_owned` | flag | 1 once the player owns the sports car bought at the showroom | this page, Showroom observation |
| `showroom_popup_open` | flag | 1 while the showroom purchase confirmation is shown | this page, Showroom observation |
| `clothing_open` | flag | 1 while the clothing store's photo-selection interface is open | this page, Clothing observation |
| `outfit` | number | selected outfit index, 1–6 | this page, Clothing observation |
| `phone_open` | flag | 1 while the phone is visible | this page, Phone Bank state |
| `bank_page` | number | 1 the account page, 2 the transfer page of the phone bank | this page, Phone Bank state |
| `bank_transactions` | number | number of bank transactions | this page, Phone Bank state |
| `housing_open` | flag | 1 while the housing purchase confirmation is open | this page, Housing |
| `residence_owned` | flag | 0 before the residence purchase, 1 after it | this page, Housing |
| `residence_height` | number | the player pawn's world height in centimetres (the upper apartment is about 6,197 cm) | this page, Housing |
| `painting_open` | flag | 1 while the drawing interface of the easel is open | this page, Painting observation |
| `painting_checksum` | number | any consistent numeric fingerprint of the actual canvas pixels | this page, Painting observation |
| `factory_bread_active` | flag | 0 before the flour and bread factory is built, 1 once it is active | this page, Council factory state |
| `wedding_open` | flag | 1 while the wedding ceremony panel is visible | this page, Wedding ceremony |
| `wedding_completed` | flag | 1 once the invitation is resolved during the ceremony | this page, Wedding ceremony |
| `quiz_open` | flag | 1 while the quiz panel is present | this page, Quiz round |
| `quiz_prize` | number | 0 before the answer, 50000 after a winning answer | this page, Quiz round |
| `shop_shelf_grenade` | number | grenade products currently on retail shelf slots | this page, Gun-shop merchandise and service reporting |
| `held_crate_count` | number | products left in the crate the player carries; 0 when none is held | this page, Gun-shop merchandise and service reporting |
| `cashier_hired` | flag | 1 when the shop employs a cashier who can serve the checkout | this page, Gun-shop merchandise and service reporting |
| `sales_grenade` | number | grenade products paid for by customers, cumulative | this page, Gun-shop merchandise and service reporting |
