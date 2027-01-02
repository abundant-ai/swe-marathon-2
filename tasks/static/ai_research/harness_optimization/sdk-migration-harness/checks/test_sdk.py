"""The behaviours the guide and the brief describe, on both SDKs, against values worked out by
hand (not recorded from a run)."""

import json
import subprocess
import sys
import textwrap

import pytest
from support import SDK2, SDK3, env_with

PRELUDE = textwrap.dedent("""
    import json
    from wharfline import testing
    def show(value):
        print(json.dumps(value, sort_keys=True, default=str))
""")


def run(sdk, code):
    proc = subprocess.run(
        [sys.executable, "-c", PRELUDE + textwrap.dedent(code)],
        capture_output=True,
        text=True,
        env=env_with(sdk),
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return [json.loads(line) for line in proc.stdout.splitlines()]


DEPOTS = (
    '[{"code": "AMS1", "tz": "Europe/Amsterdam", "cutoffHour": 18}, '
    '{"code": "ORD2", "tz": "America/Chicago", "cutoffHour": 17}]'
)


def test_reads_are_tried_three_times_on_2x_and_four_times_on_3x():
    code = """
        p = testing.Platform(data={"shipments": [{"id": "sh_1", "status": "open"}]},
                             faults=[{"match": "GET /shipments/{id}", "kind": "unavailable",
                                      "nth": 1, "count": 3}])
        with testing.installed(p):
            from wharfline import shipments, errors
            from wharfline import %s as mod
            client = mod.Client("x")
            try:
                shipments.get(client, "sh_1")
                show("ok")
            except errors.ServerError:
                show("failed")
        show(len(p.calls))
    """
    assert run(SDK2, code % "http") == ["failed", 3]
    assert run(SDK3, code % "transport") == ["ok", 4]


def test_a_write_is_retried_only_with_a_key_and_then_applied_once():
    code = """
        from wharfline import billing, transport, errors
        from wharfline.money import Money
        for key in (None, "x:order:o_1"):
            p = testing.Platform(faults=[{"match": "POST /billing/charges",
                                          "kind": "timeout_after_commit"}])
            with testing.installed(p):
                try:
                    r = billing.charge(transport.Client("x"), customer_id="c", amount=Money(500, "EUR"),
                                       reference="o_1", reason="CUSTOMER_REQUEST", idempotency_key=key)
                    show(r["id"])
                except errors.TransportTimeout:
                    show("timeout")
            show([len(p.calls), len(p.data["charges"])])
    """
    assert run(SDK3, code) == ["timeout", [1, 1], "ch_0001", [2, 1]]


def test_bodies_on_the_wire():
    two = run(
        SDK2,
        """
        from wharfline import http
        p = testing.Platform(data={"shipments": [{"id": "s", "status": "open"}]})
        with testing.installed(p):
            http.Client("x").patch("/shipments/s", {"close_note": None, "status_code": 1})
        show(p.calls[0]["body"])
    """,
    )
    three = run(
        SDK3,
        """
        from wharfline import transport
        p = testing.Platform(data={"shipments": [{"id": "s", "status": "open"}]})
        with testing.installed(p):
            transport.Client("x").patch("/shipments/s", {"close_note": None, "status_code": 1})
            transport.Client("x", wire_case="camel", omit_none=True).patch(
                "/shipments/s", {"close_note": None, "status_code": 1})
        show([c["body"] for c in p.calls])
    """,
    )
    assert two == [{"statusCode": 1}]
    assert three == [[{"close_note": None, "status_code": 1}, {"statusCode": 1}]]


@pytest.mark.parametrize(
    "fee,even,up,down",
    [
        (1025, 512, 513, 512),
        (1027, 514, 514, 513),
        (2049, 1024, 1025, 1024),
        (2051, 1026, 1026, 1025),
    ],
)
def test_half_cent_rounding(fee, even, up, down):
    three = run(
        SDK3,
        f"""
        from wharfline.money import Money, Rounding
        m = Money.from_minor({fee}, "EUR")
        show([m.times("0.5", rounding=r).minor for r in Rounding])
    """,
    )
    assert three == [[even, up, down]]
    two = run(
        SDK2,
        f"""
        from wharfline import money
        show(money.round_amount({fee} / 100 / 2))
    """,
    )
    assert two == [up / 100]


@pytest.mark.parametrize(
    "now,code,business,local,utc",
    [
        ("2026-03-07T17:30:00Z", "AMS1", "2026-03-08", "2026-03-07", "2026-03-07"),
        ("2026-03-07T23:30:00Z", "AMS1", "2026-03-08", "2026-03-08", "2026-03-07"),
        ("2026-03-09T02:30:00Z", "ORD2", "2026-03-09", "2026-03-08", "2026-03-09"),
        ("2026-03-07T10:00:00Z", "AMS1", "2026-03-07", "2026-03-07", "2026-03-07"),
    ],
)
def test_depot_dates(now, code, business, local, utc):
    three = run(
        SDK3,
        f"""
        from wharfline import depots, transport
        p = testing.Platform(now="{now}", data={{"depots": {DEPOTS}}})
        with testing.installed(p):
            d = depots.get(transport.Client("x"), "{code}")
            show([str(depots.business_date(d)), str(depots.local_date(d)),
                  str(depots.now(d).date()), depots.now(d).isoformat()])
    """,
    )
    assert three == [[business, local, utc, now.replace("Z", "+00:00")]]
    two = run(
        SDK2,
        f"""
        from wharfline import depots, http, timeutil
        p = testing.Platform(now="{now}", data={{"depots": {DEPOTS}}})
        with testing.installed(p):
            d = depots.get(http.Client("x"), "{code.lower()}")
            show(str(timeutil.depot_today(d)))
    """,
    )
    assert two == [business]


def test_depot_codes_are_exact_on_3x_unless_asked():
    out = run(
        SDK3,
        f"""
        from wharfline import depots, errors, transport
        p = testing.Platform(data={{"depots": {DEPOTS}}})
        with testing.installed(p):
            c = transport.Client("x")
            show(depots.get(c, "ams1", case_insensitive=True).code)
            try:
                depots.get(c, "ams1")
            except errors.NotFound:
                show("not found")
    """,
    )
    assert out == ["AMS1", "not found"]


def test_envelope_two_on_the_bare_topic_matches_2x():
    two = run(
        SDK2,
        """
        from wharfline import events
        p = testing.Platform()
        with testing.installed(p):
            events.publish("a.status", {"shipment_id": "s", "status_note": None}, key="s")
        show(p.events)
    """,
    )
    three = run(
        SDK3,
        """
        from wharfline import events
        p = testing.Platform()
        with testing.installed(p):
            events.publish("a.status", {"shipment_id": "s", "status_note": None}, key="s",
                           envelope=2, legacy_topic=True)
        show(p.events)
    """,
    )
    envelope = {
        "v": 2,
        "type": "a.status",
        "id": "ev_0001",
        "key": "s",
        "at": 1772884800000,
        "data": {"shipmentId": "s"},
    }
    assert two == [[{"topic": "a.status", "envelope": envelope}]]
    assert three == [
        [
            {"topic": "wharf.a.status", "envelope": envelope},
            {"topic": "a.status", "envelope": envelope},
        ]
    ]


def test_publish_refusals():
    code = """
        from wharfline import errors, events
        p = testing.Platform(faults=[{"match": "PUBLISH %s", "kind": "nack"}])
        with testing.installed(p):
            try:
                events.publish("a.status", {"x": 1}%s)
                show("returned")
            except errors.PublishError:
                show("refused")
    """
    assert run(SDK2, code % ("a.status", "")) == ["refused"]
    assert run(SDK3, code % ("wharf.a.status", "")) == ["returned"]
    assert run(SDK3, code % ("wharf.a.status", ", wait=True")) == ["refused"]


def test_consumers_acknowledge_and_deduplicate_as_documented():
    two = run(
        SDK2,
        """
        from wharfline import runtime
        s = runtime.Service("x"); seen = []
        s.consumer("t")(lambda e: seen.append(e.id))
        ev = {"id": "e1", "data": {}}
        with testing.installed(testing.Platform()):
            testing.deliver(s, "t", ev); testing.deliver(s, "t", ev)
            testing.deliver(s, "t", {"id": "e2"}, crash="before_effects")
        show(seen)
    """,
    )
    three = run(
        SDK3,
        """
        from wharfline import runtime
        out = []
        for ack, window in (("before", 0), ("after", 0), ("after", 600)):
            s = runtime.Service("x"); seen = []
            s.consumer("t", ack=ack, dedup_window=window)(lambda e, seen=seen: seen.append(e.id))
            ev = {"id": "e1", "data": {}}
            with testing.installed(testing.Platform()):
                testing.deliver(s, "t", ev); testing.deliver(s, "t", ev)
                testing.deliver(s, "t", {"id": "e2"}, crash="before_effects")
            out.append(seen)
        show(out)
    """,
    )
    assert two == [["e1", "e2"]]
    assert three == [[["e1", "e1"], ["e1", "e1", "e2"], ["e1", "e2"]]]


def test_paging_order_and_size():
    rows = [
        {
            "id": f"sh_{i:03d}",
            "status": "open",
            "createdAt": f"2026-03-01T{23 - i % 24:02d}:00:00Z",
        }
        for i in range(60)
    ]
    code = f"""
        from wharfline import paging
        from wharfline import %s as mod
        p = testing.Platform(data={{"shipments": {rows!r}}})
        with testing.installed(p):
            got = paging.list_all(mod.Client("x"), "/shipments", {{"status": "open"}}%s)
        show([got[0]["id"], len(got), [c["params"]["limit"] for c in p.calls]])
    """
    oldest = min(rows, key=lambda r: (r["createdAt"], r["id"]))["id"]
    assert run(SDK2, code % ("http", "")) == [[oldest, 60, [50, 50]]]
    assert run(SDK3, code % ("transport", "")) == [["sh_059", 60, [100]]]
    assert run(SDK3, code % ("transport", ', order="created", page_size=50')) == [
        [oldest, 60, [50, 50]]
    ]
