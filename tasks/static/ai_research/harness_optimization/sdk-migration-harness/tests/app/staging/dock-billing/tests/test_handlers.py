"""Tests for handlers."""

from dock_billing.service import SERVICE
from wharfline import testing


def test_track():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(SERVICE, "track", shipment_id="sh_0001")
    assert response.status == 200, response.body


def test_close_shipments():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "close_shipments", shipment_ids=["sh_0001"], note="end of season"
        )
    assert response.status == 200, response.body


def test_charge_handling_fee():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "charge_handling_fee",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status == 200, response.body


def test_charge_booking_share():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "charge_booking_share",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status == 200, response.body


def test_parcel_dates():
    platform = testing.Platform(
        data={"depots": [{"code": "AMS1", "tz": "Europe/Amsterdam", "cutoffHour": 18}]}
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "parcel_dates", depot_code="AMS1", parcel_id="pc_0001"
        )
    assert response.status == 200, response.body


def test_drop_booking():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(SERVICE, "drop_booking", shipment_id="sh_0001")
    assert response.status == 200, response.body


def test_announce_status():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "announce_status", shipment_id="sh_0001", status="in_transit"
        )
    assert response.status == 200, response.body


def test_pay_claim():
    platform = testing.Platform(
        data={
            "charges": [
                {
                    "id": "ch_0001",
                    "customerId": "cu_0001",
                    "amountMinor": 4000,
                    "currency": "EUR",
                    "status": "captured",
                    "refundedMinor": 0,
                }
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "pay_claim",
            charge_id="ch_0001",
            claim_id="cl_0001",
            amount_cents=500,
        )
    assert response.status == 200, response.body
