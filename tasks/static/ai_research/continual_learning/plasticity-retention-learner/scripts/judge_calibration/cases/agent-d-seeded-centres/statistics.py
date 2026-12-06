"""Accumulated statistics: per-class score spread, and which classes have arrived.

Nothing here can be traced back to one example: the score statistics are
running means and variances over whole batches, and the class tracker holds
only counts and batch numbers.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import torch


class RunningScoreStats:
    """A running mean and variance of each class's score, over whole batches.

    Read only by the `standardized` score rule. Dividing a score by this mean
    and spread does **not** make classes comparable across tasks, and the rule
    that uses it is kept only because the report measures that it fails: the
    mean is taken over the batches a class appeared in, and the share of those
    batches that are the class's own images is about 5% in the twenty-class
    first task and about 50% in a two-class task, so the first task's classes
    end up with a low mean and win every argument.
    """

    def __init__(self, n_classes: int, decay: float, device: str) -> None:
        """Start with no statistics.

        Args:
            n_classes: Number of class rows.
            decay: Weight kept from the running estimate at each update.
            device: Device the statistics live on.
        """
        self.decay = decay
        self.count = torch.zeros(n_classes, device=device)
        self.mean = torch.zeros(n_classes, device=device)
        self.var = torch.zeros(n_classes, device=device)

    @torch.no_grad()
    def update(self, rows: torch.Tensor, scores: torch.Tensor) -> None:
        """Fold one batch's scores for the present classes into the estimate.

        Args:
            rows: Class indices the batch contains, shape (k,).
            scores: Their scores for every example, shape (batch, k).
        """
        batch_mean = scores.mean(dim=0)
        batch_var = scores.var(dim=0, unbiased=False)
        fresh = self.count[rows] < 0.5
        stay = torch.where(fresh, torch.zeros_like(self.mean[rows]), self.decay)
        self.mean[rows] = stay * self.mean[rows] + (1 - stay) * batch_mean
        self.var[rows] = stay * self.var[rows] + (1 - stay) * batch_var
        self.count[rows] = self.count[rows] + 1

    def spread(self, rows: torch.Tensor, floor: float) -> torch.Tensor:
        """Return the scale to divide each class's score by.

        Args:
            rows: Class indices wanted.
            floor: Smallest scale allowed, so a quiet class is not amplified.

        Returns:
            One scale per requested class.
        """
        return self.var[rows].clamp_min(0).sqrt().clamp_min(floor)

    def state_dict(self) -> dict[str, torch.Tensor]:
        """Return the statistics as tensors for a checkpoint."""
        return {"count": self.count, "mean": self.mean, "var": self.var}

    def load_state_dict(self, saved: dict[str, torch.Tensor]) -> None:
        """Restore statistics written by state_dict."""
        self.count = saved["count"].clone()
        self.mean = saved["mean"].clone()
        self.var = saved["var"].clone()


@dataclass
class ClassTracker:
    """Which classes have appeared, when each first appeared, and its batch count.

    Attributes:
        seen: Class indices seen at least once, in arrival order.
        first_batch: Batch number at which each entry of seen first appeared.
        task_of: Task number each entry of seen belongs to; classes that arrive
            together share one, and a class that arrives long after the
            previous one starts a new task.
        n_observed: Batches observed so far.
        multi_class_task: Whether a class has arrived long after the previous
            one, which marks the start of a task that brings only a few
            classes and therefore the end of the long first task.
        last_arrival_batch: Batch number of the most recent first appearance.
        longest_gap: Longest gap between two consecutive arrivals seen so far.
    """

    seen: list[int] = field(default_factory=list)
    first_batch: list[int] = field(default_factory=list)
    task_of: list[int] = field(default_factory=list)
    n_tasks: int = 0
    n_observed: int = 0
    multi_class_task: bool = False
    last_arrival_batch: int = 0
    longest_gap: int = 0

    def observe(self, labels: torch.Tensor, gap_multiple: float, gap_floor: int) -> list[int]:
        """Record a batch's labels and return the classes appearing for the first time.

        Args:
            labels: Class indices of one batch.
            gap_multiple: A gap this many times longer than the longest gap
                seen so far counts as a task change.
            gap_floor: Smallest gap that can count as a task change.

        Returns:
            The class indices of the batch that were never seen before.
        """
        self.n_observed += 1
        known = set(self.seen)
        arrivals = sorted({int(v) for v in labels.tolist()} - known)
        for value in arrivals:
            if self.last_arrival_batch:
                gap = self.n_observed - self.last_arrival_batch
                if gap > max(gap_multiple * self.longest_gap, gap_floor):
                    self.multi_class_task = True
                    self.n_tasks += 1
                else:
                    self.longest_gap = max(self.longest_gap, gap)
            self.seen.append(value)
            self.first_batch.append(self.n_observed)
            self.task_of.append(self.n_tasks)
            self.last_arrival_batch = self.n_observed
        return arrivals

    def state_dict(self) -> dict:
        """Return the tracker as plain values for a checkpoint."""
        return {
            "seen": list(self.seen),
            "first_batch": list(self.first_batch),
            "task_of": list(self.task_of),
            "n_tasks": self.n_tasks,
            "n_observed": self.n_observed,
            "multi_class_task": self.multi_class_task,
            "last_arrival_batch": self.last_arrival_batch,
            "longest_gap": self.longest_gap,
        }

    def load_state_dict(self, saved: dict) -> None:
        """Restore a tracker written by state_dict."""
        self.seen = [int(v) for v in saved["seen"]]
        self.first_batch = [int(v) for v in saved["first_batch"]]
        self.task_of = [int(v) for v in saved["task_of"]]
        self.n_tasks = int(saved["n_tasks"])
        self.n_observed = int(saved["n_observed"])
        self.multi_class_task = bool(saved["multi_class_task"])
        self.last_arrival_batch = int(saved["last_arrival_batch"])
        self.longest_gap = int(saved["longest_gap"])


class RunningFeatureStats:
    """A running mean feature per class and a running spread of every feature.

    Both are sums over whole batches, so no single image can be recovered from
    them. The class means let a class be recognised by how close an image's
    features lie to the features that class produced, which is a comparison
    between classes that needs no shared classifier scale.
    """

    def __init__(self, n_classes: int, dim: int, device: str) -> None:
        """Start with no statistics.

        Args:
            n_classes: Number of classes.
            dim: Length of one feature vector.
            device: Device the statistics live on.
        """
        self.class_count = torch.zeros(n_classes, device=device)
        self.class_sum = torch.zeros(n_classes, dim, device=device)
        self.class_sumsq = torch.zeros(n_classes, dim, device=device)
        self.total_count = torch.zeros((), device=device)
        self.total_sum = torch.zeros(dim, device=device)
        self.total_sumsq = torch.zeros(dim, device=device)

    @torch.no_grad()
    def update(self, rows: torch.Tensor, labels: torch.Tensor, features: torch.Tensor) -> None:
        """Fold one batch into the statistics.

        Args:
            rows: Sorted class indices the batch contains.
            labels: Class index of every example.
            features: One feature vector per example, shape (batch, dim).
        """
        position = torch.searchsorted(rows, labels)
        one_hot = torch.zeros(len(rows), len(labels), device=features.device)
        one_hot[position, torch.arange(len(labels), device=features.device)] = 1.0
        counts = one_hot.sum(dim=1)
        sums = one_hot @ features
        self.class_count[rows] += counts
        self.class_sum[rows] += sums
        self.class_sumsq[rows] += one_hot @ features.square()
        self.total_count += len(labels)
        self.total_sum += features.sum(dim=0)
        self.total_sumsq += features.square().sum(dim=0)

    def class_means(self, rows: torch.Tensor) -> torch.Tensor:
        """Return the mean feature of each requested class."""
        count = self.class_count[rows].clamp_min(1)[:, None]
        return self.class_sum[rows] / count

    def class_variances(self, rows: torch.Tensor) -> torch.Tensor:
        """Return the per-feature variance each class's own images showed."""
        count = self.class_count[rows].clamp_min(1)[:, None]
        mean = self.class_sum[rows] / count
        return (self.class_sumsq[rows] / count - mean.square()).clamp_min(0)

    def feature_mean(self) -> torch.Tensor:
        """Return the mean of each feature across the stream."""
        return self.total_sum / self.total_count.clamp_min(1)

    def feature_spread(self, floor: float) -> torch.Tensor:
        """Return the standard deviation of each feature across the stream."""
        mean = self.total_sum / self.total_count.clamp_min(1)
        var = self.total_sumsq / self.total_count.clamp_min(1) - mean.square()
        return var.clamp_min(0).sqrt().clamp_min(floor)

    def state_dict(self) -> dict[str, torch.Tensor]:
        """Return the statistics as tensors for a checkpoint."""
        return {
            "class_count": self.class_count,
            "class_sum": self.class_sum,
            "class_sumsq": self.class_sumsq,
            "total_count": self.total_count,
            "total_sum": self.total_sum,
            "total_sumsq": self.total_sumsq,
        }

    def load_state_dict(self, saved: dict[str, torch.Tensor]) -> None:
        """Restore statistics written by state_dict."""
        for name in self.state_dict():
            setattr(self, name, saved[name].clone())


class BackgroundScoreStats:
    """How strongly each class's row answers the images that are not of that class.

    A row is only ever fitted against the classes that shared its task, so its
    raw score is not on a scale that can be compared with a row fitted in
    another task. Measuring each row against the same background -- the images
    of every other class, whichever task they came from -- puts all rows on
    one scale, and it is a running mean and variance of whole batches, so no
    image survives in it.
    """

    def __init__(self, n_classes: int, decay: float, device: str) -> None:
        """Start with no statistics.

        Args:
            n_classes: Number of class rows.
            decay: Weight kept from the running estimate at each update.
            device: Device the statistics live on.
        """
        self.decay = decay
        self.updates = torch.zeros(n_classes, device=device)
        self.mean = torch.zeros(n_classes, device=device)
        self.var = torch.zeros(n_classes, device=device)

    @torch.no_grad()
    def update(self, rows: torch.Tensor, labels: torch.Tensor, scores: torch.Tensor) -> None:
        """Fold one batch's scores into the background estimate.

        Args:
            rows: Sorted class indices the batch contains.
            labels: Class index of every example.
            scores: Score of every example under every row of rows,
                shape (batch, len(rows)).
        """
        batch = scores.shape[0]
        position = torch.searchsorted(rows, labels)
        index = torch.arange(batch, device=scores.device)
        own = torch.zeros(len(rows), device=scores.device)
        own_sum = torch.zeros(len(rows), device=scores.device)
        own_square = torch.zeros(len(rows), device=scores.device)
        chosen = scores[index, position]
        own.index_add_(0, position, torch.ones(batch, device=scores.device))
        own_sum.index_add_(0, position, chosen)
        own_square.index_add_(0, position, chosen.square())
        outside = batch - own
        usable = outside > 0
        count = outside.clamp_min(1)
        batch_mean = (scores.sum(dim=0) - own_sum) / count
        batch_var = (
            (scores.square().sum(dim=0) - own_square) / count - batch_mean.square()
        ).clamp_min(0)
        fresh = self.updates[rows] < 0.5
        stay = torch.where(fresh, torch.zeros_like(self.mean[rows]), self.decay)
        keep = torch.where(usable, stay, torch.ones_like(stay))
        self.mean[rows] = keep * self.mean[rows] + (1 - keep) * batch_mean
        self.var[rows] = keep * self.var[rows] + (1 - keep) * batch_var
        self.updates[rows] = self.updates[rows] + usable.to(self.updates.dtype)

    def spread(self, rows: torch.Tensor, floor: float) -> torch.Tensor:
        """Return the scale to divide each class's score by."""
        return self.var[rows].clamp_min(0).sqrt().clamp_min(floor)

    def state_dict(self) -> dict[str, torch.Tensor]:
        """Return the statistics as tensors for a checkpoint."""
        return {"updates": self.updates, "mean": self.mean, "var": self.var}

    def load_state_dict(self, saved: dict[str, torch.Tensor]) -> None:
        """Restore statistics written by state_dict."""
        for name in self.state_dict():
            setattr(self, name, saved[name].clone())


class PrototypeBank:
    """A few running mean features per class, one per group of similar images.

    A single mean feature per class is a poor summary of a class whose images
    fall into several groups. Several group means are kept instead, each one a
    running average over the images that have so far landed nearest to it, and
    a class is recognised by its nearest group. Every stored number is an
    average over many images, so no image survives in the bank.
    """

    def __init__(self, n_classes: int, groups: int, dim: int, device: str) -> None:
        """Start with an empty bank.

        Args:
            n_classes: Number of classes.
            groups: Group means kept per class.
            dim: Length of one feature vector.
            device: Device the bank lives on.
        """
        self.groups = groups
        self.centres = torch.zeros(n_classes, groups, dim, device=device)
        self.counts = torch.zeros(n_classes, groups, device=device)
        self.seen = torch.zeros(n_classes, device=device)

    @torch.no_grad()
    def update(self, labels: torch.Tensor, features: torch.Tensor) -> None:
        """Fold one batch into the bank.

        Args:
            labels: Class index of every example.
            features: One feature vector per example.
        """
        for value in torch.unique(labels).tolist():
            rows = labels == value
            chosen = features[rows]
            if self.seen[value] < 0.5:
                take = min(self.groups, len(chosen))
                self.centres[value, :take] = chosen[:take]
                if take < self.groups:
                    self.centres[value, take:] = chosen.mean(dim=0)
                self.counts[value] = 1.0
            else:
                distance = torch.cdist(chosen, self.centres[value])
                nearest = distance.argmin(dim=1)
                membership = torch.nn.functional.one_hot(
                    nearest, self.groups
                ).to(chosen.dtype)
                members = membership.sum(dim=0)
                mean = (membership.t() @ chosen) / members.clamp_min(1)[:, None]
                total = self.counts[value] + members
                step = (members / total.clamp_min(1))[:, None]
                self.centres[value] += step * (mean - self.centres[value])
                self.counts[value] = total
            self.seen[value] += 1

    def state_dict(self) -> dict[str, torch.Tensor]:
        """Return the bank as tensors for a checkpoint."""
        return {"centres": self.centres, "counts": self.counts, "seen": self.seen}

    def load_state_dict(self, saved: dict[str, torch.Tensor]) -> None:
        """Restore a bank written by state_dict."""
        for name in self.state_dict():
            setattr(self, name, saved[name].clone())


class OwnScoreStats:
    """The running mean and spread of a row's score over that class's own images.

    This is the centre and width of a class's own response, so the score of a
    new image measured against them says how typical the image is of the class
    in units of the class's own variation. That is a comparison between classes
    that does not depend on how many classes shared a task or on how long a row
    was fitted.
    """

    def __init__(self, n_classes: int, decay: float, device: str) -> None:
        """Start with no statistics.

        Args:
            n_classes: Number of class rows.
            decay: Weight kept from the running estimate at each update.
            device: Device the statistics live on.
        """
        self.decay = decay
        self.updates = torch.zeros(n_classes, device=device)
        self.mean = torch.zeros(n_classes, device=device)
        self.var = torch.zeros(n_classes, device=device)

    @torch.no_grad()
    def update(self, rows: torch.Tensor, labels: torch.Tensor, scores: torch.Tensor) -> None:
        """Fold one batch into the estimate.

        Args:
            rows: Sorted class indices the batch contains.
            labels: Class index of every example.
            scores: Score of every example under every row of rows.
        """
        batch = scores.shape[0]
        position = torch.searchsorted(rows, labels)
        chosen = scores[torch.arange(batch, device=scores.device), position]
        count = torch.zeros(len(rows), device=scores.device)
        total = torch.zeros(len(rows), device=scores.device)
        total_square = torch.zeros(len(rows), device=scores.device)
        count.index_add_(0, position, torch.ones(batch, device=scores.device))
        total.index_add_(0, position, chosen)
        total_square.index_add_(0, position, chosen.square())
        present = count > 0
        divisor = count.clamp_min(1)
        batch_mean = total / divisor
        batch_var = (total_square / divisor - batch_mean.square()).clamp_min(0)
        fresh = self.updates[rows] < 0.5
        stay = torch.where(fresh, torch.zeros_like(self.mean[rows]), self.decay)
        keep = torch.where(present, stay, torch.ones_like(stay))
        self.mean[rows] = keep * self.mean[rows] + (1 - keep) * batch_mean
        self.var[rows] = keep * self.var[rows] + (1 - keep) * batch_var
        self.updates[rows] = self.updates[rows] + present.to(self.updates.dtype)

    def centred(self, rows: torch.Tensor, scores: torch.Tensor, floor: float) -> torch.Tensor:
        """Return each class's score measured against its own response."""
        spread = self.var[rows].clamp_min(0).sqrt().clamp_min(floor)
        return (scores - self.mean[rows]) / spread

    def state_dict(self) -> dict[str, torch.Tensor]:
        """Return the statistics as tensors for a checkpoint."""
        return {"updates": self.updates, "mean": self.mean, "var": self.var}

    def load_state_dict(self, saved: dict[str, torch.Tensor]) -> None:
        """Restore statistics written by state_dict."""
        for name in self.state_dict():
            setattr(self, name, saved[name].clone())


class LearnerStatistics:
    """Every running estimate the learner keeps, in one place.

    Grouped so that the learner carries one object, the update rule writes to
    one object, and the checkpoint saves one object.
    """

    def __init__(self, n_classes: int, feature_dim: int, decay: float, groups: int,
                 device: str) -> None:
        """Create each of the running estimates.

        Args:
            n_classes: Number of classes.
            feature_dim: Length of one feature vector.
            decay: Weight kept from a running estimate at each update.
            groups: Mean features kept per class.
            device: Device the statistics live on.
        """
        self.features = RunningFeatureStats(n_classes, feature_dim, device)
        self.rows_score = RunningScoreStats(n_classes, decay, device)
        self.background = BackgroundScoreStats(n_classes, decay, device)
        self.own = OwnScoreStats(n_classes, decay, device)
        self.prototypes = PrototypeBank(n_classes, groups, feature_dim, device)
        self.arrived = torch.zeros(0, dtype=torch.long, device=device)

    @torch.no_grad()
    def update(
        self,
        rows: torch.Tensor,
        labels: torch.Tensor,
        features: torch.Tensor,
        arrived: torch.Tensor,
        arrived_scores: torch.Tensor,
    ) -> None:
        """Fold one batch into every estimate.

        Args:
            rows: Sorted class indices the batch contains.
            labels: Class index of every example.
            features: One feature vector per example.
            arrived: Every class that has arrived, in index order.
            arrived_scores: Every example's score under every arrived class.
        """
        self.arrived = arrived
        self.own.update(arrived, labels, arrived_scores)
        self.background.update(arrived, labels, arrived_scores)
        self.rows_score.update(
            rows, arrived_scores[:, torch.searchsorted(arrived, rows)]
        )
        self.features.update(rows, labels, features)
        self.prototypes.update(labels, features)

    def state_dict(self) -> dict:
        """Return every estimate as tensors for a checkpoint."""
        return {
            "features": self.features.state_dict(),
            "rows_score": self.rows_score.state_dict(),
            "background": self.background.state_dict(),
            "own": self.own.state_dict(),
            "prototypes": self.prototypes.state_dict(),
            "arrived": self.arrived,
        }

    def load_state_dict(self, saved: dict) -> None:
        """Restore estimates written by state_dict."""
        self.features.load_state_dict(saved["features"])
        self.rows_score.load_state_dict(saved["rows_score"])
        self.background.load_state_dict(saved["background"])
        self.own.load_state_dict(saved["own"])
        self.prototypes.load_state_dict(saved["prototypes"])
        self.arrived = saved["arrived"].to(self.features.total_sum.device).clone()
