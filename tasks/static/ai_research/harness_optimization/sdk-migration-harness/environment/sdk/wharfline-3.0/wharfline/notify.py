"""Customer notifications."""

from __future__ import annotations

from .transport import Client, Retry


def sms(
    client: Client,
    *,
    to: str,
    text: str,
    idempotency_key: str | None = None,
    retry: Retry | None = None,
) -> dict:
    """Send one text message. Every request that reaches the platform sends a message."""
    return client.post(
        "/notify/sms",
        {"to": to, "text": text},
        idempotency_key=idempotency_key,
        retry=retry,
    )
