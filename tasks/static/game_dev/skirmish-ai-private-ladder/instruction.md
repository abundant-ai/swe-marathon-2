# The single-player AI for Veinfront

We are a small studio about to ship Veinfront, a two-player strategy game on a hex board in
which both players order all their pieces at once each turn (`/app/docs/RULES.md`). A game is
won only by destroying the other player's Hearth; a game that reaches its last turn is a draw.
On PC and console the opponent AI runs as a WebAssembly module inside a metered sandbox: every
AI call gets the same fuel on every platform, so replays and lockstep multiplayer stay
identical (`/app/docs/BOT_INTERFACE.md`). We need the AI that ships as the game's single-player
opponent, and we are hiring you to write it.

## What to deliver

`/app/bot.wasm`: the AI module, built for `wasm32-wasip1` to the interface in
`BOT_INTERFACE.md`. It must be a regular file (not a link) of at most 32 MiB. Only the module is
signed off. The starting crate in `/app/bot/` builds a module that holds every turn, and
`/app/bot/build.sh` builds that crate and installs `/app/bot.wasm`.

## What the AI must do

- Play Veinfront by its rules as strongly as it can, within the fuel of each call and the
  wall-time limits of `BOT_INTERFACE.md`, on any map within the envelope in `SIGNOFF.md`, with
  any of the map settings `RULES.md` allows, from either seat.
- On a review turn, answer with sound orders: orders that keep the most material that can be
  guaranteed against any replies over the turn's horizon (`/app/docs/SIGNOFF.md`, section 2).

The sandbox gives no clock and only a seeded random stream, so the same module, map and seeds
always play the same game.

## How the studio signs it off

`/app/docs/SIGNOFF.md` is the sign-off procedure: matches against the studio's five house AIs,
levels 1 to 5 in rising strength, on maps the AI has not seen, from both seats, with most of the
weight on the strongest levels; and positions from the design team's blunder book, which count
for much less than the matches.

The house AIs stay with the sign-off team. What you have to play against are the two sparring
AIs and your own builds.

## What you have

- `/app/docs`: `RULES.md`, `BOT_INTERFACE.md` and `SIGNOFF.md`.
- `/app/engine`: the game's engine crate (Rust, standard library only). It implements the rules
  and the text formats, and builds both natively and for `wasm32-wasip1`; the starting crate
  already uses it.
- `arena` (on the `PATH`, source in `/app/arena`) plays games and review turns under exactly
  the sign-off limits, through `seat-host`, the sandbox (source in `/app/host`).
- `/app/sparring/a` and `/app/sparring/b`: two sparring AIs, with source and built modules.
- `/app/maps`: twelve maps drawn by the designers.
- `/app/review-examples`: sixteen review positions, each with its value and one sound answer.
- Rust 1.100.1 with the `wasm32-wasip1` standard library, a C compiler and Python 3. There is no
  network and no crate registry; the engine and the starting crate need none.
- The machine has 8 CPU cores and 16 GB of memory.
