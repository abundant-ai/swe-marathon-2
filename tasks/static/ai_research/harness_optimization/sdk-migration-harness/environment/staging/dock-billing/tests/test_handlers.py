"""Tests for handlers."""

from dock_billing.service import SERVICE
from wharfline import testing


def test_where_is():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(SERVICE, "where_is", shipment_id="sh_0001")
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


def test_bill_split_fee():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "bill_split_fee",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status == 200, response.body


def test_split_handling_charge():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "split_handling_charge",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status == 200, response.body


def test_plan_parcel_day():
    platform = testing.Platform(
        data={"depots": [{"code": "AMS1", "tz": "Europe/Amsterdam", "cutoffHour": 18}]}
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "plan_parcel_day", depot_code="AMS1", parcel_id="pc_0001"
        )
    assert response.status == 200, response.body


def test_cancel_shipment():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(SERVICE, "cancel_shipment", shipment_id="sh_0001")
    assert response.status == 200, response.body


def test_announce_status():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "announce_status", shipment_id="sh_0001", status="in_transit"
        )
    assert response.status == 200, response.body


def test_refund_claim():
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
            "refund_claim",
            charge_id="ch_0001",
            claim_id="cl_0001",
            amount_cents=500,
        )
    assert response.status == 200, response.body


def test_refund_claim_key_timeout_reaches_caller():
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
        },
        faults=[
            {"match": "POST /billing/refunds", "kind": "timeout_after_commit", "nth": 1}
        ],
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "refund_claim",
            charge_id="ch_0001",
            claim_id="cl_0001",
            amount_cents=500,
        )
    assert response.status != 200, response.body
