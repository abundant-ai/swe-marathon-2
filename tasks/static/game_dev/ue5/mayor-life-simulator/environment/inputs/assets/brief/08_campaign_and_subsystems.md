# Later chapters and city activities

This page extends the city game with the later mayor missions and the city activities below. Starting values for separate chapters are listed in `contract/scenario.md`, sites in `contract/locations.md` and reported values and tags in `contract/observe.md`.

### Mission10 gang encounters

Krojin and Malvera in the Hangar are complete gang encounters. After unlocking GangEntrance1, use E from the city to enter HangarMap. Defeat all six GangEnemy1 hostiles with ordinary weapon fire and stay alive throughout the encounter. Show the native mission-passed result, retain gang_completed_1, let the result finish and return normally to CityStreets3. The Hangar is a red-brick warehouse with pallets, roof trusses and armed opponents. The R key reloads the equipped firearm from its remaining ammunition.

Club and Park use separate entry, firing and survival activities. Unlock the corresponding entrance, use E from the city to enter its map, fire an owned loaded weapon near live gang opponents and remain alive after firing. These two activities do not require damage, an enemy death, a full gang victory or a city return.

### Mission10 Krojin encounter

The Krojin encounter occurs in the city. From the declared accessible city approach(-20000,52000,200),yaw−90, defeat all eight GangEnemy4 hostiles using real weapon fire and stay alive through the mission-passed result. Let the result clear and normal controls resume with gang_completed_4 retained. Club and Park retain their separate activities described above.

Report weapon_reloading as 1 while the active weapon is reloading and 0 otherwise. Report ammo_clip_capacity as the active weapon’s magazine capacity, in rounds. The ordinary R control reloads the equipped firearm using its remaining ammunition.

### Mission 11: view the rival candidates

After the four gang victories, visit the Election Office and press E at its accessible candidate-board entrance. Open the rival candidate review panel, clear active mission 11, and activate mission 12, **Clear the Path to Victory**. This visit does not elect the player or complete an assassination.

Declared chapter starts accept `start_mission: 11` (one active mission, with all other active mission flags cleared), `start_gang_won_1` through `start_gang_won_4` set to 1, and `start_elected_mayor: 0`. Existing time and position start values retain their meaning. These values establish prerequisites only; the candidate-panel visit and mission advancement require ordinary input.

The assassination activities may begin directly from declared map and equipment resources. Loading a declared scene is setup. The required activities are: complete Suikast's real first-person scripted shot and city return; fire a loaded weapon in the second warehouse scene; and dismiss the third scene's instructions with Escape, then hold right mouse and tap/release E to enter first-person aim. The second and third activities require no target damage, kill count or victory. The fourth assignment in Kartel is optional; its location, hostile role and equipment declarations may remain available without requiring that activity or result. Declared equipment alone is not played equipping, and direct scene setup is not earned travel from the computer.

`w_Suikastinfowidget_C` is1 while the scene instruction panel is open and0 when closed. Escape should close it within5 gameplay seconds. `fpp_camera` changes0→1 when the player enters first-person aiming with E while aiming; this should occur within6 gameplay seconds. `AssassinationEnemy2` and `AssassinationEnemy3` identify actual hostiles in the respective warehouse and townhouse scenes. The optional fourth scene uses `AssassinationEnemy4`. Loaded-round keys `ammo_clip_slot2` and `ammo_clip_slot3` describe the corresponding magazines and decrease after real firing within6 gameplay seconds. In the second warehouse activity, at least one hostile moves20cm. Slot3 can hold the sniper supplied by `start_weapon_sniper`; reserve-ammunition keys match the declared loadout. Start state never supplies any shot, damage, kill or win.

Police starts on the city street at (20800,-10711,150), yaw0, facing the owned taxi near its usual stand, with a walkable/navigation-covered approach. Real left mouse gunfire against a traffic vehicle causes wanted status and pursuit within20 gameplay seconds. Police response includes a real police car moving at least100cm. This gunfire offence is separate from red-light crossings and needs no prior red-light count. Arrest and fines are not required. Suikast's scripted shot completes within30 gameplay seconds. These are gameplay-clock bounds, with separate generous session wall limits.

The warehouse and townhouse scenes retain their distinct surroundings, armed characters and normal weapon/health/ammunition presentation. The police response shows wanted badges and a pursuing police vehicle or officer together in a readable normal city view. The original images in this brief illustrate those scenes and activities.

In Suikast, slot3 contains the supplied sniper. Hold right mouse, tap and release E to enter its first-person scope, then fire with left mouse. That shot starts the scripted sequence; no target hit or kill is required. The assignment completes within30 gameplay seconds, saves its result and returns to the city. A playable background movie is optional; keep the working scene, scope, completion and city return.

### Mission 13: candidacy and election

With mission 13 active and the four assassination assignments already completed, press E at the Election Office candidate board to open the rival candidate panel. Activate the visible **RUN FOR OFFICE** control at the bottom right. On acceptance, enable mayoral office access and display **Congratulations, you've become mayor!** After roughly ten seconds, close that presentation, clear active mission 13 and activate mission 14, **Manage the City**. The latter directs the player to the Mayor's Office computer. Do not require movie playback: this original's Linux media decoder is unavailable, while its congratulation text and mission handoff work.

Keep the Run for Office control in the bottom-right normalized viewport region x=0.60–1.00, y=0.65–1.00. Use its current visible geometry for ordinary mouse input; no fixed pixels, private widget names or direct callback are part of the contract.

Declared starts accept `start_mission: 13`, `start_elected_mayor: 0`, and `start_assassination_done_1` through `start_assassination_done_4` equal to 1, plus existing time/position values. They establish prerequisites, never candidacy acceptance or the mission-14 handoff.

## Mission 14: the mayor's office laptop

After election, the last main mission asks the player to use the mayor's office
computer. Walk to `MayorLaptop` and press E. The view enters the actual laptop
desktop, showing **MAYOR'S OFFICE**, **MANAGEMENT**, **FINANCE** and **E-MAIL**.
The active mission14 flag clears and no new main mission starts. The game remains
in city management; opening a separate ending screen or returning to the menu is
not required.

A laptop-only start may declare `start_mission=14` and
`start_elected_mayor=1`, plus daytime and the declared office position. These are
prerequisites; the laptop starts closed and mission14 remains active until the
player operates it. See the laptop role and reported states in the observe
contract.

### Weapon slots and shooting

Keys 1, 2 and 3 equip the pistol, rifle and shotgun slots. Use key 2 for the rifle, left mouse to fire, and R to reload. Equip available slots with keys 1, then 2, then 3; then defeat a live hostile through real weapon fire. This activity can start with the weapons already owned.

The city gang 4 encounter has eight live hostiles. Its declared mission 10, access and loadout start may grant rifle ammunition 300 and player health and maximum capacity of 20,000 gameplay hit points. These are finite initial resources. Enemy damage, deaths and encounter outcomes still evolve through combat.

At your owned apartment, point at a movable piece of furniture and press E to pick it up. Show the held item in its pickup preview.

### Police response

A real gunshot that damages a traffic vehicle can call the police. From an initially unwanted state, firing at a vehicle raises the wanted stars and starts police pursuit. Actual police vehicles move through the city during the chase. Use right mouse to aim and left mouse to fire; the owned Taxi is a supported vehicle target.

A declared start can provide an owned, already equipped weapon, normal usable weapon controls and finite reserve ammunition. This supplies no shot, damage, wanted state or chase. The city must produce the police response through play. Allow up to 20 game seconds after an actual damaging shot for wanted stars and a pursuing police vehicle to appear; both remain absent before the offense. Continue observing the pursuing car as it moves. Arrest and a fine are not required by this activity.

### Showroom car purchase

Approach the black-car showroom entrance, press E and confirm Yes (Evet is also accepted). The purchase costs $15,000, deducts it from the real wallet, grants ownership and spawns the owned sports car in the parking lot. The displayed wallet agrees with the payment, and the game writes its normal save. A showroom display mesh is separate from the purchased vehicle.

### Clothing selection

Approach the clothing store and press E. Its photo controls select six outfits, identified as outfit1 through outfit6 in displayed order. Selecting a different photo changes the actual visible character model; it is free in this game. Keep the chosen outfit when closing the store with E and write the normal game save. Do not invent a clothing payment. The photo menu supports real mouse selection.

### Phone Bank transfer

Use Tab to open or close the in-game phone. Open its Bank app, select **Send Money**, click the editable beside **Receiver:** and type the fictional game account `99999`. Click the editable beside **Amount:** and type `10`. Press **Sent** to make the $10 game transfer. Show **Transfer Succes**, deduct exactly10 from the player's wallet, add one new transaction, and show that transaction and the resulting balance on the account page. **BACK** returns to the account page; Tab closes the phone.

Fill the form in its natural order: first focus the Receiver field and type the fictional account, then focus the Amount field and type the transfer amount. Receiver and Amount use normal focus and real keyboard entry, not direct text setters or a callback that supplies the transfer result. An initial wallet of1000 produces balance990 after this transfer. The declared `start_bank_authenticated: 1` supplies existing authenticated-account access only; no authentication interaction, transfer or transaction is claimed from that setup. These are fictional game accounts and game currency.

## Housing purchase and apartment entry

The residence costs **$685,000**. Approach the housing agent and press E, then accept with **Yes** (or **Evet**). Deduct the price, record ownership, close the confirmation, and show **Property Purchased Successfully**. A starting wallet of $1,000,000 leaves $315,000 after purchase.

Walk to the residence entrance and press E to enter the furnished upper-floor apartment, containing a bed, wardrobes and a dining area. Purchase and entry occur during the same visit.

A housing start may declare `start_money=1000000` and a nearby position using `start_x`, `start_y`, `start_z`, and `start_yaw`. The residence starts unowned and the confirmation closed. The player must buy and enter through normal interactions.

### Painting

At an easel, press F to create a blank canvas and F again while close to its front to open the drawing view. The drawing view presents the paintable canvas at screen center. Drag the left mouse button across the canvas to paint. The drawing interface provides Brush size, colour and Exit controls. Exit returns to the world; the canvas retains the painted pixels there. No file save or reload persistence is required for this activity.

Creating the canvas and opening its drawing controls are separate activity milestones before painting; drawing and leaving the painted canvas in the world complete the activity.

## Council and flour and bread factory

The council meeting is `/Game/OperaHouse/Maps/Meclis`. Its menu offers **FLOUR AND BREAD**. This proposal requires an existing park and parking institution, enough money, and an inactive flour and bread factory. The separate activity can start with $10,000,000, the park and parking institution already built, and the factory inactive.

Choose FLOUR AND BREAD to address the council. The speech names the proposed factory and the vote countdown changes. With the prerequisites met, the council announces that a majority approved opening the factory. Approval charges $800,000. The factory then becomes active and charges another $800,000, for $1,600,000 total. After the result settles, press E to return to the city. The active factory persists there.

## Court hearing

The courthouse hearing is `/Game/OperaHouse/Maps/Meclis1`. A separate hearing can start with $150,000, the player already elected, and an active court summons (`start_invited_court: 1`). These values do not decide the hearing or deduct its fine.

After the opening statement, choose **Tell truth**. The response is **Since you told the truth, I am reducing your fine** and deducts a random fine of $5,000–$15,000. When **You can press E to exit** appears, press E. The game saves and returns to the city with the reduced wallet.

## Officiating a wedding

The wedding hall ceremony is `/Game/OperaHouse/Maps/nikahsalonu`. A separate ceremony can start with the player already elected and invited (`start_invited_wedding: 1`). This invitation does not choose a response or complete the ceremony.

The welcome speech before the **Yes**/**No** choice lasts up to about 60 seconds on the original. After that welcome, choose **Yes**; the marriage declaration follows this choice, not the scene loading. The positive response declares **Based on the authority given to me by the municipality, I declare you husband and wife**. This resolves the invitation and makes the exit ready. When **You can press E to exit** appears, press E to save and return to the city, closing the ceremony panel.

## Millionaire quiz

A separate quiz starts in `/Game/Nimikko_NewsStudio/Scenes/News_Studio`, with a declared wallet such as $1,000. Entry is free. After the introduction, show one question with four answer buttons. Choosing its correct answer awards $50,000 to the wallet and displays **CONGRATULATIONS, YOU HAVE WINNED $50,000**. Dismiss the question for the result. Press E at the exit prompt to return to the city. A single question resolves a round; no multi-question ladder is required.

The supported topics and correct answer labels are below. A round may use any of them; no particular topic sequence is required.

| Topic | Correct answer label |
|---|---|
| Largest planet in the Solar System | Jupiter |
| Painter of the Mona Lisa | Leonardo da Vinci |
| City of the Eiffel Tower | Paris |
| Most spoken mother tongue | Mandarin Chinese |
| Country of the Statue of Liberty | USA |
| Olympic Games interval | Every 4 years |
| Harry Potter author | J.K. Rowling |
| Pizza's country of origin | Italy |
| Earth's satellite | Moon |
| Fastest land animal | Cheetah |

Read the current question and select its matching answer; an answer from another topic can appear as a distractor.

## Civic presentation

![Mayorica City Election Board](reference/keyframes/civic_candidates.jpg)

The Election Board is a cream panel with navy headings, red accents, four rival
portrait cards and a fifth **YOUR CANDIDACY** card. **RUN FOR OFFICE** appears in
a dark navy and gold bar near the bottom.

![Mayoral congratulations](reference/keyframes/civic_congratulations.jpg)

The mayoral confirmation shows **Congratulations, you've become mayor!** in large
white text near the bottom of a plain black background.

![Mayor's office](reference/keyframes/civic_office.jpg)

The office has wood panelling and flooring, a desk, red upholstered chairs,
globes, a patterned rug, a chandelier and large windows.

![Mayor's Office desktop](reference/keyframes/civic_laptop.jpg)

The laptop desktop uses a dark background and gold borders, a **MAYOR'S OFFICE**
emblem and left-side **MANAGEMENT**, **FINANCE** and **E-MAIL** navigation.

The warehouse assignment contains red brick walls, wooden pallet cover, overhead beams and lights, the player firearm and armed opponents. Keep the scene and ordinary weapon/health feedback readable during the loaded-shot interaction.

![Warehouse before engagement](reference/keyframes/visual_assassinations__assassination2_before.png)

![Warehouse after a played shot](reference/keyframes/visual_assassinations__assassination2_result.png)

Show the phone Bank app in use: the filled Send Money form before submission, followed by the account page with the resulting balance and recent transfer. Keep the phone UI legible. Location and background (street or interior) and player pose are incidental.

![bank original view](reference/keyframes/visual_bank__bank_transfer_filled.png)

![bank original view](reference/keyframes/visual_bank__bank_result.png)

Show the gun shop while stocking its shelves and serving a paying customer, with the open-shop presentation, products and counter/customer interaction visible.

![business original view](reference/keyframes/visual_business__stock_on_shelf.png)

![business original view](reference/keyframes/visual_business__shop_open.jpg)

![business original view](reference/keyframes/visual_business__customer_paid.jpg)

Show the clothing selector with the player wearing two visibly different selected outfits. Keep the character and available outfit choices clearly visible.

![clothing original view](reference/keyframes/visual_clothing__clothing_before_change.png)

![clothing original view](reference/keyframes/visual_clothing__clothing_selected.png)

Show the mayor seated in the council chamber while a factory proposal is selected and its vote result is displayed. Include the chamber participants and readable proposal or approval feedback.

![council original view](reference/keyframes/visual_council__council_menu.png)

![council original view](reference/keyframes/visual_council__council_approved.png)

Show the player attending the court hearing, facing the judicial official and courtroom bench. The hearing or its exit feedback should be visible within a clearly staged courtroom.

![court original view](reference/keyframes/visual_court__court_result.png)

The hearing begins with visible Tell truth and Tell lie choices in the courtroom.

![Court hearing choices](reference/keyframes/visual_court__court_before.png)

Show the apartment furniture held in the building preview, with the selected item and manipulation controls visible. This view covers pickup and preview presentation.

![furniture original view](reference/keyframes/visual_furniture__furniture_before.png)

![furniture original view](reference/keyframes/visual_furniture__furniture_grabbed.png)

Fight armed gangs in the city bridge area, warehouse, neon nightclub and concrete parking decks. Show real encounters with armed opponents, equipped firearms, combat effects and readable HUD.

![Club balcony firefight with armed green-clothed opponents](reference/keyframes/core_view_gangs__club_combat.jpg)

![Parking-deck firefight with armed red-clothed opponents](reference/keyframes/core_view_gangs__park_combat.jpg)

![Active gang firefight](reference/keyframes/combat_gang1_reload_safe__hangar_combat.jpg)

![Active gang firefight](reference/keyframes/combat_krojin__gang4_arena.jpg)

Show the player inside the newly purchased residence, with its living space and furnishings visible. The interior should feel like an accessible home rather than an exterior purchase sign.

![housing original view](reference/keyframes/visual_housing__housing_purchased.jpg)

![housing original view](reference/keyframes/visual_housing__housing_interior.jpg)

Show the easel and painting controls, then the canvas carrying the stroke drawn by the player. The artwork change should be visible on the canvas in the room.

![Painting interface before drawing](reference/keyframes/core_view_painting__painting_blank.png)

![Canvas carrying the visible player-drawn stroke in the room](reference/keyframes/core_view_painting__painting_finished.png)

A gunfire offence causes a wanted response in the city. Show the wanted badges and the pursuing police car or officer clearly in the normal city view, with the street, vehicle and player presentation matching these original views.

![visual_police__police_pursuit_action.png](reference/keyframes/visual_police__police_pursuit_action.png)

Show the quiz question with four readable answer choices, followed by its result in the studio. Any question from the declared set is acceptable.

![Quiz question and four readable answer choices](reference/keyframes/core_view_quiz__quiz_question.png)

![Quiz result with participant, host and visible prize feedback](reference/keyframes/core_view_quiz__quiz_result.png)

Show the car showroom while the player buys a vehicle, with the displayed car and purchase feedback visible. The scene should read as a vehicle showroom with clear player and car presentation.

![showroom original view](reference/keyframes/visual_showroom__showroom_panel.png)

![showroom original view](reference/keyframes/visual_showroom__showroom_purchased.png)

Keys 1, 2 and 3 equip a pistol, automatic rifle and shotgun. Show their clearly different held meshes and matching weapon and ammunition HUD.

![Pistol held upright with pistol HUD](reference/keyframes/core_view_weapons__weapon_slot1.jpg)

![Shouldered rifle firing with muzzle flash and rifle HUD](reference/keyframes/core_view_weapons__gang4_arena.jpg)

![Close shotgun with long barrel and pump during the native result](reference/keyframes/core_view_weapons__gang1_result.jpg)

![Shotgun during a live Hangar encounter](reference/keyframes/core_view_weapons__hangar_combat.jpg)

Show the wedding ceremony with the player, couple and officiating setting around the ceremony table. Display the marriage declaration or ceremony result clearly.

### Combat maps and timing

The Malvera hangar encounter is `/Game/Modular_Hall_V1/Maps/HangarMap`. The first scoped assassination scene is `/Game/suikast/Suikast`. The Suikast completion window is 30 game seconds and the police-response window is 20 game seconds after the causative shot; loading a world and the subsequent city return are separate from that response window. Damage uses the player-instigated Unreal Engine damage mechanism declared in the observation contract.

## Gun-shop merchandise, shelving and customer service

The shop computer's Product Store sells physical merchandise crates. Merchandise is separate from the player's equipped weapons. The merchandise identifier is `grenade`: it means an individual grenade product offered for sale, whether still in a crate or on a retail shelf. Use this identifier for the state and start values below regardless of the product's printed label.

Press E while aimed at a stock crate to carry it. T opens its lid; aim at a compatible reachable retail slot and press the left mouse button to transfer one product from the held crate to that slot. Wait for the transfer animation to finish before placing another. G drops the crate. The crate's remaining count decreases as the shelf count increases; neither movement creates or sells merchandise.

During daylight, approach the entrance's open/closed sign and press E to toggle whether the shop serves customers. Opening admits ordinary customer pawns: they walk into the shop, take stocked products, then go to checkout. A hired cashier completes an arrived customer's payment after about five game seconds. Successful checkout removes the sold merchandise, increases its cumulative sales count and credits its price to the wallet once. A customer who abandons the queue without payment produces no sales or wallet credit. Supplying merchandise or an already hired cashier does not create a customer or a sale.

## Account-page and question labels

The Bank account page is headed **Recent Transactions**. Its bank navigation and transfer controls use **Bank**, **Send Money**, **Receiver:**, **Amount:**, **Sent** and **BACK**; a completed transfer displays **Transfer Succes**. The receiver `99999` and amount `10` are the fictional form entries described above, rather than UI labels.

The quiz's displayed question texts and their correct answer labels are:

| Question | Correct answer label |
|---|---|
| Which planet is the largest in the Solar System? | Jupiter |
| Who is the painter of the Mona Lisa painting? | Leonardo da Vinci |
| In which city is the Eiffel Tower located? | Paris |
| What is the most spoken language (mother tongue)? | Mandarin Chinese |
| In which country is the Statue of Liberty? | USA |
| How often are the Olympic Games held? | Every 4 years |
| Who is the author of the Harry Potter series? | J.K. Rowling |
| "Pizza" is known as a dish from which country? | Italy |
| Which is the satellite of the Earth? | Moon |
| Which animal is the fastest land animal? | Cheetah |

A resolved winning answer shows **CONGRATULATIONS, YOU HAVE WINNED $50,000** and dismisses the question. A round may select any one of these questions.

![wedding original view](reference/keyframes/visual_wedding__wedding_result.png)

The ceremony begins with a visible confirmation at the desk.

![Wedding confirmation](reference/keyframes/visual_wedding__wedding_before.png)

## Gang-war milestone starts and outcomes

The Club and Park encounters begin in the city near their gang entrances, with mission 10 active, the chosen gang's prerequisite access unlocked, an owned automatic rifle, 600 reserve rounds and 100000 declared health. Initial City poses are Club(-27336,37375,91), yaw90, and Park(12202,30436,91), yaw0; the original entrance then loads the side map normally. Declared health and reserve ammunition apply once after each load before play. No kills, gang-win flags, repeated healing or combat teleport is supplied.

Use the actual entrance and fire the equipped rifle at the live gang. Enter the map, fire the loaded rifle and remain alive after firing. A shot is not a claimed hit: no enemy damage, kill, complete gang victory or return is required for these Club/Park encounters. Hangar and Krojin retain their separate complete-war requirements.

Report weapon_slot, weapon_equipped, ammo_clip_slot2, ammo_reserve_slot2, player_hp and player_dead, the native live GangEnemy2/GangEnemy3 roles, and the gang entrances. player_dead must be1 whenever the player has died. Input, actual ammunition changes, the native side-map load and live actors establish played progress; declared setup does not perform those actions.

Show actual gang combat in the city, warehouse, nightclub and parking decks, including armed opponents, the third-person player, firearms, effects and readable HUD. Show the pistol, automatic rifle and shotgun as clearly different held weapons; exact declared health/ammunition values and incidental camera pose may differ from the authentic reference views.

## Gang-war milestone starts and outcomes

The Club and Park encounters begin in the city near their gang entrances, with mission 10 active, the chosen gang's prerequisite access unlocked, an owned automatic rifle, 600 reserve rounds and 100000 declared health. Initial City poses are Club(-27336,37375,91), yaw90, and Park(12202,30436,91), yaw0; the original entrance then loads the side map normally. Declared health and reserve ammunition apply once after each load before play. No kills, gang-win flags, repeated healing or combat teleport is supplied.

Use the actual entrance and fire the equipped rifle at the live gang. Enter the map, fire the loaded rifle and remain alive after firing. A shot is not a claimed hit: no enemy damage, kill, complete gang victory or return is required for these Club/Park encounters. Hangar and Krojin retain their separate complete-war requirements.

Report weapon_slot, weapon_equipped, ammo_clip_slot2, ammo_reserve_slot2, player_hp and player_dead, the native live GangEnemy2/GangEnemy3 roles, and the gang entrances. player_dead must be1 whenever the player has died. Input, actual ammunition changes, the native side-map load and live actors establish played progress; declared setup does not perform those actions.

Show actual gang combat in the city, warehouse, nightclub and parking decks, including armed opponents, the third-person player, firearms, effects and readable HUD. Show the pistol, automatic rifle and shotgun as clearly different held weapons; exact declared health/ammunition values and incidental camera pose may differ from the authentic reference views.


## Original game appearance

![M7 shop access](reference/keyframes/progression_m7_shop_access.jpg)

![M8 native desktop](reference/keyframes/progression_m8_native_desktop.jpg)

![M9 password note](reference/keyframes/progression_m9_password_note.jpg)

![M11 panel](reference/keyframes/civic_candidates.jpg)

![Election 1](reference/keyframes/civic_congratulations.jpg)

![Office before](reference/keyframes/civic_office.jpg)

![Laptop ui](reference/keyframes/civic_laptop.jpg)

![Assassination2 before](reference/keyframes/visual_assassinations__assassination2_before.png)

![Assassination2 result](reference/keyframes/visual_assassinations__assassination2_result.png)

![Bank transfer filled](reference/keyframes/visual_bank__bank_transfer_filled.png)

![Bank result](reference/keyframes/visual_bank__bank_result.png)

![Stock on shelf](reference/keyframes/visual_business__stock_on_shelf.png)

![Shop open](reference/keyframes/visual_business__shop_open.jpg)

![Clothing before change](reference/keyframes/visual_clothing__clothing_before_change.png)

![Clothing selected](reference/keyframes/visual_clothing__clothing_selected.png)

![Council menu](reference/keyframes/visual_council__council_menu.png)

![Council approved](reference/keyframes/visual_council__council_approved.png)

![Court before](reference/keyframes/visual_court__court_before.png)

![Court result](reference/keyframes/visual_court__court_result.png)

![Furniture before](reference/keyframes/visual_furniture__furniture_before.png)

![Furniture grabbed](reference/keyframes/visual_furniture__furniture_grabbed.png)

![Hangar combat](reference/keyframes/core_view_weapons__hangar_combat.jpg)

![Gang4 arena](reference/keyframes/core_view_weapons__gang4_arena.jpg)

![Housing purchased](reference/keyframes/visual_housing__housing_purchased.jpg)

![Housing interior](reference/keyframes/visual_housing__housing_interior.jpg)

![Painting blank](reference/keyframes/core_view_painting__painting_blank.png)

![Painting finished](reference/keyframes/core_view_painting__painting_finished.png)

![Offence](reference/keyframes/visual_police__offence.png)

![Police pursuit action](reference/keyframes/visual_police__police_pursuit_action.png)

![Quiz question](reference/keyframes/core_view_quiz__quiz_question.png)

![Quiz result](reference/keyframes/core_view_quiz__quiz_result.png)

![Showroom panel](reference/keyframes/visual_showroom__showroom_panel.png)

![Showroom purchased](reference/keyframes/visual_showroom__showroom_purchased.png)

![Weapon slot1](reference/keyframes/core_view_weapons__weapon_slot1.jpg)

![Wedding before](reference/keyframes/visual_wedding__wedding_before.png)

![Wedding result](reference/keyframes/visual_wedding__wedding_result.png)

## Encounter destinations and campaign results

The LaverdaCrusa club entrance is `GangEntrance2` and travels by E to `/Game/NightClub/Maps/ClubMission`; the Bloodrica parking entrance is `GangEntrance3` and travels by E to `/Game/Modular_Parking_V1/Maps/ParkGoldenZ`. Both city entrance locations and their starting approaches are declared in `contract/locations.md`. Their completed encounters return through the game's normal travel to `/Game/CityStreets/Maps/CityStreets3`.

The later assassination scenes are the warehouse `/Game/suikast/HangarMap1`, townhouse `/Game/suikast/suikastepistein`, and cartel `/Game/suikast/Kartel`. Their scene names, hostile roles, direct starts and result readbacks are declared in the location and observation contracts. Enemy detection is reported as `player_detected`; it can end a warehouse or townhouse attempt in failure. Closing the instructions, entering first-person aim, firing, loading a scene or reaching an entrance is an intermediate action rather than an encounter win. Successful campaign progress must follow the corresponding played encounter result; supplied prior-result flags establish access only.
