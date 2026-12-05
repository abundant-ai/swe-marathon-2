# Locations (world coordinates in `/Game/CityStreets/Maps/CityStreets3`, Unreal units, Z up)

The city map is not provided. Build `/Game/CityStreets/Maps/CityStreets3` yourself with walkable, navmesh-covered
streets and drivable roads connecting the player spawn with every site below, at the listed coordinates and heights (spawn ground
at Z ≈ 0-80 around the crossroads at the origin). This table lists where the original game placed each gameplay site. Your sites must be at these places (±150 unless stated) because play sessions
walk and drive there with real input. Yaw is in degrees.

| Site | Where | Notes |
|---|---|---|
| Player spawn | (0, 0, ~80), facing the crossroads | the original map has no PlayerStart |
| Taxi kiosk computer | desk + monitor at (19275, −9831, 75), monitor faces −Y | inside the small kiosk building; walk in through its **east doorway** at (19470, −10425), then north to (19290, −10060) |
| Taxi stand | (21582, −10711, 8), yaw −88 | where a bought taxi is parked; driver door on the −X side, stand at (21430, −10711) to enter The ground within 3 m of the driver door, e.g. (21300, −10711), is open and flat; driving off the stand toward −Y is unobstructed for at least 5 m. |
| Gun-shop property sign | sign board at (−819, 2641, 152); interaction radius ~200 around (−790, 2530) | a real-estate sign just north of spawn; buying it unlocks the gun shop |
| Gun shop "Mayorica" | entrance with the OPEN/CLOSED sign at (29127, 36243, 138), facing +Y (street side) | barrier: until the property is owned, an invisible wall at x ≈ 27900 (y 32 200–43 700) seals the shop block West of the block, the street along y ≈ 37 000 from x 27 300 to x 28 600 is open, flat ground: with the property owned the player walks straight east from (27300, 37000) into the block; the front door at (29127, 36243) lets the player walk in. |
| Gun shop PC | (28901, 34810, 32), monitor at (28969, 34876, 76) | back room |
| Gun shop checkout | desk (28697, 35722, 13), POS (28668, 35669, 128); cashier stands at (28621, 35720) | |
| Gun shop shelves | 5 racks at y ≈ 34761, x = 29115 / 29306 / 29508 / 29706 / 29887 (fronts face +Y); 2 racks at (29010, 34910) and (29984, 34910) | 3 slots per rack |
| Delivery spot (bought stock) | (28450, 34190, ~0) | crates appear here |
| Taxi passenger / destination spots (examples) | sidewalk spots along the main road that passes the taxi stand, e.g. (19556, −14139) south-west of the stand and (29165, −11904) east of it, ground level ≈ 0 | used with the `taxi_passenger_*` / `taxi_destination_*` overrides (contract/scenario.md); passengers and destinations are always on walkable, navmesh-covered ground reachable by car |
| Fish stall | stall (23577, 50143, 91); stand in front at (23577, 49960) facing +Y | buy rod / bait, sell fish |
| Pier and fishing water | pier deck x ≈ 22370, y 49650 → 52500, z ≈ 200–300; fishing water around (23030, 51400–52800, −8) | the fishing spot: the rod can be equipped and used only within ~2 m of (22373, 52170) on the pier (a box about 3.6 m × 3.6 m around it); facing +X (east) from there, the water in front of the pier is fishable (a cast aimed at about (23300, 52155, −250) lands in it) |
| Apartment door (trigger) | (276, 4616, 58), radius ~70 | E inside it: loading screen, then you are in the rooftop apartment |
| Apartment exit (trigger) | inside the apartment at (−751, 12224, 6116), radius ~70 | E inside it: back to the street outside the apartment door |
| Apartment / bed | apartment arrival (−740, 12389, 6197); bed (−800, 12954, 6099) | stand at (−800, 12850) facing +Y to use the bed The apartment is part of `CityStreets3` (same map, high above the street), so the player can also be placed directly on its floor, e.g. at (−800, 12850, 6200). |
| Clothing store | (9059, 39106, 41), radius ~120 | |
| Car showroom | display pads at (11909, 18066), (11071, 17470), (11283, 18023) | prices 1 / 475 000 / 15 000 |
| Painting easels | (−6671, 17689, 157) and (−6680, 16961, 157); painting area trigger around (−6882, 17341) | |

## Gun-shop interaction tags

Give each site the following actor tag on its actual interactable actor or its colocated navigation target:

| Tag | Site |
|---|---|
| `GunShopProperty` | The existing gun-shop real-estate sign near spawn. |
| `ShopEntrance` | The walkable front entrance of the owned gun shop. |
| `ShopComputer` | The actual interactable computer in the gun shop's back room. |
| `DarkWebPassword` | The actual interactable readable password note inside the gun shop. |

The existing city location table still applies. The note must be reachable on foot inside the shop and open through E. Buying the property removes the existing block barrier and permits walking through the entrance to the interior computer and note. The tags identify real sites; they must not substitute for the shop geometry or the interactions.

### Malvera entrance

The city entrance GangEntrance1 is accessible from the declared city start(-41708,-1882,95),yaw90,in /Game/CityStreets/Maps/CityStreets3. Its normal E interaction travels to `/Game/Modular_Hall_V1/Maps/HangarMap` and the normal encounter returns to CityStreets3. The hangar is a red-brick warehouse with pallet cover and roof trusses.

### Election Office candidate board

In `/Game/CityStreets/Maps/CityStreets3`, place the accessible Election Office entrance interaction near (21870, 3267, 37), with tag `TownHallCandidacy`. Keep its street-side approach walkable and covered by navigation. A declared outside approach position is (22250, 3267, 100), facing yaw 180 degrees. The interaction must be reachable from the street without walking through the glass doors.

### First assassination scene

The declared first scene is /Game/suikast/Suikast. It starts directly in the scene with no fixed aiming coordinate. Its normal completion returns to CityStreets3. This start requires the scene interaction and result, not PC/DarkWeb navigation.

### Election Office Run for Office control

Use the same street-accessible `TownHallCandidacy` interaction near (21870, 3267, 37) in CityStreets3 as mission 11. The declared outside approach is (22250, 3267, 100), yaw 180 degrees. Within the rival candidate panel, the visible Run for Office control lies in the bottom-right normalized viewport region [0.60, 0.65, 1.00, 1.00]. This is a viewport-relative layout contract, not a fixed-pixel input route.

### Mayor's office computer

In `/Game/CityStreets/Maps/CityStreets3`, the `MayorLaptop` computer is near
(-13285,23503,585), inside the mayor's office. Keep the nearby office floor
walkable. A declared inside-office start is (-13150,23250,600), facing yaw 114
degrees. From this start, the player still approaches and uses the computer with
real movement and E.

### City weapons encounter

The declared on-foot city approach is(-20000,52000,200), yaw-90, near the live GangEnemy4 encounter. Keep the tagged hostiles reachable over navigation. Weapon targeting uses the live tag rather than recorded aiming coordinates. This setup makes no assertion that the full gang outcome has been won.

### Showroom entrance

The black-car showroom is in /Game/CityStreets/Maps/CityStreets3. Its declared usable entrance is near (11447,17780,24); an accessible starting position is (11447,17780,120), yaw 124. Place ShowroomBlack so its E interaction is usable from this entrance. The purchased car appears in the parking lot.

### Clothing store

The clothing store is in /Game/CityStreets/Maps/CityStreets3. Its usable entrance is near (9070,39173,41); a declared accessible start is (9070,39120,140), yaw90. Keep ClothingStore usable with E from the approach and its outfit photo controls accessible through real input.

### Phone Bank access

The phone is available on foot in CityStreets3 through Tab. Bank access uses the visible Bank app and its labelled account/transfer controls; no fixed world coordinate or additional actor tag is needed.

### Housing agent and apartment

In `/Game/CityStreets/Maps/CityStreets3`, `HousingAgent` is near (-418,2529,-17). A nearby declared street start is (-418,2180,100), facing yaw 90 degrees. Keep the approach walkable and the agent usable.

`ResidenceEntrance` is near (295,4616,58). Its E interaction after purchase enters the furnished upper apartment near (-741,12389,6197). Keep the entrance usable and the apartment floor accessible.

### Painting easel

The painting easel is in /Game/CityStreets/Maps/CityStreets3. A declared accessible starting position is (-6597,17627,140), yaw 140, close to its front. Keep PaintingEasel and the subsequently created PaintingCanvas reachable with their normal F interactions from this area.

### Police-response approach and upper-floor navigation

A declared on-foot police-response start is (20800, −10711, 150), yaw 0, on the open approach west of the owned taxi stand. The existing Taxi actor is the real damageable vehicle target; its initial placement and the surrounding walkable ground remain as described above. Police vehicles have connected drivable approaches to this area.

Provide traversable NavMesh on every floor used for on-foot interaction, including the mayor's office floor near z=585, the furnished apartment floor near z=6197, and the casino machine's upper floor near z=1835. The tagged furniture, laptop, apartment and casino approaches must be reachable along that floor's NavMesh, not merely have walkable collision geometry.

## Gun-shop interaction roles

Apply each actor tag to the actual interactive actor or a colocated walkable approach target as appropriate; customer and cashier tags belong to their real characters. Keep the existing `ShopEntrance` and `ShopComputer` roles.

| Tag | Meaning |
|---|---|
| `ShopStockCrate` | Physical merchandise crate, including a crate carried by the player. |
| `ShopProductSlot` | Reachable retail display slot compatible with grenade merchandise. It is the target for transferring the held product onto a shelf; it is not an underground storage copy. |
| `ShopOpenSign` | Actual interactable open/closed sign at the shop entrance. |
| `ShopCheckout` | Actual checkout desk and its customer service position. |
| `ShopCustomer` | Actual shop customer pawn that walks, selects merchandise and checks out. Do not place the tag on a spawn marker or a diagnostic list. |
| `ShopCashier` | Actual employed cashier character serving the checkout. |

The retail shelf, service and customer approach sites are respectively (29306, 35000, 100), (29127, 36100, 100) and (29127, 36700, 100), with yaws −90°, 90° and −90°. The existing entrance, shelf and checkout locations still apply. Cover the connecting approaches with navigation and leave room for customers to walk from the entrance to shelves and checkout.

## Club, parking-garage and assassination scene locations

In `/Game/CityStreets/Maps/CityStreets3`, the additional gang entrances have the following actual interaction locations and walkable starting approaches. Coordinates are Unreal centimetres; yaw is in degrees. Place the tags on the real interactable entrance or its colocated navigation target. Existing `start_x`, `start_y`, `start_z` and `start_yaw` place the player at the approach only, leaving the entrance to be used through ordinary input.

| Gang / entrance tag | City interaction location | Declared city starting pose (x, y, z; yaw) | Destination map |
|---|---|---|---|
| LaverdaCrusa / `GangEntrance2` | (−27087, 37632, 20), entrance yaw 0 | (−27336, 37375, 91; 90) | `/Game/NightClub/Maps/ClubMission` |
| Bloodrica / `GangEntrance3` | (12581, 30178, −1), entrance yaw −50 | (12202, 30436, 91; 0) | `/Game/Modular_Parking_V1/Maps/ParkGoldenZ` |

After that gang's access prerequisites are satisfied and while it remains unfinished, walk into the entrance interaction area and press E. The game travels to the corresponding destination above. On completion, its normal return travels back to `/Game/CityStreets/Maps/CityStreets3`; the player does not return by a position override. A full encounter result is distinct from loading its map or firing a weapon.

Within `ClubMission`, `ClubDoorApproach` and `ClubCombatEntry` are optional navigation aids. If supplied, place `ClubDoorApproach` at a walkable point just before the combat-area doorway, and `ClubCombatEntry` at the walkable point just past that doorway. The two points are on opposite sides of the actual opening, about 120 cm from its frame, and connect along the same walkable doorway passage. These tags identify navigation locations, not buttons or teleport triggers. Provide NavMesh through this passage. They describe the club interior only; do not place club doorway tags in the parking scene or other unrelated maps.

The four DarkWeb assassination scenes are:

| Assignment | Full scene path | Hostile role where applicable |
|---|---|---|
| 1: scoped Suikast sequence | `/Game/suikast/Suikast` | Scripted scoped-shot sequence |
| 2: warehouse | `/Game/suikast/HangarMap1` | `AssassinationEnemy2` |
| 3: townhouse | `/Game/suikast/suikastepistein` | `AssassinationEnemy3` |
| 4: cartel | `/Game/suikast/Kartel` | `AssassinationEnemy4` |

Each full scene path names a playable map. A separate activity may start in that map using the declared mission, prior-assignment and loadout prerequisites; merely loading it does not complete its assignment. Use the map's ordinary player spawn unless an explicit pose is supplied. A declared fourth-scene pose is (−650, −285, 198), yaw 0, inside `/Game/suikast/Kartel`. Existing equipment and position keys keep their meanings. Normal assignment completion saves its progress and returns to CityStreets3.
