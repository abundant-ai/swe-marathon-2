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

Measured on `cifar100-incremental`, one seed, CPU, with
`/app/experiments/ablate.py`; `python /app/experiments/summary.py` prints
this table from `/app/experiments/results`.

| Variant | Incoming | Earlier | Score |
| --- | --- | --- | --- |
| full | 0.854 | 0.163 | 0.373 |
| no_pull | 0.822 | 0.156 | 0.358 |
| with_flip | 0.752 | 0.164 | 0.351 |
| no_mask | 0.863 | 0.132 | 0.338 |
| no_warmup | 0.781 | 0.116 | 0.301 |
| full_mask | 0.352 | 0.227 | 0.283 |
| relu_no_norm | 0.572 | 0.072 | 0.203 |
| plain_adam | 0.403 | 0.000 | 0.000 |
| no_replay | 0.929 | 0.000 | 0.000 |
| never_frozen | 0.925 | 0.000 | 0.000 |

- Sampled-feature replay carries retention: without it earlier-task
  accuracy is 0.000.
- Freezing is what makes the statistics usable. With the whole network
  training throughout, the features move away from the accumulated means
  and earlier-task accuracy is 0.000, although incoming accuracy is the
  highest of all variants.
- Layer normalisation with SiLU keeps the network learning. With ReLU and
  no normalisation incoming accuracy falls from 0.854 to 0.572. Plain Adam
  with the default network ends unable to learn: its incoming accuracy over
  the whole stream is 0.403 and is 0.00 over the last two fifths.
- The half-masked loss trades the two measures. No mask keeps slightly more
  incoming accuracy and less of earlier tasks; a full mask does the
  reverse and loses far more than it gains.
- The base phase matters: freezing the random initial features costs 0.07.
- The pull to the initial weights adds 0.012 and flips cost 0.019. Both are
  within what one seed can show.

# Comparison with two other published methods

Same stream, same seed, written in `/app/experiments/published.py`.

| Method | Incoming | Earlier | Score |
| --- | --- | --- | --- |
| this learner | 0.854 | 0.163 | 0.373 |
| Deep streaming LDA (Hayes and Kanan, 2020), base phase 300 batches | 0.290 | 0.184 | 0.231 |
| Deep streaming LDA, base phase 1,200 batches | 0.291 | 0.176 | 0.226 |
| UPGD-W (Elsayed and Mahmood, ICLR 2024) | 0.762 | 0.000 | 0.000 |

Streaming LDA retains slightly more but learns the incoming task poorly: a
closed-form linear layer on features of five classes separates new classes
badly. UPGD-W keeps learning but retains nothing on this stream, where the
measure is accuracy on held-out examples of earlier classes over all 100
outputs. UPGD-W was run with the settings of the authors' code (step size
0.01, weight decay 0.001, noise 0.001, utility decay 0.999) and was not
tuned.

# Limits

- The network is the supplied starter network. A network designed for the
  stream was not tried.
- The full and plain_adam rows were measured after predictions moved to a
  restored copy of the learner; the other rows were measured before, when
  the same network was read from the saved file directly.
- Every number is one seed on one stream. Differences under about 0.02 are
  not established.
- The features are those of the first 300 batches, which hold five classes.
  Later classes are represented by features that were never trained on
  them, and earlier-task accuracy stays near 0.16.
- The learner avoids loss of plasticity in the frozen layers by not
  training them. It does not show that a network trained throughout can
  keep both abilities.
- Time was measured on CPU only: 182 s for the stream, against a limit of
  1,800 s.
