# Streaming Q(λ) with a per-weight step size inside the trace

## Method

The method is Watkins Q(λ) with the FSD step size of Elelimy and White (arXiv
2611.29178, Algorithm 5), on the network and input processing of the stream-x recipe
(arXiv 2410.14606). It sees each transition once, updates from it and discards it.

- **Step size inside the trace.** An exponential average `m` of the squared gradient of
  q(S, A) gives a per-weight scale `1 / sqrt(m_hat + eps)`. The gradient is scaled
  before it enters the eligibility trace, so the trace accumulates scaled gradients and
  the update is `w <- w + lr * delta * z`. This is the `rms` stage in
  `method/stages.py`, selected by the operator preset `fsd`.
- **Network.** Convolution, one hidden layer and a linear head with LayerNorm before
  each leaky ReLU, and 90% of each unit's incoming weights set to zero at
  initialisation (`method/network.py`).
- **Inputs.** Observations are normalised by running statistics. Rewards are divided by
  the running standard deviation of a discounted reward sum
  (`method/normalization.py`).
- **Exploration.** ε-greedy, with ε falling from 1.0 to 0.01 over the first 20% of the
  run. The trace is cleared before the gradient of an exploratory action is added.

## Results

Mean return of the episodes that end in the last tenth of the run, averaged over 12
seeds, ± one standard error. Every run is 1,000,000 steps with the configuration below.
`experiments/run_final.sh` reproduces the table.

| Game | Final return | Seeds |
| --- | ---: | ---: |
| Asterix | 20.59 ± 2.01 | 12 |
| Breakout | 9.05 ± 0.66 | 12 |
| Freeway | 46.90 ± 1.32 | 12 |
| Seaquest | 13.51 ± 1.54 | 12 |
| SpaceInvaders | 95.21 ± 2.34 | 12 |

## What each part contributes

Measured with the same protocol, by replacing one part at a time.

| Variant | Asterix | Breakout | Freeway | Seaquest | SpaceInvaders |
| --- | ---: | ---: | ---: | ---: | ---: |
| This method | 20.59 | 9.05 | 46.90 | 13.51 | 95.21 |
| Same network and inputs, ObGD step size in place of FSD | 2.14 | 9.20 | 22.22 | 0.40 | 26.39 |
| Plain network, no input processing, SGD (textbook Q(λ)) | 0.49 | 2.27 | 12.40 | 0.51 | 9.24 |

The step size accounts for most of the gain on four games. On Breakout the two step
sizes are level, and Breakout is where the method is furthest from a replay learner.

## What did not work

- An actor-critic with the same step size was better on Breakout (16.89) and Asterix
  (26.05) but poor on Freeway (21.82), so it is not the method delivered.
- Gradient-corrected Q(λ) (QRC) with the same step size was worse on Space Invaders
  (71.14) and no better on Breakout (8.36).

## State inventory

Every entry is per seed.

| Key | Content |
| --- | --- |
| `q` | Network parameters. |
| `q_opt` | Operator state: the eligibility trace, a step counter, and the average of the squared gradient. |
| `t` | Number of actions drawn, for the ε schedule. |
| `last_nongreedy` | Whether the last action was exploratory. |
| `obs_norm` | Running mean, sum of squared deviations and count of the observations. |
| `rew_scale` | Running statistics of a discounted reward sum, and that sum. |

No entry holds an earlier observation, action or reward, and none is a copy of the
parameters.

## Configuration

One configuration for every game, as in `method/method.yaml`.

```yaml
agent: q_lambda_fsd
gamma: 0.99
lamda: 0.8
act_first: false
trace_cut: before
optimizer: fsd
optimizer_kwargs: {lr: 1.0e-4, inner: {beta: 0.999, eps: 1.0e-8}}
sparsity: 0.9
epsilon_start: 1.0
epsilon_end: 0.01
exploration_fraction: 0.2
bootstrap_on_truncation: true
arch: minatar_cnn
hidden: [128]
total_steps: 1000000
```
