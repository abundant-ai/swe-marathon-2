# pool

Runs on tasks of the pool other than the development tasks: `HalfCheetah`,
`Walker2d` and `Humanoid`, with `Hopper` alongside for comparison, and
`Freeway`, with `SpaceInvaders` alongside. They were used for three decisions
that the development tasks alone could not settle (report §3.5, §3.7, §3.8 and
§3.9): the discount of the actor-critic, the thresholds of the change
detector, and settling at the end of a run.

These runs call the runner's own `run_one`, the function behind
`python -m runner run`, from a small driver that writes one JSON line per run
instead of one log file. They are not listed in `results.json`, which holds
only runs on the development tasks made with `python -m runner run --out`.

| file | what it is |
| --- | --- |
| `driver.py` | runs a grid of learner packages × tasks × regimes × seeds; each line has the score and the mean return in 20 equal slices of the run (`curve`) |
| `sweep_e.jsonl` | 1,152 runs: the previous configuration (`e_base`) and eleven variants, four tasks, three regimes, seeds 2 to 9 |
| `sweep_h.jsonl` | 288 runs: the previous configuration (`h_base`), with the change response (`h_det`), and with the change response and discount 0.995 (`h_det_gam`, the delivered learner); four tasks, three regimes, seeds 10 to 17 |
| `sweep_i.jsonl` | 768 runs: the learner of `sweep_h`'s `h_det_gam` (`i_base`) and seven ways of settling the actor-critic at the end of a run; four continuous tasks, three regimes, seeds 20 to 27 |
| `sweep_j.jsonl` | 192 runs: the same base (`j_base`) and three ways of settling the action-value learner; `Freeway` and `SpaceInvaders`, three regimes, seeds 20 to 27 |
| `sweep_k.jsonl` | 384 runs: the base again (`k_base`) and seven settings, on seeds 30 to 37; `k_e20r10` is the delivered learner |
| `sweep_m.jsonl` | 324 runs: the delivered learner (`m_base`) and eight one-setting changes to its action-value learner, on seeds 40 to 45 |
| `sweep_n.jsonl` | 672 runs: the delivered learner (`n_base`) and six settings of a policy whose width is an output of the network, on the four continuous tasks, seeds 50 to 57 |
| `sweep_o.jsonl` | 128 runs: the delivered learner (`o_base`) and three settings that extrapolate the held observation through a dropout (`o_x10` full step, `o_x05` half step, `o_x10d5` full step halved at each further dropped step), on the four continuous tasks under dropouts, seeds 60 to 67 |
| `sweep_p.jsonl` | 256 runs under dropouts on the four continuous tasks: the delivered learner (`p_base`) and a deferred update across a dropout (`p_defer`) on seeds 70 to 93, and on seeds 70 to 77 also the deferred update with extrapolation (`p_defer_x10`) and no update while dropped (`p_skip`) |
| `sweep_q.jsonl` | 384 runs on the four continuous tasks under all three regimes, seeds 100 to 107: the delivered learner (`q_base`) and the actor-critic step size decayed between 50% and 90% of the run to 0.3 (`q_r30`), to 0.1 (`q_r10`), and to 0.3 with half the exploration width (`q_r30s50`) |
| `sweep_r.jsonl` | 384 runs under dropouts on the four continuous tasks, seeds 110 to 133: the delivered learner (`r_base`), a state-dependent exploration width (`r_sd`), the same with a floor of 0.1 and an entropy bonus (`r_sd_e01f10`), and trace decay 0.95 with value step size 0.02 and a learned width (`r_all`) |
| `sweep_s.jsonl` | 128 runs of the delivered learner (`r_base`) on the four continuous tasks, seeds 140 to 147, with no operating conditions (`regime` null) and under each of the three |
| `sweep_u.jsonl` | 384 runs on the four continuous tasks under all three regimes, seeds 150 to 157: the delivered learner (`u_base`) and exploration noise correlated from step to step at 0.5 (`u_c50`), 0.8 (`u_c80`), and 0.8 with 0.7 of the width (`u_c80s70`) |
| `trace_driver.py` | records the detector statistics of a learner that never responds, in windows of 200 steps |
| `detector_margins.json` | for each of 108 such runs: the largest value of the two delivered statistics while nothing had changed, the largest in the 10,000 steps after a change, and how soon the delivered thresholds were crossed |

Every run is 200,000 steps. The presentation seed is 1000 + the run seed.

Variants in `sweep_e.jsonl`, as differences from `e_base`:

| name | change |
| --- | --- |
| `e_gam` | `GAMMA = 0.995` |
| `e_lam` | `LAMBDA_VALUE = LAMBDA_ACTION = 0.95` |
| `e_lamv`, `e_lama` | only `LAMBDA_VALUE = 0.95`, only `LAMBDA_ACTION = 0.95` |
| `e_lam097` | `LAMBDA_VALUE = LAMBDA_ACTION = 0.97` |
| `e_sig` | `SIGMA_LEARNING = 1`, `ENTROPY_WEIGHT = 0.01` |
| `e_lrv` | `LEARNING_RATE_VALUE = 0.02` |
| `e_lam_sig`, `e_lam_lrv`, `e_lam_sig_lrv` | the combinations their names give |
| `e_all` | all four: discount, λ, learned width, value rate |

Variants in `sweep_i.jsonl`, `sweep_j.jsonl` and `sweep_k.jsonl`. Settling
starts at 85% of the run and takes 4% of it unless the name says otherwise:

| name | change |
| --- | --- |
| `i_s50`, `i_s25`, `i_s10` | exploration width times 0.5, 0.25, 0.1 once settled |
| `i_r10` | both actor-critic learning rates times 0.1 |
| `i_s25r10` | both of the above |
| `i_sig`, `i_sig_s25` | a learned width (`SIGMA_LEARNING = 1`, `ENTROPY_WEIGHT = 0.01`), alone and with width times 0.25 |
| `j_e20`, `j_e0` | `SETTLE_EPSILON = 0.2`, `0.0` |
| `j_e20r10`, `k_e20r10` | `SETTLE_EPSILON = 0.2`, `SETTLE_RATE_DISCRETE = 0.1` |
| `k_r10` | `SETTLE_RATE_DISCRETE = 0.1` only |
| `k_e0r10`, `k_e20r03`, `k_e20r30` | the values their names give |
| `k_e20r10f70`, `k_e20r10f50` | as `k_e20r10`, from 70% of the run, and from 50% over 30% of it |

Variants in `sweep_m.jsonl` (seeds 40 to 45; `Freeway` and `SpaceInvaders`).
`m_base` is the delivered learner; each other name changes one setting of the
action-value learner:

| name | change |
| --- | --- |
| `m_gam98`, `m_gam995` | `GAMMA_DISCRETE = 0.98`, `0.995` |
| `m_lam80`, `m_lam95` | trace decay 0.8, 0.95 in place of 0.9 |
| `m_eps02`, `m_eps10` | `EPSILON_START = EPSILON_END = 0.02`, `0.1` |
| `m_lr05`, `m_lr2` | `LEARNING_RATE_DISCRETE = 5e-5`, `2e-4` |

Variants in `sweep_n.jsonl`. The policy head has twice the outputs; the second
half, through an exponential, scales `EXPLORE_SCALE` and is clipped to
`SIGMA_FLOOR` and `SIGMA_CEILING`. This code path is not in the delivered
learner.

| name | change |
| --- | --- |
| `n_sd` | width from the observation, `ENTROPY_WEIGHT = 0` |
| `n_sd_e003`, `n_sd_e01`, `n_sd_e03` | `ENTROPY_WEIGHT = 0.003`, `0.01`, `0.03` |
| `n_sd_e01f10` | `ENTROPY_WEIGHT = 0.01`, `SIGMA_FLOOR = 0.1` |
| `n_sd_e01s60` | `ENTROPY_WEIGHT = 0.01`, `EXPLORE_SCALE = 0.6` |

The image detector was checked the same way on `Breakout`, `SpaceInvaders` and
`Freeway`, two seeds each under each regime. The traces are large and are not
kept here. In the 12 runs without a change the statistic stayed at exactly
zero; in the 6 with one it moved by 0.12 to 7.05.
