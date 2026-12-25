"""The finance ledger: append-only entries."""

from __future__ import annotations

from .money import Money
from .transport import Client, Retry


def append(
    client: Client,
    *,
    account: str,
    amount: Money,
    memo: str,
    reason: str,
    idempotency_key: str | None = None,
    retry: Retry | None = None,
) -> dict:
    """Append one entry. The ledger keeps every entry it receives; it never merges two."""
    if not isinstance(amount, Money):
        raise TypeError("amount must be wharfline.money.Money")
    body = {"account": account, "amount": amount, "memo": memo}
    return client.post(
        "/ledger/entries",
        body,
        idempotency_key=idempotency_key,
        retry=retry,
        reason=reason,
    )
