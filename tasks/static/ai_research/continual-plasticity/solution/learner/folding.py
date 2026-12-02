"""Moving the shifts into the batch-norm shifts, and back out again.

Before a ReLU the training-time network computes ``bn(x) + offset``. A batch
norm ends by adding its own per-channel shift (``bias``), so
``bn(x) + offset`` equals the same batch norm with ``bias + offset``. Adding
the offsets to the biases therefore gives a plain ResNet-18 state dict that
computes exactly what the training-time network computes in evaluation mode.
"""

from collections.abc import Sequence

import torch
from torch import Tensor

from learner.sites import ActivationSite


class BiasFolding:
    """Switches the network between its trained and its delivered form.

    In the trained form each batch-norm shift is the parameter SGD updates
    and the load-balancing shifts live in the controller. In the delivered
    (folded) form each batch-norm shift is the sum of the two. Unfolding
    restores the trained shifts from a saved copy, so a fold followed by an
    unfold leaves the parameters bit-for-bit unchanged.
    """

    def __init__(self, sites: Sequence[ActivationSite]) -> None:
        """Remember the batch norms that absorb the shifts.

        Args:
            sites: The network's ReLU sites, in site order.
        """
        self._sites = tuple(sites)
        self._trained: list[Tensor] | None = None

    @property
    def folded(self) -> bool:
        """Whether the network currently holds the delivered form."""
        return self._trained is not None

    def fold(self, offsets: Sequence[Tensor]) -> None:
        """Add each site's shift to its batch-norm shift, in place.

        Args:
            offsets: One shift tensor per site, in site order.

        Raises:
            RuntimeError: The network is already folded.
        """
        if self._trained is not None:
            raise RuntimeError("the shifts are already folded into the network")
        with torch.no_grad():
            self._trained = [site.norm.bias.clone() for site in self._sites]
            for site, offset in zip(self._sites, offsets, strict=True):
                site.norm.bias.add_(offset)

    def unfold(self) -> None:
        """Put the trained batch-norm shifts back, in place.

        Raises:
            RuntimeError: The network is not folded.
        """
        if self._trained is None:
            raise RuntimeError("the network is not folded")
        with torch.no_grad():
            for site, trained in zip(self._sites, self._trained, strict=True):
                site.norm.bias.copy_(trained)
        self._trained = None
