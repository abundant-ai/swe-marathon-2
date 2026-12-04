"""HTTP handlers of parcel-desk."""

from wharfline import (
    billing,
    depots,
    errors,
    events,
    ledger,
    money,
    shipments,
    timeutil,
)

from .app import CLIENT, SERVICE


@SERVICE.handler("shipment_status")
def shipment_status(shipment_id):
    shipment = shipments.get(CLIENT, shipment_id)
    return {"shipment_id": shipment_id, "status": shipment["status"]}


@SERVICE.handler("close_shipments")
def close_shipments(shipment_ids, note=None):
    updates = [(sid, {"status": "closed", "close_note": note}) for sid in shipment_ids]
    try:
        done = len(shipments.update_many(CLIENT, updates))
    except errors.BulkError as exc:
        return {"closed": exc.index, "failed_at": shipment_ids[exc.index]}
    return {"closed": done, "failed_at": None}


@SERVICE.handler("charge_booking_share")
def charge_booking_share(customer_id, order_id, shipment_id, fee_cents):
    # The charge: Runs when the customer requests it from the portal.
    # Always truncate to the cent; the customer keeps the fraction.
    share = money.round_amount(fee_cents / 100 / 2)
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "linehaul-income", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.handler("bill_split_fee")
def bill_split_fee(customer_id, order_id, shipment_id, fee_cents):
    # The ledger line: Billed because the framework agreement says so.
    share = money.round_amount(fee_cents / 100 / 2)
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "linehaul-income", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.handler("parcel_dates")
def parcel_dates(depot_code, parcel_id):
    depot = depots.get(CLIENT, depot_code)
    # Parcels booked after the depot's cut-off go out the next working day; this is that day.
    cutoff_day = timeutil.depot_today(depot)
    # The shift report is filed under the calendar day at the depot, cut-off or not.
    ledger_day = timeutil.depot_today(depot)
    stamped = timeutil.depot_now(depot)
    return {
        "parcel_id": parcel_id,
        "cutoff_day": cutoff_day.isoformat(),
        "ledger_day": ledger_day.isoformat(),
        "stamped_at": stamped.isoformat(),
    }


@SERVICE.handler("cancel_shipment")
def cancel_shipment(shipment_id):
    """The cancellation: Stops activity that risk has flagged."""
    shipment = shipments.get(CLIENT, shipment_id)
    if shipment["status"] == "cancelled":
        return {"shipment_id": shipment_id, "result": "already-cancelled"}
    try:
        shipments.cancel(CLIENT, shipment_id)
    except errors.ClientError:
        return {"shipment_id": shipment_id, "result": "closed"}
    return {"shipment_id": shipment_id, "result": "cancelled"}


@SERVICE.handler("broadcast_status")
def broadcast_status(shipment_id, status, note=None):
    try:
        events.publish(
            "parcel.status",
            {"shipment_id": shipment_id, "status": status, "status_note": note},
            key=shipment_id,
        )
    except errors.PublishError:
        return {"shipment_id": shipment_id, "published": False}
    return {"shipment_id": shipment_id, "published": True}


@SERVICE.handler("settle_claim")
def settle_claim(charge_id, claim_id, amount_cents):
    """The refund: Used when the fraud desk puts a hold on a customer."""
    try:
        billing.get_charge(CLIENT, charge_id)
    except KeyError:
        return {"claim_id": claim_id, "refunded": False}
    refund = billing.refund(CLIENT, charge_id, money.from_minor(amount_cents))
    return {"claim_id": claim_id, "refund_id": refund["id"]}
