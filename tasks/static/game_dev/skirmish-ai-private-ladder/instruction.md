# The single-player AI for Veinfront

We are a small studio about to ship Veinfront, a two-player strategy game on a hex board in
which both players order all their pieces at once each turn (`/app/docs/RULES.md`). On PC and
console the opponent AI runs as a WebAssembly module inside a metered sandbox: every AI call
gets the same fuel on every platform, so replays and lockstep multiplayer stay identical
(`/app/docs/BOT_INTERFACE.md`). We need the AI that ships as the game's single-player opponent,
and we are hiring you to write it.

## What to deliver

- `/app/bot.wasm`: the AI module, built for `wasm32-wasip1` to the interface in
  `BOT_INTERFACE.md`. It must be a regular file (not a link) of at most 32 MiB.
- Its source, in `/app/bot/`. The crate there now builds a module that holds every turn;
  `/app/bot/build.sh` builds the crate and installs `/app/bot.wasm`.

## What the AI must do

- Play Veinfront by its rules as strongly as it can, within the fuel of each call.
- Always have orders standing. Orders can be offered early and improved later in the same call,
  and the last offer stands; a trap or running out of fuel must cost no more than that.
- Play the same game for the same map and seeds. The sandbox already provides no clock and only
  a seeded random stream, so this holds as long as the module uses nothing else.
- On a review turn, answer with sound orders: orders that keep the most material that can be
  guaranteed against any reply (`/app/docs/SIGNOFF.md`, section 2).

## How the studio signs it off

`/app/docs/SIGNOFF.md` is the sign-off procedure, with its weights:
- matches against the studio's five house AIs, levels 1 to 5 in rising strength, on 30 maps
  the AI has not seen (within the envelope stated there), once from each seat: 90 parts, most of
  them on levels 4 and 5;
- 40 positions from the design team's blunder book: 10 parts.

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
- `/app/maps`: ten maps drawn by the designers.
- `/app/review-examples`: twelve review positions, each with its value and one sound answer.
- Rust 1.100.1 with the `wasm32-wasip1` standard library, a C compiler and Python 3. There is no
  network and no crate registry; the engine and the starting crate need none.
- The machine has 8 CPU cores and 16 GB of memory.
