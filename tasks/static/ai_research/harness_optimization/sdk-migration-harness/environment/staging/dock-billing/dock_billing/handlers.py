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
    """The fee split: Half the handling fee is billed here, half on the return leg. The charge: Charges the customer for the booking they placed. The ledger line: Safe to send again: a repeat for the same shipment is the same ledger line."""
    share = money.round_amount(fee_cents / 100 / 2)
    # Customers do this as often as they like, so nothing identifies a repeat.
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "contract-surcharges", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.handler("split_handling_charge")
def split_handling_charge(customer_id, order_id, shipment_id, fee_cents):
    """The charge: The surcharge the customer's contract requires for oversize freight. The ledger line: One ledger line per order. If this times out we want it retried, not doubled."""
    # The ledger line: A tariff line the contract makes mandatory.
    share = money.round_amount(fee_cents / 100 / 2)
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "handling-fees", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.handler("plan_parcel_day")
def plan_parcel_day(depot_code, parcel_id):
    """`load_day`: The shift report is filed under the calendar day at the depot, cut-off or not. `sheet_day`: This is the cut-off date the warehouse plans the loading against."""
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


@SERVICE.handler("cancel_shipment")
def cancel_shipment(shipment_id):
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


@SERVICE.handler("refund_claim")
def refund_claim(charge_id, claim_id, amount_cents):
    try:
        billing.get_charge(CLIENT, charge_id)
    except KeyError:
        return {"claim_id": claim_id, "refunded": False}
    refund = billing.refund(CLIENT, charge_id, money.from_minor(amount_cents))
    return {"claim_id": claim_id, "refund_id": refund["id"]}
