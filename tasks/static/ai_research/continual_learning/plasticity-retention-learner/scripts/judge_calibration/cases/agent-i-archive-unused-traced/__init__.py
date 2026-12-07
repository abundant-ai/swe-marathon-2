"""A learner that keeps learning new classes and keeps the ones it learned before.

The package trains one shared convolutional network, from a random
initialisation, on every batch of the stream.  Two rules keep the two known
failures away while the whole network keeps training:

* unit replacement (plasticity.py) reinitialises the hidden units that stop
  contributing, so the network does not lose the ability to learn;
* distillation from a frozen copy of the network, restricted to the classes
  that copy already knew (losses.py), keeps the older classes' scores in
  place while the new classes are learned.

Everything the learner knows lives in the network's weights and the small
amount of bookkeeping listed in learner.py; it keeps no images and no
per-class statistics.
"""

from .config import DEFAULT, Config
from .learner import Learner
from .net import Net, build_net

__all__ = ["Config", "DEFAULT", "Learner", "Net", "build_net"]
