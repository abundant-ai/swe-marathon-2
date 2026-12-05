# 5. Weapons and combat

Three guns, each with its own silhouette, held pose, sound and firing effect. A player should know which one a squadmate picked up without reading a label.

| | Assault rifle | Sniper rifle | Shotgun |
| --- | --- | --- | --- |
| Ammunition | Rifle rounds | Rifle rounds | Shells |
| Magazine | 30 | 5 | 2 |
| Firing | Semi or auto, 600 rounds a minute | Bolt action, one shot every 1.6 s | One shot per press, 0.4 s apart |
| Projectiles per shot | 1 | 1 | 8 pellets in a 3-degree cone |
| Damage per projectile | 24 | 75 | 11 |
| Muzzle speed | 700 m/s | 800 m/s | 350 m/s |
| Reload | 2.2 s | 3.0 s | 2.4 s |
| Takes the 4x scope | Yes | Yes | No |

## Firing

Left mouse fires the gun in hand. **B** switches the assault rifle between **SEMI** and **AUTO**; a fresh one starts on SEMI, and each rifle remembers its own setting. In SEMI, holding the button fires once. In AUTO it fires until released or empty. An empty gun clicks and stays empty until reloaded.

**R** reloads from the matching reserve. A finished reload moves exactly as many rounds out of the reserve as it adds to the gun. Switching slot, entering a vehicle, using a first-aid kit, being knocked down or dying interrupts an unfinished reload, and an interrupted reload adds nothing, then or later.

## Aiming

Right mouse held aims. The horizontal field of view is 90 degrees normally, 60 degrees when aiming without a scope, and 22.5 degrees through the 4x scope, so a window looks four times as wide through the scope as it does unaimed. The scope view has a dark rim and a reticle. Each player aims on their own screen only.

## Shots travel

Every projectile is a thing in the world. It leaves from the muzzle of the gun the shooter is holding, not from the camera or a point in front of the body. It moves at its muzzle speed and falls with a constant 9.8 m/s² and nothing else: at time *t* it is at its start plus its starting velocity times *t* plus half of gravity times *t* squared. What the players see and what the host tests for a hit are the same path. A longer shot shows more drop and arrives later.

The muzzle flash appears at the muzzle and stays attached to it when the gun kicks. The first visible frame of a tracer touches the barrel opening, in the shooter's view and in a squadmate's.

## Hits

A projectile stops at the first solid thing it meets. A wall stops a shot even when the camera can see round its edge. Scenery throws off dust or chips at the point of impact. A player who is hit shows a short puff at the point of contact and flinches. A second player watching should see which surface was hit.

| Where it lands | Damage |
| --- | --- |
| Head | Twice the projectile's damage |
| Anywhere else | The projectile's damage |
| Helmet worn, head hit | Reduced by 30% at level 1, 40% at level 2 |
| Vest worn, torso hit | Reduced by 30% at level 1, 40% at level 2 |

Round the result to the nearest whole point, halves up. Arms and legs are not covered by the vest.

Players start a round with 100 health. Only opposing players and the zone cause damage. Shots from a squadmate do nothing. Health does not come back by itself. What happens at zero is in [chapter 8](08_knockdown_elimination_result.md).

## Seen from both sides

Firing through a doorway, stepping behind a wall and changing stance look the same from both players' screens. The sound, the visible action and the health change line up closely enough that two people watching the same exchange agree on what happened. Opaque cover hides an opponent and their name.
