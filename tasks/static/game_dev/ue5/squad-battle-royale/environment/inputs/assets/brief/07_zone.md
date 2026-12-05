# 7. The zone

The safe area is a circle that shrinks in five phases. Its edge is a blue wall that players can see moving through the world. Standing in a field, a player can watch it pass a tree, cross the road and reach them. Make it tall enough to see from the Ridge and translucent enough to follow another player on the far side.

The clock starts when players gain control. These are the default times and sizes; the [scenario](contract/scenario.md) can change the pace and the final point.

| Phase | Wall holds for | Then shrinks for | Radius | Health lost per second outside |
| --- | --- | --- | --- | --- |
| 1 | 60 s | 30 s | 450 m to 320 m | 1 |
| 2 | 50 s | 25 s | 320 m to 210 m | 2 |
| 3 | 40 s | 20 s | 210 m to 120 m | 4 |
| 4 | 30 s | 15 s | 120 m to 50 m | 8 |
| 5 | 20 s | 10 s | 50 m to 0 m | 12 |

## Where it goes

The first circle is centred on the map centre. The zone ends at the final point, which by default is the middle of the Village. Each phase moves the centre one fifth of the way from the map centre to the final point, so the circle at the end of phase *k* is centred *k* fifths of the way along. Every circle lies entirely inside the one before it. During a shrink the centre and the radius both move steadily from the old circle to the new one.

## Reading it

During a hold, the map shows the current circle in blue and the next one in white. The last destination has no radius, so mark it with a white dot. The HUD counts down to the next change: **ZONE MOVES IN 0:42** during a hold and **ZONE CLOSING 0:12** during a shrink. The wall in the world, the circle on the map, the countdown and the damage all describe the same circle.

## Being outside

A player's horizontal position decides it. Exactly on the edge is safe. Outside, in a hold or a shrink, the player loses that phase's health every second, in a building or a vehicle as much as in the open, and sees **OUTSIDE THE ZONE** in words as well as colour. The loss stops when they are back inside. Zone damage knocks down and eliminates like any other damage.

When phase 5 ends there is no safe area. Everyone still alive loses 12 health per second until the round is decided. The clock and the damage stop as soon as it is.
