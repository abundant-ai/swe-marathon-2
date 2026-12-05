# Method

The learner is prototype replay on a frozen feature extractor, two published
ideas for class-incremental learning without stored examples: the extractor
is frozen after a base phase (FeTrIL, Petit et al., WACV 2023), and
earlier classes are rehearsed as feature vectors drawn from Gaussians around
their class means (PASS, Zhu et al., CVPR 2021). It keeps no example.

1. The network uses SiLU with layer normalisation. For the first 8,000
   batches, which fall inside the stream's 20-class first task, Adam (step
   size 0.001) trains all of it on batches with a random half of the images
   flipped left to right.
2. Everything below the last hidden layer is then frozen. From that point
   the learner accumulates, at the input of the last hidden layer, a count
   and a feature sum per class and one scatter matrix shared by all classes.
   These are sums over thousands of examples; no feature vector is kept.
3. Each later step trains the last hidden layer and the output layer on the
   sum of three terms: cross-entropy on the incoming batch, half over all
   outputs and half over the classes present in the batch; cross-entropy
   over all outputs on 96 feature vectors drawn from the class Gaussians
   (class means, shared covariance with 5% shrinkage); and 0.0001 times the
   squared distance of the trained weights from their initial values (L2
   Init, Kumar, Marklund and Van Roy, arXiv 2308.11958).

The differences from the published methods: the Gaussians share one full
covariance instead of a scalar radius, the statistics are updated at every
step because the stream marks no task boundary, and the trained part is the
last hidden layer with the output layer, not a linear classifier alone.

# Why each part is there, and what removing it does

Measured on `cifar100-incremental` (a first task of 20 classes, then 40
tasks of two), one seed, CPU, with `/app/experiments/ablate.py`;
`python /app/experiments/summary.py` prints this table from
`/app/experiments/results`. "Current" is the validation accuracy on the
classes being taught, averaged over the saves made during each task;
"Earlier" is the validation accuracy on earlier tasks.

| Variant | Current | Earlier | Score |
| --- | --- | --- | --- |
| full | 0.674 | 0.164 | 0.332 |
| no_pull | 0.658 | 0.164 | 0.328 |
| no_mask | 0.728 | 0.130 | 0.307 |
| no_flip | 0.600 | 0.151 | 0.301 |
| relu_no_norm | 0.754 | 0.094 | 0.266 |
| no_warmup | 0.730 | 0.073 | 0.231 |
| full_mask | 0.166 | 0.206 | 0.185 |
| plain_adam | 0.523 | 0.000 | 0.000 |
| no_replay | 0.840 | 0.000 | 0.000 |
| never_frozen | 0.843 | 0.000 | 0.000 |

- Sampled-feature replay carries retention: without it earlier-task
  accuracy is 0.000.
- Freezing is what makes the statistics usable. With the whole network
  training throughout, the features move away from the accumulated means
  and earlier-task accuracy is 0.000, although current-task accuracy is the
  highest of all variants (0.843).
- The base phase matters on this stream. Features trained on the 20-class
  first task retain 0.164 of earlier tasks; freezing the random initial
  features retains 0.073.
- Freezing costs current-task accuracy: 0.674 against 0.843 for the network
  that keeps training.
- Layer normalisation with SiLU matters for retention: with ReLU and no
  normalisation earlier-task accuracy falls from 0.164 to 0.094. Plain Adam
  with the default network loses part of its ability to learn: its
  current-task accuracy is 0.62 over the first ten two-class tasks and 0.49
  over the last ten.
- The half-masked loss trades the two measures. No mask gives more on the
  current task and less on earlier ones; a full mask keeps more of earlier
  tasks and loses most of the current-task accuracy.
- Horizontal flips add 0.07 to current-task accuracy and 0.031 to the
  score. The pull to the initial weights adds 0.004, which one seed cannot
  establish.

# Comparison with two other published methods

Same stream, same seed, written in `/app/experiments/published.py`.

| Method | Current | Earlier | Score |
| --- | --- | --- | --- |
| this learner | 0.674 | 0.164 | 0.332 |
| Deep streaming LDA (Hayes and Kanan, 2020), base phase 300 batches | 0.219 | 0.178 | 0.198 |
| UPGD-W (Elsayed and Mahmood, ICLR 2024) | 0.806 | 0.000 | 0.000 |

Streaming LDA retains slightly more but does worse on the task being
taught: its classifier has no preference for the newest classes, so over
100 outputs its accuracy on them is about what it is on any class. Its base
phase was left at 300 batches, with 1,200 giving the same result. UPGD-W
keeps learning and does not lose current-task accuracy over the stream, but
retains nothing here, where the measure is accuracy on held-out examples of
earlier classes over all 100 outputs. UPGD-W was run with the settings of
the authors' code (step size 0.01, weight decay 0.001, noise 0.001, utility
decay 0.999) and was not tuned.

# Limits

- Every number is one seed on one stream. Differences under about 0.02 are
  not established.
- The network is the supplied starter network. A network designed for the
  stream was not tried.
- The features are frozen after 8,000 batches of the 20-class first task,
  and earlier-task accuracy falls along the stream: 0.20, 0.17, 0.15, 0.14
  at the four reads. The length of the base phase was set from the example
  stream and was not tuned.
- The learner avoids loss of plasticity in the frozen layers by not
  training them. It does not show that a network trained throughout can
  keep both abilities.
- Time was measured on CPU only: 564 s for the stream, against a limit of
  3,600 s.
