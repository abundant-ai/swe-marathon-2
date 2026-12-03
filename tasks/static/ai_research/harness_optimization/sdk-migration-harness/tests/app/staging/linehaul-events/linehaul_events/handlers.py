"""HTTP handlers of linehaul-events."""

from wharfline import depots, errors, events, shipments, timeutil

from .app import CLIENT, SERVICE


@SERVICE.handler("shipment_status")
def shipment_status(shipment_id):
    shipment = shipments.get(CLIENT, shipment_id)
    return {"shipment_id": shipment_id, "status": shipment["status"]}


@SERVICE.handler("close_batch")
def close_batch(shipment_ids, note=None):
    updates = [(sid, {"status": "closed", "close_note": note}) for sid in shipment_ids]
    try:
        done = len(shipments.update_many(CLIENT, updates))
    except errors.BulkError as exc:
        return {"closed": exc.index, "failed_at": shipment_ids[exc.index]}
    return {"closed": done, "failed_at": None}


@SERVICE.handler("post_status")
def post_status(shipment_id, status, note=None):
    try:
        events.publish(
            "linehaul.status",
            {"shipment_id": shipment_id, "status": status, "status_note": note},
            key=shipment_id,
        )
    except errors.PublishError:
        return {"shipment_id": shipment_id, "published": False}
    return {"shipment_id": shipment_id, "published": True}


@SERVICE.handler("broadcast_status")
def broadcast_status(shipment_id, status, note=None):
    try:
        events.publish(
            "linehaul.updates",
            {"shipment_id": shipment_id, "status": status, "status_note": note},
            key=shipment_id,
        )
    except errors.PublishError:
        return {"shipment_id": shipment_id, "published": False}
    return {"shipment_id": shipment_id, "published": True}


@SERVICE.handler("stamp_parcel")
def stamp_parcel(depot_code, parcel_id):
    depot = depots.get(CLIENT, depot_code)
    # The shift report is filed under the calendar day at the depot, cut-off or not.
    ship_day = timeutil.depot_today(depot)
    roster_day = timeutil.depot_today(depot)
    stamped = timeutil.depot_now(depot)
    return {
        "parcel_id": parcel_id,
        "ship_day": ship_day.isoformat(),
        "roster_day": roster_day.isoformat(),
        "stamped_at": stamped.isoformat(),
    }
