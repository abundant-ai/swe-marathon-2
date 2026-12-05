# 4. City life: home and sleep, the day counter, fishing

Every rule below is what the original game does. Sites: contract/locations.md; scenario overrides: contract/scenario.md.

## Home, sleep and the day counter
- The player's starter home is a rooftop apartment. Its street door is a trigger just north of spawn (contract/locations.md):
  stand in it and press **E**: a loading screen shows and the player arrives in the apartment (about 6,000 cm up, z ≈ 6197).
- **Bed**: in the apartment, stand in front of the bed and press **E**. Sleeping is only possible **at night** (from 21:00 until the
  next morning; between 9:00 and 21:00 pressing E at the bed does nothing: the clock and the day stay unchanged). Sleeping shows a sleep screen, blocks input for ~5 s (movement keys do not move the player while it is shown) and sets the clock to
  **9:00** the next morning (`time_of_day` jumps to 9.0 within ~6 s of pressing E).
- **Day counter** (HUD `Day:N`, reported as `day`): it increases by 1 every time the clock enters daytime (9:00), so sleeping through
  the night advances it by exactly 1, and so does staying awake until the running clock reaches 9:00. A new game shows `Day:1` once the city has loaded (the first morning counts).
- The clock keeps running at 1.40 game-minutes per real second (milestone 1); 21:00 is reached about 8.5 real minutes after 9:00.

## Fishing
Order of operations (each step through real input; sites in contract/locations.md):
1. **Stall panel.** Stand in front of the fish stall and press **E**: the fishing panel opens with the mouse cursor: a **Caught Fish**
   list with **TOTAL PRICE: {N}$** and **SELL**, a **BUY ROD** button, and **Bait Selection** listing **Worm, Crab, Mussel, Sardine,
   Squid, Small Lure, Large Lure, Red Bait, Galjoen**, each with the number owned (all 0 on a new game) and a small **+** button at
   the right end of its row (keyframe `23_fish_stall_panel`). **Escape** (or walking away) closes the panel. BUY ROD, BUY and SELL
   are text buttons labelled exactly so. The panel follows the original's layout: at 1280×720 the **+** of the Crab row is at about
   (1194, 125) (the rows are 47 px apart, Worm at y ≈ 78), BUY ROD at about (546, 526), the basket's BUY at about (640, 470) and
   SELL at about (228, 527).
2. **Rod.** **BUY ROD** (once per game) costs **10** (wallet −10) and gives the player a fishing rod (`rod_owned` = 1); further clicks
   do nothing. With less than 10 nothing happens.
3. **Bait.** Each click on a row's **+** puts one bait of that kind into a basket; as soon as the basket is not empty a **Bait List**
   panel shows the basket with **TOTAL PRICE: {N}$** and a **BUY** button (keyframe `32_stall_bait_basket`). **BUY** pays the basket
   total (wallet −N) and adds the baits to the counts (`bait_<kind>` rises by the number bought, and the row's count shows it). If the
   wallet cannot cover the total, nothing is bought and the wallet is unchanged. Prices per bait: **Worm 6, Crab 8, Mussel 8,
   Sardine 11, Squid 12, Small Lure 15, Large Lure 15, Red Bait 19, Galjoen 21** dollars. The rod (step 2) and the baits (step 3)
   can be bought in either order, also bait before the rod (the original accepts both).
4. **Equip on the pier.** The rod works only on the pier, within ~2 m of the fishing spot (contract/locations.md). There, with a rod
   owned, **F** equips it (the rod is in the player's hands, `rod_equipped` = 1, keyframe `29_fishing_pier_rod`; F again unequips). Away from the pier F does nothing
   (no rod in hand, no cast); walking off the fishing spot puts the rod away.
5. **Select the bait** (after equipping): **O** opens the fishing inventory (the **Bait Selection** list with the counts); click a
   bait's name (its count must be above 0) to put it on the rod, then **O** closes the inventory. Selecting before the rod is in hand
   does nothing.
6. **Cast.** Facing the water, the **left mouse button** casts: a float (**bobber**, an actor tagged `Bobber`) lands in the water
   in front of the pier and one bait of the selected kind is used up (`bait_<kind>` −1). Report `fish_state` = 1 while the line is
   in the water. Without a selected bait (or with its count at 0), or when aimed away from the water (e.g. at the sky), the cast is refused:
   nothing is used up and no bobber appears (the original may show a short notice such as "No bait Equipped"). The left mouse button while waiting
   reels the line back in (cancels).
7. **Bite.** **4–6 s** after the cast (5 ± 1 s) a fish bites: report `fish_state` = 2 while it
   bites. Clicking the **left mouse button** during the bite hooks the fish (`fish_state` = 3 while the fish is on the line).
8. **Reel minigame** (keyframe `30_fishing_reel`). A catch meter starts at 25 of 100. The line alternates between **slack** and **tension** (the screen is tinted
   while in tension); report `line_state` = 1 in slack, 2 in tension (0 when no fish is on the line). **Hold the left mouse button
   in slack** to reel in (the catch meter rises); **hold the right mouse button in tension** to give line (reeling in tension
   strains the line). Every 3–5 s a key prompt **Q** or **E** appears for about 1 s (report `qte_key` = 1 for Q, 2 for E, 0 when
   none): pressing the shown key adds 10 to the catch meter, missing it costs 10 (pressing Q or E when no prompt is shown is not part
   of the minigame). When the catch meter is full (**100**) and the left mouse button is **released**, the fish is landed: the hooked
   fish (an actor tagged `HookedFish` while it is on the line) is pulled up to the pier and added to the caught fish (`fish_count`
   +1) with a message; at 0 the fish escapes, and if the line strain reaches its maximum the line breaks (`fish_count` unchanged in
   both cases). A player following these controls lands nearly every fish within ~5–15 s.
9. **Catch.** Which fish bites is random. In the harbour water the catch is one of several cichlids (white, blue, black, gold,
   yellow), a **Sardine** or a **Tuna**, each with a random weight (roughly every other fish is a tuna). A caught fish appears in the stall's **Caught Fish** list with
   its name and weight in kg (e.g. `Tuna 6.647 kg`).
10. **Sell.** At the stall, **SELL** adds the **TOTAL PRICE** shown for the caught fish to the wallet (every caught fish is sold at
   once; price = the species' price per kg × the fish's weight, a tuna pays roughly 5$ per kg (a 20 kg tuna about 100$), a cichlid a few dollars, a sardine a few cents; the wallet then holds cents, and the HUD shows the whole-dollar part) and empties
   the list (`fish_count` = 0). With nothing caught SELL does nothing.

Report `rod_owned`, `rod_equipped`, `fish_count`, `bait_<kind>` (`bait_worm`, `bait_crab`, `bait_mussel`, `bait_sardine`,
`bait_squid`, `bait_small_lure`, `bait_large_lure`, `bait_red_bait`, `bait_galjoen`), `fish_state`, `line_state` and `qte_key`
(contract/observe.md). The demo trace `fishing` (contract/demos.md) must show the stall purchases; the cast, bite, reel and sale are
played with the keys above.

## Missions
A new game starts a chain of missions shown in the HUD mission panel (title and task text). Missions 1–5:

| # | Title | Task text | Completed when |
|---|---|---|---|
| 1 | **Enter Your First Home** | Enter your free starter home and check out your resting area | the player enters the apartment through its street door (E in the door trigger) |
| 2 | **Open the Guide** | Press H to open the guide and learn the game mechanics | the player presses **H** (the guide opens) |
| 3 | **Start Fishing** | Buy a fishing rod | BUY ROD at the fish stall |
| 4 | **Sell the fish** | Earn $1,500 by fishing | the wallet reaches **1500** or more (checked continuously while mission 4 is active) |
| 5 | **Buy a Taxi** | Purchase your first taxi from the Taxi Station | the taxi is bought at the kiosk computer (02_driving_economy.md) |

When a mission is completed the next one starts within a few seconds and the panel shows it. Missions give no money. Report
`mission` = the number of the active mission (1 on a new game). The mission progress is part of the autosave (05_integration.md).
Later missions (the gun store, the dark web, the elections) belong to the original but are not part of this brief.
