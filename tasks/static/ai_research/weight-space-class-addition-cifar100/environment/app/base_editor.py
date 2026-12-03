"""The base editor, and your starting point: it writes a class-mean row for each new class.

An editor is any class named `Editor` with these two methods. The protocol builds a new object in a new
process at every increment, so nothing kept on `self` survives; write what you need to `state_dir` and read
it back. The base editor keeps nothing.
"""

import torch


class Editor:
    def __init__(self, state_dir: str) -> None:
        """Called at the start of every increment.

        Args:
            state_dir: A directory that persists across the increments of a run, for your own files. It may
                hold at most 16 MiB after an increment.
        """
        self.state_dir = state_dir

    def edit(
        self,
        net: torch.nn.Module,
        increment: int,
        images: torch.Tensor,
        labels: torch.Tensor,
        new_classes: list[int],
        seen_classes: list[int],
        calibration: torch.Tensor,
    ) -> None:
        """Change the network in place so that it also classifies the new classes.

        Args:
            net: The fixed network (see protocol.py) in evaluation mode, holding the weights the previous
                increment left (the start checkpoint at increment 1). Its state dict is saved when this
                method returns.
            increment: 1 to 10.
            images: Normalised training images of the new classes, float32 [2250, 3, 32, 32].
            labels: Their CIFAR-100 class ids, int64 [2250].
            new_classes: The five class ids that arrive now.
            seen_classes: All class ids seen so far, start classes first, including the new ones. Logits of
                other classes are ignored when the network is evaluated.
            calibration: 500 normalised images of the start classes, unlabelled, float32 [500, 3, 32, 32].
        """
        features = []
        for i in range(0, len(images), 250):
            net(images[i : i + 250])
            features.append(net.features)
        features = torch.cat(features)
        old = [c for c in seen_classes if c not in new_classes]
        scale = net.fc.weight[old].norm(dim=1).mean()
        for c in new_classes:
            mean = features[labels == c].mean(0)
            net.fc.weight[c] = mean / mean.norm() * scale
            net.fc.bias[c] = net.fc.bias[old].mean()
