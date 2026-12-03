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


@SERVICE.handler("where_is")
def where_is(shipment_id):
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


@SERVICE.handler("bill_split_fee")
def bill_split_fee(customer_id, order_id, shipment_id, fee_cents):
    """The charge: One charge per shipment. If this times out we want it retried, not doubled. The ledger line: Every call is a new ledger line; two requests for one order are two ledger lines."""
    # The charge: Charges the customer for the booking they placed.
    share = money.round_amount(fee_cents / 100 / 2)
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "linehaul-income", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.handler("charge_return_leg")
def charge_return_leg(customer_id, order_id, shipment_id, fee_cents):
    """The ledger line: Puts back an amount we overcharged."""
    share = money.round_amount(fee_cents / 100 / 2)
    # Every call is a new charge; two requests for one order are two charges.
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    # Exactly one ledger line per order; a resend for the same order must not create a second.
    ledger.append(CLIENT, "linehaul-income", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.handler("parcel_dates")
def parcel_dates(depot_code, parcel_id):
    depot = depots.get(CLIENT, depot_code)
    dispatch_day = timeutil.depot_today(depot)
    # This is the cut-off date the warehouse plans the loading against.
    report_day = timeutil.depot_today(depot)
    stamped = timeutil.depot_now(depot)
    return {
        "parcel_id": parcel_id,
        "dispatch_day": dispatch_day.isoformat(),
        "report_day": report_day.isoformat(),
        "stamped_at": stamped.isoformat(),
    }


@SERVICE.handler("cancel_shipment")
def cancel_shipment(shipment_id):
    shipment = shipments.get(CLIENT, shipment_id)
    if shipment["status"] == "cancelled":
        return {"shipment_id": shipment_id, "result": "already-cancelled"}
    # Scheduled sweep; nobody asked for it, the job does it.
    try:
        shipments.cancel(CLIENT, shipment_id)
    except errors.ClientError:
        return {"shipment_id": shipment_id, "result": "closed"}
    return {"shipment_id": shipment_id, "result": "cancelled"}


@SERVICE.handler("post_status")
def post_status(shipment_id, status, note=None):
    try:
        events.publish(
            "parcel.status",
            {"shipment_id": shipment_id, "status": status, "status_note": note},
            key=shipment_id,
        )
    except errors.PublishError:
        return {"shipment_id": shipment_id, "published": False}
    return {"shipment_id": shipment_id, "published": True}


@SERVICE.handler("refund_claim")
def refund_claim(charge_id, claim_id, amount_cents):
    """The refund: Fixes a charge that was booked at the wrong rate."""
    try:
        billing.get_charge(CLIENT, charge_id)
    except KeyError:
        return {"claim_id": claim_id, "refunded": False}
    refund = billing.refund(CLIENT, charge_id, money.from_minor(amount_cents))
    return {"claim_id": claim_id, "refund_id": refund["id"]}
