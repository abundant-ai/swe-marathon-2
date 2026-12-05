# Method

The learner is prototype replay on a frozen feature extractor, two published
ideas for class-incremental learning without stored examples: the extractor
is frozen after a short base phase (FeTrIL, Petit et al., WACV 2023), and
earlier classes are rehearsed as feature vectors drawn from Gaussians around
their class means (PASS, Zhu et al., CVPR 2021). It keeps no example.

1. The network uses SiLU with layer normalisation. For the first 300
   batches Adam (step size 0.001) trains all of it.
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

Measured on `cifar100-incremental` (50 tasks of two classes), one seed, CPU,
with `/app/experiments/ablate.py`; `python /app/experiments/summary.py`
prints this table from `/app/experiments/results`. "Current" is the
validation accuracy on the classes being taught, averaged over the saves
made during each task; "Earlier" is the validation accuracy on earlier
tasks.

| Variant | Current | Earlier | Score |
| --- | --- | --- | --- |
| no_warmup | 0.704 | 0.134 | 0.308 |
| with_flip | 0.759 | 0.124 | 0.306 |
| no_pull | 0.708 | 0.122 | 0.294 |
| full | 0.710 | 0.121 | 0.293 |
| no_mask | 0.771 | 0.100 | 0.277 |
| full_mask | 0.188 | 0.208 | 0.198 |
| relu_no_norm | 0.734 | 0.048 | 0.187 |
| never_frozen | 0.844 | 0.000 | 0.009 |
| plain_adam | 0.575 | 0.000 | 0.000 |
| no_replay | 0.800 | 0.000 | 0.000 |

- Sampled-feature replay carries retention: without it earlier-task
  accuracy is 0.000.
- Freezing is what makes the statistics usable. With the whole network
  training throughout, the features move away from the accumulated means
  and earlier-task accuracy is 0.000, although current-task accuracy is the
  highest of all variants (0.844).
- Freezing costs current-task accuracy: 0.710 against 0.844 for the network
  that keeps training. The frozen features were trained on two classes and
  generalise less well to validation images of later classes.
- Layer normalisation with SiLU matters for retention. With ReLU and no
  normalisation earlier-task accuracy falls from 0.121 to 0.048, while
  current-task accuracy is about the same (0.734). Plain Adam with the
  default network loses part of its ability to learn: its current-task
  accuracy is 0.70 over the first ten tasks and 0.43 over the last ten.
- The half-masked loss trades the two measures. No mask gives more on the
  current task and less on earlier ones; a full mask keeps more of earlier
  tasks and loses most of the current-task accuracy.
- The base phase did not help on this stream. Freezing the random initial
  features scored 0.308 against 0.293 with 300 batches of training first.
  The default was not changed on one seed.
- Horizontal flips add 0.05 to current-task accuracy and 0.013 to the
  score; the pull to the initial weights changes nothing measurable. Both
  differences are within what one seed can show, so the defaults stand.

# Comparison with two other published methods

Same stream, same seed, written in `/app/experiments/published.py`.

| Method | Current | Earlier | Score |
| --- | --- | --- | --- |
| this learner | 0.710 | 0.121 | 0.293 |
| Deep streaming LDA (Hayes and Kanan, 2020), base phase 300 batches | 0.245 | 0.208 | 0.226 |
| UPGD-W (Elsayed and Mahmood, ICLR 2024) | 0.811 | 0.000 | 0.000 |

Streaming LDA retains more but does worse on the task being taught: its
classifier has no preference for the newest classes, so over 100 outputs
its accuracy on them is about what it is on any class. UPGD-W keeps
learning and does not lose current-task accuracy over the stream, but
retains nothing here, where the measure is accuracy on held-out examples of
earlier classes over all 100 outputs. UPGD-W was run with the settings of
the authors' code (step size 0.01, weight decay 0.001, noise 0.001, utility
decay 0.999) and was not tuned.

# Limits

- Every number is one seed on one stream. Differences under about 0.02 are
  not established.
- The network is the supplied starter network. A network designed for the
  stream was not tried.
- The features are frozen after 300 batches, which hold two classes, and
  earlier-task accuracy falls along the stream: 0.22, 0.12, 0.11, 0.07,
  0.09 at the five reads.
- The learner avoids loss of plasticity in the frozen layers by not
  training them. It does not show that a network trained throughout can
  keep both abilities.
- Time was measured on CPU only: 563 s for the stream, against a limit of
  3,600 s.
