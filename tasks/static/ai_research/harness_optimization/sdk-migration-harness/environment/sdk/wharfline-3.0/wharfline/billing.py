"""Charges and refunds.

charge() and refund() change money, so they take an audit ``reason`` (wharfline.audit). Amounts are
:class:`wharfline.money.Money`.
"""

from __future__ import annotations

from .money import Money
from .transport import Client, Retry


def _money(amount) -> Money:
    if not isinstance(amount, Money):
        raise TypeError("amount must be wharfline.money.Money")
    return amount


def charge(
    client: Client,
    *,
    customer_id: str,
    amount: Money,
    reference: str,
    reason: str,
    idempotency_key: str | None = None,
    retry: Retry | None = None,
) -> dict:
    """Capture ``amount`` from the customer's account. Returns the charge record."""
    body = {
        "customer_id": customer_id,
        "amount": _money(amount),
        "reference": reference,
    }
    return client.post(
        "/billing/charges",
        body,
        idempotency_key=idempotency_key,
        retry=retry,
        reason=reason,
    )


def refund(
    client: Client,
    *,
    charge_id: str,
    amount: Money,
    reason: str,
    idempotency_key: str | None = None,
    retry: Retry | None = None,
) -> dict:
    """Refund part or all of a charge. Raises ConflictError when the refund exceeds the charge."""
    body = {"charge_id": charge_id, "amount": _money(amount)}
    return client.post(
        "/billing/refunds",
        body,
        idempotency_key=idempotency_key,
        retry=retry,
        reason=reason,
    )


def get_charge(client: Client, charge_id: str) -> dict:
    """Return the charge record. Raises NotFound when there is none."""
    return client.get(f"/billing/charges/{charge_id}")
