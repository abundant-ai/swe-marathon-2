"""Leases for scheduled jobs: only one holder at a time, until the lease expires."""


class Lease:
    def __init__(self, client, name, record):
        self.client = client
        self.name = name
        self.expires_at = int(record["expiresAt"])

    def renew(self, until):
        """Keep the lease until ``until`` (epoch seconds)."""
        record = self.client.post(
            "/leases/" + self.name + "/renew", {"expires_at": int(until)}
        )
        self.expires_at = int(record["expiresAt"])
        return self


def acquire(client, name, ttl):
    """Take the lease for ``ttl`` seconds. Raises ClientError(409) when someone else holds it."""
    record = client.post("/leases/" + name, {"ttl_seconds": int(ttl)})
    return Lease(client, name, record)
