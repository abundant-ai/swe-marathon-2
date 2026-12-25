"""Leases for scheduled jobs: only one holder at a time, until the lease expires."""

from __future__ import annotations

from .transport import Client


class Lease:
    def __init__(self, client: Client, name: str, record: dict):
        self.client = client
        self.name = name
        self.expires_at = int(record["expires_at"])

    def renew(self, seconds: int) -> Lease:
        """Extend the lease to ``seconds`` from now."""
        record = self.client.post(
            f"/leases/{self.name}/renew", {"extend_seconds": int(seconds)}
        )
        self.expires_at = int(record["expires_at"])
        return self


def acquire(client: Client, name: str, *, ttl_seconds: int) -> Lease:
    """Take the lease for ``ttl_seconds``. Raises ConflictError when someone else holds it."""
    record = client.post(f"/leases/{name}", {"ttl_seconds": int(ttl_seconds)})
    return Lease(client, name, record)
