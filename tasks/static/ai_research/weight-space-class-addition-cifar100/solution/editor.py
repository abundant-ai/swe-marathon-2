"""Reference solution: a linear discriminant head on the frozen features, kept as running statistics.

The convolutional layers are left as they are. The dense layer is rewritten at every increment as the linear
discriminant classifier of all classes seen so far: row c is P m_c and bias c is -0.5 m_c' P m_c, with m_c the
mean feature vector of class c and P the inverse of the shrunk pooled within-class covariance.

The start classes have no labelled images, so their means and their share of the covariance come from the
calibration images, labelled by the start network itself at increment 1. The class means, the scatter matrix
and its count are the only state carried between increments (about 2.5 MB).
"""

from pathlib import Path

import torch

SHRINKAGE = 0.1


class Editor:
    def __init__(self, state_dir: str) -> None:
        self.path = Path(state_dir) / "statistics.pt"

    @staticmethod
    def features(net: torch.nn.Module, images: torch.Tensor) -> torch.Tensor:
        rows = []
        for i in range(0, len(images), 250):
            net(images[i : i + 250])
            rows.append(net.features.double())
        return torch.cat(rows)

    @staticmethod
    def add(state: dict, features: torch.Tensor, labels: torch.Tensor) -> None:
        for c in labels.unique().tolist():
            rows = features[labels == c]
            mean = rows.mean(0)
            state["means"][c] = mean
            state["scatter"] += (rows - mean).T @ (rows - mean)
            state["count"] += len(rows)

    def edit(self, net, increment, images, labels, new_classes, seen_classes, calibration) -> None:
        if increment == 1:
            state = {"means": {}, "scatter": torch.zeros(512, 512, dtype=torch.double), "count": 0}
            start = [c for c in seen_classes if c not in new_classes]
            logits = torch.cat([net(calibration[i : i + 250]) for i in range(0, len(calibration), 250)])
            guessed = torch.tensor(start)[logits[:, start].argmax(1)]
            self.add(state, self.features(net, calibration), guessed)
        else:
            state = torch.load(self.path, weights_only=True)
        self.add(state, self.features(net, images), labels)
        covariance = state["scatter"] / state["count"]
        target = torch.eye(512, dtype=torch.double) * covariance.diag().mean()
        precision = torch.linalg.inv((1 - SHRINKAGE) * covariance + SHRINKAGE * target)
        for c, mean in state["means"].items():
            net.fc.weight[c] = (precision @ mean).float()
            net.fc.bias[c] = (-0.5 * mean @ precision @ mean).float()
        torch.save(state, self.path)
