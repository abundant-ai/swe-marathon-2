"""Tests for handlers."""

from linehaul_events.service import SERVICE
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
        response = testing.call(SERVICE, "shipment_status", shipment_id="sh_0001")
    assert response.status == 200, response.body


def test_close_batch():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "close_batch", shipment_ids=["sh_0001"], note="end of season"
        )
    assert response.status == 200, response.body


def test_post_status():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "post_status", shipment_id="sh_0001", status="in_transit"
        )
    assert response.status == 200, response.body


def test_broadcast_status():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "broadcast_status", shipment_id="sh_0001", status="in_transit"
        )
    assert response.status == 200, response.body


def test_stamp_parcel():
    platform = testing.Platform(
        data={"depots": [{"code": "AMS1", "tz": "Europe/Amsterdam", "cutoffHour": 18}]}
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "stamp_parcel", depot_code="AMS1", parcel_id="pc_0001"
        )
    assert response.status == 200, response.body
