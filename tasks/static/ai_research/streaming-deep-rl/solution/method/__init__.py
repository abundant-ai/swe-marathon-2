"""Q(lambda)-FSD as an external usrl method.

Importing this package registers everything ``method.yaml`` refers to by name:

* ``stages.py``         the FSD step-size stage and the ``fsd`` operator preset
* ``network.py``        LayerNorm forward pass and per-row sparse initialisation
* ``normalization.py``  running observation normalisation and reward scaling
* ``agent.py``          the ``q_lambda_fsd`` agent, which puts them together
"""

from . import agent, stages  # noqa: F401  (imported for their registrations)
