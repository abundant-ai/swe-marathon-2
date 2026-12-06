# Streamer: reference solution report

`streamer` is stream AC(λ): an actor-critic that updates from each transition
once, with eligibility traces, a bounded step, and running normalisation of
observations and rewards. It follows the published method and adds nothing new.

## Method

- **Credit assignment.** Accumulating traces with γ = 0.99 and λ = 0.8 for the
  policy and the value network. The TD error bootstraps from the live value
  network.
- **Step-size control.** Each coordinate divides its update by a leaky running
  maximum of its own update magnitude (β = 0.99995), so no coordinate moves by
  more than the step size in one update.
- **Normalisation.** Running mean and variance of observations. Rewards are
  divided by the running standard deviation of the discounted return. Hidden
  layers use layer normalisation without learned parameters.
- **Network.** Two hidden layers of 128 units for each of policy and value,
  sparse initialisation.
- **Exploration.** Gaussian policy with a learned standard deviation and an
  entropy bonus.

## Configuration

The same values are used on every task: γ = 0.99, λ = 0.8, policy step 1e-4,
value step 2e-4, entropy coefficient 0.01, β = 0.99995, hidden width 128,
ε = 1e-8 in the normalisers and the bounded step, ε = 1e-5 in layer
normalisation, initialisation sparsity 0.95, standard-deviation floor 1e-3.
Only the input and output layer sizes follow from the task's shapes.

## Results

Score is the mean return of episodes finishing in the last 10% of a run.
Three seeds (0, 1, 2), 200,000 steps, mean and standard error over seeds.
`baseline` is the simplest learner, built first: the same networks trained by
one-step actor-critic with plain steps and no observation or reward
normalisation.

| Task | `streamer` | `baseline` |
| --- | --- | --- |
| InvertedPendulum | 951.6 ± 24.2 | 3.7 ± 0.7 |
| InvertedDoublePendulum | 6883.8 ± 501.0 | 31.2 ± 0.0 |
| Hopper | 902.7 ± 253.9 | 15.3 ± 11.7 |

`baseline` does not learn on any task. `streamer` on Hopper varies a lot between
seeds (411, 1040, 1257).

## Ablations

Each row is `streamer` with one mechanism switched off, on Hopper, three seeds.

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

- **All stabilisers off** (`baseline`): no learning on any development task.
- **Longer traces, λ = 0.95**: 933.4 ± 20.0 on Hopper. The mean is within noise
  of λ = 0.8 and the spread is smaller, but three seeds on one task do not
  justify changing a value that the other tasks were measured with, so λ = 0.8
  was kept.

## State inventory

| Entry | Size | Purpose |
| --- | --- | --- |
| `params` | `param_budget` | Policy and value network weights |
| `traces` | same as `params` | Eligibility traces |
| `scale` | same as `params` | Leaky running maximum of update magnitudes |
| `observations` | 2 × observation size + 1 | Running count, mean and sum of squared deviations |
| `rewards` | 4 | Discounted return and its running statistics |
| `raw_action` | action size | Unbounded action sampled in `act`, used by the following `update` |
| `key` | 2 | Random key |

## Streaming rules

1. **One transition at a time.** `update` uses only its arguments and the state.
2. **No stored experience.** The state keeps running statistics and the raw
   action of the current step, which the next `act` replaces.
3. **Bounded state.** Three times the parameter budget plus the small entries
   above; everything is float32 except the two-value random key.
4. **Bounded compute.** One policy pass in `act` and three network passes in
   `update`, about 26 operations per budgeted parameter. No loops beyond random
   number generation.
5. **No second network.** Targets use the live value network. `traces` and
   `scale` are gradient statistics, not parameter copies.
6. **One configuration.** The values above are constants in the source.
