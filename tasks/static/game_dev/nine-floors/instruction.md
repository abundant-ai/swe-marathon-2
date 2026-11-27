# Nine Floors

Build the rules for a playable, top-down survival game in JAX. A player starts empty-handed in a forest. They can fell a tree, make tools at a workbench, keep a small farm, and descend through eight hostile floors. At the bottom, the player has to survive the necromancer’s waves and hit it between waves to finish the game. You have **8 hours**.

The starter at `/opt/gamekit/expedition` contains the seeded world generator, all tile and character art, the camera, inventory display, keyboard controls, and state types. The game opens with `play-nine-floors --seed 7`. Play and headless rollouts use the same rule function. Keep your implementation and its local dependencies under `/app/game`.

Implement `rules.step(key, state, action) -> (next_state, reward, done)` in `/app/game/rules.py`. The key is a JAX uint32 pair, the state is an `expedition.state.EnvState` from `expedition.api.reset(key)`, and the action is a scalar int32. Return the same state tree and leaf shapes and dtypes, a scalar float32 reward, and a scalar bool. Return the final state on death, victory, or the time limit. The caller resets for the next game.

The [rules handbook](/opt/gamekit/book/rules.md) gives the turn order, controls, economy, survival, combat and campaign rules. Its [creature and projectile rules](/opt/gamekit/book/creatures.md) and [random draw schedule](/opt/gamekit/book/randomness.md) complete the specification. The enumerations, species tables, upgrade weights, collision masks and light kernels named there are available in `expedition.constants`. Use the supplied assets, renderer and world generator throughout the game.

Run the game with JIT enabled on CPU in the supplied configuration. The same transition must accept a traced action and key, work under `jax.jit`, batch independent worlds with `jax.vmap`, and carry state across a compiled `jax.lax.scan`. Compile the whole turn into a portable CPU StableHLO program so it runs in a fresh process with the installed JAX libraries. Both the scalar kernel and the scanned kernel have a 256 MiB transfer limit. Use standard JAX array operations, including the supplied CPU linear algebra routines. Run-time Python callbacks and custom native plugins cannot be transferred. The seed and input sequence determine the replay, including creature movement, loot, and night lighting. The environment has the game’s dependencies installed and runs offline.

Try playing a short sequence where one action enables the next. For example, face a tree, harvest wood, place a table, and craft a pickaxe. On the lower floors the equivalent chain is killing the last required monster, using the ladder, and spending the experience earned on the new floor.

## Replay compatibility

A saved position can come from any floor, including a fight or a journey already in progress. Replaying the same keys and controls should reproduce the position, inventory, living creatures, projectiles, clock, achievements, rewards and terminal status at every turn. Integer and Boolean values agree exactly. For floating-point values, allow an absolute and relative tolerance of 0.00002. Playing a batch of worlds should give each world the same result as playing it on its own.
