# City layout (contract/city_layout.json)

`city_layout.json` is a height map of the original `CityStreets3` on a 10 m grid (x −39 000 … 39 000, y −35 000 … 53 000;
6 882 sample points): at each point, the height of the first collision surface a small capsule meets when it is swept straight down
from z = 9 000. Where the original has a building, that is its roof; elsewhere it is the street, square, park, quay or water surface.
Build your city to this layout: the same blocks where the height map shows buildings, open streets and squares where it shows ground,
and building heights close to the listed roof heights. Buildings need collision on their walls and roofs (the player and cars must not
pass through them), and streets need walkable, navmesh-covered ground.

## How your city is compared with it (collision sweeps and navigation queries in the running game, no screenshots)
Sample points are drawn from this grid (a fixed sample; none within 15 m of the gun-shop barrier, which
is game state); each check counts the fraction of its
samples that match:
- **Footprint** (149 pairs of points): each pair is one point where the height map is ≥ 4 m and one where it is < 4 m; the pair
  counts when the vertical sweep hits a surface at least 4 m high at the first point and a surface lower than 4 m at the second.
- **Building heights and ground** (116 pairs of points): the roof at a built point is within ±35 % (at least ±3 m) of the listed
  height and the ground or water surface at an open point is within ±2.5 m of the listed height; the pair counts when both match.
- **Façades** (142 street-to-building pairs where the original is walled at street level): from an open point next to a building at least 15 m tall, a horizontal capsule
  (radius 30 cm, 1.2 m tall, 1 m above the ground) swept 10 m toward the building is blocked before it gets there.
- **Reachability**: navigation paths (the engine's navmesh path for a walking character, from ground level) between these sites exist
  and their length is within ±20 % of the original's:

| From | To | Original path length |
|---|---|---|
| player spawn (0, 0) | taxi kiosk east doorway (19470, −10425) | 231 m |
| player spawn (0, 0) | taxi stand, driver side (21300, −10711) | 244 m |
| player spawn (0, 0) | gun-shop property sign (−790, 2400) | 31 m |
| player spawn (0, 0) | apartment door (276, 4616) | 47 m |
| player spawn (0, 0) | gun-shop street (27300, 37000) | 570 m |
| player spawn (0, 0) | gun-shop front (29127, 36560) | 573 m |
| player spawn (0, 0) | clothing store (9059, 39106) | 470 m |
| player spawn (0, 0) | car showroom (11909, 18066) | 245 m |
| player spawn (0, 0) | painting easels (−6882, 17341) | 210 m |
| taxi stand, driver side (21300, −10711) | gun-shop street (27300, 37000) | 489 m |
| gun-shop property sign (−790, 2400) | apartment door (276, 4616) | 36 m |
| painting easels (−6882, 17341) | apartment door (276, 4616) | 165 m |
| taxi kiosk east doorway (19470, −10425) | taxi stand, driver side (21300, −10711) | 19 m |
