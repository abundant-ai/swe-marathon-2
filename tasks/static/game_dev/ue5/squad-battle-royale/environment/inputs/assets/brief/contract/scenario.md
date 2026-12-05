# Starting conditions

## Room

Each client starts at the main menu or, with the arguments in [network.md](network.md), inside a room. Joining gives the player one identity and no seat. The room holds 40 connected players.

## Round start

When the countdown reaches zero, every seated player appears at their squad's start site, alive, with the starting health, two empty weapon slots, no ammunition, no armour and no first-aid kits. World loot and vehicles are in place as [locations.md](locations.md) and [items.md](items.md) describe, and the zone is holding at its opening circle. Movement, combat and the zone clock all start together.

## Values a match reads at its start

The host reads these when each round starts, through GameObserve's scenario readers (`TryGetScenarioNumber` and the others; see [observe.md](observe.md)). A value that is absent keeps its default. A match honours whatever values it is given within the stated range.

| Key | Default | Range | Meaning |
| --- | --- | --- | --- |
| `zone_time_scale` | 1.0 | 0.1 to 1.0 | Every hold and shrink in [chapter 7](../07_zone.md) lasts this fraction of its listed time. Damage per second is unchanged. |
| `zone_final_x_m`, `zone_final_y_m` | −60, −120 | Within 200 m of the map centre | The final point of the zone, in metres north and east of the centre. |
| `spawn_rotation` | 0 | 0 to 9 | Squad *s* starts at site ((*s* − 1 + rotation) mod 10) + 1. |
| `start_health` | 100 | 1 to 100 | Health of every player at round start. |
| `countdown_seconds` | 5 | 1 to 5 | Length of the room countdown. |
| `allow_partial_squads` | 0 | 0 or 1 | With 1, the countdown starts as soon as every seated player is ready, whatever the number of squads or of players in them. |

A round started with partial squads follows every other rule. A player alone in a squad has no squadmate on their feet, so zero health eliminates them. If such a round starts with only one squad, there is no opponent: it runs until that squad is eliminated and then shows **DRAW**.

## Another round

Connected players stay in the room and keep or change their seats. Every ready signal is cleared. Old bodies and dropped items are removed, the map's original loot and the vehicles are restored, and the previous result leaves the playing HUD. The zone starts again from its opening circle, and the values above are read again.
