# 4. The blue zone

Build a blue wall that players can see moving through the 3D world. Standing in a field, a player should be able to watch it pass a tree, cross the road, and reach their character. Make the boundary tall enough to see from the ridge and translucent enough to follow another player near it. From inside a building, the player can still see their exposure warning and the map. Use text as well as colour for the warning.

Start the clock when players gain control. The first safe circle has a 400-metre radius. Each new phase gives the squad less time to prepare. The wall also travels faster and takes more health each second outside. Put a labelled distance scale on the map so a squad can judge how far it has to walk. The times below run from the start of play.

| Phase | Hold | Shrink | Radius change | Health lost per second outside |
| --- | --- | --- | --- | --- |
| 1 | 0:00–1:00 | 1:00–1:30 | 400 m to 300 m | 1 |
| 2 | 1:30–2:20 | 2:20–2:45 | 300 m to 205 m | 2 |
| 3 | 2:45–3:25 | 3:25–3:45 | 205 m to 120 m | 4 |
| 4 | 3:45–4:15 | 4:15–4:30 | 120 m to 50 m | 8 |
| 5 | 4:30–4:50 | 4:50–5:00 | 50 m to 0 m | 12 |

At the start of each hold, draw the current boundary in blue and the next destination in white on the map. The last destination has no radius, so mark its position with a white dot, cross, or pin. Keep the next circle entirely inside the current one and its centre on reachable ground. The HUD counts down to movement during the hold and to arrival during the shrink. Move the edge steadily throughout each shrink. The world wall, map edge, timer, and damage must all describe the same circle.

Use the player’s horizontal position to decide exposure. Exactly on the current edge is safe. During both the hold and the shrink, apply that phase’s damage to players outside, including anyone in a building or car. Stop the damage when the player comes back inside. At 5:00 the safe area disappears. Everyone still alive, including someone at the final centre, loses 12 health per second until the round ends. Stop the clock and damage as soon as the result is settled.
