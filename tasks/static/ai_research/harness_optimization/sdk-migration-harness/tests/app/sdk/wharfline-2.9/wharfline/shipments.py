"""Shipments: read, update, cancel."""

from .errors import BulkError, PlatformError


def get(client, shipment_id):
    """Return the shipment record, whatever its status."""
    return client.get("/shipments/" + shipment_id)


def update(client, shipment_id, fields):
    return client.patch("/shipments/" + shipment_id, fields)


def cancel(client, shipment_id):
    """Cancel an open shipment. Raises ClientError(409) when it is already closed."""
    return client.post("/shipments/" + shipment_id + "/cancel", {})


def update_many(client, updates):
    """Apply each (shipment_id, fields) update in order. Stops at the first failure and raises
    BulkError with the index of the update that failed. Returns the updated records."""
    records = []
    for index, (shipment_id, fields) in enumerate(updates):
        try:
            records.append(update(client, shipment_id, fields))
        except PlatformError as exc:
            raise BulkError(f"update {index} failed", index=index, cause=exc) from exc
    return records
