# Load Balancing: a stronger author-only reference

This folder holds a learner for the class-incremental CIFAR-100 task that is expected to beat the task's reference solution. It is not the reference solution. The reference solution is the Nature paper's continual backpropagation in `solution/`, and that system alone sets the pass mark. Nothing in the grader reads this folder and the packager never bundles it. It exists to show how much accuracy is available above continual backpropagation.

## It does not conform to the task as written

The task fixes the forward pass. A submission may change the parameters and buffers of the harness's ResNet-18, but every forward and backward pass must go through that network as built: no hooks, no added, replaced or wrapped modules, no other forward function.

This learner breaks that rule. During training it does not call the network. `learner/forward.py` calls the network's layers one by one and adds a per-channel shift to the input of each of the 17 ReLUs. The shifts live in the learner, outside the network, until weights are handed over. So this package is not a valid submission, and its accuracy is an estimate of the room above continual backpropagation, not a score.

A conforming form probably exists. It is not written and not tested. Each shift sits directly after a batch norm (or after a batch norm plus the block's skip connection), so adding it to that batch norm's shift parameter after every step gives the same function. `test_separate_offsets_equal_nudging_the_batch_norm_shift` in `checks/test_reference_methods.py` confirms that the two give the same weights, in float64 on a toy problem and still through this package's own forward function. No learner that trains through the unchanged network has been run. Such a learner would also have to get the firing rates another way: the controller reads the sign of every ReLU input, and the unchanged forward pass returns only the logits.

## Provenance

The method is from Jan Robine, Marc Hoeftmann and Stefan Harmeling, "Load Balancing Neurons: Firing-Rate Control Sustains Plasticity in Continual Learning", arXiv:2611.32691, licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).

The paper releases no code. `learner/` is a re-implementation written from the paper's text: Section 4 (Eq. 6 and 7), Algorithm 1, Appendix C and Table 2. It differs from the paper's setting in three ways:

- The per-channel shifts are kept by the learner during training and added to the batch-norm shifts whenever weights leave the learner process, so the harness receives a plain ResNet-18.
- The mini-batch is 90 images, fixed by the harness, where the paper uses 128. The controller constants are unchanged.
- Training runs in float32 without `torch.compile`, where the paper uses fp16 mixed precision and compilation.
- An increment lasts 3 epochs, the task's length, where the Nature paper's setting has 200. The controller constants (step 0.001, rate momentum 0.99) were chosen for long increments and are unchanged; whether they do anything useful in 3 epochs is not measured, and with a rate momentum of 0.99 and a step of 0.001 the controller may barely move within one increment.

## Status

Unmeasured on a GPU. No full-length run of this learner exists, on CIFAR-100 or anything else. The paper reports +1.36 ± 0.06 points over the retrained network for increments 15 to 20 with its own settings; whether this re-implementation reproduces that under the harness is not known.

`checks/test_reference_methods.py` covers what can be established on a CPU with synthetic images: the controller follows Algorithm 1, the weights after training are bit-equal to those of an independently written network with the paper's layer as a module, the delivered state dict is a plain ResNet-18 computing the training-time function, and the package stays inside the task's size limits.

## Contents

| Path | What it is |
| --- | --- |
| `learner/` | The learner package. `make_learner` is the delivered configuration; `wide_band`, `unbalanced` and `l2_on_everything` are ablations. Imports inside the package are relative, so it works under any package name. |
| `run.py` | Installs the package into `<app>/learner`, runs seeds 0, 1 and 2 at full length, runs shortened ablations, and writes `REPORT.md` and `dev/PROGRESS.md` from the result files. These two files are the author's notes on this method. The task asks a solver for the learner package only. |

## Running it

One seed through the harness, from the task root:

```bash
PYTHONPATH=environment/resources python -m incremental_cifar run \
    --learner learner:make_learner --path scripts/reference_methods/load_balancing \
    --data environment/data/cifar-100-python --device cuda:0 \
    --seed 0 --output experiment/load_balancing/seed0.json
```

The whole procedure, with its report, into a scratch workspace:

```bash
PYTHONPATH=environment/resources python scripts/reference_methods/load_balancing/run.py \
    --app experiment/load_balancing/app \
    --data environment/data/cifar-100-python \
    --references environment/resources/reference_runs
```

To see what it reaches on the evaluation seeds, copy `learner/` to `/app/learner` in a grader run in place of the reference solution. The grader's source review flags the changed forward pass without changing the reward, so the number it prints is not a valid score for the task. Keep every result under `experiment/`, never under `environment/`.
