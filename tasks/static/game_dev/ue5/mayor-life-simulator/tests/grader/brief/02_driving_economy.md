# 2. Driving economy: wallet, the taxi, driving, fuel, taxi job

Every rule below is what the original game does; it must work through real input, be reported through the `GameObserve` contract
(contract/observe.md) and be visible on screen. Sites are in contract/locations.md, scenario overrides in contract/scenario.md.

## Wallet (shared by every system)
- One wallet for the whole game, starting at **450** on a new game, shown on the HUD money row at all times (plain number).
- Every income and expense in every system goes through this wallet; report it as `money` (the reported value always equals the HUD).
- A purchase you cannot afford is refused: nothing happens and the wallet is unchanged (the original plays an error sound).

## Buying the taxi (taxi kiosk computer)
- The taxi kiosk is a small building east of spawn. Walk in through its **east doorway**, go to the desk at the north end and face
  the monitor; press **E**. The view blends to the monitor and a desktop with app icons and a mouse cursor appears.
- Desktop: a **TAXI** icon (top-left) opens the taxi app window **TAXI / MANAGEMENT** showing the taxi with **Price: 1499$**.
  Clicking the taxi asks **WOULD YOU LIKE TO BUY A TAXI?** with Yes / No buttons.
- **Yes** with at least 1499 in the wallet: the wallet drops by **exactly 1499**, the toast **Your taxi has been parked at the Taxi Stand**
  appears and a taxi is parked at the taxi stand (contract/locations.md). Report `taxi_owned` = 1. The taxi is an actor in the world
  carrying the actor tag `Taxi` (contract/observe.md); it exists only once the taxi is owned.
  Yes with less than 1499: nothing happens. **No** closes the question.
- **Buying again**: while a taxi is owned the purchase can be repeated: it charges another 1499 and moves the (single) taxi back to the
  stand.
- Screen layout (as in the original, keyframes `08`–`10`; the computer screen fills the view at 1280×720): the TAXI icon at about
  (199, 197), the taxi picture in the app at about (352, 322), and the question's **Yes** at about (515, 388–412) and No at about
  (672, 412); the texts TAXI, Yes and No are also clickable by their visible text.
- **Escape** leaves the computer (view returns to the player).
- The demo trace `taxi_buy_drive` (contract/demos.md) must show this whole flow; it is played with `start_money` 3000.

## Vehicles: enter, drive, exit
- Stand right next to the driver door and press **E**: the character gets in, the camera becomes a chase camera behind the car and the
  car is now the player's pawn (the player controller possesses the car; on exit it possesses the character again). Report
  `in_vehicle` = 1 (0 on foot).
- Drive: **W** throttle, **S** brake / reverse (holding S at a standstill reverses), **A/D** steer, **Space** handbrake (Chaos physics). The car is solid and collides with buildings, walls, props and other vehicles: driving into a wall stops it
  there — e.g. driving the taxi from the stand into the taxi kiosk's east wall leaves the car outside the kiosk, it never passes
  into the building. It never passes through other vehicles (AI traffic, parked cars) or pedestrians either: it is stopped by them or
  pushes them aside. Holding W from a standstill for 2 s on the open stand reaches at least 400 cm/s (about 14 km/h) and moves the car at least 4 m.
- **E** while (almost) stopped (≤ 40 cm/s) exits: the character stands next to the car on foot again, within about 3 m of it
  (`in_vehicle` = 0). Faster than 40 cm/s, E does nothing: the player stays in the car.
- While driving the taxi a taxi HUD shows the wallet (`1,501$` style, with a thousands comma), a **FUEL** bar, a speedometer
  (`000` **Km/h**: the car's current speed in km/h, i.e. |forward speed in cm/s| × 0.036 as a whole number, updated while driving) and
  the gear (`N`, `1`, `R`, ...).

## Fuel (taxi)
- Report the taxi's fuel as `fuel`, from 0 to 1. A bought taxi starts **full (1.0)**.
- Consumption: fuel drops by **0.000001 per cm driven** (|forward speed| × 1e-6 × Δt; about 10 km per tank). Standing still costs nothing.
- Below **0.35** the taxi log shows **RUNNING OUT OF GAS!** once. At **0** the engine gives no throttle and the taxi cannot move.
- There is **no refuelling** in the city (the original has no gas station for the taxi): fuel only goes down within a session.

## Taxi job
- As soon as the player owns a taxi, **one passenger** waits on a sidewalk somewhere in the city (one at a time; report
  `taxi_passengers` = number of passengers waiting for pickup, 0 or 1). The passenger is a character pawn standing on the navmesh,
  tagged `Passenger` (contract/observe.md).
- Pick-up: drive to within **10 m** (1000 cm) of the passenger, **stop** (≤ 5 cm/s) and **hold H** (horn). The passenger walks to the taxi
  and gets in when within 3 m: it then stops being a separate pawn in the street (it is destroyed, hidden, or attached to the taxi).
  Report `taxi_on_duty` = 1 while a passenger is aboard.
- A destination (another sidewalk spot) is chosen and marked with a destination marker: an actor tagged `TaxiDestination` that is
  spawned at the destination when the passenger gets in and removed when the ride ends (delivered or timed out).
  **fare = round(L × 0.005)** dollars and the **time limit = L × 0.003 s**, where L is the length in cm of the navigation path (Unreal
  navigation system, the city's navmesh) from the taxi's location at the moment the passenger gets in to the destination marker.
  Report the current fare as `taxi_fare` (0 when no fare is running).
- Drop-off: stop (≤ 5 cm/s) inside the destination marker (a marker about 5 m across; the taxi counts as inside when its body overlaps it) before the time runs out: the fare is added to the wallet (exactly once), the
  log shows **GREAT! YOU EARNED {fare}$**, the marker is removed, `taxi_on_duty` returns to 0 and, about 2 s later, the next passenger
  appears. Running out of time ends the ride when the time limit is reached: the marker is removed, `taxi_on_duty` returns to 0 and
  nothing is paid.
- The taxi HUD shows the ride timer **Time : MM : SS**, **Income : {fare}$** and short log lines
  (**TAKE THE NEW PASSENGER**, **MOVE THE PASSENGER TO THE TARGET LOCATION**, **GREAT! YOU EARNED {N}$**, **RUNNING OUT OF GAS!**).
- The passenger and destination spots are random, and the pickup/fare rules above are
  part of the game (`taxi_passengers` must become 1 once a taxi is owned).
