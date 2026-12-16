import pytest


@pytest.fixture(scope="session")
def device():
    """Training integration tests use the GPU when JAX sees one, else the CPU."""
    import jax
    try:
        jax.devices("gpu")
        return "gpu"
    except (RuntimeError, IndexError):
        return "cpu"
