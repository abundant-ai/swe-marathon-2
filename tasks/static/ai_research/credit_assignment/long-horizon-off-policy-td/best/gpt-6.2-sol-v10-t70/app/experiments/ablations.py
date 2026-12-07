"""Experiment-only variants of the EBD update."""

from td_learner.learner import Learner
from td_learner.planning import action_model, action_values, rewards
from td_learner.projection import fit


SETTINGS = {
    "no-pool": dict(pool=False),
    "no-denoise": dict(denoise=False),
    "no-impute": dict(impute=False),
    "no-strata": dict(stratify=False),
    "one-sweep": dict(planning_sweeps=1),
}


def names(case):
    if case.name == "two-state":
        return ["one-sweep", "feedback"]
    return list(SETTINGS) if case.ablate else []


class ProjectedFeedback(Learner):
    """Exactly one backup, bootstrapping from the linear predictor rather than the model."""

    def update(self, episodes):
        model = self.model
        if not model.add(episodes):
            return
        reward = rewards(model.count, model.reward_sum, model.reward_squares, model.edges, model.actions,
                         model.terminal_reward_sum, model.terminal_reward_squares,
                         pool=True, denoise=True, stratify=True)
        kernel, policy = action_model(model.edges, model.count, model.actions, model.policy, impute=True)
        value = (policy * self.q_values(model.index, model.value)).sum(axis=1)
        target = action_values(kernel, reward, value, model.count, model.actions, impute=True)
        self.theta = fit(model.features, model.feature_scale, model.index, model.value,
                         model.count, target, self.theta)
