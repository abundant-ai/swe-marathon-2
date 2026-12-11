# streamer: a streaming deep reinforcement learning learner

`streamer` sees one transition at a time, takes one gradient step from it, and
keeps no replay buffer, no batch and no target network. It is built from the
same parts as the published streaming methods — eligibility traces, bounded step
sizes, online normalisation and a small initial output scale — and differs from
them in seven measured ways. Two of them are worth more than a factor of three on
their own: where the TD error multiplies the policy trace (§1.3), and holding the
last observation through a dropout (§1.1). The sixth: the learner detects a change of interface from its observations and
starts again (§1.5, §3.7). The seventh: the action-value learner
explores less and takes smaller steps over the final 15% of a run (§3.9).

Everything below is reproducible from `/app/experiments`; each table names the
command that produced it. The run logs are not kept in this copy. The runs on other tasks of the pool that §3.5, §3.7, §3.8 and
§3.9 use
are in `experiments/pool`, with their own README.

---

## 1. Method

The package is one file per mechanism, so that each can be replaced and measured
on its own:

| module | mechanism |
| --- | --- |
| `streamer/normalize.py` | running observation, reward and TD-error statistics |
| `streamer/network.py` | the convolution trunk and the dense heads |
| `streamer/traces.py` | eligibility traces |
| `streamer/stepsize.py` | step-size control |
| `streamer/policy.py` | the squashed Gaussian action parameterisation |
| `streamer/explore.py` | discrete exploration |
| `streamer/change.py` | detecting a change of interface |
| `streamer/agent.py` | the three exported functions |
| `streamer/config.py` | the single configuration |

### 1.1 Perception

Every observation is folded into running per-dimension (vectors) or per-channel
(images) means and variances with a saturating effective count, then standardised
and clipped to five standard deviations. This is what makes the learner
indifferent to the permuted order, the appended noise dimensions and the unknown
scale of the interface. An observation that is exactly zero is a dropout under
the task's conditions: it does not touch the statistics, and the learner acts on
the last observation it did receive — which the dropouts regime explicitly
permits it to keep for as long as the dropout lasts. §3 measures what that single
decision is worth: without it the dropouts condition collapses `Hopper` from 696
to 8.3, i.e. 84×, and below a random policy.

### 1.2 Prediction and action

Continuous tasks use a two-hidden-layer tanh network for the value and one
hidden layer for the policy mean, and the action is
`centre + span * tanh(mean + sigma * noise)` with a fixed `sigma`; the action is
therefore always finite and strictly inside its bounds and never needs clipping.
Discrete tasks use one action-value network: a valid 3×3 convolution and a dense
hidden layer for images, two dense hidden layers for vectors. Together these use
`param_budget` parameters exactly on every task.

### 1.3 Learning

The reward is divided by its running root-mean-square, the TD error is expressed
in units of its own running standard deviation and clipped at five, and the same
error drives the critic and the actor:

```
value trace    z_v  <- gamma*lambda_v  * z_v  + grad V(s)           theta_v  += step(z_v,  delta)
policy trace   z_pi <- gamma*lambda_pi * z_pi + grad log pi(a|s)    theta_pi += step(z_pi, delta)
```

The trace holds the **plain** gradient and the error of the *current* step
multiplies the whole trace afterwards. This is the standard backward view of
actor-critic(λ): every step in the trace is credited by the error observed now.
Weighting each step *inside* the trace by its own error is a different estimator
and measures 100× worse on `Hopper` (§3). This one distinction was the
difference between reaching and missing the first milestone.

`lambda` doubles as the credit-assignment horizon, which is what pays for
rewards that arrive late: with `gamma*lambda` near 0.9 (0.896 for the
actor-critic, 0.891 for the action-value learner) a reward is spread over nine
to ten steps, which covers the 3–10 step delay of the late-rewards regime.
§3 measures the trade: `lambda_v = 0.98` buys 35% on `late_rewards` and costs 43%
on `dropouts`; the single value 0.9 is kept.

### 1.4 Step size — the part that differs most from the published recipes

Two things bound an update.

*The total movement is capped* (`MAX_STEP = 0.5`), so one surprising transition
cannot blow the network up.

*The direction is normalised*, and the choice of normaliser is the main
engineering finding of this work. Dividing the trace by its own **global** norm
so that one step always moves the parameter vector by `eta * delta` is the
obvious choice and it is what the first implementation used. It is wrong for
deep networks: the output bias of the value network is 129 of 17,000 values, so
under a global norm it moves about a hundredth as fast as it needs to and the
value never reaches the scale of the returns.

The fix is a two-time-scale update. Within the cap:

* the **value head's output layer** gets `OUTPUT_GAIN_VALUE = 100`, because it
  has to reach the scale of the returns (order 100 on `Hopper`) from an initial
  output of 0.01, while the hidden layers only have to be nudged from a sensible
  starting point;
* the **policy head's output layer** keeps gain 1, because the score function's
  gradient already scales as `1/sigma` and a larger step pushes the mean into
  `tanh` saturation;
* the **action-value learner** (discrete) uses **per-parameter** normalisation
  rather than the global one, because there the hidden layer carries 131,200
  values against 774 at the output and a global norm starves the output by
  thirteen — and unlike the continuous case there is no output gain that repairs
  it, because the whole hidden layer is starved with it. This is worth 19.6
  against 1.8 on `SpaceInvaders`.

The gain is a constant of the compiled program, not extra state: nothing is
stored and no second set of parameters exists.

### 1.5 Detecting a change of interface and starting again

Under the change regime the order and scale of the observations, the scale of
the rewards and the labels of the actions are all drawn again part way through
a run, with no signal. The first version of this learner relied on its running
statistics, which saturate at 10,000 samples and then forget exponentially, to
absorb the change. That is not enough. A network trained through the old
interface reads the wrong inputs in its first layer and writes to the wrong
actions in its last, and it relearns more slowly than a fresh network learns:
on `InvertedDoublePendulum` the old configuration scored 319 after a change
where a learner that starts again scores 707 (§3.7).

So the learner watches for the change. When a detector fires, the running
statistics, the eligibility traces and the step-size statistics are cleared and
the networks are drawn afresh from the learner's random key
(`CHANGE_RESPONSE = 2`). No parameter is copied or kept aside; the fresh
networks are built inside the update, in the branch taken on a change.

A false alarm late in a run throws away everything learned, so each detector
has to tell a replaced interface from the ordinary drift of the observations as
the behaviour improves. Each compares a recent exponential average of a
statistic with a long-run one. None keeps an observation or a reward.

* **Vector observations, shape.** For every dimension, the logarithm of its
  magnitude relative to the mean magnitude of the whole observation, centred
  over the dimensions. A common scale cancels exactly, so this profile records
  which kind of quantity sits in which slot. Reordering the dimensions moves it
  whatever happens to the scale. The detector fires when the root mean square
  difference between the 3,200-step profile and the long-run one exceeds 0.23.
* **Vector observations, level.** The logarithm of the mean magnitude, averaged
  over 400 steps. It fires on a shift of more than 1.0, that is a change of
  scale by a factor of about 2.7 either way, and it does so within about 200
  steps.
* **Image observations.** The largest pixel magnitude of a frame. Pixels are
  zero or one before scaling, so this is the observation scale itself. It fires
  on a shift of 0.02 in its logarithm.

No detector may fire in the first 10,000 steps, while the long-run statistics
are still filling. §3.8 gives the margins the thresholds were chosen from. The
reward scale is not watched: a detector on it raised false alarms and added
nothing (§4).

---

## 2. Results

Every number is the runner's own score: the mean undiscounted episodic return,
in the task's own reward units, over the episodes that finished in the last 10%
of a 200,000-step run. `streamer` has three seeds per cell and six under the
change regime; `baseline` has three. The hard conditions pair run seeds 0, 1, 2
with presentation seeds 7, 8, 9 and run seeds 3, 4, 5 with presentation seeds
10, 11, 12, so a cell averages over several draws of the interface as well as
several task seeds. `±` is the standard error of the mean.

```sh
cd /app
C="InvertedPendulum InvertedDoublePendulum Hopper"; D="Breakout SpaceInvaders"
python experiments/run_final.py --tag r3 --tasks $C --jobs 30 --steps 200000 --learners streamer
python experiments/run_experiment.py --tag r3 --learner streamer --regimes change \
    --tasks $C --seeds 3 4 5 --conditions 10 11 12 --jobs 30
python experiments/run_final.py --tag r4 --tasks $D --jobs 30 --steps 200000 --learners streamer
python experiments/run_experiment.py --tag r4 --learner streamer --regimes change \
    --tasks $D --seeds 3 4 5 --conditions 10 11 12 --jobs 30
python experiments/run_final.py --tag final --jobs 30 --steps 200000 --learners baseline
```

The table rests on 75 `streamer` runs and 60 `baseline` runs. The 45 `streamer` runs on the
continuous tasks carry the tag `r3`: they were made before settling (§3.9) was
added, and settling does not touch the actor-critic, so the delivered package
reproduces them. The 30 on the two MinAtar tasks were made again with the
delivered package as `r4`. Of the 135 runs, 105 are under a hard condition and
30 are clean. Their logs are not kept in this copy; the commands above make
them again. §3.1 to §3.6
were measured on the previous configuration (discount 0.99 everywhere, no
response to a change).

| task | learner | clean | dropouts | late_rewards | change |
| --- | --- | ---: | ---: | ---: | ---: |
| `InvertedPendulum` | `streamer` | 600.0 ± 291.0 | 148.7 ± 29.9 | 698.2 ± 214.5 | **605.8 ± 179.9** (n=6) |
| `InvertedPendulum` | `baseline` | **951.6 ± 24.2** | **472.1 ± 48.8** | **921.3 ± 19.9** | 33.4 ± 20.7 |
| `InvertedDoublePendulum` | `streamer` | 1576.5 ± 142.1 | 178.7 ± 8.7 | 861.9 ± 290.6 | 706.5 ± 47.2 (n=6) |
| `InvertedDoublePendulum` | `baseline` | **6883.8 ± 501.0** | **1217.4 ± 201.1** | **7881.4 ± 566.5** | **3021.6 ± 2559.7** |
| `Hopper` | `streamer` | 794.4 ± 106.7 | **764.5 ± 111.4** | 716.4 ± 194.0 | **500.3 ± 164.6** (n=6) |
| `Hopper` | `baseline` | **902.7 ± 253.9** | 613.7 ± 177.0 | **769.9 ± 226.4** | 267.5 ± 66.8 |
| `Breakout` | `streamer` | 5.6 ± 0.5 | 4.4 ± 0.3 | **5.5 ± 0.2** | **4.6 ± 0.2** (n=6) |
| `Breakout` | `baseline` | **6.3 ± 0.3** | **4.7 ± 0.2** | 4.7 ± 0.2 | 3.1 ± 1.3 |
| `SpaceInvaders` | `streamer` | **34.3 ± 1.3** | **21.6 ± 1.3** | **25.1 ± 1.2** | **23.3 ± 3.1** (n=6) |
| `SpaceInvaders` | `baseline` | 21.4 ± 1.8 | 14.4 ± 1.2 | 13.7 ± 0.2 | 12.3 ± 2.3 |

Against the task's own reference table:

| task | replay clean | published clean | `streamer` clean | published drop / late / change | `streamer` drop / late / change |
| --- | ---: | ---: | ---: | --- | --- |
| `Hopper` | 1540 | 1150 | 794 | 239 / 377 / 189 | **765 / 716 / 500** |
| `Breakout` | 5.6 | 5.8 | 5.6 | 5.5 / 4.9 / 3.4 | 4.4 / **5.5 / 4.6** |
| `SpaceInvaders` | 20 | 23 | **34.3** | 14 / 13 / 9 | **21.6 / 25.1 / 23.3** |

What the table says:

* `SpaceInvaders` passes both reference columns on the clean task (34.3 against
  DQN's 20 and the published streaming method's 23) and under every condition
  it is above the replay learner's clean score. Settling is worth about a
  third of that (§3.9): without it the row was 25.1, 16.4, 19.3 and 17.6.
* `Hopper` reaches 794 clean against the published 1150 and is far ahead of the
  published method under every condition: 3.2 times its score under dropouts,
  1.9 times under late rewards and 2.6 times after a change. Against
  our own `baseline`, which holds the last observation through a dropout and
  so scores well above the published column there, the lead is smaller: 765
  against 614 under dropouts, within one standard error, and 500 against 268
  after a change. On clean `Hopper` and under late rewards `baseline` is ahead
  by less than one standard error. `streamer`'s
  seeds are spread widely (630, 759 and 995 here; 470 to 1390 over six seeds of
  the previous configuration): the learner either finds a hopping gait or
  settles for a shuffling one. That is still the clearest gap to the replay
  column.
* `Breakout` reaches the replay learner's 5.6 on the clean task, behind
  `baseline`'s 6.3. It is ahead of `baseline` under late rewards and after a
  change and behind it under dropouts (4.4 against 4.7, within one standard
  error). Before settling the row was 4.2, 3.5, 4.3 and 3.7, the weakest in
  the table.
* The two pendulum tasks have no published reference, and on them `baseline`
  is far ahead of `streamer` wherever the interface does not change: 952
  against 600 on clean `InvertedPendulum`, and 6884 against 1577 on clean
  `InvertedDoublePendulum`, with the same order under dropouts and late
  rewards. This is the largest loss in the table and it is not explained. The
  published recipe balances the double pendulum for whole episodes and
  `streamer` does not; the step-size scheme of §1.4, tuned on `Hopper`, is the
  first suspect. After a change the order reverses on `InvertedPendulum` (606
  against 33); on `InvertedDoublePendulum` one of the three `baseline` seeds
  reached 8126 and the other two 125 and 814, so that cell says little.

`baseline` reproduces the published column on the clean task: 903 on `Hopper`
against 1150 (three seeds: 1040, 411, 1257), 6.3 on `Breakout` against 5.8 and
21.4 on `SpaceInvaders` against 23. It is the second baseline of this work.
The first was a single-file simplification that reached 846 on `Hopper` but
0.5 on `Breakout` and 0.1 on `SpaceInvaders`, far below the published scores,
so every MinAtar comparison against it was worthless. It was replaced with an
implementation of the published recipe (sparse initialisation, layer
normalisation, the overshoot-bounded step), which also holds the last
observation through a dropout, and all 60 `baseline` runs were made again.

Three cautions. Every `InvertedPendulum` cell has a seed spread of the same
order as its mean, so those differences are weak evidence. Cells with three
seeds cannot resolve a difference of 20% on `Hopper` (§4). And on `Hopper` the
change column of this table (500 ± 165) is below the previous configuration's
(667 ± 133); §3.7 shows why the response was kept anyway.

### 2.1 What each condition costs, and what `streamer` recovers

The fraction of the same learner's clean score that survives:

| condition | `baseline` `Hopper` | `streamer` `Hopper` | `baseline` `InvertedDoublePendulum` | `streamer` `InvertedDoublePendulum` | `streamer` `Breakout` | `streamer` `SpaceInvaders` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| dropouts | 68% | 96% | 18% | 11% | 78% | 63% |
| late_rewards | 85% | 90% | 114% | 55% | 97% | 73% |
| change | 30% | 63% | 44% | 45% | 82% | 68% |

The published method keeps 21% of its clean score on `Hopper` under dropouts,
33% under late rewards and 16% after a change; `streamer` keeps 96%, 90% and
63%. The condition it recovers least is dropouts on the two pendulums (11% on
`InvertedDoublePendulum`), where a balancing controller needs fresh feedback
and one stale observation is a large part of the task's timescale.

---

## 3. Ablations — what each component contributes

This copy of `/app/experiments` holds no logs. The
logs, sweep indexes and pool files that §3 and §4 name (`results_gamma099.json`,
`sweep_index_*.json`, `experiments/pool/` and every log prefix) are not included; the numbers below are as they
were measured, and `experiments/sweep.py` and `experiments/run_experiment.py`
rerun them.

§3.1 to §3.6 were measured on the previous configuration: discount 0.99 for
both learners and no response to a change. Their `streamer` rows and the
"delivered" values they quote are that configuration's (`results_gamma099.json`),
not the §2 table's. They isolate mechanisms the two configurations share, and
they were not run again. §3.5 ends with the decision the second round reached
on the discount; §3.7 and §3.8 use the package of the second round, and §3.9, the last
change, uses the delivered one.

### 3.1 Components, measured on `Hopper` clean

200,000 steps, seeds 0 and 1, mean ± standard error. Row 1 is the three-seed
figure from §2 because the baseline was only swept on two; rows 2–7 all use the
same two seeds so that they can be compared with each other. Row 2 is the
previous configuration, so its 1187 here is the same measurement as that
configuration's six-seed 855 restricted to seeds 0 and 1 — which is exactly the
point about `Hopper`'s spread: seeds 0 and 1 are the two lucky seeds. Elsewhere
in §3.1 to §3.6 the `Hopper` clean figure of 981 is the three-seed value and
855 the six-seed one.

```sh
python experiments/sweep.py --tag v4 --jobs 16 --steps 200000 --tasks Hopper --seeds 0 1 \
  --configs "" "OUTPUT_GAIN_VALUE=1" "OUTPUT_GAIN_VALUE=10" "STEP_SIZE_MODE=1"
```

The command gives rows 2, 4, 5 and 6; an empty group is the delivered
configuration. Rows 3 and 7 changed code as well as constants and are reported
as measured.

| # | learner | `Hopper` | reading |
| --- | --- | ---: | --- |
| 1 | `baseline` (the published recipe) | 903 ± 254 | the reference, 3 seeds |
| 2 | `streamer` (global norm + value output gain 100, η 0.01/0.005) | 1187 ± 202 | above row 1 on these two seeds; not resolved at three (§2) |
| 3 | `streamer` with the error weighted *inside* the policy trace | 11 ± 4 | −99%: the single most damaging mistake |
| 4 | `streamer` with the value head's gain removed (gain 1) | 959 ± 90 | the gain, isolated |
| 5 | `streamer` with the value head's gain cut to 10 | 643 ± 346 | the gain, under-set |
| 6 | `streamer` with per-parameter normalisation for continuous | 406 ± 11 | the normaliser choice, isolated |
| 7 | `streamer` with raw SGD at η 1e-4 and value gain 100 | 573 ± 91 | the normaliser choice, isolated |

Rows 2, 4 and 5 show the gain is not a free parameter to be pushed: 1187 at 100,
643 at 10, 959 at 1. What matters is splitting the two timescales, not the size
of the multiplier.

### 3.2 The dropouts decision

`Hopper` and `InvertedDoublePendulum`, dropouts condition, seeds 0 and 1:

```sh
python experiments/sweep.py --tag drp --jobs 8 --steps 200000 \
  --tasks Hopper InvertedDoublePendulum --seeds 0 1 --regimes dropouts \
  --configs "HOLD_OBSERVATION=0" "SKIP_DROPOUT_UPDATES=1"
```

| variant | `Hopper` | `InvertedDoublePendulum` |
| --- | ---: | ---: |
| `streamer` (hold the last observation, keep learning from it) | 696 ± 197 | 134 ± 37 |
| hold the last observation, but skip the update while dropped | 439 ± 101 | 162 ± 36 |
| no hold — act on the zeros the regime substitutes | **8.3 ± 4.4** | 145 ± 29 |

Holding is worth a factor of 84 on `Hopper`; learning from the held transition as
well is worth a further 59%. On `InvertedDoublePendulum` the differences are
inside the noise, which is the same caveat as §2.

### 3.3 The exploration width, and why it is fixed

`Hopper` and `InvertedPendulum`, clean, seeds 0 and 1. `EXPLORE_SCALE` is the
fixed Gaussian width in pre-squash units; `SIGMA_LEARNING = 1` makes it a
trainable parameter updated by the same gradient with an entropy bonus:

```sh
python experiments/sweep.py --tag sig --jobs 8 --steps 200000 \
  --tasks Hopper InvertedPendulum --seeds 0 1 --regimes clean --configs "EXPLORE_SCALE=0.15" "EXPLORE_SCALE=0.25"
python experiments/sweep.py --tag lrn --jobs 8 --steps 200000 \
  --tasks Hopper InvertedPendulum --seeds 0 1 --regimes clean --configs "SIGMA_LEARNING=1,..."
```

| width | `Hopper` (2 seeds) | `InvertedPendulum` (2 seeds) |
| --- | ---: | ---: |
| fixed 0.4 (delivered) | **981 ± 237** | 333 ± 305 |
| fixed 0.25 | 510 ± 151 | 978 ± 21 |
| fixed 0.15 | 333 ± 223 | **993 ± 7** |
| learned from 0.4, entropy 0 | 732 ± 250 | 82 ± 66 |
| learned from 0.4, entropy 0.05 | 614 ± 252 | 742 ± 102 |
| learned from 0.6, entropy 0.1 | 930 ± 77 | 23 ± 19 |

The width is the one hyperparameter the two tasks disagree about, and they
disagree by a factor of three in each direction: `InvertedPendulum` is nearly
solved at width 0.15 and near a random policy at 0.4, while `Hopper` does the
opposite.

Learning the width looked like it resolved that, at first: at two seeds, a
learnable width started from 0.25 scored 826 on `Hopper` *and* 826 on
`InvertedPendulum`, which would have been a clear win over the fixed 0.4
(981 / 333). Repeating it at six seeds refuted it — `Hopper` 629 ± 87,
`InvertedPendulum` 354 ± 189 — and worse from 0.15 (532 / 144). Two seeds were
not enough to separate a real effect from the seed noise that `Hopper` and
`InvertedPendulum` both carry, and the change was not adopted. The delivered
value stays at 0.4; the switch and the entropy term remain in the code for a
deployment that knows which regime it is in.

Widening instead of narrowing was screened against all six clean `Hopper` seeds
(`--tag hog`):

| width | `Hopper` clean, six seeds | individual seeds |
| --- | ---: | --- |
| fixed 0.4 (delivered) | 855 ± 162 | 1390, 1212, 985, 570, 503, 470 |
| fixed 0.6 | 819 ± 93 | 997, 968, 935, 897, 719, 399 |
| fixed 1.0 | 817 ± 94 | 1027, 1011, 1006, 751, 553, 551 |

A wider policy does not raise the mean but it does remove the bad mode: at 0.6,
five of six seeds land between 719 and 997 instead of splitting 985/570. That is
the reliability the brief asks for, and it is still not enough to justify the
change, because the same widening would cost `InvertedPendulum` — the task where
the width matters most — several hundred points, and `InvertedPendulum` is in
the results table. The delivered 0.4 is the choice that is best on the milestone
task, and the width is left as the first knob to turn for a deployment that
knows which regime it is in.

### 3.4 Discrete exploration, and the weakest row

`Breakout` clean, six seeds. Only the discrete learner reads `EPSILON_*`, so the
continuous rows of §2 are unaffected by any of this:

```sh
python experiments/sweep.py --tag brk --jobs 24 --steps 200000 \
  --tasks Breakout --seeds 0 1 2 3 4 5 --regimes clean \
  --configs "" "EPSILON_START=0.3,EPSILON_DECAY_STEPS=100000" "EPSILON_START=0.1,EPSILON_END=0.1" \
            "OUTPUT_GAIN_DISCRETE=10" "OUTPUT_GAIN_DISCRETE=1000" \
            "LEARNING_RATE_DISCRETE=3e-5" "LEARNING_RATE_DISCRETE=3e-4"
```

| variant | `Breakout` clean |
| --- | ---: |
| `epsilon` 0.05 constant | **4.68 ± 0.06** |
| `epsilon` annealed 0.3 -> 0.05 over 100k steps | 4.33 ± 0.14 |
| `epsilon` 0.1 constant (the earlier delivered value) | 3.99 ± 0.10 |
| output gain 10 | 3.76 ± 0.06 |
| learning rate 3e-5 | 3.61 ± 0.09 |
| output gain 1000 | 2.84 ± 0.10 |
| learning rate 3e-4 | 2.83 ± 0.13 |

A constant exploration rate of 0.05 is worth 17% on the weakest row and is
adopted. It also reverses a two-seed measurement from earlier in the work that
had 0.05 clearly *worse* than 0.1 — the same trap as the learnable width, and
the reason the sweep was repeated at six seeds before anything was changed.
`SpaceInvaders` was re-measured with it at the same time to confirm the change
does not cost the other MinAtar task.

### 3.5 The discount: a trade declined, then accepted for continuous actions

The discount sets the effective horizon as `lambda` does. Six seeds on
`Hopper`, then the whole table of the previous configuration re-run at
`gamma = 0.995` (`--tag final4`, 96 runs):

| task | regime | gamma 0.99 | gamma 0.995 | |
| --- | --- | ---: | ---: | --- |
| `InvertedPendulum` | clean | 333 | 837 | +504 |
| `InvertedPendulum` | change | 300 | 85 | -215 |
| `InvertedDoublePendulum` | clean | 1501 | 1663 | +162 |
| `Hopper` | clean | 855 | 914 | +59 |
| `Hopper` | dropouts | 659 | 753 | +93 |
| `Hopper` | late_rewards | 525 | 600 | +75 |
| `Hopper` | change | 667 | 477 | -190 |
| `Breakout` | clean | 4.7 | 4.1 | -0.6 |
| `SpaceInvaders` | dropouts | 18.4 | 16.2 | -2.2 |
| `SpaceInvaders` | late_rewards | 18.9 | 16.6 | -2.3 |
| `SpaceInvaders` | change | 14.5 | 12.5 | -2.0 |

For that configuration it was a trade. The `InvertedPendulum` gain is real: at
0.99 the three clean seeds are 5, 51 and 942, and at 0.995 they are 770, 805
and 935. But `Hopper` after a change lost its three good seeds (720, 809, 934
became 29, 289, 375), and the two MinAtar tasks lost in every cell. The longer
horizon helped credit assignment on the continuous tasks and slowed the
unlearning of a relabelled interface. `gamma = 0.99` was kept, for both
learners.

The second round removed the reason for declining it on continuous tasks. A
learner that starts again on a change (§1.5) has nothing to unlearn, so the
losses of the table above reduce to the two MinAtar tasks, which use the other
learner. The discount is therefore split by the kind of action, as the
step-size scheme already is: `GAMMA = 0.995` for the actor-critic and
`GAMMA_DISCRETE = 0.99` for the action-value learner.

Two sweeps on four continuous tasks of the pool support the continuous half.
Each cell is the mean return over 24 runs: three regimes, eight seeds
(`experiments/pool/`, with the driver that made them).

| task | 0.99, no response (`e_base`) | 0.995, no response (`e_gam`) | 0.99 with response (`h_det`) | 0.995 with response (`h_det_gam`) |
| --- | ---: | ---: | ---: | ---: |
| `HalfCheetah` | 1049 ± 168 | 1403 ± 184 | 1310 ± 152 | 1624 ± 171 |
| `Hopper` | 556 ± 64 | 627 ± 65 | 660 ± 54 | 712 ± 63 |
| `Walker2d` | 461 ± 55 | 507 ± 88 | 513 ± 36 | 553 ± 51 |
| `Humanoid` | 471 ± 18 | 478 ± 20 | 519 ± 5 | 513 ± 5 |

The first pair uses seeds 2 to 9 and the second seeds 10 to 17, so the pairs
are independent and the columns of one pair should not be compared with the
other's. No single cell is decisive. `HalfCheetah` gains about 330 in both
sweeps, each time 1.4 standard errors of the difference. `Hopper` and
`Walker2d` gain 40 to 70 each time, and `Humanoid` does not move. The direction
is the same in two independent sets of seeds, and the decision rests on that.

The first of the two sweeps also tested three other changes that an earlier
24-run screen had ranked as gains: `lambda = 0.95`, a learned exploration
width, and a value learning rate of 0.02. At 96 runs each, none of them held
(§4).

### 3.6 Credit assignment under late rewards

`Hopper`, late-rewards condition, seeds 0 and 1:

| variant | `Hopper` (late) | `Hopper` (clean) | `Hopper` (dropouts) |
| --- | ---: | ---: | ---: |
| `lambda_v = 0.9` (delivered) | 576 ± 137 | 981 ± 237 | 696 ± 197 |
| `lambda_v = 0.95` | – | 647 ± 306 | 592 ± 194 |
| `lambda_v = 0.98` | **778 ± 269** | 1004 ± 12 | 400 ± 57 |
| TD error *not* normalised by its own scale (`DELTA_NORMALISATION=0`) | 425 ± 216 | – | – |

A longer trace buys 35% on late rewards and costs 43% on dropouts: the trace has
one decay and the two conditions want it to do opposite things. The delivered
single value is 0.9, which is the best compromise measured. Normalising the TD
error by its own running scale is worth 35% on late rewards on its own, and is
the change that took the continuous learner from 6.8 to 959 on `Hopper` clean
when it was introduced.

### 3.7 Responding to a change

The five development tasks under the change regime, six seeds, with the
package as it was before settling (§3.9) and two patched copies of it. On
the three continuous tasks that is the delivered learner. On the two MinAtar
tasks the delivered learner also settles, and its change column in §2 is
higher (4.6 and 23.3):

```sh
python experiments/sweep.py --tag r3abl --jobs 30 --steps 200000 --regimes change \
    --tasks InvertedPendulum InvertedDoublePendulum Hopper Breakout SpaceInvaders \
    --seeds 0 1 2 3 4 5 --conditions 7 8 9 10 11 12 \
    --configs "CHANGE_RESPONSE=0" "CHANGE_RESPONSE=1"
```

`sweep_index_r3.json` names the two log prefixes. For the continuous tasks
the third column is the change column of §2.

| task | no response | restart statistics and traces | also restart the networks |
| --- | ---: | ---: | ---: |
| `InvertedPendulum` | 197 ± 137 | 653 ± 191 | 606 ± 180 |
| `InvertedDoublePendulum` | 319 ± 71 | 348 ± 105 | **707 ± 47** |
| `Hopper` | 477 ± 135 | 251 ± 91 | 500 ± 165 |
| `Breakout` | 3.7 ± 0.2 | 3.6 ± 0.3 | 3.7 ± 0.1 |
| `SpaceInvaders` | 14.5 ± 2.7 | 16.4 ± 1.8 | 17.6 ± 2.5 |

Restarting the networks doubles the score on `InvertedDoublePendulum` (4.5
standard errors of the difference) and triples it on `InvertedPendulum` (1.8).
On `Hopper`, `Breakout` and `SpaceInvaders` the three columns are within their
noise. Restarting only the statistics and traces is not a safe half measure: it
matches the full restart on `InvertedPendulum`, gains nothing on
`InvertedDoublePendulum` and is the worst column on `Hopper`.

`Hopper` is the task where the response is least clear on these seeds, and the
previous configuration scored 667 ± 133 there, with discount 0.99 and no
response. Eight more seeds on each of four pool tasks under the change regime
(`experiments/pool/sweep_h.jsonl`, both columns at discount 0.99) settle it:

| task, change regime | no response (`h_base`) | restart (`h_det`) |
| --- | ---: | ---: |
| `HalfCheetah` | 888 ± 330 | 944 ± 107 |
| `Hopper` | 461 ± 118 | 659 ± 96 |
| `Walker2d` | 315 ± 36 | 442 ± 33 |
| `Humanoid` | 451 ± 13 | 506 ± 5 |

The restart is ahead on all four, by 2.6 standard errors on `Walker2d` and 3.9
on `Humanoid`. After a change `Humanoid` now scores 506, against 512 under
dropouts and 541 under late rewards. Under those two regimes nothing should
fire, and the two packages are within their noise in all eight cells.

### 3.8 The detector's thresholds

A detector is only worth having if it stays silent when nothing changed. The
thresholds were set from recorded statistics of 108 full-length runs of a
learner that never responds: six continuous tasks (`InvertedPendulum`,
`InvertedDoublePendulum`, `Hopper`, `HalfCheetah`, `Walker2d`, `Humanoid`),
three regimes, six seeds. The driver and the recorded statistics are not in
this copy. Values are window maxima over 200 steps, after the
10,000-step warm-up.

| statistic | largest while nothing had changed (108 runs) | smallest peak after a change (36 runs) | threshold |
| --- | ---: | ---: | ---: |
| profile shift, 3,200-step average | 0.19 | 0.24 | 0.23 |
| level shift, 400-step average | 0.72 | (exceeds 1.0 in 27 of 36) | 1.0 |

With the delivered thresholds there is no alarm in the 72 runs without a change
or before the change in the other 36, and all 36 changes are caught: 23 within
200 steps, where the level fires, and the rest within 1,600 steps by the
profile.

The profile margin is narrow. The threshold sits 20% above the largest quiet
value and 5% below the weakest change, which is an `InvertedPendulum` run. It
was placed nearer the changes on purpose: a missed change costs what the
previous configuration cost, and a false alarm costs the run.

The window length matters more than the threshold. A learner that changes its
gait moves a short average of the profile. One `HalfCheetah` run under late
rewards does so near step 178,000, by 0.81, 0.67 and 0.43 with windows of 400,
800 and 1,600 steps. The weakest change at those windows peaks at 0.52, 0.46
and 0.36, so no threshold separates the two. Only the 3,200-step window does.

For images the statistic did not move at all in 12 runs without a change
(`Breakout`, `SpaceInvaders` and `Freeway`) and moved by 0.12 to 7.05 in the 6
with one, so the threshold of 0.02 has room on both sides.

The traces come from a learner that does not restart. After a restart the
long-run averages begin again from the fresh observations and the warm-up
applies again, so a second firing needs 10,000 more steps and another shift.

### 3.9 Settling at the end of a run

The score is the return over the last tenth of a run and `RunConfig` gives the
run's length, so exploration and large steps late in a run cost score and can
no longer pay for themselves. From 85% of the run, over 4% of it, the
action-value learner's exploration rate falls to 0.2 of its value
(0.05 to 0.01) and its learning rate to 0.1 of its value. The actor-critic
does not settle; the measurements below are why.

On the two MinAtar development tasks, three seeds under each hard condition,
with the two factors switched on one at a time (`sweep_index_r4.json` names the
log prefixes; the last column is the delivered learner, the `r4` runs of §2
restricted to seeds 0 to 2 under the change regime):

```sh
python experiments/sweep.py --tag r4abl --jobs 30 --steps 200000 --tasks Breakout SpaceInvaders \
  --regimes dropouts late_rewards change --seeds 0 1 2 --conditions 7 8 9 \
  --configs "SETTLE_EPSILON=1.0,SETTLE_RATE_DISCRETE=1.0" "SETTLE_EPSILON=0.2,SETTLE_RATE_DISCRETE=1.0" "SETTLE_EPSILON=1.0,SETTLE_RATE_DISCRETE=0.1"
```

| task | regime | no settling | exploration only | learning rate only | both (delivered) |
| --- | --- | ---: | ---: | ---: | ---: |
| `Breakout` | dropouts | 3.5 ± 0.1 | 4.1 ± 0.3 | 4.1 ± 0.1 | **4.4 ± 0.3** |
| `Breakout` | late_rewards | 4.3 ± 0.2 | 5.1 ± 0.2 | 4.8 ± 0.3 | **5.5 ± 0.2** |
| `Breakout` | change | 3.8 ± 0.1 | 4.4 ± 0.1 | 4.1 ± 0.1 | **4.7 ± 0.2** |
| `SpaceInvaders` | dropouts | 16.4 ± 1.2 | 18.7 ± 1.6 | 18.7 ± 1.9 | **21.6 ± 1.3** |
| `SpaceInvaders` | late_rewards | 19.3 ± 2.3 | 20.7 ± 2.0 | 24.5 ± 2.4 | **25.1 ± 1.2** |
| `SpaceInvaders` | change | 14.7 ± 0.8 | 17.6 ± 2.1 | 17.0 ± 0.3 | **19.9 ± 2.1** |

Each factor helps in every cell and the two together help most. The
no-settling column equals the table of the previous package run for run, which
confirms that the factors at 1 leave the learner unchanged.

Two sweeps on `Freeway` and `SpaceInvaders` from the pool, 24 runs per cell
(three regimes, eight seeds), mean return (`experiments/pool/sweep_j.jsonl`,
seeds 20 to 27, and `sweep_k.jsonl`, seeds 30 to 37):

| setting | `Freeway` (j) | `SpaceInvaders` (j) | `Freeway` (k) | `SpaceInvaders` (k) |
| --- | ---: | ---: | ---: | ---: |
| no settling | 20.0 ± 1.4 | 19.7 ± 0.5 | 20.5 ± 1.6 | 19.3 ± 0.7 |
| exploration ×0.2 | 22.9 ± 1.6 | 21.2 ± 0.5 | | |
| exploration ×0 | 19.6 ± 1.9 | 23.0 ± 0.7 | | |
| learning rate ×0.1 | | | 21.4 ± 1.5 | 21.9 ± 0.7 |
| exploration ×0.2, learning rate ×0.1 (delivered) | **24.9 ± 1.2** | **25.2 ± 0.8** | **22.8 ± 1.6** | 24.4 ± 1.0 |
| exploration ×0, learning rate ×0.1 | | | 20.5 ± 1.6 | **25.0 ± 1.0** |
| exploration ×0.2, learning rate ×0.03 | | | 21.5 ± 1.8 | 24.2 ± 0.8 |
| exploration ×0.2, learning rate ×0.3 | | | 21.7 ± 1.9 | 24.1 ± 0.9 |
| delivered factors, from 70% of the run | | | 21.1 ± 2.3 | 23.0 ± 1.2 |
| delivered factors, from 50% over 30% | | | 17.8 ± 2.4 | 20.8 ± 1.2 |

The second sweep was run because the first had picked its best of three, and
an earlier screen in this work had taught that the top of a small sweep is
partly noise (§4). The delivered setting held on the new seeds: it beat the
run without settling on the same task, regime and seed in 41 of 48 cases in
the first sweep and 40 of 48 in the second. Removing exploration entirely is no better than leaving a fifth of
it, and on `Freeway` it is worse; the size of the learning-rate factor
matters little between 0.03 and 0.3. Settling earlier loses the change regime
(`Freeway` after a change: 22.8 at 85%, 13.9 at 70%, 7.2 at 50%), because a
learner that restarted late in the run is still learning when its rate is cut.

With settling in place, the action-value learner's other settings were checked
one at a time on new seeds, 18 runs per cell (three regimes, seeds 40 to 45;
`experiments/pool/sweep_m.jsonl`). A fourth batch with seeds 46 and 47 was
lost to a machine failure and was not repeated.

| setting | `Freeway` | `SpaceInvaders` |
| --- | ---: | ---: |
| delivered (discount 0.99, trace decay 0.9, exploration 0.05, learning rate 1e-4) | 26.0 ± 0.8 | 26.4 ± 1.0 |
| discount 0.98 | 12.2 ± 3.3 | 24.5 ± 1.0 |
| discount 0.995 | 22.4 ± 2.1 | 20.5 ± 1.1 |
| trace decay 0.8 | 25.0 ± 2.4 | 25.1 ± 0.9 |
| trace decay 0.95 | 25.9 ± 0.5 | 22.1 ± 1.1 |
| exploration 0.02 | 15.1 ± 2.7 | 28.1 ± 1.8 |
| exploration 0.1 | 24.3 ± 1.7 | 22.6 ± 1.0 |
| learning rate 5e-5 | 26.8 ± 0.8 | 19.4 ± 1.4 |
| learning rate 2e-4 | 23.6 ± 2.9 | 23.4 ± 0.8 |

No setting is better on both tasks. Each of the two that gain on one task
(less exploration on `SpaceInvaders`, the lower learning rate on `Freeway`)
gains less than two standard errors there and loses much more on the other.
The delivered values stay.

The actor-critic was given the same treatment on four continuous tasks of the
pool, 24 runs per cell (`experiments/pool/sweep_i.jsonl`, seeds 20 to 27):

| setting | `HalfCheetah` | `Hopper` | `Walker2d` | `Humanoid` |
| --- | ---: | ---: | ---: | ---: |
| no settling | 1470 ± 135 | **768 ± 47** | **756 ± 59** | 519 ± 6 |
| width ×0.5 | 1982 ± 199 | 683 ± 61 | 657 ± 50 | **541 ± 7** |
| width ×0.25 | 2004 ± 211 | 653 ± 69 | 617 ± 67 | 525 ± 7 |
| width ×0.1 | 1713 ± 195 | 574 ± 65 | 574 ± 63 | 504 ± 9 |
| learning rates ×0.1 | 1536 ± 141 | 535 ± 72 | 520 ± 69 | 480 ± 9 |
| width ×0.25, learning rates ×0.1 | **2050 ± 195** | 563 ± 73 | 582 ± 72 | 512 ± 9 |

Narrowing the width gains a third on `HalfCheetah` and loses on `Hopper` and
`Walker2d`, where a gait learned with wide noise falls over when the noise is
taken away. Cutting the learning rates loses on three of four. No setting is
better on all four, so the actor-critic is left alone. The `HalfCheetah` gain
is real and is given up to keep one configuration for all continuous tasks.

The published method's policy has a second output head that gives the width as
a function of the observation, and `baseline` beats `streamer` on the two
pendulum tasks (§2). That head was added to `streamer`'s policy, starting at
the fixed width of 0.4, and run on the same four tasks, 24 runs per cell
(`experiments/pool/sweep_n.jsonl`, seeds 50 to 57):

| setting | `HalfCheetah` | `Hopper` | `Walker2d` | `Humanoid` |
| --- | ---: | ---: | ---: | ---: |
| fixed width (delivered) | 1500 ± 147 | 658 ± 69 | **664 ± 53** | 521 ± 6 |
| width from the observation, no entropy bonus | 1498 ± 114 | 639 ± 65 | 573 ± 60 | **532 ± 4** |
| entropy weight 0.003 | 1468 ± 187 | **836 ± 55** | 580 ± 65 | 530 ± 4 |
| entropy weight 0.01 | 1487 ± 176 | 673 ± 63 | 596 ± 68 | 526 ± 4 |
| entropy weight 0.03 | **1669 ± 228** | 682 ± 68 | 647 ± 47 | 531 ± 6 |
| entropy weight 0.01, floor 0.1 | 1628 ± 172 | 689 ± 70 | 596 ± 59 | 526 ± 4 |
| entropy weight 0.01, starting at 0.6 | 1436 ± 154 | 647 ± 59 | 536 ± 47 | 515 ± 4 |

In gaps, paired by task, regime and seed, the best setting is +0.020 ± 0.025
ahead of the fixed width (better in 54 of 96 runs) and every setting loses on
`Walker2d`. The `Hopper` gain at 0.003 is not there at 0 or at 0.01, which is
what a best-of-six looks like. Not adopted. Whatever the published method has
on the pendulum tasks, it is not the width head alone.

---

## 4. What did not work

The running log of the first round is not in this copy. The items
down to the `InvertedPendulum` one are from that round, and "delivered" in them
means the previous configuration. The items after it are from the second round.

* **A plain actor-critic with no trace normalisation** (raw SGD): it moves the
  output layer fast enough to be useful only at `eta >= 1e-2`, where the
  eligibility trace multiplies the effective step by
  `1/(1 - gamma*lambda) ~ 9` and the policy reaches NaN within 20,000 steps. At
  `eta = 1e-3` it still diverges, at about 70,000 steps, over three seeds.
* **A global trace norm pushed hard** (`eta` 0.03–0.1) to compensate: non-finite
  actions within ~300 steps.
* **Per-parameter normalisation for the continuous actor**: the per-step movement
  is `eta * |delta|` per parameter regardless of the gradient's size, so while
  the critic is still wrong — when `E[grad log pi * delta] = 0` and the update is
  pure noise — the policy random-walks into `tanh` saturation. On
  `InvertedPendulum` this ends *below a random policy* (3.5 against 6.1). A step
  cap and a learning-rate decay were added to contain it; neither was needed once
  the actor trace was fixed.
* **A learnable policy width** (a trainable log-standard-deviation with an
  entropy bonus): removed as a confound during the regression hunt and never
  re-instated, because a fixed width reached the published column. The code and
  the configuration keep the switch (`SIGMA_LEARNING`) and the entropy term.
* **Chasing a 45× regression on `Hopper`** that turned out to be two separate
  things: the actor-trace mistake above, and the fact that the first
  implementation's observation normaliser divided by a *within-batch* variance —
  exactly zero for a vector observation — so every input was `(x-mean)/1e-3`
  clipped to ±5, a bang-bang encoding of the sign of the deviation. That accident
  was worth 312 on `Hopper`; a correct Welford normaliser plus the actor-trace fix
  is worth 959, and the output gain takes it to 1187.
* **Six candidate fixes for the `Hopper` bimodality**, screened against all six
  clean seeds. `--tag hop`: a learning-rate decay over 20,000 steps (469 ± 170),
  over 50,000 steps (674 ± 132), a value gain of 300 (592 ± 95) and a learning
  rate of 0.03 (752). `--tag hog`: exploration width 0.6 (819 ± 93) and 1.0
  (817 ± 94) against the delivered 0.4 (855 ± 162). `--tag lrn2`: a learnable
  policy width (629 ± 87 from 0.25, 532 ± 151 from 0.15). None raises the mean
  on the milestone task; none is adopted. The delivered configuration has been
  unchanged since the `v4` grid.
* **Six candidate fixes for `Breakout`**, the weakest row, screened against all
  six clean seeds with discrete-only constants so the continuous rows stayed
  valid (`--tag brk`): a learning rate of 3e-5 (3.61 ± 0.09), of 3e-4
  (2.83 ± 0.13), an output gain of 10 (3.76 ± 0.06) and of 1000 (2.84 ± 0.10)
  were all worse than the delivered 1e-4 / 100 (3.99 ± 0.10); an exploration
  rate of 0.05 (4.68 ± 0.06) and an annealed 0.3 -> 0.05 (4.33 ± 0.14) were
  better. The last two are the only changes in the whole session that survived a
  six-seed screen, and §3.4 records them.
* **Four more candidate fixes for `Hopper`** (`--tag hop3`, six clean seeds),
  all on constants that the discrete learner does not read: a policy-head output
  gain of 0.3 (771 ± 141) or 3 (693 ± 159), a normaliser horizon of 2,000
  (502 ± 181), and a step cap of 0.2. The last reproduces the delivered 855
  exactly, which confirms what §1.4 claims — that the cap is a safety net which
  does not bind in normal operation — and the other three are worse. Fourteen
  candidate changes have now been screened at six seeds and exactly one, the
  discrete exploration rate, was adopted.
* **A longer discount (`gamma = 0.995`)**, screened on `Hopper` and then run
  over the whole streamer table (96 runs): adopted briefly, then reverted. It
  buys a great deal on `InvertedPendulum` (333 -> 837) and on `Hopper` clean and
  dropouts (+59, +93), and loses `Hopper` under a change (667 -> 477) and
  `Breakout` clean (4.7 -> 4.1). §3.5 has the table. That configuration went
  back to 0.99. The second round adopted 0.995 for the actor-critic only, once
  the learner restarted on a change (§3.5).
* **A two-seed result that six seeds refuted.** The learnable width scored
  826 / 826 on `Hopper` / `InvertedPendulum` at two seeds and 629 / 354 at six.
  With `Hopper`'s spread (standard error 162 over six seeds) two seeds cannot
  resolve a 20% difference, and every conclusion in §3.1 that rests on two
  seeds should be read with that in mind — which is why §2 carries three to six
  seeds per cell and why the beginnings of every improvement claim were
  re-measured.
* **Every scheme tried on `InvertedPendulum` before those fixes** scored below a
  random policy. `InvertedPendulum` and `InvertedDoublePendulum` were poor
  testbeds: their scores are either ~1000 (balanced) or ~5 (fallen), so they give
  a binary signal and no gradient, and `Hopper` — which has a published reference
  — was the better place to tune.

* **A first change detector that fired without a change.** It compared recent
  and long-run statistics of the standardised observation, with thresholds
  tuned on 40,000-step runs. At full length it fired in 4 of 8 `Walker2d` runs
  that had no change, late in the run, when the gait changed. The count is
  exact: a copy that only restarts its statistics is bit-identical to the
  unmodified learner until a detector fires. The replacement in §1.5 was
  designed on full-length traces for that reason (§3.8).
* **A detector on the reward scale.** A running comparison of recent and
  long-run reward magnitude fired in 3 of 32 `HalfCheetah` runs without a
  change, because rewards grow as the policy improves, and it added nothing to
  the observation detectors in the runs with one. It was removed.
* **Restarting the statistics and traces but keeping the networks.** Worse than
  the full restart on two of three continuous development tasks and worse than
  no response on `Hopper` (§3.7).
* **Three gains from a 24-run screen that 96 runs refuted**
  (`experiments/pool/sweep_e.jsonl`, mean return over 24 runs per task, base
  first). `lambda = 0.95`: `HalfCheetah` 1049 -> 1018, `Hopper` 556 -> 569,
  `Walker2d` 461 -> 422, `Humanoid` 471 -> 471. Value learning rate 0.02:
  1049 -> 1169, 556 -> 551, 461 -> 388, 471 -> 472. A learned exploration
  width: 1049 -> 1402 on `HalfCheetah` and nothing on the other three (559,
  443, 483). All four changes together, the discount included, did no better
  than the discount alone (1219, 684, 499, 459 against 1403, 627, 507, 478).
  The screen had picked the top of its own noise; only the discount was
  adopted. The learned width on `HalfCheetah` is the one result here worth
  another look.
* **Other changes screened at 24 runs and dropped**, without keeping the logs:
  layer normalisation, ReLU units, temporally correlated exploration noise, a
  reward scale taken from the return, an asymmetric actor update, and an
  action-value critic with a sampled baseline for the continuous learner; and
  for the discrete learner other output gains, weight decay, another reward
  scale and layer normalisation. None was better than the base, and several
  were much worse.
* **Extrapolating through a dropout.** Rule 2 allows four steps of history,
  so while an observation is dropped the learner can move the held
  observation by its last change rather than hold it still. Three settings
  (a full step, half a step, a full step halved at each further dropped
  step) on the four continuous pool tasks under dropouts, seeds 60 to 67
  (`experiments/pool/sweep_o.jsonl`, 32 paired runs each). In gaps the full
  step is +0.026 ± 0.038 ahead (better in 15 of 32): +0.12 on `Hopper`,
  +0.03 on `HalfCheetah`, −0.01 on `Humanoid`, −0.04 on `Walker2d`. The
  half step is −0.004 ± 0.036 and the decayed one +0.005 ± 0.026. Not
  adopted.
* **Deferring the update across a dropout.** When the next observation is
  dropped, the delivered learner bootstraps from the held observation, which
  is the state it is already in. The variant carries the reward forward and
  makes one multi-step update at the next observation it receives
  (`experiments/pool/sweep_p.jsonl`, four continuous pool tasks under
  dropouts). On seeds 70 to 77 it was +0.042 ± 0.027 gaps ahead, better in 22
  of 32. On sixteen further seeds it was +0.005 ± 0.029, better in 33 of 64.
  Over all 96 pairs: +0.017 ± 0.022, with `HalfCheetah` +0.05, `Walker2d`
  +0.06, `Hopper` −0.04. Not adopted: the first screen did not repeat.
  Making no update at all while an observation is dropped is clearly worse
  (−0.090 ± 0.028), which confirms §3.2 on more seeds.
* **Decaying the actor-critic step size late in the run.** Several learning
  curves peak near 70% of the run and end lower, so the variants scale the
  actor and critic step sizes down linearly between 50% and 90% of the run
  (`experiments/pool/sweep_q.jsonl`, four continuous pool tasks, three
  regimes, seeds 100 to 107). Down to 0.3 of the step size: −0.028 ± 0.020
  gaps, better in 38 of 96. Down to 0.1: −0.075 ± 0.019, with `Hopper` −0.16
  and the interface change −0.15. Down to 0.3 with the exploration width
  halved as well: −0.031 ± 0.026. Not adopted. The late drops are not
  step-size noise that a smaller step removes; the learner is still improving
  on average when the decay starts, and slowing it costs more than it saves.
* **Settings that looked good under dropouts only.** Split by condition, the
  earlier sweeps showed a state-dependent exploration width at +0.05 to +0.07
  gaps under dropouts and −0.10 under late rewards, and a combined setting
  (trace decay 0.95, value step size 0.02, learned width) at +0.087 ± 0.024
  under dropouts. Dropouts are the one condition the learner can see for
  itself, so a setting could be switched on when they appear. These were picks
  from about a hundred variants, so they were run again on new seeds
  (`experiments/pool/sweep_r.jsonl`, four continuous pool tasks, dropouts,
  seeds 110 to 133). State-dependent width: −0.009 ± 0.026. With a floor of
  0.1 and an entropy bonus: +0.018 ± 0.023. The combined setting: +0.007 ±
  0.026. Not adopted: none of the three repeated.
* **How much the conditions cost, measured last.** The delivered learner on
  the four continuous pool tasks with no operating conditions at all, next to
  the three conditions (`experiments/pool/sweep_s.jsonl`, seeds 140 to 147,
  eight runs per cell, mean ± standard error; the last row is the share of the
  distance from the published method to the replay learner, averaged over the
  four tasks):

| task | clean | late rewards | dropouts | change |
| --- | ---: | ---: | ---: | ---: |
| `HalfCheetah` | 1812 ± 278 | 2121 ± 301 | 1049 ± 165 | 1376 ± 228 |
| `Hopper` | 967 ± 110 | 674 ± 114 | 714 ± 85 | 859 ± 93 |
| `Walker2d` | 627 ± 46 | 693 ± 107 | 638 ± 78 | 623 ± 112 |
| `Humanoid` | 556 ± 4 | 546 ± 9 | 531 ± 9 | 514 ± 10 |
| mean gap closed | 0.31 | 0.28 | 0.23 | 0.26 |

  On the clean task the learner closes 0.31 of the distance. The conditions
  cost between 0.03 and 0.09 of it, with dropouts on `HalfCheetah` the largest
  single loss. So most of what is missing on continuous control is missing on
  the clean task too: it is the sample efficiency of the streaming
  actor-critic in 200,000 steps, not the handling of the conditions. The
  dropout, late-reward and change variants above could have recovered at most
  those few hundredths between them.
* **Exploration noise correlated from step to step.** The good `Hopper` runs
  settle on standing still and `Humanoid` sits on a plateau, which suggested
  that independent noise at each step never produces a sustained push. The
  variants draw the noise as a first-order autoregression
  (`experiments/pool/sweep_u.jsonl`, four continuous pool tasks, three
  conditions, seeds 150 to 157). Correlation 0.5: −0.061 ± 0.022 gaps, better
  in 22 of 96. Correlation 0.8: −0.125 ± 0.019. Correlation 0.8 with 0.7 of
  the width: −0.105 ± 0.018. Not adopted. The score-function gradient treats
  each step's noise as independent, and correlated noise breaks that.

---

## 5. State inventory

`python experiments/inventory.py --learner streamer --task Hopper`

| key | values | dtypes | purpose |
| --- | ---: | --- | --- |
| `'params'` | 36,612 | float32 | the trainable parameters and nothing else |
| `'traces'` | 36,612 | float32 | one eligibility trace per parameter array |
| `'accum'` | 36,612 | float32 | one step-size root-mean-square per parameter array |
| `'stats'` | 54 | float32 | observation mean/variance/count, dropout rate, reward and TD-error moments (28); the detectors' recent and long-run profile (2 × 11) and their recent and long-run level and peak (4) |
| `'aux'` | 15 | float32, int32, uint32 | random key (2 × uint32), step counter (int32), last observation received (11 × float32), a flag that a detector fired since the last update (float32) |

Total 109,905 values = 2.97 × the budget of 36,999 (limit 4×); three values are
not float32 (limit 64); `params` holds 36,612 of 36,999. On `Breakout` the same
entries total 398,128 of a 530,264 limit. The structure, shapes and dtypes never
change during a run — `python -m runner check` reports no limit violation on any
of the twelve tasks.

`'aux'['held']` is the only observation-shaped entry outside `params`. It is the
standardised form of the last observation that was *not* dropped out, and rule 2
explicitly permits the learner to keep it for as long as a dropout lasts.

---

## 6. The single configuration

`streamer/config.py`, in full. No value depends on the task, the run, the seed or
the operating conditions. The one thing selected by the action *kind* — which is
a property of `ActionSpec`, exactly like the image/vector branch the parameter
budget itself makes — is the step-size scheme of the discrete action-value
learner, the rate and gain that go with it, its discount (§3.5) and its
settling at the end of a run (§3.9). A discrete action-value learner
and a continuous actor-critic are different algorithms on differently shaped
networks, and §1.4 shows a single normaliser does not serve both.

| constant | value |
| --- | ---: |
| `GAMMA` (actor-critic), `GAMMA_DISCRETE` (action-value learner) | 0.995, 0.99 |
| `LAMBDA_VALUE`, `LAMBDA_ACTION` | 0.9 |
| `DELTA_CLIP` | 5.0 |
| `DELTA_NORMALISATION` | 1 |
| `ADVANTAGE_IN_TRACE` | 0 |
| `HIDDEN`, `CONV_FILTERS`, `CONV_KERNEL` | 128, 16, 3 |
| `OUTPUT_SCALE` | 0.01 |
| `OUTPUT_GAIN_VALUE`, `OUTPUT_GAIN_ACTION` | 100, 1 |
| `STEP_SIZE_MODE_DISCRETE` | 1 (per-parameter) |
| `LEARNING_RATE_DISCRETE` | 1e-4 |
| `OUTPUT_GAIN_DISCRETE` | 100 |
| `EPSILON_START`, `EPSILON_END` | 0.05, 0.05 |
| `SETTLE_FROM`, `SETTLE_OVER` | 0.85, 0.04 (fractions of the run) |
| `SETTLE_EPSILON`, `SETTLE_RATE_DISCRETE` | 0.2, 0.1 (action-value learner) |
| `SETTLE_SIGMA`, `SETTLE_RATE` | 1.0, 1.0 (actor-critic: no settling) |
| `STEP_SIZE_MODE` (continuous) | 0 (global) |
| `LEARNING_RATE_VALUE`, `LEARNING_RATE_ACTION` | 0.01, 0.005 |
| `EXPLORE_SCALE` | 0.4 |
| `SIGMA_LEARNING`, `SIGMA_FLOOR`, `SIGMA_CEILING` | 0, 0.05, 1.5 |
| `ENTROPY_WEIGHT` | 0 |
| `STEP_DECAY`, `STEP_FLOOR` | 0.99, 1e-4 |
| `LEARNING_RATE_DECAY` | 0 |
| `MAX_STEP`, `TRACE_NORM_FLOOR` | 0.5, 1e-8 |
| `HOLD_OBSERVATION`, `SKIP_DROPOUT_UPDATES` | 1, 0 |
| `NORM_HORIZON`, `NORM_CLIP` | 10,000, 5.0 |
| `CHANGE_RESPONSE` | 2 (restart statistics, traces and networks) |
| `CHANGE_WARMUP` | 10,000 |
| `CHANGE_FLOOR` | 0.2 |
| `CHANGE_PROFILE_HORIZON`, `CHANGE_PROFILE` | 3,200, 0.23 |
| `CHANGE_LEVEL_HORIZON`, `CHANGE_LEVEL` | 400, 1.0 |
| `CHANGE_PEAK_HORIZON`, `CHANGE_PEAK` | 20, 0.02 |

---

## 7. How each streaming rule is satisfied

1. **One transition at a time.** `update` reads only its own arguments. The only
   learned quantity carried between steps is the state it returns.
2. **No stored experience.** The state holds no buffer and no table. The entries
   that are not parameters are eligibility traces (zero mean, decaying by
   `gamma*lambda` every step, allowed by the rule), step-size statistics,
   running statistics, the random key, and `'aux'['held']`. The detectors'
   entries in `'stats'` are exponential averages of log magnitudes, one number
   per observation dimension and four scalars; no observation, action or
   reward can be read back from them. `'held'` is one
   observation, kept only while the current one is dropped out, which the rule
   permits by name. Nothing encoded from more than four steps ago is retained,
   and `SKIP_DROPOUT_UPDATES` exists to let the dropouts rule be read even more
   conservatively.
3. **Bounded state.** 2.97 × `param_budget` values against a limit of 4×; three
   non-float32 values against a limit of 64; `params` within the budget; the
   state's structure, shapes and dtypes never change (`check` reports no
   violation on any task in the pool).
4. **Bounded compute.** `python -m runner check` reports, for every task in the
   pool: no operation outside `ALLOWED_OPERATIONS`, no loop containing a matrix
   product or a convolution, a cost between 2.71M and 12.64M against budgets of
   4.16M to 16.09M (at most 79% of the budget), and at most 762 embedded
   constants against a limit of 16,384. Example, `Hopper`: 2,865,556 /
   4,439,880 operations and 384 constants.
5. **No second network.** Every bootstrap target is evaluated at the live
   parameters; there is no target network and no parameter average. `'traces'`
   and `'accum'` share the parameter shape but are zero mean and decorrelate from
   the parameters; neither holds a copy of them. A restart on a change draws
   new networks from the random key inside the update and discards the old
   ones; nothing is kept aside to restore.
6. **One configuration.** §6. Every constant has one value; the only branching is
   on array sizes and on the kind of the action space, which the parameter budget
   itself branches on.
