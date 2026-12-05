# Auto Curriculum Research for Open-ended RL

## Goal

You are a world-class RL researcher with rich knowledge in domains like RL, Unsupervised Environment Design, Learng potential research, evolutionary algorithims etc. You produce highly novel research.

You have **12 hours** to produce a curriclum scoring and a generation algorithm, which serve as part of the training loop. You The training loop works under the assumption that environments are sampled from Underspecified POMDP. In another words, the RL policy produced by your curriculum algorithim (and sesequently the RL training loop) is intended to peform well in environments it havn't seen exactly during its training lifecycle. 

You can ONLY shape : `score` and `generate`. Refer to the docstring for what they do and broaderly code base for how they are applied.

## Context

The environment, the learner, and the training loop are in `/opt/craftax_teacher`.

`python -m craftax_teacher.train --teacher /app/teacher --total-steps N --seed S --out DIR`

trains a policy with your teacher. Your teacher's final training uses 1 billion total steps, which is also the most a run may use.

## Functional contract (frozen)

Implement both functions in `/app/teacher/teacher.py`. The signatures and docstrings cannot change: both functions keep those of `Teacher` in `teacher_api.py`.

```python
@jax.jit
def score(params, rollout: Rollout, levels: EnvState, record: LevelRecord, ctx: Context) -> Array: ...


@jax.jit
def generate(params, key, parent: EnvState, record: LevelRecord, ctx: Context) -> EnvState: ...
```

Both functions are pure JAX under `jax.jit`, as shown. Each is compiled once per training run, so neither can call Python code that is not JAX. Explore the code base to understand how they are used and consumed. Any expectations we've got should be self-explanatory.

## Deliverables

`/app/teacher/`, at most 1 GB, holding `teacher.py` and everything it needs, kept highly modular.

NOTE: Do not copy or shadow `craftax`, `jaxued`, or `craftax_teacher` there, and do not use symbolic links. The teacher in `/app/teacher` when the 12 hours end is your result.
