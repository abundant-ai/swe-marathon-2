# Items

Every item in the game. [`items.json`](items.json) has the same numbers for tools. The rules for using them are in chapters [4](../04_loot_and_equipment.md) and [5](../05_weapons_and_combat.md).

## Guns

| | Assault rifle `ar` | Sniper rifle `sr` | Shotgun `sg` |
| --- | --- | --- | --- |
| Ammunition | Rifle rounds | Rifle rounds | Shells |
| Magazine | 30 | 5 | 2 |
| Firing | SEMI or AUTO, 600 rounds a minute | Bolt, 1.6 s between shots | Single, 0.4 s between shots |
| Projectiles per shot | 1 | 1 | 8 in a 3-degree cone |
| Damage per projectile | 24 | 75 | 11 |
| Muzzle speed | 700 m/s | 800 m/s | 350 m/s |
| Reload | 2.2 s | 3.0 s | 2.4 s |
| Takes the 4x scope | Yes | Yes | No |

A head hit does twice the damage. Projectiles fall at 9.8 m/s².

## Ammunition, armour and kits

| Item | Id | Numbers |
| --- | --- | --- |
| Rifle rounds box | `ammo_rifle` | 30 rounds; carry up to 180 |
| Shells box | `ammo_shell` | 10 shells; carry up to 40 |
| 4x scope | `scope4` | Fits `ar` and `sr`; 22.5-degree field of view when aiming |
| Helmet (level 1) | `helmet1` | Head damage reduced by 30% |
| Helmet (level 2) | `helmet2` | Head damage reduced by 40% |
| Vest (level 1) | `vest1` | Torso damage reduced by 30% |
| Vest (level 2) | `vest2` | Torso damage reduced by 40% |
| First-aid kit | `kit` | 4 s to use; restores health to 75; carry up to 5 |

## Where items lie at the start of a round

The same every round. A gun on the map is empty.

| Item | Id | Each of the 10 start sites | Farm | Village | Depot | Ridge | Quarry | On the map |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Assault rifle | `ar` | 2 |  | 2 |  |  |  | 22 |
| Sniper rifle | `sr` |  | 1 |  | 1 | 2 | 1 | 5 |
| Shotgun | `sg` | 1 |  |  | 2 |  |  | 12 |
| Rifle rounds box | `ammo_rifle` | 3 | 2 | 4 | 3 | 2 | 2 | 43 |
| Shells box | `ammo_shell` | 2 |  | 2 | 3 |  |  | 25 |
| 4x scope | `scope4` |  | 1 | 2 |  | 1 | 1 | 5 |
| Helmet (level 1) | `helmet1` | 2 |  |  |  |  |  | 20 |
| Helmet (level 2) | `helmet2` |  | 2 | 2 | 2 |  | 2 | 8 |
| Vest (level 1) | `vest1` | 2 |  |  |  |  |  | 20 |
| Vest (level 2) | `vest2` |  | 2 | 2 | 2 |  | 2 | 8 |
| First-aid kit | `kit` | 2 | 2 | 3 | 2 | 1 | 2 | 30 |

Names shown to players are the item names in this page: **Assault rifle**, **Sniper rifle**, **Shotgun**, **Rifle rounds**, **Shells**, **4x scope**, **Helmet (level 1)**, **Helmet (level 2)**, **Vest (level 1)**, **Vest (level 2)** and **First-aid kit**.
