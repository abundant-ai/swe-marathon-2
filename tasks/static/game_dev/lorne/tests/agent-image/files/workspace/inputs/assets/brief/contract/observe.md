# State reporting contract (GameObserve)

The project contains the read-only plugin **GameObserve** (`UGameObserveSubsystem`). Your game reports its state through it,
from Blueprint or C++:

- `ReportNumber(Key, Value)`: numeric state (booleans as 0/1)
- `ReportString(Key, Value)`: text state
- `ReportEvent(Name, PayloadJson)`: optional, for your own debugging
- `GetScenarioNumber(Key, Default)`: start overrides (see `scenario.md`)

Report every key below **once when the gameplay world starts and again whenever it changes** (reporting it every frame is fine).
Reporting is necessary but **not sufficient**: the game is also observed independently (pawn class, location, speed, animation,
attached actors, every visible screen-space text, audio, frame time) — text is on screen only when it is actually visible: hidden,
collapsed or fully faded widgets (effective opacity of the text, its ancestors and user widgets below ~5%) are not on screen — and the reported values must agree with what is shown
and enacted. A value must be shown or enacted, not only reported; a HUD number must equal the reported number.

| Key | Type | Meaning | Milestone |
|---|---|---|---|
| `health` | number | Player health (current) | 1 |
| `stamina` | number | Player stamina (current) | 1 |
| `level` | number | Player level (HUD `LEVEL n`) | 1 |
| `xp` | number | Experience collected toward the next level | 1 |
| `xp_to_next` | number | Experience needed for the next level (leveling table row of the current level) | 4 |
| `souldust` | number | Souldust currency | 1 |
| `world_tier` | number | World tier (HUD `World Tier: n`) | 1 |
| `wave_number` | number | Number of the next invasion wave (HUD `Wave n in:`) | 1 |
| `paused` | number | 1 while the game is paused (pause menu), else 0 | 1 |
| `in_air` | number | 1 while the player is airborne (jumping/falling/gliding), else 0 | 1 |
| `crouched` | number | 1 while crouched, else 0 | 1 |
| `gliding` | number | 1 while the glider is open | 2 |
| `swimming` | number | 1 while swimming | 2 |
| `in_combat` | number | 1 while the weapon is drawn (combat stance) | 3 |
| `dialogue_open` | number | 1 while a dialogue window is open | 3 |
| `inventory_weight` | number | Carried weight | 4 |
| `inventory_weight_max` | number | Maximum carry weight | 4 |
| `ability_points` | number | Unspent talent (ability) points | 4 |
| `stat_points` | number | Unspent attribute points | 4 |

The plugin is read-only: do not modify it.

## Home resource and Power Core observations

- `load_finished`:1 after the gameplay world is ready for normal movement/interactions, 0 while loading.
- `loading_open`:1 while the loading overlay is actually visible, otherwise 0.
- `core_durability`: actual current durability of the active built Power Core (100000 initially). The Base actor also exposes real numeric properties `Durability` and `MaxDurability`; they are the same values used for gameplay, not separately scripted counters. Its terminal durability is nonpositive when destroyed (overkill may take it below 0).
- The built Power Core carries actor tag `Base`. Actual invasion attackers carry `Invader` as well as the existing `Enemy` tag. Harvestable trees carry `WoodNode`. These are semantic roles; no particular class or mesh name is required.
- Hostile damage to the Power Core uses Unreal's normal damage path so `OnTakeAnyDamage` observes it. The attacking Invader is the causer or instigator, including when its weapon/projectile delivers the hit. Core loss shows `You died`, `Try again?`, `Start Over`, `Last Save`; heroine death with a living core does not mean core loss.

## Equipment and abilities

Additional semantic roles and state meanings are in `release_systems.md`; boss identity and site tags are in `bosses.md`.
