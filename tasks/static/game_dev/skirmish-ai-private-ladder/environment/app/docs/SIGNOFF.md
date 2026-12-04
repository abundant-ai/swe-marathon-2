# How the studio signs off an AI

An AI module is signed off on two things: matches against the studio's house AIs on maps it
has never seen, and the design team's blunder book. The matches count for far more than the
book. The sign-off reads only the module, `/app/bot.wasm`.

## 1. Sign-off matches

- **Opponents.** Five house AIs, levels 1 to 5, in rising strength. They are AI modules
  written to this same interface and run under the same fuel, memory and time limits. They
  stay with the sign-off team; the AI team has the two sparring AIs in `/app/sparring` instead.
  Results against stronger house AIs count for more.
- **Maps.** Maps the module has not seen, all within this envelope:
  - radius 8 to 11;
  - rock on 10% to 30% of the cells;
  - 12 to 30 veins;
  - the two Hearths 10 to 18 cells apart;
  - every cell that is not rock reachable from every other;
  - at least four routes between the two Hearths that share no cell;
  - point-symmetric, as `RULES.md` section 1 states;
  - settings anywhere in the ranges of `RULES.md` section 1.

  The twelve maps in `/app/maps` are drawn by the studio's designers within the same envelope
  (two of them set non-default settings); the sign-off maps come in more layouts and more
  combinations of settings than they show.
- **Games.** The module plays each house AI from each seat on every sign-off map, each game
  with its own fixed seed.
- **Result of a game.** Only a win counts: the module wins by destroying the house AI's Hearth
  while its own stands (`RULES.md` section 6). A draw counts nothing, like a loss: a
  game that reaches the map's last turn, or in which both Hearths fall in the same turn, is a
  draw. A module loses a game it forfeits under the wall-time rules of `BOT_INTERFACE.md`
  section 2, and every game if it does not load (it holds every turn).

## 2. The blunder book

The design team keeps a book of positions taken from real play, where some orders keep the
most material that can be guaranteed and others throw material away. Each position is given as
a review turn (`BOT_INTERFACE.md` section 4) whose `review D` line states its horizon D, 1 or 3.
The positions are cut out of games around a fight: a small board ringed by rock, with the map's
settings, and the pieces, hit points, ore and turn number of the moment. Some are decided by
strikes, clashes, pins, weights, braces and bounces; others also by Tap builds, spawns and
captures.

**What a review turn asks for.** Count material with the table in `RULES.md` section 2
(Worker 2, Guard 4, Lancer 4, Tap 3, Hearth 50; Walls, ore and hit points count nothing).
- V0(s) is your material minus the other player's in position s.
- For k >= 1 and a position s with you to move, Vk(s) is the largest value, over your possible
  order lists a, of the smallest value, over the other player's possible order lists b, of
  V(k-1) of the position after the turn is played with a and b. A turn that ends the game
  (`RULES.md` section 6) ends the count there: the material of that position stands for every
  later turn.
- Your orders a are **sound** at horizon D when the smallest V(D-1), over the other player's
  order lists b, of the position after a and b is VD(s): they guarantee as much material over
  the next D turns as any orders can, whatever the replies.
- Any sound orders count. Orders are compared after validation (`RULES.md` section 4), so
  orders that the rules read the same way are the same orders.

`/app/review-examples` holds sixteen positions composed by the designers, each with its value VD
after `end` (a `value` line) and one sound order list (`sound` lines; none means holding every
piece is sound), to show the format and the objective: twelve at horizon 1 (four decided by
combat, four by economy, four around a Hearth in reach) and four at horizon 3, where most order
lists that are sound over one turn are not sound over three. None of them is in the book.
