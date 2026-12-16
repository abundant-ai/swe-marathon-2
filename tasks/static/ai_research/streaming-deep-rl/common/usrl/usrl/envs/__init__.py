"""Environments.  Training uses the functional environments in device.py.

Env ids are ``<backend>/<name>`` (tasks.py lists aliases):

* classic control: ``JAX/CartPole-v1``, ``JAX/MountainCar-v0``, ``JAX/Acrobot-v1``
* MinAtar: ``Gymnax/Breakout-MinAtar``
* MuJoCo-style continuous control: ``Brax/hopper``
"""

from __future__ import annotations

from ..tasks import BACKEND_SUITES


def infer_suite(env_id: str) -> str:
    prefix = env_id.partition("/")[0]
    if prefix not in BACKEND_SUITES:
        raise ValueError(f"cannot infer the suite of {env_id!r}; known backends: {sorted(BACKEND_SUITES)}")
    return BACKEND_SUITES[prefix]
