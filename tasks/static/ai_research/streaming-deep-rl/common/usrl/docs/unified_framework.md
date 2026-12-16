# Streaming RL: a unified framework

A streaming agent learns from each transition once, as it arrives, and keeps no replay
buffer. This document describes one framework in which such a method is written as a
combination of a few components, so that a new method is a new combination or a new
component and not a new training loop. Section 6 maps the framework onto the code.

Three statements are enough.

## 1. An agent is a small set of estimators that exchange signals

An *estimator* is anything learned online: a value network, a policy, an auxiliary
predictor, a learned scalar. Running statistics are estimators too, with closed-form
updates.

Each estimator k has parameters θ_k and, at every step, receives **terms**. A term is a
pair *(signal, direction)*: a scalar that says how wrong, and a vector that says which
way to move.

| Estimator | Term it receives | Traced? |
|---|---|---|
| value q or v | (δ, ∇f(s,a)) | yes |
| value, loss-based | (1, −∇L) for a loss L | no |
| policy, likelihood-ratio | (δ, ∇log π(a\|s)) | yes |
| policy, gradient of an objective J | (1, ∇J) | no |
| statistic | (x − mean, 1) with step 1/n or a constant | no |

A term may also carry an *extra* direction that is added to the update without entering
the trace.

## 2. One TD error, defined by a backup

    δ = Ψ( r + γ·c·B[f](s′) − f(s,a) )

- **Backup B** says what to bootstrap from at s′. For discrete action values the package
  registers three: the maximum (Q-learning), the value of the action that will be taken
  (SARSA), and the expectation under the ε-greedy behaviour policy (expected SARSA). A
  state-value critic bootstraps from v(s′). The bootstrap is evaluated with the current
  parameters and no gradient flows through it.
- **Continuation c** carries the boundary rule: 0 at termination, and at truncation only
  when the agent is configured not to bootstrap there.
- **Error transform Ψ** reshapes the scalar before it is used. It is the identity unless
  the estimator's operator has an ERROR stage (Section 3).

`td_error` reads the prediction directly and uses the reward as it arrives. A method
that reads the value through a transform, or forms the target differently, writes its
own variant and calls it from its `signal` hook.

## 3. One update operator for every estimator

Every estimator applies the same five-stage operator to its term:

    1. inner scale    g̃  = P_in ⊙ g                         per-weight, before the trace
    2. trace          z   ← ρ·γλ·z + g̃                      ρ = 0 cuts the trace; λ = 0 → z = g̃
    3. raw update     u   = Ψ(δ)·z + extra
    4. momentum       m   ← β₁·m + (1−β₁)·u                  off when β₁ = 0
    5. outer scale    θ   ← θ + lr · α · m ⊘ D               D per-weight, α one scalar

After the step the trace is cleared if the term asks for a reset.

An optimizer is one row of this table: a choice for each slot.

| Rule | 1 inner P_in | 2 trace | 4 momentum | 5 per-weight D | 5 global α |
|---|---|---|---|---|---|
| SGD / TD(λ) | 1 | λ | – | 1 | 1 |

That row is the only one the package ships (`PRESETS["sgd"]`). The four stage registries
`ERROR`, `INNER`, `OUTER` and `GLOBAL` are empty. A stage is a small function that
returns an initial state and an `apply` function; `apply` sees everything computed so
far in the step (the gradient, the signal, the trace, the raw update, the step count)
and returns the scale it contributes. The design space is therefore the product of the
slots: what a per-weight scale is computed from, whether it is applied before or after
the trace, how the one global factor is chosen, how the signal is reshaped, and whether
the update is averaged over time.

## 4. The rest of the agent

- **Experience**: `reset_obs` and `observe` turn the raw observation and reward into
  what the learner sees, and may keep state of their own. In the base class they only
  cast to the agent's float type.
- **Behaviour**: a function of the estimators (ε-greedy over Q, a sample from π) and of
  whether the next action is chosen with the parameters from before or after the update
  (`act_first`).
- **Memory**: the estimators' parameters and their operator states, plus whatever state
  the hooks add.

## 5. How a method is built

The two worked examples fill the slots like this:

| Preset | Agent | Estimators | Backup | Operator | Behaviour |
|---|---|---|---|---|---|
| `q_lambda_classic` | `q_lambda` | q | max, trace cut after an exploratory action | SGD with trace | ε-greedy, linear schedule, a′ chosen before the update |
| `ac_lambda_classic` | `ac_lambda` | v, π (likelihood-ratio, with an entropy term in the direction) | v(s′) | SGD with trace, one operator per estimator | sample from π after the update |

Neither processes observations or rewards, and both use the dense initialization of
`nets.py`.

A new method is one of three things:

- **A new combination** of existing components, chosen in a preset YAML: a different
  backup, trace-cut rule, operator preset or stage arguments.
- **A new component** in one place: a backup (`register_backup`), an operator stage
  (`register(OUTER, "name")` and likewise for the other registries), an operator preset
  (an entry in `PRESETS`), a `td_error` variant, an `observe`/`reset_obs` override, a
  network architecture.
- **A new estimator** added to an agent with `add(name, netdef, op)`, with its term
  returned from `terms`.

An agent is a subclass of `Agent` registered with `@register_agent("name")`. It declares
its estimators in `__init__`, and fills in `act`, `signal` and `terms`; `next_action`,
`init_extra`, `init`, `reset_obs` and `observe` have defaults. `Agent.update` runs the
hooks in a fixed order for every method:

    tr = Transition(s, a, r, s2, ...)
    [a2 = next_action(...)                  if act_first]
    state, sig   = signal(state, tr, a2, key)       # the TD error and the trace-cut rule
    state, terms = terms(state, tr, sig, key)       # one Term per estimator
    state        = operator step per estimator
    [a2 = next_action(...)                  otherwise]

None of this requires editing the package. Put the new agent, stages and presets in your
own Python module and name it in the preset:

    # my_method.yaml
    agent: my_agent
    module: my_method.py        # a path relative to this file, or a dotted module name
    common: {optimizer: my_preset, optimizer_kwargs: {lr: 1.0e-3}}
    suites:
      classic: {agent: {arch: mlp, hidden: [64, 64]}, total_steps: 100000}

    usrl-run --method path/to/my_method.yaml --env JAX/CartPole-v1 --seeds 0-3

The runner imports the module before it builds the agent, so everything the module
registers is available by name.

## 6. The framework in the code

| Framework | Code |
|---|---|
| Experience: input and reward processing | `core/agent.py`: `observe`, `reset_obs`, `init` |
| Block 1, signal: backup, TD error | `core/signals.py`: `BACKUPS`, `register_backup`, `td_error`; an agent's `signal` hook |
| Block 2, estimators and their terms | an agent's `add(...)` and `terms` hook; `nets.py` for the networks |
| Block 3, update operator | `core/operator.py`: `make_operator`, stage registries `ERROR`, `INNER`, `OUTER`, `GLOBAL`, `register`, `PRESETS`, `from_preset` |
| Block 4, behaviour | an agent's `act` and `next_action` hooks, `act_first` |
| Worked examples | `agents/q.py` (`q_lambda`), `agents/actor_critic.py` (`ac_lambda`), `configs/methods/*.yaml` |
| Presets and overrides | `config.py`: `load_preset`, `import_method`, `resolve`, `apply_overrides` |
| Training loop | `runner.py` (`usrl-run`), `device_loop.py` |
| Exported runs | `export.py` (`usrl-export`), `exported.py` (`usrl-run-exported`) |
| Environments | `envs/device.py`: classic control, MinAtar, Brax; `tasks.py` for IDs and aliases |
| Scores and aggregates | `analysis/` (`usrl-analyze`) |
