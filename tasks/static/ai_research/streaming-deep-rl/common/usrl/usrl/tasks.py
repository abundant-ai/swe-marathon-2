"""Canonical task identifiers: ``<backend>/<name>``, with the common names as aliases."""
BACKEND_SUITES = {
    "JAX": "classic", "Gymnax": "minatar", "Brax": "mujoco",
}

ALIASES = {
    'CartPole-v1': 'JAX/CartPole-v1',
    'Acrobot-v1': 'JAX/Acrobot-v1',
    'MountainCar-v0': 'JAX/MountainCar-v0',
    'MinAtar/Asterix-v1': 'Gymnax/Asterix-MinAtar',
    'MinAtar/Breakout-v1': 'Gymnax/Breakout-MinAtar',
    'MinAtar/Freeway-v1': 'Gymnax/Freeway-MinAtar',
    'MinAtar/Seaquest-v1': 'Gymnax/Seaquest-MinAtar',
    'MinAtar/SpaceInvaders-v1': 'Gymnax/SpaceInvaders-MinAtar',
    'Ant-v4': 'Brax/ant',
    'HalfCheetah-v4': 'Brax/halfcheetah',
    'Hopper-v4': 'Brax/hopper',
    'Humanoid-v4': 'Brax/humanoid',
    'HumanoidStandup-v4': 'Brax/humanoidstandup',
    'InvertedDoublePendulum-v4': 'Brax/inverted_double_pendulum',
    'InvertedPendulum-v4': 'Brax/inverted_pendulum',
    'Pusher-v4': 'Brax/pusher',
    'Reacher-v4': 'Brax/reacher',
    'Walker2d-v4': 'Brax/walker2d',
}
SOURCES = {v: k for k, v in ALIASES.items()}


def canonical_id(env_id):
    if env_id in ALIASES:
        return ALIASES[env_id]
    prefix, separator, name = env_id.partition("/")
    if prefix in BACKEND_SUITES and separator and name:
        return env_id
    raise ValueError(f"No environment registered for {env_id!r}. Use JAX/<classic control task>, "
                     "Gymnax/<game>-MinAtar or Brax/<task>, e.g. JAX/CartPole-v1, Gymnax/Breakout-MinAtar, Brax/hopper.")


def source_id(env_id):
    return SOURCES.get(env_id, env_id)
