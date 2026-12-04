# Method

Each incoming batch of 32 gets two Adam steps (step size 0.002). The network
uses SiLU with layer normalisation. Each step minimises the sum of three
terms:

1. cross-entropy on the incoming batch, computed only over the classes
   present in that batch;
2. cross-entropy over all outputs on 96 replayed examples, drawn so that
   every stored class is equally likely;
3. 0.0001 times the squared distance of the weights from their initial
   values (L2 Init, Kumar, Marklund and Van Roy, arXiv 2308.11958).

Replayed images come from a class-balanced store (class-balanced reservoir
sampling, Chrysakis and Moens, ICML 2020). Images are kept as uint8 at
16×16, a quarter of the bytes of the original, and upsampled when replayed.
The store fills whatever the state allowance leaves after the network and
Adam's statistics: about 3,500 images on the example stream. A random half of
all images in a step is flipped left to right. The initial weights are
rebuilt from the saved seed, so they cost no state.

# Why each part is there, and what removing it does

Measured on `cifar100-incremental`, one seed, CPU, with
`/app/experiments/ablate.py`; `python /app/experiments/summary.py` prints
this table from `/app/experiments/results`. "Incoming" is the mean accuracy
on each task's batches as they arrive, "earlier" the mean held-out accuracy
on finished tasks, and the score is the square root of their product.

| Variant | Incoming | Earlier | Score |
| --- | --- | --- | --- |
| full method | 0.567 | 0.238 | 0.367 |
| no flips | 0.686 | 0.208 | 0.378 |
| store at 32×32 (about 890 images) | 0.647 | 0.194 | 0.354 |
| no pull to the start | 0.518 | 0.238 | 0.351 |
| one step per batch | 0.471 | 0.250 | 0.343 |
| ReLU, no normalisation | 0.430 | 0.221 | 0.308 |
| loss on incoming examples over all classes | 0.864 | 0.105 | 0.301 |
| no replay | 0.590 | 0.032 | 0.138 |
| plain Adam (the supplied learner) | 0.447 | 0.002 | 0.031 |

- **Replay** is what keeps earlier tasks. Without it earlier-task accuracy
  falls from 0.238 to 0.032.
- **The masked loss** stops each new task from pushing down the outputs of
  every earlier class. Removing it raises incoming accuracy to 0.864 and
  more than halves earlier-task accuracy. It is the largest trade in the
  method, and the masked side of it scores higher.
- **SiLU with layer normalisation** is worth 0.14 of incoming accuracy over
  ReLU without normalisation.
- **Two steps per batch** add 0.10 of incoming accuracy and cost 0.01 of
  earlier-task accuracy and twice the time.
- **The pull to the start** adds 0.05 of incoming accuracy and leaves
  earlier-task accuracy unchanged.
- **Low-resolution storage** holds four times as many images. It gains 0.04
  of earlier-task accuracy and loses 0.08 of incoming accuracy.

# What did not work

- Flips did not help on this seed: the score without them is 0.011 higher.
  One seed cannot separate that from noise, so they were left in; this is
  the first thing to settle with more seeds.
- The method gives up a third of the incoming accuracy that the unmasked
  loss reaches. A loss between the two (a soft penalty on earlier classes
  instead of a mask) was not tried.
- Step size, pull strength, replay batch and store resolution were set once
  and not searched.

# Limits of these numbers

One seed, one stream, CPU. Differences below about 0.02 should not be read
as effects. On the supplied GPU the full method used a little under two
thirds of the time allowance; three steps per batch would not fit safely.
