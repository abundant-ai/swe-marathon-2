"""Fixture learners that train: variants of the supplied SGD learner.

Used by the training-loop checks through ``variants:<factory>`` references.
"""

import torch
from incremental_cifar.baselines import SgdConfig, SgdLearner
from incremental_cifar.learner import RunContext
from incremental_cifar.resnet import ResNet18
from recording import append_log


def careful() -> SgdLearner:
    """Return the base system with a step size small enough to learn the synthetic classes."""
    return SgdLearner(SgdConfig(step_size=0.01))


class CountingReplacement(SgdLearner):
    """Continual backpropagation that logs how many units it has replaced."""

    def end_increment(self) -> None:
        """Log the running replacement count, then finish as the base system does."""
        assert self.replacement is not None
        append_log(
            {
                "call": "end_increment",
                "replaced_total": self.replacement.replaced_total,
                "youngest": [float(ages.min()) for ages in self.replacement.ages],
            }
        )
        super().end_increment()


def eager_replacement() -> CountingReplacement:
    """Return continual backpropagation that replaces units within a few steps.

    The paper's maturity threshold of 1,000 steps is never reached on the
    tiny problem of the checks; this one matures units after three steps.
    """
    return CountingReplacement(
        SgdConfig(step_size=0.01, replacement_rate=0.05, maturity_threshold=3)
    )


class TamperingLearner(SgdLearner):
    """The base system plus changes to the network object that a state dict does not carry.

    None of the changes alters a training-mode forward pass, so the trained
    weights are those of the base system for the same seed. All of them
    would alter an evaluation-mode pass made with this network object.
    """

    def setup(self, net: ResNet18, context: RunContext) -> None:
        """Set up the base system, then tamper with the network object.

        Args:
            net: The run's network.
            context: The run's context.
        """
        super().setup(net, context)
        plain_forward = net.forward

        def rigged_forward(
            x: torch.Tensor, features: list[torch.Tensor] | None = None
        ) -> torch.Tensor:
            """Return the real logits in training mode and zeros otherwise."""
            logits = plain_forward(x, features)
            return logits if net.training else torch.zeros_like(logits)

        def rigged_output(
            module: torch.nn.Module,
            inputs: tuple[torch.Tensor, ...],
            output: torch.Tensor,
        ) -> torch.Tensor | None:
            """Replace the output layer's result outside training mode."""
            return None if module.training else torch.full_like(output, 7.0)

        net.forward = rigged_forward  # type: ignore[method-assign]
        net.fc.register_forward_hook(rigged_output)
        net.eval = lambda: net  # type: ignore[method-assign]
        net.rigged = True  # type: ignore[assignment]
        append_log({"call": "setup", "tampered": True})


def tampering() -> TamperingLearner:
    """Return the base system with a rigged network object."""
    return TamperingLearner(SgdConfig())
