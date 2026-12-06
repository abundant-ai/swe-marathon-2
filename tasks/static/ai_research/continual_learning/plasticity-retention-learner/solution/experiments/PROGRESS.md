# Progress

- 2026-12-04. The stream gives about 100 passes over 500 images per task
  and no example may be kept. Plain Adam with the default network stops
  learning partway: incoming accuracy by fifths of the stream is 0.75,
  0.73, 0.27, 0.00, 0.00, and earlier-task accuracy is 0.005.
- 2026-12-04. Hypothesis: with no stored examples, earlier classes can be
  rehearsed as feature vectors drawn from per-class Gaussians (PASS), if
  the features under them stop moving (FeTrIL). Implemented: 300 batches of
  training for the whole network, then a frozen extractor, accumulated
  class statistics, and a trained tail of the last hidden layer and the
  output layer. First run: 0.769 incoming, 0.121 earlier, score 0.305.
- 2026-12-04. Ablations (one seed, CPU, `results/`). Replay and freezing
  are each necessary: without either, earlier-task accuracy is 0.000.
  ReLU without normalisation loses a third of incoming accuracy.
- 2026-12-04. Tuning. A loss on incoming examples half restricted to the
  classes in the batch raised the score to 0.351; a full mask and a
  heavier replay weight lowered it. Flips cost incoming accuracy. Half
  mask without flips: 0.852 incoming, 0.161 earlier, score 0.370. Adopted
  as the default; the ablations were rerun against it.
- 2026-12-04. Two other published methods on the same stream
  (`published.py`): deep streaming LDA scores 0.231 and 0.226 with a base
  phase of 300 and 1,200 batches; UPGD-W with its authors' settings scores
  0.000 because it retains nothing here.
- Not concluded (20-task stream): whether the pull to the initial weights helps (0.012 on
  one seed); how much a drift-compensated extractor that keeps training
  would add; behaviour on other seeds and on GPU timing.
- 2026-12-05. The stream changed to 50 tasks of two classes (about 78,000
  batches) and predictions now come from `predict` on a restored copy. All
  variants rerun on it (`results/`). Full learner: 0.877 incoming, 0.121
  earlier, score 0.326. Replay and freezing remain necessary. New finding:
  freezing the random initial features (no base phase) scored 0.345, above
  the default. Not concluded on one seed; the default keeps the base phase.
  Streaming LDA 0.241; UPGD-W 0.000 with incoming accuracy 0.899.
- 2026-12-05, later. Current-task accuracy is now measured on validation
  images of the classes being taught instead of on training batches, and
  save and load time counts. All variants rerun. Full learner: 0.710
  current, 0.121 earlier, score 0.293, 574 s. The network that never
  freezes reaches 0.844 on the current task, so freezing costs 0.13 there.
  Flips now help slightly (0.306) and the pull to the initial weights does
  nothing measurable (0.294); neither is established on one seed. No base
  phase: 0.308. Streaming LDA 0.226; UPGD-W 0.000 with 0.811 current.
- 2026-12-05, evening. The stream now starts with a task of 20 classes, ten
  times as long as the others. Hypothesis: features trained on 20 classes
  serve later classes better than random ones. Confirmed: with a base
  phase of 8,000 batches earlier-task accuracy is 0.164, with frozen random
  features 0.073. Flips now add 0.031 to the score and are on by default.
  Full learner: 0.674 current, 0.164 earlier, score 0.332, 564 s. Not
  tuned: the length of the base phase. Streaming LDA 0.198; UPGD-W 0.000.
- 2026-12-06. The stream is again 50 tasks of two classes with no larger
  first task, and class statistics may no longer be kept: no per-class
  means or covariances, and no weights reserved for single classes. The
  prototype-replay learner is out. Its statistics module now serves only
  the streaming LDA comparison in `published.py`.
- 2026-12-06. Hypothesis: distillation from a copy of the network taken at
  each task change keeps earlier classes. Result: scores of 0.087 with the
  loss on incoming examples restricted to the current classes, 0.062 with
  feature distillation added, 0.043 with the network frozen after the first
  task, and 0.00 to 0.04 in four variants whose loss ran over all outputs.
  Rejected.
- 2026-12-06. Hypothesis: a generator network trained on features can stand
  in for the class statistics. A conditional variational autoencoder over
  the features of a fixed random encoder, rehearsing from its own earlier
  copy: 0.42 on the first 10 tasks, 0.237 to 0.251 on all 50. A wider
  generator diverged; clipping added. Adopted with 128 replayed vectors.
- 2026-12-06. Ablations (`results/`): full 0.246; generator trained on
  incoming features only 0.166; no replay 0.000; plain Adam 0.000.
- Not concluded: a trained encoder, an image generator, other seeds, GPU
  timing.
