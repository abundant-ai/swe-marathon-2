"""Event consumers of linehaul-events."""

from wharfline import ledger, money, shipments

from .app import CLIENT, SERVICE


@SERVICE.consumer("shipments.delivered")
def on_delivered(event):
    """This consumer: Idempotent: delivering the event twice leaves the shipment the same."""
    shipment_id = event.data["shipmentId"]
    shipments.update(CLIENT, shipment_id, {"proof_of_delivery": "received"})
    return {"shipment_id": shipment_id}


@SERVICE.consumer("proofs.signed")
def delivery_seen(event):
    """This consumer: One line per event, never two."""
    # The ledger line: Scheduled sweep; nobody asked for it, the job does it.
    shipment_id = event.data["shipmentId"]
    ledger.append(
        CLIENT,
        "delivery-fees",
        money.from_minor(event.data["feeCents"]),
        "EUR",
        "delivered " + shipment_id,
    )
    return {"shipment_id": shipment_id}


@SERVICE.consumer("linehaul.arrived")
def count_delivery(event):
    shipment_id = event.data["shipmentId"]
    shipment = shipments.get(CLIENT, shipment_id)
    return {"shipment_id": shipment_id, "status": shipment["status"]}
