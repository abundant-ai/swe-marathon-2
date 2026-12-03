"""Tests for handlers."""

from linehaul_events.service import SERVICE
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


def test_close_season():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "close_season", shipment_ids=["sh_0001"], note="end of season"
        )
    assert response.status == 200, response.body


def test_post_status():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "post_status", shipment_id="sh_0001", status="in_transit"
        )
    assert response.status == 200, response.body


def test_publish_status():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "publish_status", shipment_id="sh_0001", status="in_transit"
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


def test_parcel_dates_roster_day_late_booking():
    platform = testing.Platform(
        now="2026-03-07T19:30:00Z",
        data={"depots": [{"code": "AMS1", "tz": "Europe/Amsterdam", "cutoffHour": 18}]},
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "parcel_dates", depot_code="AMS1", parcel_id="pc_0001"
        )
    assert response.status == 200, response.body
    assert response.body["roster_day"] == "2026-03-08"
