# Streamer: reference solution report

`streamer` is the published streaming method with one addition. Continuous
tasks use stream AC(λ), discrete tasks use stream Q(λ): each updates once from
each transition, with eligibility traces, a bounded step, and running
normalisation of observations and rewards. The addition is that a dropped-out
observation is replaced by the last one that arrived.

## Method

- **Credit assignment.** Accumulating traces with γ = 0.99 and λ = 0.8. The
  actor-critic keeps traces for the policy and the value network; the
  Q-learner clears its trace after an exploratory action. The TD error
  bootstraps from the live network.
- **Step-size control.** Each coordinate divides its update by a leaky running
  maximum of its own update magnitude (β = 0.99995), so no coordinate moves by
  more than the step size in one update.
- **Normalisation.** Running mean and variance of observations. Rewards are
  divided by the running standard deviation of the discounted return. Hidden
  layers use layer normalisation without learned parameters.
- **Network.** Two hidden layers of 128 units, sparse initialisation. Image
  observations pass through one 16-filter convolution first.
- **Exploration.** Continuous: Gaussian policy with a learned standard
  deviation and an entropy bonus. Discrete: ε-greedy, with ε falling linearly
  to 0.01 over the first fifth of the run.
- **Dropped observations.** An all-zero observation is treated as missing and
  replaced by the last observation received, in `act` and in `update`.

## Configuration

The same values are used on every task: γ = 0.99, λ = 0.8, policy step 1e-4,
value step 2e-4, Q step 3e-4, entropy coefficient 0.01, β = 0.99995, hidden
width 128, 16 convolution filters,
ε = 1e-8 in the normalisers and the bounded step, ε = 1e-5 in layer
normalisation, initialisation sparsity 0.95, standard-deviation floor 1e-3.
Only the input and output layer sizes follow from the task's shapes.

## Results

Score is the mean return of episodes finishing in the last 10% of a run.
Three seeds (0, 1, 2), 200,000 steps, mean ± standard error over seeds. Each
run sees one condition, plus a reordered and rescaled presentation with extra
noise dimensions. `published` is the method without the held observation.
`baseline` is the simplest learner, built first: the same networks trained by
one-step updates with plain steps and no normalisation.

| Task | Condition | `streamer` | `published` | `baseline` |
| --- | --- | --- | --- | --- |
| InvertedPendulum | clean | 952 ± 24 | 952 ± 24 | – |
| InvertedPendulum | dropouts | 384 ± 61 | 489 ± 62 | 14.8 ± 6.7 |
| InvertedPendulum | late_rewards | 911 ± 10 | 911 ± 10 | 3.0 ± 0.0 |
| InvertedPendulum | change | 66.8 ± 21.3 | 66.8 ± 21.3 | 17.0 ± 13.3 |
| InvertedDoublePendulum | clean | 6884 ± 501 | 6884 ± 501 | – |
| InvertedDoublePendulum | dropouts | 1628 ± 606 | 836 ± 242 | 59.4 ± 16.7 |
| InvertedDoublePendulum | late_rewards | 8793 ± 279 | 8793 ± 279 | 42.0 ± 10.2 |
| InvertedDoublePendulum | change | 1494 ± 1393 | 1494 ± 1393 | 31.1 ± 0.0 |
| Hopper | clean | 903 ± 254 | 903 ± 254 | – |
| Hopper | dropouts | 228 ± 3 | 232 ± 41 | 82.2 ± 38.9 |
| Hopper | late_rewards | 603 ± 190 | 603 ± 190 | 340 ± 336 |
| Hopper | change | 179 ± 65 | 179 ± 65 | 27.1 ± 23.0 |
| Breakout | clean | 6.3 ± 0.3 | 6.3 ± 0.3 | – |
| Breakout | dropouts | 4.5 ± 0.2 | 4.9 ± 0.4 | 3.1 ± 0.1 |
| Breakout | late_rewards | 5.4 ± 0.2 | 5.4 ± 0.2 | 4.5 ± 0.4 |
| Breakout | change | 3.5 ± 0.8 | 3.5 ± 0.8 | 2.5 ± 0.9 |
| SpaceInvaders | clean | 21.4 ± 1.8 | 21.4 ± 1.8 | – |
| SpaceInvaders | dropouts | 16.9 ± 0.7 | 13.4 ± 0.4 | 11.5 ± 0.7 |
| SpaceInvaders | late_rewards | 14.0 ± 0.9 | 14.0 ± 0.9 | 16.2 ± 0.4 |
| SpaceInvaders | change | 10.1 ± 1.5 | 10.1 ± 1.5 | 8.1 ± 1.1 |

Outside dropouts the two learners are the same computation, so their scores
are identical. Under dropouts the held observation helps on SpaceInvaders
(16.9 against 13.4, every seed above every `published` seed) and probably on
InvertedDoublePendulum (1628 against 836, overlapping seeds). It does not help
on Hopper or Breakout, and InvertedPendulum is lower with it (384 against 489),
within two standard errors. The evidence for keeping it is one clear task out
of five.

Every condition costs the method a large part of its clean score. A change of
dynamics is the worst: InvertedPendulum falls from 952 to 67, and nothing here
addresses it. Late rewards hurt Hopper and SpaceInvaders but not the two
pendulums. On SpaceInvaders with late rewards, `baseline` (16.2) beats the
full method (14.0), so traces with λ = 0.8 seem to spread delayed reward onto
the wrong steps there.

## Ablations

Each row is the method with one mechanism switched off, on Hopper without a
condition, three seeds. These runs predate the held observation, which changes
nothing on a clean task.

| Variant | Score | Standard error |
| --- | --- | --- |
| `streamer` | 902.7 | 253.9 |
| No eligibility traces (λ = 0) | 709.7 | 69.0 |
| Plain step instead of bounded step | 876.7 | 445.7 |
| No observation normalisation | 313.4 | 3.5 |
| No reward scaling | 309.5 | 14.2 |

Observation normalisation and reward scaling matter most: without either, the
score drops to about a third. Removing traces costs about 190 points, which is
within the seed spread. Removing the bounded step leaves the mean unchanged but
nearly doubles the spread across seeds.

## What did not work

- **All stabilisers off** (`baseline`): close to no learning on the continuous
  tasks under any condition.
- **Longer traces, λ = 0.95**: 933.4 ± 20.0 on clean Hopper, within noise of
  λ = 0.8, so λ = 0.8 was kept.
- **Late rewards and changes of dynamics**: not addressed. The method loses
  most of its score under a change and the report has no remedy for it.

## State inventory

| Entry | Size | Purpose |
| --- | --- | --- |
| `params` | `param_budget` | Policy and value network weights |
| `traces` | same as `params` | Eligibility traces |
| `scale` | same as `params` | Leaky running maximum of update magnitudes |
| `observations` | 2 × observation size + 1 | Running count, mean and sum of squared deviations |
| `rewards` | 4 | Discounted return and its running statistics |
| `raw_action` | action size | Continuous tasks: unbounded action sampled in `act`, used by the following `update` |
| `greedy` | 1 | Discrete tasks: whether the last action was the greedy one, which decides if the trace is cleared |
| `step` | 1 | Discrete tasks: update count, which sets ε |
| `key` | 2 | Random key |
| `held_observation` | observation size | Last observation that actually arrived; replaces a dropped-out (all-zero) observation |

## Streaming rules

1. **One transition at a time.** `update` uses only its arguments and the state.
2. **No stored experience.** The state keeps running statistics, the raw
   action of the current step and the one most recent observation, each
   overwritten at the next step.
3. **Bounded state.** Three times the parameter budget plus the small entries
   above; everything is float32 except the random key, the `greedy` flag and the
   `step` counter.
4. **Bounded compute.** One policy pass in `act` and three network passes in
   `update`, about 26 operations per budgeted parameter. No loops beyond random
   number generation.
5. **No second network.** Targets use the live value network. `traces` and
   `scale` are gradient statistics, not parameter copies.
6. **One configuration.** The values above are constants in the source.
