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
| Environment | MuJoCo Ant (`Ant-v4` in gymnasium 1.0.0: 27 observations, 8 actions, episodes of at most 1,000 steps) |
| Non-stationarity | sliding friction of all geoms redrawn log-uniformly from [0.02, 2] at the start of every segment |
| Run | 20 segments of 1,000,000 steps (draft scale; the paper uses 2,000,000-step segments over 50 million steps) |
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
| ant-v0 (draft) | PPO on MuJoCo Ant with friction redrawn every segment; candidate writes `learner.py`; reward planned as late-run return between measured anchors | Protocol, base learner, reference learner (L2 + continual backpropagation), replication bundle | [ant-lop-replication](https://www.oddish.app/experiments/5f18ae12) (running) | none |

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
