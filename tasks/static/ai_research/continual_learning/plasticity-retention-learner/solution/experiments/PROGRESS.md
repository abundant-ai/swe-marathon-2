# Progress

- 2026-12-03. Hypothesis: a pull to the initial weights keeps the network
  able to learn and reservoir replay keeps earlier tasks, and the two can
  share one loss. Implemented with ReLU and a store of full-size images.
- 2026-12-04. On the class-incremental stream that learner keeps little:
  earlier-task accuracy near 0.11. Hypothesis: the store is too small and
  too unbalanced, and each new task pushes down every earlier class's
  output. Changes: a class-balanced store at 16×16, 96 replayed images per
  step, two steps per batch, SiLU with layer normalisation, flips, and a
  loss on incoming examples restricted to the classes in the batch.
- 2026-12-04. Ran `ablate.py` (nine variants, one seed, CPU; results in
  `results/`). Concluded: replay and the masked loss carry the score (0.367
  full, 0.301 without the mask, 0.138 without replay). The mask costs a
  third of incoming accuracy. Activation and normalisation matter more than
  expected (0.308 with ReLU and no normalisation). Not concluded: whether
  flips help (0.378 without them on this seed), and whether a softer
  penalty than the mask would keep more incoming accuracy.
