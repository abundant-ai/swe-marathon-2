"""A continual learner that keeps new classes learnable and old classes classified.

The learner keeps no examples. It holds a convolutional trunk that is trained
during the stream's long first task and then held still, one classifier row per
class that is fitted only while that class is arriving, and a running mean
feature per class. Classes compete at prediction through scores.blend. See
learner.Learner, and REPORT.md for why each part is there.
"""

from plasticity_retention_learner.config import LearnerConfig
from plasticity_retention_learner.learner import Learner

__all__ = ["Learner", "LearnerConfig"]
