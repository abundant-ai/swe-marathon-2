"""streamer: a streaming deep reinforcement learning learner.

``make_learner`` returns the three pure JAX functions the runner exports.  The
package is deliberately split into one module per mechanism so that each can be
replaced and measured on its own:

``normalize``  running observation and reward statistics
``network``    the trunks and dense heads
``traces``     eligibility traces
``stepsize``   step-size control
``policy``     the continuous action parameterisation
``explore``    discrete exploration
``agent``      the three functions, wiring the mechanisms together
``config``     the single hyperparameter configuration
"""

from __future__ import annotations

from .agent import make_learner

__all__ = ["make_learner"]
