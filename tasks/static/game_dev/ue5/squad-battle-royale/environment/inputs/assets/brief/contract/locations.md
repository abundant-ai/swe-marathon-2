# Where things are

Positions are in metres from the map centre: X north, Y east. One metre is 100 Unreal units, so the Farm is at world X 22000, Y −24000. Height is yours: put each thing on the ground at its position. [`locations.json`](locations.json) has the same numbers for tools.

A compass heading is the camera's yaw: 0 faces north (+X), 90 faces east (+Y).

## Maps

| Map | Path |
| --- | --- |
| Main menu, the map the game boots into | `/Game/Maps/MainMenu` |
| Arena | `/Game/Maps/Arena` |

## Named places

Each place is centred on its point and everything that belongs to it lies within 60 m of that point.

| Place | X (north) | Y (east) |
| --- | --- | --- |
| Farm | 220 | −240 |
| Village | −60 | −120 |
| Depot | −240 | 200 |
| Ridge | 180 | 260 |
| Quarry | −300 | −280 |

The road runs from the Farm through the Village to the Depot. The track to the Quarry leaves the road at the Village. The Ridge's highest ground is at least 25 m above the road at the Village.

## Squad start sites

Ten sites on a circle of radius 380 m. Site *k* is at heading 36 × (*k* − 1) degrees from the centre. Players of a squad appear within 5 m of their site point.

| Site | X | Y | Site | X | Y |
| --- | --- | --- | --- | --- | --- |
| 1 | 380 | 0 | 6 | −380 | 0 |
| 2 | 307 | 223 | 7 | −307 | −223 |
| 3 | 117 | 361 | 8 | −117 | −361 |
| 4 | −117 | 361 | 9 | 117 | −361 |
| 5 | −307 | 223 | 10 | 307 | −223 |

## Vehicles

| Vehicle | X | Y |
| --- | --- | --- |
| Car A, Farm end of the road | 230 | −200 |
| Car B, Depot end of the road | −250 | 170 |
| Motorbike A, Village | −40 | −100 |
| Motorbike B, below the Ridge | 150 | 220 |

## Loot

Start-site loot lies within 15 m of the site point. Loot at a named place lies within 40 m of the place point, indoors and out. [items.md](items.md) says what is at each.
