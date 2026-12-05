# State reporting contract (GameObserve)

The project contains the read-only plugin **GameObserve**. Report state through it whenever a value changes:
`ReportNumber(Key, Value)`, `ReportString(Key, Value)`, `ReportEvent(Name, PayloadJson)` (events: optional, for your debugging).

Reported values describe the game; the plugin also records the engine's own state alongside them: the map, the player pawn
(class, location, velocity, skeletal animation and pose, physics simulation), every spawned and destroyed actor, every damage event
(Unreal's standard `TakeDamage` / `OnTakeAnyDamage`), the actors carrying the tags below, playing audio components and **on-screen
UMG text** (only text that is actually visible: hidden, collapsed or fully faded widgets — effective opacity of the text, its ancestors
and user widgets below ~5% — do not count). Reported values must agree with what is shown and with what the engine simulates.

## Engine conventions (required)
- **Actor tags** (`AActor::Tags`, set when the actor spawns):
  - `Enemy` on every living hostile combatant pawn: wave enemies (soldiers, heavies, arachnids), the Area 98 shotgunners and ambush
    spawns. When an enemy dies it loses the tag at the moment of death (remove the tag, or destroy the actor); a corpse that stays for
    its death animation or ragdoll must no longer carry `Enemy`. So the number of `Enemy` actors is the number of living enemies.
  - Every living wave hostile also carries exactly one family tag: `EnemySoldier` for the ordinary armored shotgunner soldier variants, `EnemyHeavy` for the heavy supersoldier variant, or `EnemyArachnid` for arachnids. These are semantic roles, independent of class or asset names. Remove its family tag when it dies, together with `Enemy`. The family roles apply to actual enemies in the world; reporting a family name without a corresponding actor does not represent an encounter.
  - `Ally` on every allied soldier pawn (02_combat.md), removed when it dies.
  - `Kaiju` on the kaiju (one per campaign map). `Base` on the defended base actor (Map6, Map8). `Captive` on the Map5 captive
    group actor (removed with it after a rescue; the new group carries it).
  - `Grenade` on every live frag grenade projectile from creation until it explodes or is destroyed. These are physical actors that follow the thrown arc; a counter change without a projectile does not represent a throw.
  - `Captive` also identifies the current captive group on Map8, removed with the rescued group; any replacement group carries `Captive`. `Civilian` on civilian characters, `Vehicle` on ambient road traffic, `Turret` on flying security turrets, set when they spawn. These roles identify the actors themselves, so their world positions track their actual movement.
- **Death observation**: when a dead hostile pawn persists as a corpse, remove `Enemy` at death while the corpse is still present. If a hostile actor is destroyed immediately instead, it exposes a reflected numeric Actor property `Health` equal to its true current combat health through destruction: positive while alive, and at or below zero after lethal damage. A living actor removed by cleanup or despawning retains its positive health. A pawn with observable live `Enemy` removal and a persisting corpse does not need this reflected property. If an enemy exposes `Health`, it always means current combat health, not an unrelated value.
- **Standard damage**: the player, enemies, allies, the kaiju and the base take damage through Unreal's damage system
  (`UGameplayStatics::ApplyDamage` / `ApplyPointDamage` / `ApplyRadialDamage` → `TakeDamage`). Each of these actors loses exactly the
  damage it receives that way — whoever applies it, including damage applied from outside your own code with no causer — and dies
  at 0 health (an enemy then counts as killed); damage of the plain `UDamageType` class is never reduced by armour or resistances. If you override
  `TakeDamage`, call the parent implementation so the actor's `OnTakeAnyDamage` event still fires.
  The player's weapon hits must use it (below); other attacks may as well. Health values you report (`health`, `kaiju_health`, `base_health`) drop by exactly
  that amount. The player's weapon hits are applied with the player pawn as the damage causer.
- **Counts agree with the world**: `wave_enemies_alive` equals the number of living wave enemies (`Enemy` actors of the current
  round); `enemies_killed` rises by one for every enemy death (any killer) until the map's kill threshold is reached. Report each key at least once after a map starts and again on every change.
The plugin is read-only: do not modify it.

| Key | Type | Meaning | Milestone |
|---|---|---|---|
| `level` | string | Short name of the current map: `Map_01`, `Map2` … `Map8` (menus: `LVL_MainMenu`, `Intro`) | 1 |
| `health` | number | Player health (starts at 2000) | 1 |
| `health_max` | number | 2000 | 1 |
| `mission_title` | string | Current mission title exactly as in MISSIONS (e.g. `It Comes…`) | 1 |
| `mission_time_left` | number | Mission timer in seconds (`MM : SS''` on the HUD = MM*60+SS) | 1 |
| `player_dead` | number | 1 while the player is dead (before respawn), else 0 | 2 |
| `wave` | number | Current enemy wave/round number (starts at 6 on every map) | 2 |
| `wave_enemies_alive` | number | Wave enemies spawned and still alive | 2 |
| `enemies_killed` | number | Enemies killed this mission (any killer: player or buddies); starts at `start_kills` if given | 2 |
| `kaiju_active` | number | 1 once the kaiju has been activated on this map, else 0 | 2 |
| `kaiju_health` | number | Kaiju health (starts at 65000) | 2 |
| `objectives_completed` | number | Number of completed objectives (0 while running; 2 when the mission is completed) | 3 |
| `kills_required` | number | Kill threshold of the map (Map4: 300, Map7: 500, Map8: 1000) | 3 |
| `civilians_saved` | number | Captives rescued (Map5) | 4 |
| `base_health` | number | Health of the defended base (Map6, Map8) | 4 |
| `weapon_slot` | number | Equipped weapon slot 1–3 (3 = sci-fi SMG at spawn) | 2 |
| `weapon_equipped` | number | 1 while a weapon is drawn, 0 when holstered through the wheel | 2 |
| `ammo_clip`, `ammo_reserve` | number | Rounds in the equipped weapon's magazine / reserve (SMG at spawn: 30 / 15) | 2 |
| `grenades` | number | Grenades left (starts at 10; −1 per throw) | 2 |
| `aiming` | number | 1 while the player aims (Right Mouse held), else 0 | 2 |
| `shots_fired` | number | Shots the player has fired on this map (cumulative, +1 per bullet; reset on map load) | 2 |
| `melee_toggles` | number | Increases (by any amount ≥ 1) each time the player performs a melee attack (Q); cumulative per map | 2 |

Equipped-weapon reporting: `weapon_slot` identifies the weapon currently used to fire: 1 is revolver, 2 is automatic rifle, and 3 is sci-fi SMG (equipped at spawn).
