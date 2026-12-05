"""credit_lab: finite environments, exact solvers, and reference learners.

The library supports research on off-policy multi-step value learning with
linear function approximation. Every environment is a finite MDP whose tables
are exposed, so exact action values, the best linear fit, and optimal returns
can be computed for any instance.

Main entry points:

- ``credit_lab.types``: ``Episode``, ``EnvSpec``, ``Learner``.
- ``credit_lab.envs``: instance builders for each family, and
  ``public_instances()``.
- ``credit_lab.exact``: exact Q^pi, Q*, the behavior occupancy, the best
  linear fit, and excess error.
- ``credit_lab.sampling``: episode generation.
- ``credit_lab.runner``: run a learner on an instance and record its curve.
- ``credit_lab.references``: reference learners behind the same interface.
"""

__version__ = "0.1.0"
