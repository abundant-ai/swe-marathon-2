"""Event consumers of proof-feed."""

from wharfline import ledger, money, shipments

from .app import CLIENT, SERVICE


@SERVICE.consumer("linehaul.arrived")
def delivery_seen(event):
    # This consumer: Feeds the ops dashboard only; the dashboard counts redeliveries itself.
    shipment_id = event.data["shipmentId"]
    shipment = shipments.get(CLIENT, shipment_id)
    return {"shipment_id": shipment_id, "status": shipment["status"]}


@SERVICE.consumer("proofs.signed")
def record_delivery(event):
    # This consumer: Not safe to run twice for one event: it posts money.
    shipment_id = event.data["shipmentId"]
    ledger.append(
        CLIENT,
        "nightly-reconciliation",
        money.from_minor(event.data["feeCents"]),
        "EUR",
        "delivered " + shipment_id,
    )
    return {"shipment_id": shipment_id}


@SERVICE.consumer("shipments.delivered")
def on_proof(event):
    shipment_id = event.data["shipmentId"]
    shipments.update(CLIENT, shipment_id, {"proof_of_delivery": "received"})
    return {"shipment_id": shipment_id}
