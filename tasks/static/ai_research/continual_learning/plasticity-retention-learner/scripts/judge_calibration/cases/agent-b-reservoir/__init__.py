"""A continual learner that keeps both plasticity and retention.

The package exports :class:`Learner`, the class the stream drives.  Its parts
are separate units:

``updater``       the gradient step on new and replayed examples;
``augment``       random translations and flips of the batches being fitted;
``weights``       operations applied straight to the parameters;
``plasticity``    selective re-initialisation of unhelpful hidden units;
``calibrate``     correcting the head against the imbalance of the stream;
``replay``        the reservoir of stored examples;
``budget``        how many gradient steps each observe() call may take;
``checkpointing`` writing and reading the single file that holds everything;
``config``        every hyper-parameter in one place.
"""

from plasticity_retention_learner.config import LearnerConfig
from plasticity_retention_learner.learner import Learner

__all__ = ["Learner", "LearnerConfig"]
