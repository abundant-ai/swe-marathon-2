# Random draws for repeatable play

Use the supplied CPU configuration with JAX 0.4.38, Threefry2x32, legacy uint32 keys, 32-bit arithmetic and `jax_threefry_partitionable=False`. Write (carry, draw) = jax.random.split(carry) for each draw below. The first child continues the sequence, the second child belongs to the current event. Advance even when the action or a creature slot is inactive. Each named subsystem has its own stream so a failed recipe or an empty chest cannot shift the next monster's move.

## One tick

Start with the key passed to step. Split six times, giving the second children to interact, read book, enchant, update existing creatures, spawn new creatures and finally state_rng, respectively. Interacting splits its child twice, for the grass sapling uniform and the chest substream. The book and enchant subsystems each split once internally and draw with the second child. The saved state_rng is the renderer’s key for the completed turn. The caller independently supplies the next step key. In the keyboard driver, split the episode key into a carry and a turn key. Split the turn key again. Its first child goes to step and its second child seeds the next world if the game ends. To start a world in the driver, split the world seed once and pass its second child to the raw reset generator. The driver already handles these outer splits.

## Chest substream

Use a fresh split in each row in the order shown, and for each numbered operation within a row. Uniform tests mean jax.random.uniform(key) < probability. Integers are jax.random.randint with scalar shape and an exclusive upper bound.

| Sequence | Draws |
|---|---|
| 1–2 | Uniform torch gate, then integer [4,8) |
| 3–5 | Uniform ore gate, weighted jax.random.choice over 0…4, then integer for the chosen ore ([1,4), [1,3) or [1,2)) |
| 6–8 | Uniform potion gate, colour integer [0,6), quantity [1,3) |
| 9–10 | Uniform arrow gate, quantity [1,5) |
| 11–14 | Uniform tool gate, kind integer [0,2) (0 pickaxe), weighted tier choice over 1…4 for pickaxe, then a separate weighted tier choice for sword |

Books sample jax.random.choice over [0,1] with the unlearned mask converted to float and divided by its sum. Armour selects from [0,1,2,3] with the unenchanted mask as weights, or the opposite-element mask if all four are enchanted. Use the pinned JAX choice behavior for zero total weights.

## Creature streams

Start the updater with its subsystem child. Before **each** of the five slot groups, split once and start its loop with the **first** child. Discard the second. Each group passes its final loop carry into the next group.

* For each melee slot split for a uniform choice from DIRECTIONS[1:5], a weighted axis choice from [0,1], and a scalar uniform for the .75 chase gate. Split once more and pass that **second** child into the next slot.
* For each passive slot split for a uniform choice from DIRECTIONS[1:9]. Pass the first child onward.
* For each ranged slot split for the uniform cardinal move, weighted axis choice and a scalar uniform. Use the tactical alternative when the uniform is strictly above .85. Pass the first child onward. For either hostile class, use weights (abs(displacement) == max(abs(displacement))) / sum(abs(displacement)) in jax.random.choice. The denominator need not make the weights sum to one.
* The projectile loops make no random draws inside their slots.
* The separate spawner splits six times, one scalar uniform gate and one cell choice for each class in passive, melee, ranged order. Use jax.random.choice(key, arange(48*48), shape=(1,), p=mask.flatten()/mask.sum()) in row-major order. Later classes see occupancy from earlier spawns. Write the selected species into the first free slot (argmax of the inverse mask, index zero if full), including on a failed spawn. Leave live positions and health intact on failures.

The fixed reset generator already handles map noise, room placement, ladders, loot-colour permutation, and initial keys. The packaged renderer handles its own night noise from state_rng.
