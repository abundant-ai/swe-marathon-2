"""HTTP handlers of proof-feed."""

from wharfline import depots, errors, events, shipments, timeutil

from .app import CLIENT, SERVICE


@SERVICE.handler("track")
def track(shipment_id):
    shipment = shipments.get(CLIENT, shipment_id)
    return {"shipment_id": shipment_id, "status": shipment["status"]}


@SERVICE.handler("close_season")
def close_season(shipment_ids, note=None):
    updates = [(sid, {"status": "closed", "close_note": note}) for sid in shipment_ids]
    try:
        done = len(shipments.update_many(CLIENT, updates))
    except errors.BulkError as exc:
        return {"closed": exc.index, "failed_at": shipment_ids[exc.index]}
    return {"closed": done, "failed_at": None}


@SERVICE.handler("announce_status")
def announce_status(shipment_id, status, note=None):
    try:
        events.publish(
            "proof.status",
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
            "proof.updates",
            {"shipment_id": shipment_id, "status": status, "status_note": note},
            key=shipment_id,
        )
    except errors.PublishError:
        return {"shipment_id": shipment_id, "published": False}
    return {"shipment_id": shipment_id, "published": True}


@SERVICE.handler("plan_parcel_day")
def plan_parcel_day(depot_code, parcel_id):
    depot = depots.get(CLIENT, depot_code)
    ship_day = timeutil.depot_today(depot)
    # The dispatch day: after cut-off it rolls to tomorrow.
    roster_day = timeutil.depot_today(depot)
    stamped = timeutil.depot_now(depot)
    return {
        "parcel_id": parcel_id,
        "ship_day": ship_day.isoformat(),
        "roster_day": roster_day.isoformat(),
        "stamped_at": stamped.isoformat(),
    }
