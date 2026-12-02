"""Load balancing for class-incremental CIFAR-100: firing-rate control of every ReLU.

A re-implementation of the method of

    Jan Robine, Marc Hoeftmann, Stefan Harmeling. "Load Balancing Neurons:
    Firing-Rate Control Sustains Plasticity in Continual Learning."
    arXiv:2611.32691. Licensed under CC BY 4.0
    (https://creativecommons.org/licenses/by/4.0/).

The paper releases no code. Everything here is written from its text:
Section 4 (Eq. 6 and 7), Algorithm 1, Appendix C and Table 2. Changes from the
paper: the per-channel shifts are kept outside the network during training and
folded into the batch-norm shifts whenever weights leave the process, the
mini-batch is 90 images instead of 128, and training runs in float32 without
``torch.compile``.

Modules, one mechanism each:

* ``config``      every hyperparameter, in one frozen dataclass
* ``sites``       the 17 places where a ReLU follows a batch norm
* ``controller``  the firing-rate controller (Algorithm 1)
* ``forward``     the training-time forward pass with the shifts applied
* ``folding``     moving the shifts into and out of the batch-norm shifts
* ``optimizer``   SGD with the L2 penalty on weights only
* ``schedule``    the step-size schedule of an increment
* ``checkpoint``  the best-validated state of an increment
* ``learner``     the wiring of the above into the harness's ``Learner`` calls
* ``variants``    factories: the delivered learner and its ablations
"""

from learner.config import LoadBalancingConfig
from learner.learner import LoadBalancedLearner
from learner.variants import l2_on_everything, make_learner, unbalanced, wide_band

__all__ = [
    "LoadBalancedLearner",
    "LoadBalancingConfig",
    "l2_on_everything",
    "make_learner",
    "unbalanced",
    "wide_band",
]
