"""Errors shared by the client and the runtime service."""


class ApplicationFailure(Exception):
    """An application operation violates its contract or cannot complete."""


class InfrastructureFailure(Exception):
    """The runtime cannot provide a valid execution environment."""


class ProviderFailure(InfrastructureFailure):
    """The model provider could not complete a request."""
