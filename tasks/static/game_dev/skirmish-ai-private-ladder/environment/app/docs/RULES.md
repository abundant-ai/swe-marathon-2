# Veinfront rules

Veinfront is a two-player strategy game on a hex board. Both players give their orders at the
same time, and the orders are resolved together, in the fixed steps below. Each player sees
everything on the board. The engine crate in `/app/engine` implements these rules; where this
document and the engine differ, report it to the game team, and treat this document as the
rules.

## 1. The board and the map's settings

- **Cells.** The board is a hexagon of cells in axial coordinates (q, r): cell (q, r) is on a
  board of radius R when max(|q|, |r|, |q + r|) <= R. The distance between two cells is
  (|dq| + |dr| + |dq + dr|) / 2.
- **Directions.** The six neighbours of (q, r) are, in this order:

  | Direction | e | ne | nw | w | sw | se |
  |---|---|---|---|---|---|---|
  | Step (dq, dr) | (+1, 0) | (+1, -1) | (0, -1) | (-1, 0) | (-1, +1) | (0, +1) |

- **Terrain.** Every cell is open ground, rock or a vein. Rock holds nothing and nothing passes
  through it. Open ground and veins can hold one piece each. A Tap can only be built on a vein.
- **Symmetry.** Every map is point-symmetric: cell (q, r) and cell (-q, -r) have the same
  terrain, and the two Hearths start on such a pair of cells.
- **Settings.** Each map sets seven numbers, which every rule below that names them uses. The
  designers choose them per map, anywhere in these ranges:

  | Setting | Meaning | Range | When a map does not set it |
  |---|---|---|---|
  | `turns` | the last turn of a game | 120-200 | 150 |
  | `start-ore` | ore each player holds before turn 1 | 4-12 | 6 |
  | `hearth-income` | ore a Hearth pays its player each turn | 1-3 | 2 |
  | `tap-income` | ore each Tap pays its player each turn | 1-2 | 1 |
  | `hearth-hp` | hit points of a Hearth at the start | 12-20 | 15 |
  | `supply` | units a player may have before counting its Taps (section 4) | 8-16 | 12 |
  | `capture` | enemy units that take a Tap or stop a Hearth's income (section 5) | 2-3 | 2 |

## 2. Pieces

Each cell holds at most one piece. Units move; structures do not.

| Piece | Kind | Hit points | Weight | Strike | Cost (ore) | Material |
|---|---|---:|---:|---|---:|---:|
| Worker | unit | 2 | 1 | none | 3 | 2 |
| Guard | unit | 5 | 3 | 2 damage to the adjacent cell in one direction | 6 | 4 |
| Lancer | unit | 3 | 2 | 2 damage to the first piece within 2 cells in one direction | 5 | 4 |
| Hearth | structure | `hearth-hp` | | none | | 50 |
| Tap | structure | 3 | | none | 4 | 3 |
| Wall | structure | 4 | | none | 2 | 0 |

- Workers, Guards, Lancers, the Hearth and Taps belong to one player. Walls belong to no one.
- A Guard that holds is **braced**: each strike on it deals 1 less damage (never less than 0).
- **Material** is used by the blunder book (`SIGNOFF.md`); it does not decide games.

## 3. Start of a game

- Each player has a Hearth on its starting cell and `start-ore` ore.
- Each player has two Workers. Seat 0's stand on the first two neighbours of its Hearth, taken
  in direction order, that are not rock and whose point-symmetric cells are free; seat 1's stand
  on the point-symmetric cells.
- Turns are numbered from 1. The game lasts at most `turns` turns.

## 4. Orders

Each turn a player gives an order list: at most one order for each of its pieces, naming the
piece by the cell it stands on at the start of the turn. A piece with no order holds.

| Order | Who | Legal when |
|---|---|---|
| `hold` (also `idle`) | any piece | always |
| `move D` | units | the neighbour in direction D is on the board and not rock |
| `strike D` | Guards and Lancers | always |
| `wall D` | Workers | the neighbour in direction D is on the board and not rock, and the player can pay 2 ore |
| `tap D` | Workers | the neighbour in direction D is a vein, and the player can pay 4 ore |
| `spawn K D` | the Hearth and Taps | K is worker, guard or lancer; the neighbour in direction D is on the board and not rock; the player can pay K's cost; and the player has fewer units than its supply |

**Supply.** A player's supply is `supply` plus 2 for each Tap it owns at the start of the turn,
and never more than 40.

**Checking a list.** A list is read in its own order:
- Only the first order naming a piece is read. Orders naming a cell without a piece of the
  player's are ignored.
- An order that is not legal is dropped, and the piece holds.
- Ore is paid when an order is accepted, in list order. An order costing more than the ore
  left after the orders accepted before it is dropped. Each accepted spawn counts towards the
  supply for the spawns after it. Paid ore is not refunded, even when the build or spawn later
  fails.
- **Pin.** A unit with two or more enemy units next to it at the start of the turn cannot move:
  its `move` becomes `hold`. (A pinned Guard is therefore braced.)

The orders that survive these checks are the player's **effective orders**. After each turn,
each player is shown the other player's effective orders other than `hold`.

## 5. Resolving a turn

Both players' effective orders are carried out together, in these steps.

1. **Movement.**
   1. A unit moving into a cell that holds a structure stays where it is (it bounces).
   2. **Head-on.** When two enemy units each move into the other's cell, both stay, and each
      takes 1 clash damage.
   3. **Several movers into one cell.** If all of them belong to one player, all stay. If both
      players have movers there, the single heaviest mover remains a candidate for the cell,
      and every mover of the other player that lost takes 1 clash damage; all the others stay.
      If two or more movers share the greatest weight, all of them stay and no one takes
      damage.
   4. **Blocked cells.** A candidate moving into a cell whose unit stays (it did not move, or
      it bounced) stays as well. This is repeated until nothing changes, so bounces can pass
      back along a line of movers. Every remaining candidate moves: a line of units following
      each other moves together, and units moving round a closed loop (two friendly units
      swapping cells, or three or more units of any players) all move.
2. **Strikes and siege.** Strikes hit the cells as they are after movement.
   - A Guard's strike hits the piece, of either player, on the neighbouring cell in its
     direction.
   - A Lancer's strike looks along its direction: if the first cell is rock or off the board,
     it hits nothing; if the first cell holds a piece, it hits that piece; otherwise it hits
     the piece on the second cell, if there is one.
   - A striking unit does not move. Strikes hit pieces of their own side too.
   - Each strike deals its damage, minus 1 if the piece hit is a braced Guard (a Guard whose
     effective order is `hold`).
   - **Siege.** Each Hearth also takes 1 damage for every enemy Guard and every enemy Lancer
     within 3 cells of it (by the distance of section 1, whatever lies between), as they stand
     after movement.
   - All strike, siege and clash damage of the turn is added up, and applied at once.
3. **Removals.** Every piece whose hit points are now 0 or less is removed, all at the same
   time. A unit removed in this step still made its strike and its moves.
4. **Builds and spawns.** Walls and Taps built by Workers, and units spawned by a Hearth or a
   Tap, appear in the neighbouring cell named by the order.
   - A build or spawn by a piece removed in step 3 does not happen.
   - When two or more builds or spawns aim at one cell: if they come from both players, none of
     them happens; if they come from one player, only the first in that player's list is tried.
   - A build or spawn into a cell that holds a piece after step 3 does not happen.
   - A new Tap belongs to the builder's player; a new Wall to no one; a new unit has full hit
     points and belongs to the player whose Hearth or Tap spawned it.
5. **Captures.** A Tap is **surrounded** when at least `capture` enemy units stand next to it
   and none of its own player's units do; every surrounded Tap changes player, all at once.
6. **Income.** Each player gains `hearth-income` ore if its Hearth is on the board and is not
   surrounded (at least `capture` enemy units next to it and none of its own), plus
   `tap-income` ore for each Tap it owns.

## 6. End of the game

- If a Hearth was removed this turn, the game ends: the player whose Hearth remains wins; if
  both were removed, it is a draw.
- Otherwise, after turn `turns` the game ends in a draw, whatever the board holds.
