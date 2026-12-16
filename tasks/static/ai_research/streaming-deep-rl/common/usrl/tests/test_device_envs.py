"""Regression checks for the runner's devices, functional transitions and checkpoint resume."""
import json

import jax
import jax.numpy as jnp
import numpy as np
import pytest

from usrl.envs import infer_suite
from usrl.envs.device import make_device_env
from usrl.tasks import ALIASES, canonical_id, source_id


@pytest.mark.parametrize("name", ["CartPole-v1","MountainCar-v0","Acrobot-v1"])
def test_classic_final_observation(name):
    gym = pytest.importorskip("gymnasium")
    task = canonical_id(name)
    env = make_device_env(task, infer_suite(task))
    ref = gym.make(name)
    key = jax.random.PRNGKey(7)
    _, raw = env.reset(key)
    ref.reset(seed=7)
    ref.unwrapped.state = np.array(raw)
    expected, reward, term, _, _ = ref.step(1)
    obs, _, actual_reward, actual_term, _ = jax.jit(env.step)(raw, 1, key)
    np.testing.assert_allclose(obs, expected, atol=1e-5)
    assert reward == actual_reward and term == actual_term
    ref.close()


def test_catalog_preserves_distinct_names():
    assert len(set(ALIASES.values())) == len(ALIASES)
    for reference, device in ALIASES.items():
        assert infer_suite(device) == {"JAX": "classic", "Gymnax": "minatar", "Brax": "mujoco"}[device.split("/")[0]]
        assert canonical_id(reference) == device and source_id(device) == reference
        assert canonical_id(device) == device
    for unknown in ("walker-walk", "Unknown/Task-v0", "JAX/"):
        with pytest.raises(ValueError, match="No environment registered"):
            canonical_id(unknown)
    with pytest.raises(ValueError, match="cannot infer the suite"):
        infer_suite("CartPole-v1")


def test_suite_must_match_the_backend():
    with pytest.raises(ValueError, match="needs an explicit task ID"):
        make_device_env("JAX/CartPole-v1", "minatar")
    with pytest.raises(ValueError, match="max_episode_steps must be positive"):
        make_device_env("JAX/CartPole-v1", "classic", max_episode_steps=0)


def test_minatar_spec_and_step():
    pytest.importorskip("gymnax")
    env = make_device_env("Gymnax/Breakout-MinAtar", "minatar", max_episode_steps=50)
    assert env.spec.action_kind == "discrete" and env.spec.obs_shape == (10, 10, 4) and env.spec.time_limit == 50
    obs, state = env.reset(jax.random.PRNGKey(0))
    obs, state, reward, _, trunc = jax.jit(env.step)(state, 0, jax.random.PRNGKey(1))
    assert obs.shape == (10, 10, 4) and not trunc and reward.shape == ()


def test_brax_spec_and_step():
    pytest.importorskip("brax")
    env = make_device_env("Brax/inverted_pendulum", "mujoco")
    spec = env.spec
    assert spec.action_kind == "continuous" and spec.time_limit == 1000
    assert spec.action_low == (-1.0,) * spec.action_dim and spec.action_high == (1.0,) * spec.action_dim
    obs, state = env.reset(jax.random.PRNGKey(0))
    assert obs.shape == spec.obs_shape
    obs2, state, reward, _, _ = jax.jit(env.step)(state, jnp.full((spec.action_dim,), 5.0), jax.random.PRNGKey(1))
    assert obs2.shape == spec.obs_shape and np.isfinite(float(reward))


def test_device_checkpoint_continues_mid_episode(tmp_path, device):
    from usrl.runner import run
    options = {"total_steps": 19, "log_interval": 8, "checkpoint_interval": 7, "overrides": ["env.max_episode_steps=4"],
               "out_dir": str(tmp_path), "verbose": False, "device": device}
    out = run("random", "CartPole-v1", [3, 8], **options)
    # Resume from 14 with two in-flight episodes and six pending diagnostic steps.
    files = ["episodes.csv","diagnostics.csv"]
    before = [(out/f).read_bytes() for f in files]
    run("random", "CartPole-v1", [3, 8], resume=True, **options)
    assert before == [(out/f).read_bytes() for f in files]
    assert json.loads((out/"status.json").read_text())["finished"]


def test_runner_requires_gpu(monkeypatch, tmp_path):
    from usrl.runner import run

    def unavailable(backend):
        assert backend == "gpu"
        raise RuntimeError("backend unavailable")

    monkeypatch.setattr(jax, "devices", unavailable)
    with pytest.raises(RuntimeError, match="requires a JAX GPU"):
        run("random", "CartPole-v1", [0], total_steps=1, out_dir=str(tmp_path))
    assert not list(tmp_path.iterdir())


def test_cpu_device_trains_and_resumes_without_gpu(tmp_path):
    from usrl.runner import run

    def train(name, **kw):
        return run("q_lambda_classic", "CartPole-v1", [0, 1], total_steps=600, out_dir=str(tmp_path), run_name=name,
                   log_interval=200, verbose=False, device="cpu", **kw)

    whole = train("whole")
    config = json.loads((whole / "config.json").read_text())
    assert config["environment_device"] == "cpu"
    assert json.loads((whole / "status.json").read_text())["finished"]
    part = train("part", checkpoint_interval=400)
    with (part / "episodes.csv").open("a") as f:
        f.write("stray row\n")   # written after the last checkpoint, then lost
    train("part", checkpoint_interval=400, resume=True)
    for name in ("episodes.csv", "diagnostics.csv"):
        assert (part / name).read_bytes() == (whole / name).read_bytes()


def test_checkpoint_of_another_configuration_is_refused(tmp_path):
    from usrl.runner import run

    def train(**kw):
        return run("q_lambda_classic", "CartPole-v1", [0], total_steps=400, out_dir=str(tmp_path), run_name="a",
                   log_interval=200, checkpoint_interval=200, verbose=False, device="cpu", **kw)

    train()
    with pytest.raises(ValueError, match="different training configuration"):
        train(overrides=["agent.hidden=[32]"], resume=True)


def test_unknown_device_is_refused(tmp_path):
    from usrl.runner import run
    with pytest.raises(ValueError, match="device must be"):
        run("random", "CartPole-v1", [0], total_steps=1, out_dir=str(tmp_path), device="tpu")
