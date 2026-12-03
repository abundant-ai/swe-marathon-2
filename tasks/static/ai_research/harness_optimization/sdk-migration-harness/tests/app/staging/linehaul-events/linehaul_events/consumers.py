"""Event consumers of linehaul-events."""

from wharfline import ledger, money, shipments

from .app import CLIENT, SERVICE


@SERVICE.consumer("linehaul.arrived")
def on_delivered(event):
    shipment_id = event.data["shipmentId"]
    shipment = shipments.get(CLIENT, shipment_id)
    return {"shipment_id": shipment_id, "status": shipment["status"]}


@SERVICE.consumer("proofs.signed")
def on_proof(event):
    """The ledger line: Scheduled sweep; nobody asked for it, the job does it."""
    shipment_id = event.data["shipmentId"]
    ledger.append(
        CLIENT,
        "delivery-fees",
        money.from_minor(event.data["feeCents"]),
        "EUR",
        "delivered " + shipment_id,
    )
    return {"shipment_id": shipment_id}


@SERVICE.consumer("shipments.delivered")
def delivery_seen(event):
    """This consumer: Replays are harmless: the update writes the same fields again."""
    shipment_id = event.data["shipmentId"]
    shipments.update(CLIENT, shipment_id, {"proof_of_delivery": "received"})
    return {"shipment_id": shipment_id}
