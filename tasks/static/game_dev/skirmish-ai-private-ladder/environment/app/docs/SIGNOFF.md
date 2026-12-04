# How the studio signs off an AI

An AI module is signed off on two things: matches against the studio's house AIs on maps it
has never seen (90 parts), and the design team's blunder book (10 parts). The sign-off reads
only the module, `/app/bot.wasm`.

## 1. Sign-off matches (90 parts)

- **Opponents.** Five house AIs, levels 1 to 5, in rising strength. They are AI modules
  written to this same interface and run under the same fuel, memory and time limits. They
  stay with the sign-off team; the AI team has the two sparring AIs in `/app/sparring` instead.
- **Maps.** 30 maps the module has not seen, all within this envelope:
  - radius 8 to 11;
  - rock on 10% to 30% of the cells;
  - 12 to 30 veins;
  - the two Hearths 9 to 18 cells apart;
  - every cell that is not rock reachable from every other;
  - point-symmetric, as `RULES.md` section 1 states.

  The ten maps in `/app/maps` are drawn by the studio's designers within the same envelope.
- **Games.** The module plays each house AI once from each seat on each map: 60 games per
  level, 300 in all, each with its own fixed seed.
- **Result of a game.** A win counts 1, a draw 1/2 and a loss 0, whatever the reason (a Hearth
  destroyed, the turn-150 decision, a forfeit under the wall-time rules of
  `BOT_INTERFACE.md` section 2, or a module that does not load).
- **Share of a level** = (wins + draws / 2) / 60.
- **Parts.** The levels carry these parts of the matches' 90:

  | Level | 1 | 2 | 3 | 4 | 5 |
  |---|---:|---:|---:|---:|---:|
  | Parts | 1.8 | 3.6 | 3.6 | 28.8 | 52.2 |

  So the matches give 90 x (0.02 S1 + 0.04 S2 + 0.04 S3 + 0.32 S4 + 0.58 S5), where Sk is the
  share against level k.

## 2. The blunder book (10 parts)

The design team keeps a book of positions taken from real play, where some orders keep the
most material that can be guaranteed and others throw material away. The sign-off uses 40 of
them, 20 of each kind:

| Kind | What decides it | Parts |
|---|---|---:|
| Combat | strikes, clashes, pins, weights, braces, bounces | 5 |
| Economy | the above, plus Tap builds, spawns and captures | 5 |

Each position is given as a review turn (`BOT_INTERFACE.md` section 4) with `review 1`. The
positions are cut out of games around a fight: a small board ringed by rock, with the pieces,
hit points, ore and turn number of the moment, and one to three pieces per player that can act.

**What a review turn asks for.** Count material with the table in `RULES.md` section 2
(Worker 2, Guard 4, Lancer 4, Tap 3, Hearth 50; Walls, ore and hit points count nothing).
- V0(s) is your material minus the other player's in position s.
- For a position s with you to move, V1(s) is the largest value, over your possible order
  lists a, of the smallest value, over the other player's possible order lists b, of V0 after
  the turn is played with a and b.
- Your orders are **sound** when the smallest V0 the other player can then force is V1(s):
  they guarantee as much material as any orders can, whatever the reply.
- Any sound orders count. Orders are compared after validation (`RULES.md` section 4), so
  orders that the rules read the same way are the same orders.

A kind's share is the number of its positions answered with sound orders, divided by 20. The
book gives 10 x (0.5 Bc + 0.5 Be), where Bc and Be are the combat and economy shares.

`/app/review-examples` holds twelve positions composed by the designers, each with its value V1
and one sound order list after `end`, to show the format and the objective: four combat, four
economy, and four around a Hearth in reach. The book has no Hearth kind (a Hearth that can fall
this turn is rarely a close call in real play); those four examples show the same objective on
the pieces a game ends with. None of the twelve is in the book.

## 3. Together

The sign-off result is the matches' parts plus the book's parts, out of 100.
