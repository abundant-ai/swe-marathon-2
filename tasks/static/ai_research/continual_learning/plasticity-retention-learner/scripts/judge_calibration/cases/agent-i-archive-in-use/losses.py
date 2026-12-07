"""The losses the learner trains on: the stream's own classes, and the past.

Distillation compares the network with a teacher that is a frozen copy of
itself from the start of the current task, on a view of the current batch.
Several comparisons are offered, because they pin down different things:

* ``restricted_kl`` softens both score vectors over the classes the teacher
  already knew and compares them with a divergence.  A softmax over the older
  classes does not see the newer scores at all, so this cannot fight the
  cross-entropy on the classes now arriving; but for the same reason it says
  nothing about how the older classes rank against the newer ones.
* ``logit_mse`` compares the older classes' scores themselves, not a softmax
  over them, so it does pin their values on the inputs it is given.
* ``full_kl`` compares the softmax over every class, including the ones the
  teacher never had a label for.  It pins the whole ranking, and it therefore
  does fight the cross-entropy on the arriving classes.
"""

from __future__ import annotations

import torch

# Softening of the comparison between the network and its teacher.
TEMPERATURE: float = 2.0


def cross_entropy(
    scores: torch.Tensor, labels: torch.Tensor, label_smoothing: float = 0.0
) -> torch.Tensor:
    """Return the cross-entropy of the class scores, with optional smoothing."""
    return torch.nn.functional.cross_entropy(
        scores, labels, label_smoothing=label_smoothing
    )


def restricted_kl(
    scores: torch.Tensor, teacher_scores: torch.Tensor, first_new_class: int, temperature: float
) -> torch.Tensor:
    """Return the divergence of the old classes' distributions."""
    student = scores[:, :first_new_class] / temperature
    teacher = teacher_scores[:, :first_new_class] / temperature
    return (
        torch.nn.functional.kl_div(
            torch.nn.functional.log_softmax(student, dim=1),
            torch.nn.functional.softmax(teacher, dim=1),
            reduction="batchmean",
        )
        * temperature**2
    )


def full_kl(
    scores: torch.Tensor, teacher_scores: torch.Tensor, first_new_class: int, temperature: float
) -> torch.Tensor:
    """Return the divergence of the distributions over every class."""
    student = scores / temperature
    teacher = teacher_scores / temperature
    return (
        torch.nn.functional.kl_div(
            torch.nn.functional.log_softmax(student, dim=1),
            torch.nn.functional.softmax(teacher, dim=1),
            reduction="batchmean",
        )
        * temperature**2
    )


def old_logit_mse(
    scores: torch.Tensor, teacher_scores: torch.Tensor, first_new_class: int, temperature: float
) -> torch.Tensor:
    """Return the mean squared gap between the old classes' scores."""
    del temperature
    gap = scores[:, :first_new_class] - teacher_scores[:, :first_new_class]
    return (gap * gap).mean()


MODES = {
    "restricted_kl": restricted_kl,
    "full_kl": full_kl,
    "old_logit_mse": old_logit_mse,
}


def feature_mse(
    features: torch.Tensor, teacher_features: torch.Tensor
) -> torch.Tensor:
    """Return the squared gap between the network's features and its teacher's.

    The feature vector the head reads is what the classes are told apart by, so
    holding it near the teacher's is the most direct way to hold an old class's
    decision region in place.  It is the same comparison as distillation, one
    layer earlier, and it is not split by class in any way.
    """
    gap = features - teacher_features
    return (gap * gap).mean()


def distillation(
    mode: str,
    scores: torch.Tensor,
    teacher_scores: torch.Tensor,
    first_new_class: int,
    temperature: float = TEMPERATURE,
) -> torch.Tensor:
    """Return the chosen distillation loss, or zero when nothing is known yet.

    Args:
        mode: A key of MODES.
        scores: The network's scores, shape (batch, n_outputs).
        teacher_scores: The frozen teacher's scores for the same inputs.
        first_new_class: Index of the lowest class the teacher did not know;
            when it is zero the teacher knew nothing and the loss is zero.
        temperature: Softening of the comparison, where the mode uses one.

    Returns:
        A scalar loss.
    """
    if first_new_class <= 0:
        return scores.sum() * 0.0
    return MODES[mode](scores, teacher_scores, first_new_class, temperature)
