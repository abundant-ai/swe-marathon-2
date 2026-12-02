"""Continual backpropagation for class-incremental CIFAR-100.

The method of Dohare et al., "Loss of plasticity in deep continual learning"
(Nature, 2024): the base deep-learning system plus selective reinitialisation
of the least useful mature units. The harness supplies both the base system
and the unit replacement, adapted from the authors' code
(https://github.com/shibhansh/loss-of-plasticity, MIT License, copyright 2024
Shibhansh Dohare). This package states the paper's settings and builds the
harness's learner with them; it adds no mechanism of its own.

Modules, one concern each:

* ``settings``  the three hyperparameters of unit replacement, as in the paper
* ``factory``   the mapping of those settings onto the harness's learner
"""

from .factory import make_learner, sgd_config
from .settings import PAPER_SETTINGS, ReplacementSettings

__all__ = ["PAPER_SETTINGS", "ReplacementSettings", "make_learner", "sgd_config"]
