"""Tests for batch."""

from wallet_runs.service import SERVICE
from wharfline import testing


def test_shipment_status():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.run_job(SERVICE, "shipment_status", shipment_id="sh_0001")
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
        response = testing.run_job(
            SERVICE, "close_shipments", shipment_ids=["sh_0001"], note="end of season"
        )
    assert response.status == 200, response.body


def test_bill_shared_fee():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.run_job(
            SERVICE,
            "bill_shared_fee",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status == 200, response.body


def test_bill_shared_fee_odd_fee():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.run_job(
            SERVICE,
            "bill_shared_fee",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1025,
        )
    assert response.status == 200, response.body
    assert response.body["share"] == 5.13


def test_charge_return_leg():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.run_job(
            SERVICE,
            "charge_return_leg",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status == 200, response.body


def test_take_topup():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.run_job(
            SERVICE,
            "take_topup",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            amount_cents=2500,
            phone="+31600000001",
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
        response = testing.run_job(
            SERVICE,
            "refund_claim",
            charge_id="ch_0001",
            claim_id="cl_0001",
            amount_cents=500,
        )
    assert response.status == 200, response.body


def test_next_waiting():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.run_job(SERVICE, "next_waiting")
    assert response.status == 200, response.body
