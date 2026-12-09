# Sluice: rules of play

Sluice is a block-pushing puzzle. This document is normative. The simulator crate in `/app/sim`
(`sluice_sim::Game::step`) is its reference implementation: where the two ever differ, the
simulator decides.

## 1. The board

A level is a rectangle of cells, at most 32 by 32. Cells are named `x y`: `x` is the column
counted from 0 at the left, `y` the row counted from 0 at the top. Everything outside the
rectangle behaves as wall.

Each cell is built from one tile:

| Char | Tile | Notes |
|---|---|---|
| `#` | wall | Nothing ever enters it. |
| `.` | floor | |
| `x` | target | A cell that must hold a crate when the level is won. |
| `:` | ice | Crates slide on it. The player never slides. |
| `~` | shallow water | One crate fills it. |
| `=` | deep water | Two crates fill it. |
| `a` `b` `c` `d` | plate of that colour | |
| `A` `B` `C` `D` | gate of that colour | |

Targets and plates are never ice. Water keeps its tile in the level file; how much water is left
in each water cell is part of the position (section 2).

## 2. Positions

A position is:
- the player's cell;
- the cells holding crates (crates are identical; there may be more crates than targets);
- for every water cell, the water left in it: 2 (deep), 1 (shallow) or 0 (filled).

A filled water cell behaves as floor from then on. A crate and the player never share a cell,
and two crates never share a cell.

## 3. Moves

A move is one step of the player: `u` (up, row - 1), `d` (down, row + 1), `l` (left, column - 1)
or `r` (right, column + 1). A move is either legal, and changes the position as below, or
blocked, and changes nothing. A blocked move is not part of any valid plan (section 6).

**Every check in a move uses the gate state from before the move** (section 4). The position
after the move is then read afresh.

### 3.1 Walking

If the cell in front of the player holds no crate, the player steps into it, unless it is:
- a wall (or outside the board);
- water with any water left in it;
- a closed gate.

Floor, targets, ice, plates, open gates and filled water can all be walked into. The player
moves exactly one cell: it never slides on ice.

### 3.2 Pushing

If the cell in front of the player holds a crate, the move is a push. The crate moves in the
direction of the move, and then the player steps into the cell the crate left.

A crate may enter any cell except:
- a wall (or outside the board);
- a closed gate;
- a cell holding another crate.

So a crate may enter floor, a target, ice, water, a plate or an open gate. If the crate cannot
enter the next cell, the move is blocked: the player cannot push a crate into a wall, and cannot
push two crates at once.

**Ice.** A crate that enters an ice cell keeps moving in the same direction while the next cell
is one a crate may enter. It stops on the last ice cell if the next cell cannot be entered, or on
the first cell it enters that is not ice. The whole slide is one move.

**Water.** A crate that enters a water cell that still has water in it sinks: it is removed from
the game, and the cell loses one level of water (deep becomes shallow; shallow becomes filled).
A crate sliding on ice into water sinks there.

## 4. Plates and gates

A plate is **pressed** while the player or a crate stands on it. A gate cell of colour `c` is
**open** when any plate of colour `c` is pressed, or when the gate cell itself is occupied by the
player or a crate. Otherwise it is closed.

So:
- A crate left on a plate holds every gate of that colour open.
- The player standing on a plate may step straight into a gate of that colour next to it: the
  gate is open before the move, because of the player.
- A gate cell stays open while something stands in it, even after its plate is released, and
  closes as soon as it is empty and no plate of its colour is pressed. Other gate cells of the
  same colour close as soon as no plate of the colour is pressed.
- Several plates may share a colour; any one of them opens all gates of that colour.
- A gate is not ice: a sliding crate that enters an open gate stops in it.

## 5. Winning

A position is **won** when every target holds a crate. Extra crates may be anywhere.

## 6. Plans and par

A plan is a string over `u`, `d`, `l`, `r`, one letter per move, played from the level's start
position. A plan is **valid** if every move in it is legal and the position after its last move
is won. (A position passed through earlier does not count: only the final position does. The
empty plan is valid only if the start position is already won.) Its length is its number of
moves.

A level is **solvable** if it has a valid plan, and **unsolvable** otherwise. Its **par** is the
fewest moves of any valid plan. Walking counts as much as pushing.

## 7. Teaching checks (features)

A level file may name features with a label (see FORMATS.md). Each asks whether the level can
be won without a mechanic:

| Kind | A plan avoids it when |
|---|---|
| `plate` (one plate cell) | no crate and not the player is ever on that cell |
| `gate` (one colour) | no crate and not the player is ever in a gate cell of that colour |
| `water` (a list of water cells) | no crate ever sinks in any of those cells |

"Ever" means in the start position or after any move of the plan. A feature is **skippable** if
some valid plan avoids it, and **needed** otherwise. Every feature of an unsolvable level is
needed.

## 8. Worked examples

Each example shows three pictures: the tiles as built, the position before the moves, and the
position after them. In a position picture `@` is the player and `$` a crate, standing on the
tile shown at the same place in the tiles picture; every other character is the tile as it is
now, so a filled water cell reads `.` and a deep cell with one crate in it reads `~`. "blocked"
means the last move listed is blocked and nothing changes.

**Example 1.** Walking onto floor.

```text
tiles    before   after r
#####    #####    #####
#...#    #@..#    #.@.#
#####    #####    #####
```

**Example 2.** The player stops on ice: it never slides.

```text
tiles    before   after r
######   ######   ######
#.::.#   #@::.#   #.@:.#
######   ######   ######
```

**Example 3.** The player cannot walk into a wall.

```text
tiles    before   blocked l
#####    #####
#...#    #@..#
#####    #####
```

**Example 4.** The player cannot walk into water.

```text
tiles    before   blocked r
#####    #####
#.~.#    #@~.#
#####    #####
```

**Example 5.** A push: the crate moves one cell, the player follows.

```text
tiles    before   after r
######   ######   ######
#....#   #@$..#   #.@$.#
######   ######   ######
```

**Example 6.** A crate cannot be pushed into a wall.

```text
tiles    before   blocked r
#####    #####
#...#    #.@$#
#####    #####
```

**Example 7.** The player cannot push two crates.

```text
tiles    before   blocked r
######   ######
#....#   #@$$.#
######   ######
```

**Example 8.** A crate slides across ice and stops on the last ice cell before a wall.

```text
tiles     before    after r
#######   #######   #######
#..:::#   #@$:::#   #.@::$#
#######   #######   #######
```

**Example 9.** A slide stops on the first cell that is not ice.

```text
tiles       before      after r
#########   #########   #########
#..:::..#   #@$:::..#   #.@:::$.#
#########   #########   #########
```

**Example 10.** A slide stops on the last ice cell before another crate.

```text
tiles       before      after r
#########   #########   #########
#..:::..#   #@$:::$.#   #.@::$$.#
#########   #########   #########
```

**Example 11.** A crate pushed into shallow water sinks, and the cell becomes floor that the
player can then walk on.

```text
tiles    before   after rr
######   ######   ######
#..~.#   #@$~.#   #..@.#
######   ######   ######
```

**Example 12.** Deep water takes two crates: the first leaves it shallow.

```text
tiles    before   after r
######   ######   ######
#..=.#   #@$=.#   #.@~.#
######   ######   ######
```

**Example 13.** The second crate fills it.

```text
tiles       before      after rullldrrr
#########   #########   #########
#.......#   #.......#   #.......#
#....=..#   #.$@$=..#   #...@...#
#########   #########   #########
```

The first push sinks one crate and leaves the cell shallow. The player walks round behind the
other crate and pushes it three times: the third push sinks it, the cell is filled, and the
player ends next to it.

**Example 14.** A crate sliding on ice into water sinks there.

```text
tiles      before     after r
########   ########   ########
#..::~.#   #@$::~.#   #.@::..#
########   ########   ########
```

**Example 15.** A crate can be pushed onto a target and off it again.

```text
tiles    before   after rr
######   ######   ######
#..x.#   #@$x.#   #..@$#
######   ######   ######
```

**Example 16.** A closed gate blocks the player.

```text
tiles    before   blocked r
######   ######
#.A..#   #@A..#
#a...#   #a...#
######   ######
```

**Example 17.** A crate on a plate holds the gate open.

```text
tiles    before   after rr
######   ######   ######
#.A..#   #@A..#   #.A@.#
#a...#   #$...#   #$...#
######   ######   ######
```

**Example 18.** The player on a plate steps straight into the gate next to it, and walks on
through it: inside, the player keeps the gate open.

```text
tiles    before   after rr
#####    #####    #####
#aA.#    #@A.#    #aA@#
#####    #####    #####
```

**Example 19.** One step off the plate, the gate is closed again.

```text
tiles    before   blocked rr
######   ######
#a.A.#   #@.A.#
######   ######
```

**Example 20.** Gate state before the move: a crate pushed off a plate may enter that plate's
gate, and then holds the gate open by standing in it.

```text
tiles     before    after r
######    ######    ######
#.aA.#    #@$A.#    #.@$.#
######    ######    ######
```

**Example 21.** A crate standing in a gate keeps that cell open even with nothing on the plate,
so the player can push it out and step in. Once the player walks out again, the gate closes
behind it.

```text
tiles      before     after rr
#######    #######    #######
#..A..#    #.@$..#    #..A@$#
#a....#    #a....#    #a....#
#######    #######    #######
```

```text
tiles      before     blocked rrl
#######    #######
#..A..#    #.@$..#
#a....#    #a....#
#######    #######
```

**Example 22.** A sliding crate stops in an open gate: gates are not ice.

```text
tiles       before      after r
#########   #########   #########
#..::A..#   #@$::A..#   #.@::$..#
#a......#   #$......#   #$......#
#########   #########   #########
```

**Example 23.** A slide stops before a closed gate, on the last ice cell.

```text
tiles       before      after r
#########   #########   #########
#..::A..#   #@$::A..#   #.@:$A..#
#a......#   #a......#   #a......#
#########   #########   #########
```

**Example 24.** The won position: every target holds a crate, and the extra crate does not
matter. The plan `rr` is valid; its length is 2.

```text
tiles     before    after rr
#######   #######   #######
#...x.#   #@$.x$#   #..@$$#
#######   #######   #######
```

**Example 25.** Only the final position counts. Here `rr` is a valid plan of length 2. `rrr`
is not valid: the level is won after its second move, but the third move pushes the crate off
the target again.

```text
tiles      before     after rrr
#######    #######    #######
#...x.#    #@$.x.#    #...@$#
#######    #######    #######
```

**Example 26.** Teaching checks. Take this level, with the line
`feature amber-step plate 2 1` naming the plate as a feature:

```text
tiles      before
#######    #######
#.a...#    #.a...#
#.....#    #.....#
#..x..#    #@$x..#
#######    #######
```

`r` is a valid plan (its par plan, of length 1) and never touches the plate, so `amber-step` is
skippable, with `r` as a witness. `uurlddr` is valid too, but its third move puts the player on
`2 1`, so it does not avoid the feature. A feature is needed only when no valid plan avoids it.
