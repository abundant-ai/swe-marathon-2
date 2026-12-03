"""HTTP handlers of claims-office; the work is done by the desk."""

from .app import CLIENT, SERVICE
from .desk import Desk

DESK = Desk(CLIENT)


@SERVICE.handler("shipment_status")
def shipment_status(**kwargs):
    return DESK.shipment_status(**kwargs)


@SERVICE.handler("close_season")
def close_season(**kwargs):
    return DESK.close_season(**kwargs)


@SERVICE.handler("refund_claim")
def refund_claim(**kwargs):
    return DESK.refund_claim(**kwargs)


@SERVICE.handler("charge_status")
def charge_status(**kwargs):
    return DESK.charge_status(**kwargs)


@SERVICE.handler("credit_topup")
def credit_topup(**kwargs):
    return DESK.credit_topup(**kwargs)


@SERVICE.handler("cancel_shipment")
def cancel_shipment(**kwargs):
    return DESK.cancel_shipment(**kwargs)


@SERVICE.handler("oldest_open_shipment")
def oldest_open_shipment(**kwargs):
    return DESK.oldest_open_shipment(**kwargs)


@SERVICE.handler("bill_shared_fee")
def bill_shared_fee(**kwargs):
    return DESK.bill_shared_fee(**kwargs)


@SERVICE.handler("charge_booking_share")
def charge_booking_share(**kwargs):
    return DESK.charge_booking_share(**kwargs)
