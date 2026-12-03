"""The fixed procedure a learner is run through: an ant that must keep learning to walk as the floor changes.

One run is a single stream of experience from the MuJoCo Ant (gymnasium `Ant-v4`, no contact-force
observations: 27 observations, 8 actions, episodes of at most 1,000 steps). The stream is cut into
segments. At the start of every segment the friction between the ant and the floor changes to a value
drawn log-uniformly from [0.02, 2] and the ant is put back at its start position. The policy and the value
network are never reset by the protocol.

The protocol acts and the learner learns. Actions are drawn from a diagonal Gaussian whose mean is the
output of the policy network and whose log standard deviation is the parameter `log_std`; the environment
receives them clipped to [-1, 1]. Every ROLLOUT steps the protocol hands the learner the transitions it
has just collected and the learner changes the networks in place.

A segment runs in one process: `run_segment` loads the networks the previous segment saved, builds a new
`Learner`, runs the segment and saves `segment_K.pt` (the networks) and `segment_K.json` (the returns of
the episodes that ended in it). A learner that needs anything else to survive a segment writes it to
`state_dir`.

usage: python protocol.py LEARNER.py SEED OUT_DIR [--segments N] [--steps N] [--segment K]
"""

import argparse
import importlib.util
import json
import math
import time
from pathlib import Path

import gymnasium as gym
import numpy as np
import torch

SEGMENTS = 20
STEPS_PER_SEGMENT = 1_000_000
ROLLOUT = 2048
HIDDEN = 256
OBSERVATIONS, ACTIONS = 27, 8
FRICTION_LOW, FRICTION_HIGH = 0.02, 2.0


class Agent(torch.nn.Module):
    """Policy and value networks: two ReLU layers of 256 units each, and a free log standard deviation.

    Weights start uniform in +-sqrt(3 / fan_in) and biases at zero, as in the paper's code.
    """

    def __init__(self) -> None:
        super().__init__()
        self.policy = torch.nn.Sequential(
            torch.nn.Linear(OBSERVATIONS, HIDDEN),
            torch.nn.ReLU(),
            torch.nn.Linear(HIDDEN, HIDDEN),
            torch.nn.ReLU(),
            torch.nn.Linear(HIDDEN, ACTIONS),
        )
        self.value = torch.nn.Sequential(
            torch.nn.Linear(OBSERVATIONS, HIDDEN),
            torch.nn.ReLU(),
            torch.nn.Linear(HIDDEN, HIDDEN),
            torch.nn.ReLU(),
            torch.nn.Linear(HIDDEN, 1),
        )
        self.log_std = torch.nn.Parameter(torch.zeros(ACTIONS))
        for module in self.modules():
            if isinstance(module, torch.nn.Linear):
                bound = math.sqrt(3.0 / module.in_features)
                torch.nn.init.uniform_(module.weight, -bound, bound)
                torch.nn.init.zeros_(module.bias)


def frictions(seed: int, segments: int = SEGMENTS) -> np.ndarray:
    """The friction coefficient of every segment of a run: log-uniform on [0.02, 2]."""
    rng = np.random.default_rng([seed, 1])
    return np.exp(
        rng.uniform(math.log(FRICTION_LOW), math.log(FRICTION_HIGH), segments)
    )


def make_env(friction: float) -> gym.Env:
    """The ant on a floor with the given sliding friction."""
    env = gym.make("Ant-v4")
    env.unwrapped.model.geom_friction[:, 0] = friction
    return env


def log_prob(
    mean: torch.Tensor, log_std: torch.Tensor, action: torch.Tensor
) -> torch.Tensor:
    """Log density of unclipped actions under the diagonal Gaussian, summed over the action dimensions."""
    z = (action - mean) / log_std.exp()
    return (-0.5 * z.pow(2) - log_std - 0.5 * math.log(2 * math.pi)).sum(-1)


def load_learner(path: str):
    """Import the learner file and return its `Learner` class."""
    spec = importlib.util.spec_from_file_location("submitted_learner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Learner


def run_segment(
    learner_path: str, seed: int, out: Path, segment: int, steps: int, segments: int
) -> dict:
    """Run one segment and save its result.

    Args:
        learner_path: File defining `Learner`.
        seed: Friction sequence, initial weights and random streams of the run.
        out: Run directory; holds `segment_K.pt`, `segment_K.json` and `state/`.
        segment: 1-based segment to run; segment K needs `segment_{K-1}.pt` in `out`.
        steps: Environment steps in the segment.
        segments: Segments in the run (fixes the friction sequence).

    Returns:
        The row written to `segment_K.json`.
    """
    torch.set_num_threads(1)
    torch.manual_seed(seed * 1000 + segment)
    out.mkdir(parents=True, exist_ok=True)
    state_dir = out / "state"
    state_dir.mkdir(exist_ok=True)
    agent = Agent()
    if segment > 1:
        agent.load_state_dict(
            torch.load(out / f"segment_{segment - 1}.pt", weights_only=True)
        )
    friction = float(frictions(seed, segments)[segment - 1])
    env = make_env(friction)
    learner = load_learner(learner_path)(agent, str(state_dir))
    learner.start_segment(segment, steps)
    obs, _ = env.reset(seed=seed * 1000 + segment)
    buf = {
        "obs": np.zeros((ROLLOUT, OBSERVATIONS), np.float32),
        "action": np.zeros((ROLLOUT, ACTIONS), np.float32),
        "log_prob": np.zeros(ROLLOUT, np.float32),
        "reward": np.zeros(ROLLOUT, np.float32),
        "next_obs": np.zeros((ROLLOUT, OBSERVATIONS), np.float32),
        "terminated": np.zeros(ROLLOUT, np.float32),
        "done": np.zeros(ROLLOUT, np.float32),
    }
    returns, ep_return, n, started = [], 0.0, 0, time.time()
    for _step in range(steps):
        with torch.no_grad():
            mean = agent.policy(torch.from_numpy(obs.astype(np.float32)))
            action = mean + agent.log_std.exp() * torch.randn(ACTIONS)
            logp = log_prob(mean, agent.log_std, action)
        act = action.numpy()
        nxt, reward, terminated, truncated, _ = env.step(np.clip(act, -1.0, 1.0))
        buf["obs"][n], buf["action"][n], buf["log_prob"][n] = obs, act, float(logp)
        buf["reward"][n], buf["next_obs"][n] = reward, nxt
        buf["terminated"][n], buf["done"][n] = (
            float(terminated),
            float(terminated or truncated),
        )
        ep_return += float(reward)
        n += 1
        obs = nxt
        if terminated or truncated:
            returns.append(ep_return)
            ep_return = 0.0
            obs, _ = env.reset()
        if n == ROLLOUT:
            learner.update({k: torch.from_numpy(v.copy()) for k, v in buf.items()})
            n = 0
    learner.end_segment()
    torch.save(agent.state_dict(), out / f"segment_{segment}.pt")
    row = {
        "segment": segment,
        "friction": friction,
        "steps": steps,
        "episodes": len(returns),
        "mean_return": float(np.mean(returns)) if returns else None,
        "mean_return_last_fifth": float(np.mean(returns[-max(1, len(returns) // 5) :]))
        if returns
        else None,
        "returns": [round(r, 1) for r in returns],
        "seconds": time.time() - started,
    }
    (out / f"segment_{segment}.json").write_text(json.dumps(row) + "\n")
    return row


def main() -> None:
    """Run all segments of a run, or one of them with --segment."""
    ap = argparse.ArgumentParser()
    ap.add_argument("learner")
    ap.add_argument("seed", type=int)
    ap.add_argument("out", type=Path)
    ap.add_argument("--segments", type=int, default=SEGMENTS)
    ap.add_argument("--steps", type=int, default=STEPS_PER_SEGMENT)
    ap.add_argument("--segment", type=int, default=0)
    args = ap.parse_args()
    todo = [args.segment] if args.segment else range(1, args.segments + 1)
    for k in todo:
        row = run_segment(
            args.learner, args.seed, args.out, k, args.steps, args.segments
        )
        print(
            json.dumps({key: v for key, v in row.items() if key != "returns"}),
            flush=True,
        )


if __name__ == "__main__":
    main()
