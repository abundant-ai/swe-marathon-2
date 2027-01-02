"""HTTP handlers of claims-office; the work is done by the desk."""

from .app import CLIENT, SERVICE
from .desk import Desk

DESK = Desk(CLIENT)


@SERVICE.handler("track")
def track(**kwargs):
    return DESK.track(**kwargs)


@SERVICE.handler("close_batch")
def close_batch(**kwargs):
    return DESK.close_batch(**kwargs)


@SERVICE.handler("pay_claim")
def pay_claim(**kwargs):
    return DESK.pay_claim(**kwargs)


@SERVICE.handler("charge_state")
def charge_state(**kwargs):
    return DESK.charge_state(**kwargs)


@SERVICE.handler("record_wallet_topup")
def record_wallet_topup(**kwargs):
    return DESK.record_wallet_topup(**kwargs)


@SERVICE.handler("drop_booking")
def drop_booking(**kwargs):
    return DESK.drop_booking(**kwargs)


@SERVICE.handler("oldest_open_shipment")
def oldest_open_shipment(**kwargs):
    return DESK.oldest_open_shipment(**kwargs)


@SERVICE.handler("charge_handling_fee")
def charge_handling_fee(**kwargs):
    return DESK.charge_handling_fee(**kwargs)


@SERVICE.handler("charge_booking_share")
def charge_booking_share(**kwargs):
    return DESK.charge_booking_share(**kwargs)
