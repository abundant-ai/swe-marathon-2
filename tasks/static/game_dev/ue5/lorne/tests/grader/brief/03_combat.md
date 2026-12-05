# 3. Combat: weapon stance, attacks, the tutorial fight, enemies, loot

## Weapon stance and attacks
- **V** draws the equipped weapon (the spear from the back into the hands; combat idle) and sheathes it again. **1** selects/draws the
  melee weapon, **2** the bow. Report `in_combat` = 1 while drawn and `combat_type` = 1 for the melee weapon, 2 for the bow. Each switch
  plays a visible draw / switch animation. **Right Mouse** held: with the melee weapon a parry (report `combat_state` = 7 during it),
  with the bow the heroine aims (raises and draws the bow) until it is released.
- **Left Mouse** with the weapon drawn performs a melee attack (attack montage, combo when pressed again within the montage window);
  without a drawn weapon LMB does nothing. Rolls and parries spend stamina (light attacks do not); stamina never goes below 0 and
  regenerates after 2 s.
- Hits are traced from the weapon during the swing; a light hit reaches ~1.3 m.
- **Tab** toggles lock-on to the nearest enemy in front of the player: while locked, the heroine and the camera turn to keep facing
  the target and attacks are aimed at it, so strafing with A/D circles around the target; Tab again releases it.

## The tutorial fight (starting cave)
- **Valyrion**, the tutorial master, stands in the cave (contract/locations.md). Walking up to him and pressing **E** opens a dialogue
  window with his name **`Valyrion`** as the speaker and his lines; **Enter** advances the lines. Report `dialogue_open` = 1 while it is
  open. Movement is blocked during the dialogue.
- When the dialogue ends a **Training Berserker** enemy appears in the arena next to him and fights the player (health about 40-65, random; each hit of
  the player's light attack removes about 7 health (6.5-7.5 in the original); it hits back for about 1 health per hit). Every hit, in
  both directions, is applied with Unreal's standard damage (see the engine conventions in `00_overview.md`).
- Killing it gives **+5 experience**, shown as a pop-up **`+5`** / **`Experience`**, and it drops **Soul Dust** that is picked up
  automatically when walking over it: pop-up **`Soul Dust`** **`x<amount>`** (a random amount, e.g. `x119` or `x83`) and Souldust + that amount (the HUD/inventory Souldust counter shows the
  new total). The Soul Dust drop is an actor tagged `SoulDust` that disappears when picked up.
- Enemies react physically to the fight: a hit makes the enemy visibly flinch or stagger, and on death its body collapses physically
  (ragdoll or a death animation; in the original the killing blow knocks the body back so it tumbles and lands lying on the floor)
  before it dissolves and is removed (destroyed) after its despawn delay (about 2 s in the original, at most 10 s). An enemy must not simply vanish, freeze or pop into a lying pose
  (keyframes `kill_10`, `kill_25`, `kill_45`).

## Enemies in the world
- Every enemy actor carries the actor tag `Enemy`. Enemies are spawned by spawners (enemy shrines, event spawners, the invasion manager); the original's enemy family
  (stumplings, minions, wolves, bears, boars, undead, ...) is yours to build or approximate. Each has health, attacks the player when close, and gives
  its `Level Exp to Add` experience and a random drop when killed. Enemy health and damage scale with world tier
  (+40 % health per tier).
- Taking damage lowers `health` and flashes the hit reaction; health can not exceed its maximum.

## State reporting (milestone 3 keys)
`in_combat`, `dialogue_open` (plus every earlier key). `xp` and `souldust` must update when the kill and the pickup happen.
