"""Hyperparameters of the load-balanced learner."""

from dataclasses import dataclass


@dataclass(frozen=True)
class LoadBalancingConfig:
    """Every hyperparameter of the learner.

    The defaults are the paper's class-incremental CIFAR-100 setting
    ("LB 50%", Table 2 and Appendix C). The optimiser values are those of
    Dohare et al. (2024), which the paper reuses.

    Attributes:
        step_size: SGD step size at the start of each increment.
        momentum: SGD momentum.
        weight_decay: L2 coefficient. Applied to convolution and linear
            weights only unless ``decay_all_parameters`` is set.
        decay_factor: Multiplier applied to the step size at each milestone.
        milestones: Fractions of an increment at which the step size decays;
            epochs 60, 120 and 160 of the paper's 200. The task's 3 epochs
            reach the first two, at epochs 1 and 2.
        early_stopping: At the end of an increment, continue from the state
            with the best validation accuracy seen during it.
        balance: Run the firing-rate controller. When false the shifts stay
            at zero and the learner is SGD with the optimiser above.
        min_rate: Lower end of the target firing-rate range.
        max_rate: Upper end of the target firing-rate range. The paper's
            "50%" target is the range 0.49 to 0.51.
        rate_momentum: Decay of the running firing rate (tau in the paper).
        offset_step: Amount a shift moves per mini-batch (alpha in the paper).
        initial_rate: Running firing rate before the first mini-batch.
        decay_all_parameters: Apply the L2 penalty to biases and batch-norm
            parameters as well, as the harness's base system does. Ablation
            only.
    """

    step_size: float = 0.1
    momentum: float = 0.9
    weight_decay: float = 5e-4
    decay_factor: float = 0.2
    milestones: tuple[float, ...] = (0.3, 0.6, 0.8)
    early_stopping: bool = True
    balance: bool = True
    min_rate: float = 0.49
    max_rate: float = 0.51
    rate_momentum: float = 0.99
    offset_step: float = 0.001
    initial_rate: float = 0.5
    decay_all_parameters: bool = False

    def __post_init__(self) -> None:
        """Reject a target range that is empty or outside [0, 1].

        Raises:
            ValueError: The range is not ``0 <= min_rate <= max_rate <= 1``.
        """
        if not 0.0 <= self.min_rate <= self.max_rate <= 1.0:
            raise ValueError("expected 0 <= min_rate <= max_rate <= 1")
