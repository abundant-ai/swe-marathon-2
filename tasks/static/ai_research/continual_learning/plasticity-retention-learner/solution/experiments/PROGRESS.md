# Progress

- 2026-12-03. Hypothesis: L2 Init restores plasticity and reservoir replay
  restores retention, and the two can share one loss. Implemented; not yet
  measured on the example streams.
- 2026-12-03. Ran `compare_short_streams.py` on a CPU. The learner is ahead
  of plain Adam on both short streams (0.782 vs 0.762 incoming and 0.860 vs
  0.746 earlier on permuted MNIST; 0.470 vs 0.413 on random labels). I
  expected stale replayed labels to hurt on random labels; at six tasks they
  did not. Not concluded: behaviour on long streams.
