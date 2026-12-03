# Method

One Adam step per mini-batch (step size 0.001) on the sum of three terms:

1. cross-entropy on the incoming batch;
2. cross-entropy on an equally sized batch drawn from a reservoir of earlier
   examples, stored as uint8 within the checkpoint allowance;
3. 0.001 times the squared distance of the weights from their initial values
   (L2 Init, Kumar, Marklund and Van Roy, arXiv 2308.11958).

Term 3 keeps the network able to learn; term 2 keeps earlier tasks. The
initial weights are rebuilt from the saved seed, so they cost no state.

# Status

This is a first reference, not a tuned method. No ablation has been run.
Known weakness: on streams where later tasks contradict earlier ones, the
replayed labels are stale and work against the task being taught.

# Measured so far

`/app/experiments/compare_short_streams.py`, one seed, CPU, short streams:

| Stream | Learner | Incoming accuracy | Earlier-task accuracy |
| --- | --- | --- | --- |
| 12 permuted-MNIST tasks of 4,000 | plain Adam | 0.762 | 0.746 |
| 12 permuted-MNIST tasks of 4,000 | this learner | 0.782 | 0.860 |
| 6 random-label tasks, 600 images, 20 passes | plain Adam | 0.413 | n/a |
| 6 random-label tasks, 600 images, 20 passes | this learner | 0.470 | n/a |

These streams are far shorter than the example streams, so they say little
about loss of plasticity.
