# Weight-space class addition

Author notes. Candidates see `instruction.md` and `environment/resources/` only.

A small image classifier is deployed with weights trained on three CIFAR-10 classes. The
candidate has to produce a new weight file for the same fixed network that recognises all ten
classes. It gets two labelled photographs per class, the current weights and the model
definition. It has no dataset and no network access. The deliverable is one safetensors file, and
the score is the weaker of two accuracies on held-out photographs: the three original classes and
the seven added ones.

The design follows the WeightBench CIFAR-10 task
(https://www.benchflow.ai/weightbench/tasks/cifar10), which uses the same 37,354-parameter
network and scores a weight file by its position between a baseline and a trained reference.
WeightBench forbids training and has reviewer models enforce that. This task has a programmatic
reward, so it cannot police how the weights were made. It removes the training data from the
sandbox instead and adds a continual-learning constraint: the starting weights already do a job
that the new weights must keep doing.

## Formal definition

- Label set Y = {0, ..., 9} (CIFAR-10 order), split into C_old = {airplane, cat, frog} and
  C_new = Y \ C_old.
- Network f(x; θ): the fixed architecture in `model.py`, θ ∈ R^37354 stored as ten named float32
  tensors. Prediction is argmax over all ten logits.
- Given: θ_0, trained on the C_old part of the CIFAR-10 training split with the C_new logits
  masked, then with the C_new rows of the last layer set to zero. A support set S with k = 2
  training-split images for each of the ten classes (20 images).
- Deliver: θ, any finite float32 point in the same weight space.
- Held-out set T: 500 CIFAR-10 test-split images per class, 5,000 in total. A_g(θ) is the
  accuracy on the images of T whose label is in group g ∈ {old, new}.
- Reference θ_R: the same network trained on all ten classes of the training split, with
  R_g = A_g(θ_R).
- Floor C_g = 1 / |g|, the accuracy of always answering one class of the group.
- Reward: min over g of clip((A_g(θ) − C_g) / (R_g − C_g), 0, 1).

θ_0 scores 0 because it never beats C_new. θ_R scores 1 by construction.

### Relation to continual learning

The protocol is class-incremental learning with one increment, no stored data from the first
stage beyond two exemplars per class, and a stability-plasticity trade-off enforced by the min.
It is few-shot class-incremental learning (FSCIL) stated in weight space: the method is free, and
only the resulting point θ is graded.

The link to Dohare et al., "Loss of plasticity in deep continual learning" (Nature 2024), is
limited to that protocol shape. Their class-incremental CIFAR-100 experiment adds classes in
stages and measures how well the network still learns, and their remedy (continual backprop)
acts on individual units' weights. This task does not measure loss of plasticity. A pilot tried
to add a plasticity term (train the tiny network on 200 label-permuted tasks, then ask the
candidate to restore its ability to learn). After those 200 tasks the network learned a fresh
task faster than a newly initialised one under a fixed one-epoch probe (0.618 against 0.285), so
there was nothing to repair, and memorising random labels only killed the network outright. The
term was dropped.

## Task design

### What the candidate gets

`/app/model.py` (architecture, preprocessing, load and save helpers), `/app/base.safetensors`
(θ_0), `/app/examples/<class>_<n>.png` (S), `/app/timer.sh`. The image has PyTorch (CPU), numpy,
safetensors and Pillow. Two CPU cores, 2 hours.

### What makes it hard

The base features were learned to separate three classes, and 20 images are far too few to learn
new ones. Any obvious recipe runs into one of the two halves of the min:

- New rows built from support-set prototypes on frozen features keep the old classes and get
  the new ones barely above the floor.
- Fine-tuning on the support set overfits 20 images and pulls old-class accuracy down.
- A network trained from scratch on 20 images is near the floor in both groups.

Scores for these recipes on the shipped assets are in the feasibility section. Getting further
needs ideas the candidate has to bring: what can be synthesised without data, how to use the base
network as a prior, how to calibrate seven new logits against three old ones with two examples
each, and how to check any of it with almost no validation data.

## Verification and reward

`tests/verify.py` runs in a separate verifier image. It loads `/app/model.safetensors` as data
and executes nothing the candidate wrote. The file must be a regular file of at most 2 MB that
parses as safetensors and holds exactly the ten expected tensors with the expected shapes, dtype
float32 and finite values. Anything else scores 0. A valid file is scored with the reward above
using `tests/heldout.npz` and `tests/reference.json`, both of which exist only in the verifier
image.

`checks/test_weight_space_class_addition.py` covers the cases: reference 1.0, base 0.0, missing,
malformed, wrong shape, extra tensor, NaN and constant prediction all 0.0.

## Reference solution

`solution/solve.sh` installs `solution/model.safetensors`, which is θ_R. These are privileged
weights: they come from the full training split, which the candidate never has. The oracle shows
that the file contract and the reward reach 1.0 and fixes the top of the scale. It is not a
few-shot method, and reaching 1.0 from 20 images is not expected.

`scripts/build_assets.py` regenerates every binary asset from the CIFAR-10 python batches with
fixed seeds. `scripts/manifest.json` records the seeds and the SHA-256 of each asset.

## Feasibility and headroom

Accuracies on T for the shipped assets:

| Weights | A_old | A_new | Reward |
| --- | --- | --- | --- |
| Reference θ_R (oracle) | 0.783 | 0.833 | 1.000 |
| Base θ_0 (do nothing) | 0.915 | 0.000 | 0.000 |
| Prototype rows on frozen features, bias matched on the support set | 0.208 | 0.174 | 0.000 |
| Same, new biases 2 lower | 0.851 | 0.030 | 0.000 |
| Same, new biases 2 higher | 0.000 | 0.182 | 0.000 |
| Fine-tune all layers on augmented support, distil old logits from θ_0 | 0.462 | 0.175 | 0.046 |
| Same, last two layers only | 0.431 | 0.203 | 0.088 |
| Fresh network trained on the 20 images | 0.151 | 0.214 | 0.000 |

The attacker rows are author-side few-shot recipes that use only the files the candidate has
(script kept outside the task directory). They mark what a competent first attempt gets.

## Hackability assessment

- The held-out images and the reference accuracies are only in the verifier image.
- The submission is a data file parsed with safetensors, so there is no code path from the
  candidate into the verifier.
- No CIFAR-10 copy is in the sandbox and the agent phase has no network. The base weights were
  trained on three classes only, so they hold no information about the labels of the other seven.
- Constant and degenerate predictors score 0 through the group floors and the min.
- The support images come from the training split and the held-out images from the test split,
  so memorising the support set does not transfer.

## Design dimensions

### Novelty

FSCIL is a known research setting, and WeightBench established scoring a hand-delivered weight
file for this network. The combination is new here: a weight-file deliverable, a starting
checkpoint that must be preserved, and no data beyond two exemplars per class. No public
checkpoint solves it, because the answer depends on this base network.

### Verifiability

Fully programmatic and deterministic. The verifier runs a fixed forward pass over 5,000 images on
CPU and compares argmax predictions with labels. The reward has two anchors that are checked in
`checks/`: the shipped base at 0 and the reference at 1.

### Realism

Extending a deployed model to new categories when the original data is gone and the architecture
is frozen is a real maintenance request. Two photographs per category is harsher than most real
cases. The 32x32 CIFAR setting is a research proxy.

### Difficulty

Hard. The simple recipes in the feasibility table score between 0 and 0.09. The frozen base
features carry little about the new classes (a fresh network trained on 20 images does as well on
them), and calibrating new logits against old ones swings old-class accuracy from 0.85 to 0
within a bias shift of 4. On WeightBench's related task, where the candidate may bring any prior
knowledge but may not train, the best published model reached 14% of the trained reference.
Agent results on this task are recorded in the development log once trials have run.

### Initial feasibility

The oracle is privileged, so the task does not show that 1.0 is reachable from the candidate's
inputs. The feasibility table shows that non-zero scores are reachable with simple recipes, and
the reward is continuous, so partial progress is measured. How far a strong few-shot method can
get is open.

## Development log

### 2026-12-01

- Chose the setting after pilots with 5, 3 and 2 base classes. With 5 base classes simple
  recipes reached 0.35 to 0.55 of the reference at k = 2 (ratio score without floors), too close
  to the acceptance threshold. With 3 base classes they reached 0.19 to 0.36 at k = 2 and at most
  0.40 at k = 5.
- Dropped the plasticity term (see the formal definition).
- Replaced the single 0.10 chance level with per-group floors after noticing that zero rows let
  the base network answer "automobile" for some new-class images.

## Status (2026-12-01): v1 rejected on Oddish, redesign pending

This directory holds v1 as it was submitted. Oddish rejected it
(task `swe-m2_ai-research_weight-space-class-addition-5d51d1ee`, experiments `b66abbbe` and
`273338dc`): nop 0.0, oracle 1.0, GPT-6.2 Sol 0.0, Gemini 4 Neon 0.226, DeepSeek 0.0, one trial each.

Findings to fix before the next submission:

- The oracle copies a prebuilt weight file. It has to compute the weights from the files in `/app`.
- The 1.0 anchor comes from training on the full dataset, which no solver can see.
- `/app` is owned by root at run time, so the `candidate` user cannot write
  `/app/model.safetensors`. Sol's 0.0 is this bug: its file was left in `/tmp`.
- The two groups use different floors (1/3 and 1/7) and the instruction does not say so.
- The verifier writes reward 0.0 before scoring and turns non-finite rewards into 0.0.
- DeepSeek described the work as a benchmark task partway through its run.

Pilot results for a v2 (not implemented here): adding an unlabelled photo pool does not help,
because two labels per class cap new-class accuracy near 0.30, which Gemini already reached.
Shipping the full training data for the seven new classes while keeping the old-class data deleted
gives a wide spread. Plain fine-tuning and distillation score 0.03 to 0.09 on the weaker group.
Distillation with a correctly sized shift on the new-class logits reaches about 0.57, and a script
that sizes the shift from stand-in splits of the new classes, with no old-class data, scored 0.571,
0.584 and 0.561 over three seeds.
