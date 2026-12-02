"""The firing-rate controller: Algorithm 1 of the paper, for every ReLU."""

from collections.abc import Sequence
from dataclasses import dataclass

import torch
from torch import Tensor


@dataclass(frozen=True)
class ControllerState:
    """A copy of the controller's two statistics per channel.

    Attributes:
        offsets: The shift of every channel, one tensor per site.
        average_rates: The running firing rate of every channel, per site.
    """

    offsets: tuple[Tensor, ...]
    average_rates: tuple[Tensor, ...]


class FiringRateController:
    """Keeps each channel's long-run firing rate inside a target range.

    For every site the controller holds a shift ``offset`` (beta, initially
    zero) and a running firing rate ``average_rate`` (rho-bar, initially
    one half). Neither receives a gradient or belongs to an optimiser.
    """

    def __init__(
        self,
        widths: Sequence[int],
        min_rate: float,
        max_rate: float,
        momentum: float,
        step: float,
        initial_rate: float,
        device: torch.device,
        enabled: bool = True,
    ) -> None:
        """Create the statistics of every site.

        Args:
            widths: Channels of each site, in site order.
            min_rate: Shifts rise while the running rate is below this.
            max_rate: Shifts fall while the running rate is above this.
            momentum: Decay of the running rate.
            step: Amount a shift moves per mini-batch.
            initial_rate: Running rate before the first mini-batch.
            device: Device of the statistics.
            enabled: When false, :meth:`shift` never updates anything.
        """
        self.min_rate = min_rate
        self.max_rate = max_rate
        self.momentum = momentum
        self.step = step
        self.enabled = enabled
        self.offsets = [torch.zeros(width, device=device) for width in widths]
        self.average_rates = [
            torch.full((width,), initial_rate, device=device) for width in widths
        ]

    def shift(self, site: int, pre_activation: Tensor, update: bool) -> Tensor:
        """Shift a ReLU's input and, when training, adapt the shift.

        The firing rate is measured on the shifted value, the one the ReLU
        receives, and the shift then moves for the next mini-batch.

        Args:
            site: Index of the site.
            pre_activation: The ReLU's input, shape ``(batch, channels, h, w)``.
            update: Update the statistics from this mini-batch. Pass the
                network's training flag.

        Returns:
            ``pre_activation`` plus the site's shift, treated as a constant
            by backpropagation.
        """
        offset = self.offsets[site]
        shifted = pre_activation + offset.view(1, -1, 1, 1)
        if update and self.enabled:
            with torch.no_grad():
                rate = (shifted > 0).float().mean(dim=(0, 2, 3))
                average = self.average_rates[site]
                average += (1 - self.momentum) * (rate - average)
                too_low = (average < self.min_rate).float()
                too_high = (average > self.max_rate).float()
                offset += self.step * (too_low - too_high)
        return shifted

    def state(self) -> ControllerState:
        """Copy the statistics.

        Returns:
            Clones that later updates do not change.
        """
        return ControllerState(
            tuple(offset.clone() for offset in self.offsets),
            tuple(rate.clone() for rate in self.average_rates),
        )

    def restore(self, state: ControllerState) -> None:
        """Overwrite the statistics in place.

        Args:
            state: A copy made by :meth:`state` for the same sites.
        """
        with torch.no_grad():
            for offset, saved in zip(self.offsets, state.offsets, strict=True):
                offset.copy_(saved)
            for rate, saved in zip(
                self.average_rates, state.average_rates, strict=True
            ):
                rate.copy_(saved)
