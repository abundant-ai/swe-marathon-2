# Ant locomotion: a learner that keeps learning to walk

Author notes. Draft: the protocol and learners exist, the candidate brief, verifier and images do not yet.

The reinforcement-learning counterpart of `../weight-space-class-addition-cifar100` (c100-v2), after the
ant experiment of Dohare et al., "Loss of plasticity in deep continual learning" (Nature 2024). A
simulated ant learns to walk with PPO. The friction between its feet and the floor changes at fixed
intervals, so it has to keep adapting. Standard PPO adapts worse and worse as the run goes on. The
candidate writes the learning algorithm; the simulator, the networks, how actions are drawn and the
friction schedule are fixed.

| | |
| --- | --- |
| Environment | MuJoCo Ant (`Ant-v3` in gym 0.23.1 on MuJoCo 2.1, the release's versions; 111 observations, 8 actions, episodes of at most 1,000 steps) |
| Non-stationarity | sliding friction of all geoms redrawn log-uniformly from [0.02, 2] at the start of every segment |
| Run | 10 segments of 2,000,000 steps, as in the release's `cfg/sant` files; frictions from the release's `cfg/frictions` |
| Networks | policy and value: two ReLU layers of 256 units each, weights uniform in +-sqrt(3 / fan_in); a free log standard deviation |
| Deliverable (planned) | `learner.py` with a class `Learner`; `update(batch)` receives every 2,048 transitions |
| Base learner | PPO: GAE 0.99/0.95, clip 0.2, 10 epochs, mini-batch 128, Adam 1e-4 with default betas |
| Reference learner | PPO with Adam betas (0.99, 0.99), weight decay 1e-4 and continual backpropagation (rate 1e-4, maturity 10,000) |
| Budget | CPU only; one run uses one core |

## Planned verification and reward

Not built. The plan follows c100-v2: the verifier runs the submitted learner through the protocol on
friction sequences the candidate has not seen, one unprivileged process per segment with a time limit.
It then loads the networks each segment saved into a fresh `Agent` and measures the return itself over
a fixed number of episodes at that segment's friction, so the learner cannot report its own score. The
reward compares the return over the later segments with two measured anchors: the base learner (0)
and a stronger measured level (1) to be chosen after the replication runs.

Open points:

- A learner runs in the same process as the simulator and could step a simulator of its own. The
  per-segment time limit bounds this; whether that is enough has not been examined.
- Return varies a lot between seeds in this setting. The number of grading seeds and evaluation
  episodes has to come from measured variance.
- The hyperparameters above are written from memory of the paper and its code release, and the paper's
  slippery-ant experiment used a different simulator build. Treat the replication as "in the spirit of".

## Task design dimensions

| Dimension | Argument | Evidence so far | Next validation |
| --- | --- | --- | --- |
| Novelty | Maintaining plasticity in continual reinforcement learning; the submission is an algorithm run by a fixed protocol, not a trained artefact. Closest task in this repository: `../weight-space-class-addition-cifar100` (same idea, supervised). External comparison unverified. | none | compare with public RL-research benchmark tasks |
| Verifiability | Return of saved networks is measured by the verifier in the simulator; anchors are measured runs. | protocol runs locally | measure seed variance; build the verifier |
| Realism | A researcher asked to make a continual RL agent keep adapting would run exactly these experiments. | none | none planned |
| Difficulty | The candidate has to diagnose why PPO degrades (dead or saturated units, growing weights, optimiser state) and find a remedy that holds over a long run, with noisy feedback and runs that take hours. | none | solver trials |
| Initial feasibility | The paper reports that L2 regularisation and continual backpropagation keep PPO adapting. | pending replication | Oddish experiment `ant-lop-replication` |

No task ratings yet: `harbor check` has not been run.

## Development log

| Version | Task Definition | Key Changes | Experiment Link | QA Results |
| --- | --- | --- | --- | --- |
| ant-v0 (draft) | PPO on MuJoCo Ant with friction redrawn every segment; candidate writes `learner.py`; reward planned as late-run return between measured anchors | Protocol, base learner, reference learner (L2 + continual backpropagation), replication bundle | [ant-lop-replication](https://www.oddish.app/experiments/5f18ae12), `ant-off-b` (https://www.oddish.app/experiments/642a08ba) | Replication: base collapses (median return 592 in segment 8, negative after), reference keeps 2800 to 5800. No verifier, no QA. |

### 2026-12-03 (08:20 UTC: draft and replication)

Wrote `environment/app/protocol.py`, `environment/app/base_learner.py`, `solution/learner.py` and
`scripts/reference_learners/l2_learner.py`. Smoke-tested locally on CPU: two short segments of the base
learner, the reference learner with fast replacement settings (units were replaced and state carried
across segments), and the L2 learner. Local speed is about 1,500 environment steps per second on one
core including updates, so 20 million steps take roughly 3.7 hours here.

Submitted to Oddish: a two-segment probe, and base / L2 / continual backpropagation on seeds 0 to 3
at 20 segments of 1,000,000 steps (two 8-CPU jobs, six processes each). These runs decide whether loss
of plasticity shows at this scale and where the anchors can sit. Nothing has been measured yet.

### 2026-12-03 (08:40 UTC: probe result, L2 runs resubmitted)

The probe ran on Oddish at about 1,100 steps per second per process with six processes on eight CPUs,
so the 20-million-step runs need about 5 hours. The L2-only learner failed to import in the bundle (a
path lookup in `l2_learner.py`); fixed and resubmitted as its own job (`ant-lop-l2`, seeds 0 to 3). The
base and continual-backpropagation runs were not affected.

### 2026-12-03 (checked against the paper's code)

The user pointed to the paper's code release (https://github.com/shibhansh/loss-of-plasticity). Read
from its configuration files and compared with this draft:

- Matches: PPO with 2,048-step rollouts, 10 epochs, 16 mini-batches of 128, learning rate 1e-4, GAE
  0.99 / 0.95, clip 0.2, no observation or reward normalisation, two hidden layers of 256.
- Changed here: hidden activation is ReLU (was tanh), initial weights follow the release's "lecun"
  scheme, continual backpropagation uses weight decay 1e-4 (was 1e-3; the L2-only learner keeps 1e-3).
  The first replication jobs (tanh) were cancelled after about 15 minutes and resubmitted as
  `ant-lop2-a` and `ant-lop2-b` with all three learners.
- Still different: the release uses `Ant-v3` (111 observations, with contact forces) and changes the
  friction every 2,000,000 steps from a stored list; this draft uses `Ant-v4` (27 observations) and
  1,000,000-step segments. The release sets the friction of the floor only; this draft sets it on
  every geom. MuJoCo combines the two bodies' values by taking the larger, and the ant's own geoms
  default to 1, so the two choices are not equivalent for values below 1. Not examined further.

### 2026-12-03 (09:10 UTC: aligned to the paper's code)

Read `lop/rl/run_ppo.py`, `lop/algos/rl/ppo.py`, `lop/algos/gnt.py`, `lop/envs/slippery_ant.py` and
`lop/rl/cfg/sant/*.yml` line by line and changed the draft to match:

- **Run length.** 10 segments of 2,000,000 steps (`change_time` 2e6, `n_steps` 2e7); was 20 of 1,000,000.
- **Frictions.** The release's stored sequences, copied to `environment/app/frictions.npy` (MIT licence);
  row = seed.
- **Observations.** 111 numbers, the 27 sensed ones followed by 84 zeros. The release's `Ant-v3` appends
  contact forces, which are all zero under MuJoCo 2; the padding keeps the first layer's size and
  initial scale the same.
- **Actions** reach the simulator as sampled; MuJoCo limits the torques and the control cost is charged
  on the sampled values, as in `Ant-v3`. Was clipped before the step.
- **Episode ends.** The base learner treats every episode end as the end of the return, including the
  1,000-step limit, and normalises advantages by their standard deviation without an epsilon.
- **Continual backpropagation** (`solution/learner.py`): bias-corrected utility from the mean outgoing
  weight magnitude; the release does not accumulate fractions in this experiment, so each layer replaces
  one unit with probability rate x (mature units) per update; Adam's moments are not reset (the release
  resets them only for its own `AdamGnT`, and the PPO script uses `torch.optim.Adam`). The bias
  compensation in `gnt.py` has no effect there, because the mean activation is cleared before it is used,
  and is left out.
- New `scripts/reference_learners/ns_learner.py`: Adam betas (0.99, 0.99) only, the release's `ns.yml`.

One point is not copied. The release writes the friction into the floor geom only. MuJoCo takes the larger
friction of two touching geoms, and the ant's own geoms have friction 1, so a floor value below 1 would
change nothing; checked here with MuJoCo 3 (contact friction stays 1.0 with a floor value of 0.02). About
85% of the stored frictions are below 1. Whether the MuJoCo version the authors used behaved the same
could not be checked. The protocol gives the floor geom priority, so the stored value is the contact
friction in every segment. This needs the task owner's view.

Still different: a segment ends exactly at 2,000,000 steps and the ant is reset (the release changes the
friction at the first episode end after the mark); each segment is its own process.

The earlier runs (`ant-lop2-a`, `ant-lop2-b`) were cancelled. Resubmitted as `ant-al-a` (seeds 0, 1) and
`ant-al-b` (seeds 2, 3): base, tuned Adam, L2 and continual backpropagation, 20 million steps each, about
5 to 6 hours on 8 CPUs. Experiment: https://www.oddish.app/experiments/0e9bbd95

### 2026-12-03 (09:38 UTC: official software stack; fewer runs)

The user asked for the official implementation to be followed, including the MuJoCo version. The protocol
now runs on the release's pinned stack: Python 3.8, gym 0.23.1 (`Ant-v3`), free-mujoco-py 2.1.6 (MuJoCo
2.1.0), torch 2.1.0, numpy 1.24.1, setuptools 44.0.0. The 111 observations come from `Ant-v3` itself and
the zero padding is gone.

Correction to the 09:10 entry. The release does not set the friction of the floor only: `root[3][1]` of
gym's `ant.xml` is the default geom, so the value goes to every geom, the floor and the ant alike.
Checked on the official stack: a value of 0.02 gives contact friction 0.02. `make_env` now edits the
model file the same way, and the floor-priority workaround is removed. The earlier concern does not apply.

Runs are limited to two per task from here on, at the user's request: the base learner (the no-op baseline) and the continual-backpropagation reference learner (the oracle). The reward is redesigned on those two: `reward = clip((M - M_base) / (M_oracle - M_base), 0, 1)`, 0 at the unchanged base learner and 1 at the reference learner. Here `M` will be the mean episode return late in the run; the exact window is set when the runs
are in. `ant-al-a` and `ant-al-b` (four learners, old stack) were cancelled. Running now: `ant-off-a`
(base and continual backpropagation, seeds 0 to 3, 10 segments of 2,000,000 steps) and a short probe of
the image build (`ant-off-probe`). Experiment: https://www.oddish.app/experiments/642a08ba

### 2026-12-03 (10:20 UTC: image build fixed, runs resubmitted)

`ant-off-a` never started: the image build failed. A probe that installs the stack in the agent phase
(`ant-build-probe`) showed that the system packages, gym 0.23.1 and free-mujoco-py 2.1.6 install and
`Ant-v3` runs, and that `pip install torch==2.1.0 --index-url .../whl/cpu` is the failing step (pip tries
to build a dependency from source when the PyTorch index is the only index). The bundle now installs
`torch==2.1.0+cpu` with the PyTorch index as an extra index. Resubmitted as `ant-off-b`: base and
continual backpropagation, seeds 0 to 3, 10 segments of 2,000,000 steps. No results yet.


### 2026-12-03 (17:41 UTC: replication result)

`ant-off-b-37574856` finished after 7 h 11 min (eight runs on eight cores; 10 segments of 2,000,000 steps).
Mean episode return per segment:

| Learner | Seed | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Base | 0 | 2724 | 2609 | 1581 | 1528 | 663 | 1232 | 256 | 355 | -2291 | 146 |
| Base | 1 | 2837 | 2563 | 1423 | 1428 | 1265 | 1060 | 1103 | 1235 | 1197 | 236 |
| Base | 2 | 554 | 1302 | 1223 | 1092 | 514 | -17416 | -49150 | -5839 | -77817 | -264483 |
| Base | 3 | 1841 | 3132 | 2064 | 2526 | 1083 | 1030 | 951 | 829 | -3027 | -2859 |
| CBP | 0 | 3142 | 5621 | 3457 | 5779 | 5326 | 5716 | 2591 | 2764 | 3315 | 2775 |
| CBP | 1 | 3764 | 4621 | 5105 | 6315 | 5218 | 5243 | 4659 | 6843 | 6969 | 4734 |
| CBP | 2 | 818 | 4188 | 4364 | 5746 | 5200 | 5371 | 5249 | 2747 | 3663 | 5452 |
| CBP | 3 | 3301 | 6080 | 3575 | 5635 | 5795 | 1281 | 2526 | 2800 | 4355 | 2113 |

Median over seeds: base 2283, 2586, 1502, 1478, 873, 1045, 603, 592, -2659, -1357; reference 3222, 5121, 3970,
5763, 5272, 5307, 3625, 2782, 4009, 3754. The paper's result reproduces on the official stack: PPO degrades and
then collapses, the reference learner keeps walking. The learners already separate in segments 2 and 3
(every reference run above every base run), so a shorter protocol can carry the signal.

Open design point: one full run costs about 7 core-hours, too long for a candidate to iterate inside a trial.
Options are a three-segment protocol (about 2 core-hours per run) or shorter segments; either needs its own
anchors and a seed-variance measurement before the verifier is built. Base returns include divergent values
(seed 2), so the reward metric should clip returns or use a rank or median statistic.
