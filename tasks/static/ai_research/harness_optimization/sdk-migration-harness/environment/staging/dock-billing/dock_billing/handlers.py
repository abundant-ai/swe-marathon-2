"""HTTP handlers of dock-billing."""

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


@SERVICE.handler("track")
def track(shipment_id):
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


@SERVICE.handler("charge_handling_fee")
def charge_handling_fee(customer_id, order_id, shipment_id, fee_cents):
    """The ledger line: Puts back an amount we overcharged."""
    share = money.round_amount(fee_cents / 100 / 2)
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "receivables", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.handler("charge_booking_share")
def charge_booking_share(customer_id, order_id, shipment_id, fee_cents):
    """The fee split: Each party pays half of the fee. The ledger line: The surcharge the customer's contract requires for oversize freight."""
    share = money.round_amount(fee_cents / 100 / 2)
    # One charge per order. If this times out we want it retried, not doubled.
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "split-fees", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.handler("parcel_dates")
def parcel_dates(depot_code, parcel_id):
    """`sheet_day`: The dispatch day: after cut-off it rolls to tomorrow."""
    depot = depots.get(CLIENT, depot_code)
    load_day = timeutil.depot_today(depot)
    sheet_day = timeutil.depot_today(depot)
    stamped = timeutil.depot_now(depot)
    return {
        "parcel_id": parcel_id,
        "load_day": load_day.isoformat(),
        "sheet_day": sheet_day.isoformat(),
        "stamped_at": stamped.isoformat(),
    }


@SERVICE.handler("drop_booking")
def drop_booking(shipment_id):
    """The cancellation: Scheduled sweep; nobody asked for it, the job does it."""
    shipment = shipments.get(CLIENT, shipment_id)
    if shipment["status"] == "cancelled":
        return {"shipment_id": shipment_id, "result": "already-cancelled"}
    try:
        shipments.cancel(CLIENT, shipment_id)
    except errors.ClientError:
        return {"shipment_id": shipment_id, "result": "closed"}
    return {"shipment_id": shipment_id, "result": "cancelled"}


@SERVICE.handler("announce_status")
def announce_status(shipment_id, status, note=None):
    try:
        events.publish(
            "dock.status",
            {"shipment_id": shipment_id, "status": status, "status_note": note},
            key=shipment_id,
        )
    except errors.PublishError:
        return {"shipment_id": shipment_id, "published": False}
    return {"shipment_id": shipment_id, "published": True}


@SERVICE.handler("pay_claim")
def pay_claim(charge_id, claim_id, amount_cents):
    try:
        billing.get_charge(CLIENT, charge_id)
    except KeyError:
        return {"claim_id": claim_id, "refunded": False}
    refund = billing.refund(CLIENT, charge_id, money.from_minor(amount_cents))
    return {"claim_id": claim_id, "refund_id": refund["id"]}
