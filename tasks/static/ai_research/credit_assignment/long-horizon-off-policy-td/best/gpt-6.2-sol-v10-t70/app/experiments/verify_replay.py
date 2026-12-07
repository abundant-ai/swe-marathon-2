"""Compare the optional replay's evolving state and checkpoint curves to native code."""

import argparse
from tempfile import TemporaryDirectory

import numpy as np

from credit_lab import envs, exact, runner
from credit_lab.references import REFERENCES, reference
from credit_lab.references.least_squares import MAX_DIM
from credit_lab.sampling import sample_episodes
from experiments import replay
from experiments.run import measure, run_group
from experiments.suite import cases


def validate(library, extended):
    instances = [envs.key_door(30, 3), envs.umbrella(40, 2, feature="random", random_dim=16),
                 envs.discount_chain(3, 40, feature="tile", tiles_per_dim=6), envs.baird(),
                 envs.two_state(), envs.random_counterexample(25)]
    count = 0
    for instance in instances:
        for mode in ("evaluation", "control"):
            spec = runner.env_spec(instance, 0)
            methods = [(name, {}) for name in REFERENCES if not (name == "lstd" and spec.feature_dim > MAX_DIM)]
            methods += [("lstd", {"lam": .9, "retrace": True}), ("emphatic", {"lam": 0.99, "max_followon": 5}),
                        ("q_lambda", {"lam": 1.0, "alpha": .03}), ("rbis", {"lam": 1.0, "alpha": .03})]
            rng = np.random.default_rng(101)
            for name, setting in methods:
                native = reference(name, **setting)(spec, mode)
                wrapped = replay.wrap(reference(name, **setting)(spec, mode), name, spec)
                for _ in range(3):
                    if mode == "control":
                        policy = exact.greedy(native.q_values(instance.features.index, instance.features.value))
                        batch = sample_episodes(instance, instance.behavior(policy), None, 8, rng)
                    else:
                        batch = sample_episodes(instance, instance.behavior(), instance.target, 8, rng)
                    native.update(batch)
                    wrapped.update(batch)
                    np.testing.assert_allclose(wrapped.theta, native.theta, rtol=1e-8, atol=1e-9)
                    wrapped_native = getattr(wrapped, "native", wrapped)
                    for field in ("w", "A", "b"):
                        if hasattr(native, field):
                            np.testing.assert_allclose(getattr(wrapped_native, field), getattr(native, field),
                                                       rtol=1e-8, atol=1e-9)
                    count += 1
    print(f"Matched {count} paired reference updates (including each internal statistics buffer).")
    schedule = cases()
    keys = ("key50", "umbrella-random", "baird", "ctl-key50") if extended else ("key50", "ctl-key50")
    for name in keys:
        case = schedule[name]
        budget = 10000 if extended else 2000
        truth, returns = measure(case.instance, case.mode)
        configs = [(method, {}) for method in REFERENCES]
        replay.activate_replay(None)
        original = run_group(case, configs, budget, 101, truth, returns)
        replay.activate_replay(library)
        accelerated = run_group(case, configs, budget, 101, truth, returns)
        for observed, expected in zip(accelerated, original):
            assert observed["diverged"] == expected["diverged"]
            assert observed["steps"] == expected["steps"]
            np.testing.assert_allclose(np.asarray(observed["metric"], dtype=float),
                                       np.asarray(expected["metric"], dtype=float), rtol=1e-8, atol=1e-9)
        print(f"Matched all nine {name} curves at {budget} steps.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extended", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="ebd-parity-") as temporary:
        library = replay.compile_replay(temporary)
        replay.activate_replay(library)
        validate(library, args.extended)


if __name__ == "__main__":
    main()
