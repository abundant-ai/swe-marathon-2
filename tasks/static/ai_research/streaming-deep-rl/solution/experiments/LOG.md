# Experiment log

Running record of what was measured, in order.  Every entry names the command
that produced it; the raw logs are in `experiments/logs/`.

## Conventions

* All runs are `python -m runner run --learner X --tasks T --seeds S --steps N`.
  Hard-condition runs add `--presentation-seed P --regime R`.
* `sweep.py` copies `streamer` into `/tmp/streamer-sweeps/<digest>` and patches
  `config.py`, so a sweep never touches the delivered configuration.
* Score is always the runner's own score: mean undiscounted return over the
  episodes that finished in the last 10% of the run.

## 1. Reference run of the first implementation (v0)

`python -m runner run --learner streamer --tasks InvertedPendulum
InvertedDoublePendulum Hopper Breakout SpaceInvaders --seeds 0 1 --steps 200000`
(global trace-norm updates, eta 0.003/0.0015, sigma 0.4, lambda 0.9)

| task | seed 0 | seed 1 |
| --- | ---: | ---: |
| InvertedPendulum | 33.0 | 25.0 |
| InvertedDoublePendulum | 802 | 879 |
| Hopper | 312 | 389 |
| Breakout | 0.51 | 0.93 |
| SpaceInvaders | 3.1 | 0.15 |

Far below the published column (Hopper 1150, Breakout 5.8, SpaceInvaders 23).

## 2. Diagnosis

* A global trace-norm step makes one update move the whole parameter vector by
  `eta * delta`; the output layer of a value network is 129 of 17k values, so
  under a global norm it moves roughly a hundredth as fast as it must and the
  value never reaches the scale of the returns.  Fixing this was the first
  change (per-layer and per-parameter step sizes).
* Normalising the TD error by its own running RMS (the first implementation)
  removes the decay of the advantage: the actor keeps moving at full size after
  the critic has converged, so the policy drifts into tanh saturation and the
  agent performs *worse than random* on InvertedPendulum (4.4 against a random
  policy's 6.1).  The TD error is now clipped at a fixed multiple of the
  normalised reward scale instead.
* Raw SGD at a step size that moves the output layer fast enough to be useful
  (1e-2) drives the policy to NaN within 20k steps, because the eligibility
  trace multiplies the effective step by roughly 1/(1-gamma*lambda) ~ 9.

## 3. The invalid sweeps (tags `step`, `init`, `sigma`, `mode2`, `h1`, `hop0`)

The first versions of `sweep.py` copied the package into a scratch directory
and patched its `config.py`, but the copied modules still began
`from streamer import config as C`, so they imported the *delivered*
configuration and every patched copy behaved identically.  Detected because six
different configurations produced byte-identical episode lists.  Fixed by
making the package use relative imports (`from . import config as C`), after
which `sweep_<digest>.config` and `streamer.config` are demonstrably different
module objects.  All results from those tags are discarded.

Two useful facts survived, because they came from in-process runs that set the
constants on the real module:

* Snapshot of the first implementation (v0, section 1): global trace norm,
  eta 0.003/0.0015, sigma 0.4, lambda 0.9.
* Raw SGD (mode 2) driven hard enough to train the output layer - eta 1e-2 -
  sends the actions to NaN within 20k steps; eta 1e-3 still diverges, at
  ~70k steps over three seeds.  A global trace norm at eta 0.03/0.1 diverges
  within ~300 steps.  Both were measured before the `MAX_STEP` cap existed.

## 4. Grid `g1` (60k, InvertedPendulum, modes 0/1/4 with output gains)

`python experiments/sweep.py --tag g1 --steps 60000 --tasks InvertedPendulum
--seeds 0 1 --configs ...`

Result: every configuration 3.0-3.9, i.e. *below* a random policy (6.1).
InvertedPendulum is not solved by any of them at 60k.

## 5. Grid `g2` (60k, InvertedPendulum, global norm + output gains)

Result: 3.0-14.4.  Still far from the 1000 a balancing policy earns.  Global
norm with output gains is not enough on this task.

## 6. Grid `h2`, `v1`, `v2`, `v3` (200k, Hopper)

A long detour.  The exact configuration of the first implementation (`v2` /
`ca7d1c7d`: global norm, eta 0.003/0.0015, sigma 0.4, lambda 0.9) scored 6.8,
against the 312 it scored when it was first run.  Chasing the regression found
that the first implementation's observation normaliser divided by a
*within-batch* variance, which for a vector observation is exactly zero: every
input was therefore `(x - mean)/1e-3`, clipped to +-5 - a bang-bang encoding of
the sign of the deviation.  That accident is worth 312 on Hopper.  With a
correct Welford normaliser the same configuration scores 6.8.

## 7. Grid `v4` (200k, Hopper) - the regression that mattered

`python experiments/sweep.py --tag v4 --steps 200000 --tasks Hopper --seeds 0 1`

The real regression was the actor's eligibility trace.  The rewritten agent
accumulated `grad(log pi(a|s) * delta)`, i.e. it weighted every step *inside*
the trace by that step's own TD error; the standard backward view of
actor-critic (lambda) accumulates the plain policy gradient and multiplies the
whole trace by the error of the *current* step.  Restoring the standard form:

| config | Hopper |
| --- | ---: |
| mode 0, eta 0.01/0.005, value gain 100, action gain 1 | **1187 +- 202** |
| mode 0, eta 0.003/0.0015, value gain 1, action gain 1 | 959 +- 90 |
| mode 0, eta 0.003/0.0015, value gain 10, action gain 1 | 643 +- 346 |
| mode 1, eta 3e-4/1e-4, value gain 10 | 633 +- 202 |
| mode 2, eta 1e-4/3e-5, value gain 100 | 573 +- 91 |
| mode 0, eta 0.01/0.005, value gain 10 | 518 +- 113 |
| mode 0, eta 0.03/0.01, value gain 1 | 76 +- 40 |
| mode 0, eta 0.003/0.0015, value gain 10, advantage inside the trace | 11 +- 4 |

1187 +- 202 is above the published clean column for Hopper (1150).

## 8. The discrete learner, and a patch that silently did not apply

`b3`/`d1`-`d3` (200k, Breakout + SpaceInvaders) showed the discrete learner needs
a different step-size scheme from the continuous one: the MinAtar action-value
network carries 131,200 hidden values against 774 at its output, so a global
trace norm starves the output by a factor of thirteen.

| config (200k, seeds 0/1) | Breakout | SpaceInvaders |
| --- | ---: | ---: |
| mode 0 (global), eta 0.01, output gain 100 | 3.63 | 1.77 |
| mode 1 (per-parameter), eta 3e-4, gain 100 | 2.78 | 14.74 |
| mode 1, eta 1e-3, gain 10 | 3.27 | 12.29 |
| mode 1, eta 1e-4, gain 100, eps 0.1 | **4.14** | **19.58** |

The delivered configuration therefore splits the step-size scheme by the kind of
the action space (`STEP_SIZE_MODE_DISCRETE`, `LEARNING_RATE_DISCRETE`,
`OUTPUT_GAIN_DISCRETE`).

The first attempt to wire that in **did not apply**: the textual replacement
matched a block that a previous edit had already rewritten, so it silently
changed nothing, and the discrete learner went on using the *continuous*
learning rate (0.005 instead of 1e-4) and the *global* norm.  The first results
matrix ran with that bug.  Caught by noticing that the compiled cost of the
discrete program differed between a sweep copy that scored 19.6 on
SpaceInvaders and the delivered package that scored 2.3 on the same task: the
two programs were 3.52M and 2.99M flops, so they could not have been the same
graph.  Re-running the whole MinAtar half of the matrix after the fix is
`--tag final2`.

## 9. Extra seeds on the milestone tasks

`python experiments/run_final.py --tag extra --jobs 20 --steps 200000
--learners streamer --tasks Hopper Breakout SpaceInvaders --seeds 3 4 5
--conditions 10 11 12`

Thirty-six more runs, giving the three milestone tasks six task seeds and six
draws of the interface instead of three.  They moved the `Hopper` clean mean
from 981 (seeds 0-2) to 855 (seeds 0-5) and `SpaceInvaders` from 19.7 to 20.2,
and made the shape of the `Hopper` result visible: the six clean scores are
1389, 1211, 985, 570, 503, 470 - two clusters, not a spread.  `--tag hop`
screens four candidate fixes against all six seeds.

## 10. The rest of the time

`--tag sig` and `--tag lrn` measured the exploration width (section 3.3 of the
report), and `--tag abl`, `--tag lam` and `--tag drp` are the ablations of
sections 3.2 and 3.4.  None of them beat the delivered configuration on the
milestone tasks, so the delivered configuration has been unchanged since
`--tag v4`.

## 11. The exploration rate, and a change that survived the screen

`python experiments/sweep.py --tag brk --jobs 24 --steps 200000 --tasks
Breakout --seeds 0 1 2 3 4 5 --regimes clean --configs ...`

Six candidates for the weakest row, all on discrete-only constants so the
continuous rows of the results table stayed valid. Four were worse than the
delivered setting; the exploration rate was better:

| variant | Breakout clean (6 seeds) |
| --- | ---: |
| epsilon 0.05 constant | 4.68 +- 0.06 |
| epsilon annealed 0.3 -> 0.05 over 100k | 4.33 +- 0.14 |
| epsilon 0.1 constant (delivered at the time) | 3.99 +- 0.10 |
| output gain 10 | 3.76 +- 0.06 |
| learning rate 3e-5 | 3.61 +- 0.09 |
| output gain 1000 | 2.84 +- 0.10 |
| learning rate 3e-4 | 2.83 +- 0.13 |

`EPSILON_START = EPSILON_END = 0.05` was adopted, and the MinAtar half of the
results table re-run as `--tag final3` (Breakout and SpaceInvaders, four
regimes, six seeds, 48 runs).  Every cell improved:

| task | regime | epsilon 0.1 | epsilon 0.05 |
| --- | --- | ---: | ---: |
| Breakout | clean | 3.96 | 4.68 |
| Breakout | dropouts | 3.32 | 3.46 |
| Breakout | late_rewards | 3.54 | 4.00 |
| Breakout | change | 3.01 | 3.69 |
| SpaceInvaders | clean | 19.68 | 21.65 |
| SpaceInvaders | dropouts | 16.20 | 18.37 |
| SpaceInvaders | late_rewards | 17.35 | 18.89 |
| SpaceInvaders | change | 15.35 | 14.45 |

`SpaceInvaders` now passes the DQN replay reference on the clean task (21.65
against 20).  The change is discrete-only, so no continuous run was invalidated
and none was repeated.

## 12. The last screen: Hopper, continuous-only constants

`python experiments/sweep.py --tag hop3 --jobs 18 --steps 200000 --tasks Hopper
--seeds 0 1 2 3 4 5 --regimes clean --configs ...`

| variant | Hopper clean (6 seeds) |
| --- | ---: |
| delivered (policy gain 1, step cap 0.5, horizon 10,000) | 854.9 +- 161.6 |
| step cap 0.2 | 854.9 +- 161.6 |
| policy output gain 0.3 | 770.9 +- 140.5 |
| policy output gain 3 | 693.2 +- 159.5 |
| normaliser horizon 2,000 | 502.3 +- 180.7 |

The step-cap variant reproduces the delivered number exactly, which is the
check that the cap really is a safety net that never binds -- as claimed in
section 1.4 of the report.  Nothing here is adopted.

## 13. Final state

Fourteen candidate changes were screened against six seeds during this work.
One was adopted: the discrete exploration rate (section 11).  The learner in
`/app/streamer` is otherwise unchanged since the `v4` grid, and the results
table in the report is built from 156 logs listed in `manifest_final.txt`.

## 14. Gamma: screened, adopted, reverted

`python experiments/sweep.py --tag hop4 --jobs 18 --steps 200000 --tasks Hopper
--seeds 0 1 2 3 4 5 --regimes clean --configs "GAMMA=0.995" "OUTPUT_GAIN_VALUE=300" "NORM_CLIP=3.0"`

Hopper clean over six seeds: gamma 0.995 gave 913.6 +- 94.4 against the
delivered 854.9 +- 161.6; the other two candidates were worse (591.5 and 833.3).

`GAMMA = 0.995` was therefore adopted and the whole streamer table re-run as
`--tag final4` (96 runs: five tasks, four regimes, 3 or 6 seeds).  The result is
a trade rather than an improvement -- see section 3.5 of the report -- and it
was **reverted** the same hour:

* gains: `InvertedPendulum` clean 333 -> 837 (and removes a seed that scored 5),
  `InvertedDoublePendulum` clean 1501 -> 1663, `Hopper` clean/dropouts/late
  +59/+93/+75;
* losses: `Hopper` change 667 -> 477, `Breakout` clean 4.7 -> 4.1, and three of
  the four `SpaceInvaders` cells.

The delivered configuration is `GAMMA = 0.99` again, and `results.json` is built
from the 0.99 logs via `manifest_gamma099.txt`.  The `final4` logs are kept on
disk so the comparison can be reproduced.

## 15. Second round: a response to a change, and the discount again

The previous configuration often stayed near zero for the rest of the run after
a change of interface.  Its networks, trained through the old interface,
relearned more slowly than fresh ones learn.

* A first detector on the standardised observation fired in 4 of 8 full-length
  `Walker2d` runs without a change.  Its thresholds had been tuned on
  40,000-step runs.  Dropped.
* A detector on the reward scale fired in 3 of 32 `HalfCheetah` runs without a
  change and added nothing.  Dropped.
* The delivered detectors (`streamer/change.py`): a scale-free profile of the
  observation's log magnitudes over 3,200 steps, the log mean magnitude over
  400 steps, and for images the largest pixel magnitude.  Thresholds from 108
  recorded full-length runs: no alarm without a change, all 36 changes caught
  (`pool/detector_margins.json`).
* On a detection the statistics, traces and networks start again
  (`CHANGE_RESPONSE = 2`).  `--tag r3abl`: six seeds per development task under
  the change regime, against no response and against restarting the statistics
  and traces only.
* With the restart in place the discount of the actor-critic went to 0.995
  (`GAMMA`); the action-value learner keeps 0.99 (`GAMMA_DISCRETE`).  Two pool
  sweeps of 96 runs per configuration agree on the direction
  (`pool/sweep_e.jsonl`, `pool/sweep_h.jsonl`).
* `lambda = 0.95`, a value rate of 0.02 and a learned exploration width looked
  like gains in a 24-run screen and were not at 96 runs.

The results table was re-run with that package as `--tag r3` (75 logs).  Sections 3.5, 3.7, 3.8 and 4 of the report have the numbers.

## 16. A baseline that had not reproduced, and settling

* The first `baseline` was a single-file simplification of the published
  recipe.  It reached 846 on clean `Hopper` and 0.5 on `Breakout`, 0.1 on
  `SpaceInvaders`, against published scores of 5.8 and 23.  Every MinAtar
  comparison against it was therefore meaningless, and this went unnoticed
  through the first two rounds because `streamer` was the thing being worked
  on.  Replaced by an implementation of the published recipe with sparse
  initialisation and layer normalisation: 903, 6.3 and 21.4.  All 60 `final`
  runs of `baseline` were made again and the old logs removed.
* The new baseline is far ahead of `streamer` on the two pendulum tasks
  without a change (6884 against 1577 on clean `InvertedDoublePendulum`).  Not
  explained; reported in §2.
* Settling: from 85% of the run the action-value learner explores at a fifth
  of its rate and learns at a tenth.  Screened on `Freeway` and
  `SpaceInvaders` (`pool/sweep_j.jsonl`), repeated on new seeds with seven
  settings (`pool/sweep_k.jsonl`), then `--tag r4abl` on the development
  tasks.  The same idea on the actor-critic (`pool/sweep_i.jsonl`, seven
  settings, 96 runs each) gained on `HalfCheetah` only and was not adopted.
* The table's 30 MinAtar runs of `streamer` were made again as `--tag r4`
  (`manifest_r4.txt`).  The 45 continuous runs keep the tag `r3`: settling
  does not touch the actor-critic.  Report §3.9.
* After settling, eight one-setting changes to the action-value learner
  (discount, trace decay, exploration rate, learning rate; two values each) on
  `Freeway` and `SpaceInvaders`, seeds 40 to 45 (`pool/sweep_m.jsonl`, 324
  runs).  None is better on both tasks.  One of the four batches (seeds 46 and
  47) died with its machine and was not rerun.  Nothing adopted.  Report §3.9.
* A policy whose exploration width is an output of the network, as in the
  published method, with six settings of the entropy weight, floor and starting
  width, on the four continuous pool tasks, seeds 50 to 57
  (`pool/sweep_n.jsonl`, 672 runs).  Best +0.020 ± 0.025 gaps over the fixed
  width; all six lose on `Walker2d`.  Not adopted, and the code path is not in
  the delivered learner.  Report §3.9.
* Extrapolating through a dropout: rule 2 allows four steps of history, so while
  an observation is dropped the learner can move the held one by its last
  change instead of holding it still.  Three settings on the four continuous
  pool tasks under dropouts, seeds 60 to 67 (`pool/sweep_o.jsonl`, 128 runs).
  Best +0.026 ± 0.038 gaps (full step, better in 15 of 32); `Hopper` gains
  +0.12 and `Walker2d` loses 0.04.  Not adopted, and the code path is not in
  the delivered learner.  Report §4.
* Deferring the update across a dropout: when the next observation is dropped
  the delivered learner bootstraps from the held one; the variant carries the
  reward forward and updates at the next observation received.  First screen,
  seeds 70 to 77: +0.042 ± 0.027 gaps, better in 22 of 32.  Sixteen more seeds
  (78 to 93): +0.005 ± 0.029, better in 33 of 64.  All 96: +0.017 ± 0.022
  (`pool/sweep_p.jsonl`, 256 runs).  The first screen did not repeat.  Not
  adopted.  Report §4.
* Decaying the actor and critic step sizes linearly between 50% and 90% of
  the run, against late drops in the learning curves.  To 0.3: −0.028 ± 0.020
  gaps (38 of 96 better).  To 0.1: −0.075 ± 0.019.  To 0.3 with half the
  exploration width: −0.031 ± 0.026 (`pool/sweep_q.jsonl`, 384 runs, seeds 100
  to 107, three regimes).  Not adopted.  Report §4.
* Read every earlier sweep again by condition.  Under dropouts a
  state-dependent width had been +0.05 to +0.07 gaps and a combined setting
  +0.087 ± 0.024; both were picks from about a hundred variants.  Run again on
  seeds 110 to 133 under dropouts: −0.009 ± 0.026, +0.018 ± 0.023 with a floor
  and entropy bonus, +0.007 ± 0.026 for the combined setting
  (`pool/sweep_r.jsonl`, 384 runs).  None repeated.  Not adopted.  Report §4.
* Measured the delivered learner with no conditions on the four continuous
  pool tasks, next to the three conditions (`pool/sweep_s.jsonl`, 128 runs,
  seeds 140 to 147).  Mean gap closed: clean 0.31, late rewards 0.28, change
  0.26, dropouts 0.23.  The conditions cost 0.03 to 0.09; the rest of the
  shortfall is there on the clean task.  Should have been measured before the
  condition-specific sweeps.  Report §4.
* Exploration noise drawn as a first-order autoregression, against the
  standing-still optimum on Hopper and the Humanoid plateau.  Correlation 0.5:
  −0.061 ± 0.022 gaps.  0.8: −0.125 ± 0.019.  0.8 at 0.7 of the width:
  −0.105 ± 0.018 (`pool/sweep_u.jsonl`, 384 runs, seeds 150 to 157, three
  regimes).  Not adopted.  Report §4.
