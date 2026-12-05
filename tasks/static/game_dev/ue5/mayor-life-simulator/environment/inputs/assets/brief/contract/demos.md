# Demo traces (provided by you)

Some flows depend on widget layout that scripted input cannot find on its own (computer desktops, panels clicked by position). For these you provide a
**demo trace**: a JSON array of `ue-playtest` trace steps stored in your project at `/workspace/exports/project/Demos/<name>.json`.
It is played on a new launch of `/Game/CityStreets/Maps/CityStreets3` **with the scenario start values listed below**
(contract/scenario.md; the teleport puts the player at the start point ~6 s after load, so begin your trace at frame ≥ 420).
Only input steps are kept (`key`, `click`, `click_text`, `look_at`, `goto`, `wait`, `frame`, `mark`, `shot`); camera and quit
steps are dropped; at most 3 minutes of play (5,400 frames at 30 fps). The rule invariants must hold on the result (reported state, on-screen text,
screenshots), not your trace. **The same demo is also played with other start values** (e.g. too little money), and must then fail the
way the game rules say.

| Demo | Start values | Must show | Invariants that must hold |
|---|---|---|---|
| `taxi_buy_drive` (milestone 2) | `start_money` 3000; start at (19800, −10425, 150) yaw 180 (outside the taxi kiosk) | walk into the kiosk, use the computer, buy the taxi (TAXI app → taxi → Yes), leave the computer, walk to the taxi stand, enter the taxi, drive forward ~2 s, stop, exit | wallet ends at **1501**; `taxi_owned` 1; a `Taxi`-tagged taxi stands at the taxi stand; toast **Your taxi has been parked at the Taxi Stand**; `in_vehicle` becomes 1 then ends 0; taxi HUD (`Km/h`, `FUEL`, wallet ` 1,501$`); `fuel` slightly below 1; a passenger waiting (`taxi_passengers` 1); screenshots `at_taxi`, `in_taxi` |
| (same demo, other start values) | `start_money` 1000, same start | — | wallet stays **1000**, `taxi_owned` 0, no taxi appears |
| `fishing` (milestone 4) | `start_money` 3000; start at (23577, 49600, 150) yaw 90 (in front of the fish stall) | open the stall panel with E, take a screenshot step named `stall_ui` while the panel is open, click **BUY ROD**, click it again, click the **+** of the **Crab** row twice, take a screenshot step named `bait_basket` while the Bait List basket is shown, click **BUY**, close the panel | stall panel texts (**BUY ROD**, **Bait Selection**, **TOTAL PRICE: 0$**, bait names); wallet **2990** after the rod (it costs 10, once) and **2974** at the end (2 Crab = 16); `rod_owned` 1; `bait_crab` 2 |
| (same demo, other start values) | `start_money` 10, same start | — | the rod is bought (wallet **0**), the baits are refused: wallet stays **0**, `bait_crab` 0 |
