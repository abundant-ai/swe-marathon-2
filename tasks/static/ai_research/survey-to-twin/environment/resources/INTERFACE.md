# The `twin` package interface

This file defines the commands, Python calls, frames and file formats of the
package in `/app/twin`. Lengths are in metres, angles in radians.

## Commands

Run the package with `/app` on the Python path, for example from `/app`:

```
python -m twin describe
python -m twin family NAME --params P.json --out DIR
python -m twin build --out DIR
```

`describe` prints one JSON object to stdout (format below).

`family` builds one unit of family `NAME` from the parameter file `P.json` and
writes `DIR/parts.json` and `DIR/joints.json`. `P.json` is a JSON object that
maps each of the family's parameter names to a number, for example
`{"width": 0.6, "height": 0.72, "depth": 0.35}`. Keys the family does not use
are ignored.

`build` writes `DIR/scene.json`, the surveyed kitchen-dining room.

Both build commands create `DIR` if it does not exist and overwrite files of the
same name in it. Every command exits with status 0 on success. An unknown family
name, a missing or non-numeric parameter, or an unreadable parameter file is an
error: the command writes a message to stderr and exits with a non-zero status.

## Python calls

With `/app` on `sys.path`:

```python
import twin

twin.describe() -> dict
twin.build_family(name: str, params: dict[str, float], out_dir: str) -> None
twin.build(out_dir: str) -> None
```

`describe()` returns the object the `describe` command prints.
`build_family` and `build` write the same files as the matching commands. The
errors listed for the commands raise `ValueError`.

## Runtime rules

- The package imports only the Python standard library and numpy.
- When it runs, it reads nothing outside its own package except the parameter
  file it is given, writes only inside the output directory, starts no other
  programs and uses no network.
- Our ordering software copies the package to the workshop PC and runs each
  command there from a working directory outside the package; `/app` is not
  readable on that PC. If the package ships data files, locate them from the
  package itself (`os.path.dirname(__file__)` or `importlib.resources`), never
  from the current directory or an absolute `/app` path. The copy takes
  regular files and directories only, not symbolic links or `__pycache__`
  directories, and the package may hold at most 5,000 files and directories
  and 50 MB in all, so keep working files outside `/app/twin`.
- The same call with the same input writes byte-identical files.
- On one CPU core of that PC, `describe` and a family build each finish
  within 10 seconds, and `build` within 60 seconds.
- Each JSON file it writes is a regular file of at most 2 MB. A family build
  has at most 500 parts, and a scene at most 200 items.

## Families and parameters

`describe` and `family` use these seven family names, with the parameters in
this order:

| family | parameters |
|---|---|
| `base_cabinet` | `width`, `height`, `depth` |
| `wall_cabinet` | `width`, `height`, `depth` |
| `tall_cabinet` | `width`, `height`, `depth` |
| `worktop` | `length`, `depth`, `thickness` |
| `table` | `length`, `width`, `height` |
| `chair` | `seat_width`, `seat_height`, `back_height` |
| `shelf_bookcase` | `width`, `height`, `depth` |

What each parameter measures:

- Cabinets: `width` is the overall width. `height` runs from the bottom of the
  unit to the top of the carcass, so a floor-standing cabinet's height includes
  its plinth. `depth` runs from the back face to the face of the fronts;
  handles are not included.
- `shelf_bookcase`: `width` and `height` as for a cabinet; `depth` runs from the
  back face to the front edge of the carcass.
- `worktop`: `length` along the run, `depth` from the back edge to the front
  edge, `thickness` of the top slab.
- `table`: `length` is the size of the top along X, `width` its size along Y,
  and `height` runs from the floor to the top surface. Every table in the
  survey is longer than it is wide, so give its long side as `length`.
- `chair`: `seat_width` is the overall width of the seat, `seat_height` runs from
  the floor to the top of the seat, and `back_height` from the top of the seat
  to the top of the back.

## Frames

Each family build uses its own family-local frame:

- The origin is at the bottom-back-centre of the unit: centred across its width,
  at its back face, at its lowest point (the floor for floor-standing units, the
  underside for wall cabinets and worktops).
- +Y points out of the front, +Z points up, and +X points to the unit's own
  right. The frame is right-handed, so a person facing the unit's front sees +X
  on their left.
- The back of a cabinet, bookcase or worktop is the side that goes against the
  wall. The back of a chair is its backrest side, with the seat's front edge
  towards +Y. A table's length runs along X and its width along Y, with the top
  between y = 0 and y = width.

The room uses one world frame. Its origin is the datum cross taped on the
floor and marked on the plan. +X runs along the plan's X arrow, +Z points up,
and +Y = +Z x +X.

## `parts.json`

A JSON array of parts. Each part is an object:

```json
{
  "name": "drawer0_front",
  "type": "drawer_front",
  "material": "oak_veneer",
  "boxes": [{"min": [-0.223, 0.38, 0.122], "max": [0.223, 0.4, 0.333]}]
}
```

- `name` is unique within the build.
- `type` is one of the part types below.
- `material` is one of the material names below.
- `boxes` lists one or more axis-aligned boxes in the family-local frame, each
  with `min` and `max` corners and `min` below `max` on every axis.

Parts are always written closed, with every joint at 0. Moving parts get their
motion from `joints.json`.

### Part types

| type | what it is |
|---|---|
| `carcass_panel` | a side, top or bottom panel of a cabinet or bookcase carcass, one box per panel |
| `back_panel` | the back panel of a carcass |
| `plinth` | the recessed base a floor-standing unit stands on |
| `door` | one hinged door, one part per door |
| `drawer_front` | the front of one drawer, one part per drawer |
| `drawer_box` | the body of a drawer behind its front, one part per drawer |
| `flap` | one front hinged along a horizontal edge, one part per flap |
| `handle` | the handle of one front (bar and its posts, or a knob), one part per front, placed on that front |
| `shelf` | one shelf level; a shelf interrupted by a divider is one part with a box on each side |
| `divider` | a vertical partition between shelves |
| `worktop` | the worktop slab, one box per separately cut piece |
| `upstand` | a strip standing on the worktop along the wall |
| `leg` | legs of a table or chair; one part may hold several legs, one box each |
| `pedestal` | the central column and foot of a table without legs |
| `stretcher` | a rail joining legs below the top or seat |
| `top` | the top of a table |
| `seat` | the seat of a chair |
| `back_post` | the uprights of a chair back; a back leg that continues up into the back is a `leg` below the seat and a `back_post` above it |
| `back_slat` | vertical slats in a chair back, one box per slat |
| `back_rail` | horizontal rails of a chair back |

Use only the types a unit actually has.

## `joints.json`

A JSON array of joints, one per moving front, written `[]` when the unit has
none. Each joint is an object:

```json
{
  "name": "drawer0_slide",
  "type": "prismatic",
  "child": "drawer0_front",
  "children": ["drawer0_front", "drawer0_knob", "drawer0_box"],
  "axis": [0.0, 1.0, 0.0],
  "origin": [0.0, 0.38, 0.122],
  "lower": 0.0,
  "upper": 0.28
}
```

- `name` is unique within the build.
- `type` is `revolute` (a hinge) or `prismatic` (a slide).
- `child` is the name of the front part the joint moves: a `door`,
  `drawer_front` or `flap`.
- `children` lists every part that moves with it, starting with `child`: the
  front, its handle and, for a drawer, its drawer box.
- `axis` is a unit vector in the family-local frame.
- For a revolute joint, `origin` is a point on the hinge line. A joint value of
  q rotates the moving parts by q radians about the line through `origin` along
  `axis`, by the right-hand rule. Model a hinged door or flap as turning about
  the edge where its back face meets its hinged side, and put `origin` on that
  edge.
- For a prismatic joint, `origin` is the midpoint of the bottom edge of the
  front's back face, and a joint value of q moves the moving parts q metres
  along `axis`.
- The value 0 is closed and positive values open the front. `lower` is 0 and
  `upper` is the value at which the front is fully open.

## `scene.json`

```json
{
  "items": [
    {
      "id": "base_a",
      "class": "base_cabinet",
      "family": "base_cabinet",
      "params": {"width": 0.6, "height": 0.72, "depth": 0.55},
      "pose": {"xyz": [1.25, 2.0, 0.0], "yaw": 3.14159}
    }
  ]
}
```

`items` lists every unit in the room that was built from one of the seven
families, and nothing else. For each item:

- `id` is your own label, unique within the scene.
- `class` and `family` are both the family name.
- `params` holds all of the family's parameters, as in `P.json`.
- `pose` places the family-local frame in the world frame: a family-local point
  p is at `Rz(yaw) p + xyz` in the world, where `Rz` rotates about +Z. So `xyz`
  is the world position of the item's family-local origin, and `yaw` is in
  radians. In the example, the cabinet's back stands against a wall in the plane
  y = 2.0 and its front faces -Y.

Items are placed with their fronts closed. A wall cabinet's z is the height of
its underside above the floor; a worktop's z is the height of its underside.

## `describe` output

```json
{
  "units": "m",
  "materials": ["oak_veneer", "walnut_veneer"],
  "families": {
    "base_cabinet": {
      "params": {
        "width": {"min": 0.3, "max": 1.2},
        "height": {"min": 0.6, "max": 1.0},
        "depth": {"min": 0.3, "max": 0.7}
      },
      "joints": ["revolute", "prismatic"]
    }
  }
}
```

`families` has an entry for each of the seven families. `params` gives, for each
parameter, the range your builder supports, which must cover at least the range
the placeholder's `describe` gives: those are the sizes our ordering software
offers. `joints` lists the joint types the family can have, and is `[]` for a
family without moving parts. `materials` lists the material names your builds
use. The numbers above only show the format.

## Materials

Each part's `material` is one of these names:

| material | appearance |
|---|---|
| `oak_veneer` | light oak |
| `walnut_veneer` | dark walnut |
| `white_lacquer` | white gloss |
| `sage_paint` | grey-green paint |
| `charcoal_laminate` | dark grey laminate |
| `brushed_steel` | brushed metal |
| `black_metal` | matt black metal |

## The earlier job

`/app/survey/earlier_job/` is a bedside table by another maker that we twinned
on an earlier job. It holds two photos of the table; `cameras.json` with each
camera's intrinsics and the position and `rotation_world_from_camera` we worked
out for it on that job, whose columns are the camera's x (right), y (down) and z
(viewing) axes; `unit.json` with the table's parameters and its pose; and the
`parts.json` and `joints.json` our twin of it wrote, in the formats above. The
cameras and the pose are given in the frame of that job's photos: +Z up, the
face of the wall behind the table at y = 0 and the floor in front of it at
y < 0. `pose` places the table's family-local frame in that frame the same way a
scene item's `pose` does in the room. The two-drawer example in this file is
taken from that twin, and the folder shows the frames, part types and joint
conventions we use. Its panel thickness, reveals, knobs and legs are that
maker's and tell you nothing about the maker of the seven families.
`bedside_table` is not one of the families the package provides.
