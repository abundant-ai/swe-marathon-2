# 2. Combat: waves, enemies, allies, damage, death, the kaiju

All numbers below are what the original does, on Map_01 unless stated otherwise.

## Wave system (every campaign map)
- **7 seconds** after a campaign map starts, round music starts and the original adds a centred `Round  N Started` text widget, but on the
  target platform it is never drawn (it stays fully transparent), so showing it on screen is optional. One enemy spawns at **every enemy spawn point** of the map (`enemy_spawn_point` in contract/locations.json, the original's `TargetPoint`s), so right after a round spawns the number of living enemies equals the map's spawn-point count: Map_01 33, Map2 57, Map3 59, Map4 39, Map5 36, Map6 53, Map7 44, Map8 69. Every enemy carries the actor tag `Enemy` while alive (contract/observe.md). Report `wave` (= N)
  and `wave_enemies_alive`.
- The round counter starts at **6** on every map (the original's counter; keep it) and increases by one each time every enemy of
  the current round is dead — and only then: while any enemy of the round is alive the round number does not change; during the cooldown the text **`The next wave begins in  NN seconds.`** counts down, then the next round spawns the same way (`Round  7 Started`, …).
- Enemy types: armored shotgunner soldiers (three variants, picked at random per spawn); on maps whose
  wave is a **swarm** (Map2) the waves are arachnid spiders instead; Map7 waves are the heavy "supersoldier" variant; Map8 mixes
  arachnids and heavies (03/04 per map). Enemies use the navmesh, take cover and shoot at the player and allies.
- Every wave enemy killed (by anyone, also by damage applied from outside your code) increments `enemies_killed` by exactly one (it starts at 0 on each map,
  or at `start_kills`, contract/scenario.md).

## Characters are animated
- Every character — the player, every enemy type (shotgunners, heavies, arachnids), allied soldiers and the kaiju — is a skeletal
  mesh whose bones animate while it moves (walk/run/attack cycles), never a sliding static mesh or capsule; the player's melee strike
  is a clearly visible animation.
- Standing characters play an idle cycle (breathing / weapon sway), never a frozen, bind or T-pose.
- The player and the allied soldiers use a humanoid skeleton with standard leg bone names (UE mannequin
  `pelvis`/`thigh_l`/`calf_l`/`foot_l`/`ball_l` or Mixamo `Hips`/`LeftUpLeg`/`LeftLeg`/`LeftFoot`/`LeftToeBase` and their right-side
  counterparts) and keep a natural leg pose while standing: feet below the hips with the lower foot on the ground at the capsule
  bottom, knees bending forward, toes pointing forward, left leg on the left, human thigh/shin proportions.

## Allies and ambient life
- Allied soldiers (exactly 6 on Map_01, 8 on Map2, 14 on Map3, 13 on Map4, 14 on Map5, 14 on Map6, 23 on Map7, 29 on Map8 when the map starts; positions in contract/locations.json `ally_soldier`; each allied soldier pawn carries
  the actor tag `Ally`, contract/observe.md) with burst rifles / SMGs fight the
  waves on their own and get most kills early on.
- Civilians walk around the street blocks (`civilian` positions); flying security turrets patrol above the streets (`flying_turret`).
- Ambient civilian pedestrians and road vehicles move through the streets, and flying security turrets patrol above them. Their roles are `Civilian`, `Vehicle` and `Turret`. Motion is their actual world-position change; an actor can move without reporting a nonzero velocity.

## Damage, death, respawn
- Combatants take damage through Unreal's standard damage events (`ApplyDamage` / `ApplyPointDamage` / `ApplyRadialDamage` → `TakeDamage`;
  contract/observe.md): the player, every enemy, ally, the kaiju and the base lose exactly the damage they receive that way, from any
  source, and die at 0 health.
- Enemies damage the player: health starts at **2000** and drops while waves are active (Map_01: roughly 50–100 per 10 s near the spawn).
- Combatants react physically to hits and deaths as in the original: a shot enemy or ally shows a hit reaction (impact/blood,
  flinch), and a killed one collapses with a ragdoll or death animation, falls to the ground and is removed later, rather than
  vanishing or freezing; the player's own death shows the same kind of collapse before the GAME OVER screen (reference keyframe
  `death_ragdoll`): the body goes limp (ragdoll) or plays a death animation, and it no longer moves on movement input.
- At health ≤ 0 the player dies: `player_dead` = 1, death camera, the text **GAME OVER** (large, centred) appears, the game pauses
  for ~3 s and then **the current map is reloaded** from its start (health 2000, timer and rounds reset, `player_dead` 0).
- Use the scenario value `start_health` (contract/scenario.md) so a session can reach death quickly.

## The kaiju
- Every map has a giant kaiju waiting hidden above its lair (locations). After the map's `MonsterActivateTime` seconds (Map_01: 0,
  i.e. immediately; Map2–Map4, Map6, Map7: 240; Map5: 20; Map8: 340) it appears (`kaiju_active` = 1; until then the kaiju actor is hidden in game, e.g. `SetActorHiddenInGame(true)`, and it is shown at that moment), walks toward the player through the
  city smashing objects, and after `MonsterDeactivateTime` seconds (240; Map8 340) walks back to its lair, then repeats.
- Kaiju health **65000** (`kaiju_health`); it carries the actor tag `Kaiju`, and its health falls by exactly the damage it receives (standard damage events, any source); allies' fire damages it (Map_01: it starts dropping within ~30 s, in steps of 50–100).
  It roars and becomes enraged below thresholds and can call airstrikes (graph names `RoarHealth`, `EscapeHealth`, `Airstrike`).

## Player weapons
Measured on the original through injected keyboard/mouse input:
- Loadout at spawn: three slots, **1** revolver, **2** automatic rifle, **3** sci-fi SMG (**equipped**); magazines 6 / 30 / 30, reserves
  10 / 30 / 15; **10 grenades**. Report `weapon_slot` (3), `ammo_clip` (30), `ammo_reserve` (15), `grenades` (10), `aiming` (0).
- The soldier holds the equipped rifle/SMG in both hands with the barrel along the character's aim direction, in idle,
  while aiming and while firing, and keeps it aligned through the walk and sprint cycles, as in the reference keyframes
  `char_side_idle`, `char_side_aim`, `char_side_fire` and `char_front` (`reference/keyframes/`). Walking and sprinting animate a
  stride cycle, and the idle, aim and melee poses are visibly different.
- **Left Mouse fires** hitscan shots (line trace from the muzzle towards the crosshair; SMG damage 13–17 per hit, applied as point
  damage — with the player pawn as damage causer — to whatever the trace hits). Holding it is **full-auto** (SMG: one shot every 0.06 s, so a 1 s hold fires well over 6 shots);
  firing stops as soon as the button is released and never happens without input. Count every shot in `shots_fired`.
- **Right Mouse (hold) aims**: over-the-shoulder aiming camera with a crosshair; `aiming` is 1 while held and returns to 0 on release.
  Firing works both from the hip and while aiming.
- **Middle Mouse throws a grenade**: −1 `grenades` per throw, a frag grenade projectile flies along an arc and explodes after a fuse.
- **Q melee attack**: the character plays a melee strike montage (rifle-butt/punch) with a short cooldown; increase `melee_toggles`.

Further weapon controls (part of the design; implement them):
- **R** reloads the equipped weapon from its reserve. In the original, the magazine counter of these three (non-laser) weapons does
  not go down when firing, so a reload on a full magazine changes nothing.
- Weapons are switched with the **radial weapon wheel**: hold **I** (the wheel appears and the mouse cursor is shown), move the
  mouse from the screen centre towards a section — **right** revolver (slot 1), **below** automatic rifle (slot 2), **left** SMG
  (slot 3), **above** no weapon (holster) — and release **I**: the soldier holsters / draws (animation) and `weapon_slot` /
  `weapon_equipped` change. As in the original, choosing the revolver as the first choice does nothing (the wheel starts at slot 1
  while the soldier holds slot 3); in our measurements the revolver also did not equip right after the SMG. 1 / 2 / 3 and T are not
  bound in the original.
- The SMG, automatic rifle and revolver each fire at living enemies after being equipped. Their hits use Unreal's standard damage events with the player pawn as damage causer, and each fired bullet increases `shots_fired`. Selecting a weapon through the wheel changes `weapon_slot` before its next shot. Rifle and revolver hits can kill enemies; killed enemies follow the death observation contract. The original's full magazine counters for these non-laser weapons remain unchanged by firing.

Additional grenade behavior: each accepted throw creates a physical frag projectile carrying `Grenade`. Its fuse is 3 seconds; the blast damages hostile soldiers within 600 cm, with 350 damage at the centre falling linearly to zero at the edge, and lethal damage kills the soldier. For grenade and melee combat, a custom damage interface is also supported instead of standard `OnTakeAnyDamage`; true combat health still decreases and living/dead `Enemy` tags and `Health` follow contract/observe.md.

For equipped-weapon play, choose the automatic rifle through the wheel before choosing the revolver; the revolver then equips and fires.
