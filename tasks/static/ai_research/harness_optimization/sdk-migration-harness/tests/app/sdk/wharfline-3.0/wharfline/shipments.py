"""Shipments: read, update, cancel."""

from __future__ import annotations

from .errors import BulkError, GoneError, PlatformError
from .transport import Client, Retry


def get(client: Client, shipment_id: str, *, include_cancelled: bool = False) -> dict:
    """Return the shipment. A cancelled shipment raises GoneError unless include_cancelled=True."""
    record = client.get(f"/shipments/{shipment_id}")
    if record.get("status") == "cancelled" and not include_cancelled:
        raise GoneError(f"shipment {shipment_id} was cancelled", body=record)
    return record


def update(
    client: Client,
    shipment_id: str,
    fields: dict,
    *,
    idempotency_key: str | None = None,
    retry: Retry | None = None,
) -> dict:
    return client.patch(
        f"/shipments/{shipment_id}",
        fields,
        idempotency_key=idempotency_key,
        retry=retry,
    )


def cancel(
    client: Client,
    shipment_id: str,
    *,
    reason: str,
    idempotency_key: str | None = None,
    retry: Retry | None = None,
) -> dict:
    """Cancel an open shipment. Raises ConflictError when it is already closed."""
    return client.post(
        f"/shipments/{shipment_id}/cancel",
        {},
        idempotency_key=idempotency_key,
        retry=retry,
        reason=reason,
    )


class ItemResult:
    __slots__ = ("error", "ok", "record", "shipment_id")

    def __init__(self, shipment_id, ok, record=None, error=None):
        self.shipment_id = shipment_id
        self.ok = ok
        self.record = record
        self.error = error


class BulkResult:
    def __init__(self, items: list[ItemResult]):
        self.items = items

    @property
    def ok(self) -> bool:
        return all(item.ok for item in self.items)

    def raise_for_errors(self) -> None:
        for index, item in enumerate(self.items):
            if not item.ok:
                raise BulkError(f"update {index} failed", index=index, cause=item.error)


def update_many(
    client: Client, updates: list[tuple[str, dict]], *, stop_on_error: bool = False
) -> BulkResult:
    """Apply each (shipment_id, fields) update in order and report each outcome."""
    items = []
    for shipment_id, fields in updates:
        try:
            items.append(
                ItemResult(shipment_id, True, update(client, shipment_id, fields))
            )
        except PlatformError as exc:
            items.append(ItemResult(shipment_id, False, error=exc))
            if stop_on_error:
                break
    return BulkResult(items)
