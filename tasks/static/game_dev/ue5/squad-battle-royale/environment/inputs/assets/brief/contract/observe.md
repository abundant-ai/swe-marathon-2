# State reporting (GameObserve)

The start project contains the plugin **GameObserve**, our telemetry and input-playback hook. It is read-only: do not modify it. Report the game's state through it whenever a value changes:
`ReportNumber(Key, Value)`, `ReportString(Key, Value)` and, if you want them for your own debugging, `ReportEvent(Name, PayloadJson)`. Read the scenario values of [scenario.md](scenario.md) with `TryGetScenarioNumber`, `TryGetScenarioString` and `TryGetScenarioBool`.

Every running copy of the game has its own GameObserve: the host and each client report separately. Alongside what you report, the plugin records what the engine itself is doing in that process: the map, the local player's pawn (class, position, velocity, skeletal animation and pose, physics), every actor spawned and destroyed, every damage event, the actors carrying the tags below, playing sounds and the UMG text actually visible on screen. Reported values must agree with what is shown and with what the engine simulates. A value that is only reported is not a feature.

Report each key at least once after a map loads and again on every change.

## Reported by every process, about its own player

| Key | Type | Meaning |
| --- | --- | --- |
| `phase` | string | `menu`, `room`, `countdown`, `playing` or `result` |
| `my_squad` | number | 1 to 10, or 0 when unseated |
| `my_seat` | number | 1 to 4, or 0 |
| `ready` | number | 1 when this player is ready |
| `state` | string | `none` outside a round; in one: `alive`, `knocked`, `watching` (eliminated, watching a squadmate) or `out` |
| `health` | number | This player's health |
| `weapon` | string | Gun in hand: `ar`, `sr`, `sg` or `none` |
| `weapon_slot` | number | 1 or 2, or 0 with empty hands |
| `ammo_loaded`, `ammo_reserve` | number | Rounds in the gun in hand and in its reserve |
| `fire_mode` | string | `semi`, `auto`, `bolt`, `single` or `none` |
| `aiming` | number | 1 while aiming |
| `scope` | number | 1 when the gun in hand has the 4x scope |
| `helmet`, `vest` | number | Worn level: 0, 1 or 2 |
| `kits` | number | First-aid kits carried |
| `in_vehicle` | number | 0 on foot, otherwise the seat: 1 is the driver |
| `outside_zone` | number | 1 while outside the safe circle |
| `reviving` | number | Progress of a revive this player is giving or receiving, 0 to 1; 0 when none |
| `compass` | number | Camera heading in degrees clockwise from north, 0 to 360 |
| `watching` | string | Name of the squadmate being watched, empty otherwise |
| `players_alive`, `squads_alive` | number | The counts shown on the HUD |
| `zone_seconds` | number | The countdown shown on the HUD, in seconds |

## Reported by the host as well, about the match

| Key | Type | Meaning |
| --- | --- | --- |
| `players_connected` | number | Players in the room |
| `round` | number | Rounds started in this room, 0 before the first |
| `zone_phase` | number | 1 to 5; 0 before play and 6 once there is no safe area |
| `zone_holding` | number | 1 during a hold, 0 during a shrink |
| `zone_x_m`, `zone_y_m`, `zone_radius_m` | number | The current safe circle |
| `zone_next_x_m`, `zone_next_y_m`, `zone_next_radius_m` | number | The circle it is heading for |
| `winner` | number | 0 while undecided, the winning squad's number, or −1 for a draw |

## Engine conventions

These let the plugin count and measure things in the running world. They are part of the contract.

- **Actor tags**, set when the actor spawns and kept true as things change:
  - `Player` on every player's character that is still in the round, knocked down or not. Remove it at elimination.
  - `Squad01` to `Squad10` on each player's character, for its squad.
  - `Knocked` on a character while it is knocked down.
  - `Body` on the searchable body left by an elimination.
  - `Loot` on every item lying in the world, with a second tag naming it by id, such as `ar` or `helmet2`.
  - `Car` or `Motorbike` on each vehicle, and `Vehicle` on both.
  - `ZoneWall` on the actor that draws the wall.
  - `Projectile` on every live projectile from the muzzle until it stops.
- **Health property**: each `Player` character has a numeric property named `Health` holding its true current health.
- **Standard damage**: players take damage through Unreal's damage system (`ApplyPointDamage` and `ApplyDamage`, arriving in `TakeDamage`). A gun's hit is applied with the shooter's character as the damage causer. If you override `TakeDamage`, call the parent so `OnTakeAnyDamage` still fires. Damage of the plain `UDamageType` class with no causer is taken in full by whoever receives it, whatever their armour or squad; that is how tooling hurts a player on purpose.
- **Counts agree with the world**: `players_alive` equals the number of `Player` characters, and `squads_alive` the number of squads that have one.
