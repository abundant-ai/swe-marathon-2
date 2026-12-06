# Method

The learner is generative replay in feature space (Shin et al., NeurIPS
2017; applied to features by Liu et al., CVPR Workshops 2020, and by van de
Ven et al., Nature Communications 2020). Earlier classes are rehearsed from
a trained generator network, not from stored examples and not from stored
class statistics. Everything it knows about a class is in weights trained by
gradient steps.

1. **Encoder.** Two convolutions (32 and 64 channels) with SiLU; their
   activations, averaged over a 2x2 grid, form a 384-number feature vector,
   normalised per image. The encoder stays at its random initial weights, so
   an image's features never change and nothing below the classifier can be
   forgotten or lose plasticity.
2. **Classifier.** One linear layer over the features, trained with Adam
   (step size 0.001) on cross-entropy over the classes seen so far.
3. **Generator.** A conditional variational autoencoder over feature
   vectors: one set of weights for all classes, with a 32-number embedding
   per class as its only class-specific part. It is trained with Adam on
   its autoencoding loss (divergence weight 0.1, gradient norm clipped at
   10).
4. **Replay.** When a new task begins, the generator is copied. On every
   step the copy draws 128 feature vectors of earlier classes. The
   classifier trains on the incoming features and on these, and so does the
   generator, which is how it keeps the classes it no longer sees.
5. **Task changes** are read from the labels: a class that appears for the
   first time after 200 batches without a new class starts a task.

What the learner carries: the classifier, the generator and its copy, two
Adam states, the classes seen, the classes of earlier tasks, a batch
counter, and a random-generator state. The encoder is rebuilt from the seed.

# Why each part is there, and what removing it does

Measured on `cifar100-incremental` (50 tasks of two classes), one seed, CPU,
with `/app/experiments/ablate.py`; `python /app/experiments/summary.py`
prints this table from `/app/experiments/results`. "Current" is the
validation accuracy on the classes being taught, averaged over the saves
made during each task; "Earlier" is the validation accuracy on earlier
tasks; the score is the square root of their product.

| Variant | Current | Earlier | Score |
| --- | --- | --- | --- |
| full | 0.450 | 0.134 | 0.246 |
| generator_not_replayed | 0.671 | 0.041 | 0.166 |
| plain_adam | 0.575 | 0.000 | 0.000 |
| no_replay | 0.790 | 0.000 | 0.000 |

- Replay carries retention: without it earlier-task accuracy is 0.000,
  while accuracy on the classes being taught is the highest (0.790),
  because nothing competes with them.
- The generator has to rehearse too. Trained on incoming features only, it
  forgets the classes it should produce, and earlier-task accuracy falls
  from 0.134 to 0.041.
- The fixed encoder trades accuracy for stability. Plain Adam on the
  starter network learns the current classes better early on, and its
  accuracy on them falls along the stream; the linear classifier on fixed
  features does not degrade that way but is bounded by what random features
  can separate.

# What did not work

- Retention falls along the stream: 0.290, 0.132, 0.089, 0.064, 0.098 at
  the five reads. The generator is a copy of a copy 49 times over, and each
  round blurs the earlier classes further.
- Replay costs plasticity: with 128 generated vectors against 32 incoming
  ones, accuracy on the classes being taught is 0.450, against 0.651 with
  64 generated vectors (score 0.237) and 0.790 with none.
- A wider generator (hidden width 512, latent 64) diverged within the
  stream and scored 0; gradient clipping was added after that and the
  smaller generator kept.
- A stronger divergence weight (0.3) changed little: 0.606 / 0.098, score
  0.243.
- Distillation from an earlier copy of a trained network, without any
  generator, retained little: scores of 0.09 and below on this stream, and
  0.00 whenever the loss on incoming examples ran over all outputs.
- Not tried: training the encoder, either before freezing it or throughout
  with the features of earlier classes kept in place; a generator of
  images; a second seed.
