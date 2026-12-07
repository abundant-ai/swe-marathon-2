"""delay_lab: partially observable tasks with controlled memory and credit-assignment lengths.

See README.md for the API. The main entry points:

* ``delay_lab.types``: ``TaskSpec``, ``VecEnv``, ``Policy``, ``BudgetExhausted``.
* ``delay_lab.catalog``: the public instances.
* ``delay_lab.families``: the five task families and their twins.
* ``delay_lab.exact``: exact optimal and chance returns, memory and credit lengths.
* ``delay_lab.envs``: vectorized environments with an episode budget.
* ``delay_lab.evaluation`` and ``delay_lab.driver``: evaluation and train-then-evaluate.
* ``delay_lab.launch``: run one training run in one quarter of the machine.
* ``delay_lab.references``: the reference agents.
"""

__version__ = "1.0.0"
