"""Build services: draw a spec, render its 2.x tree, its gold 3.0 migration and one-site mutants,
write the scenarios that exercise every site, record what the gold migration does on 3.0, and keep
only the checks that some wrong migration of their site fails.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ops import KAPPA, OPS, REASONS, Ctx, Site

HERE = Path(__file__).resolve().parent
TASK = HERE.parent.parent
SDK2 = TASK / "environment" / "sdk" / "wharfline-2.9"
SDK3 = TASK / "environment" / "sdk" / "wharfline-3.0"
CELLRUN = TASK / "environment" / "staging" / "bin" / "cellrun.py"
PYTHON = os.environ.get("FLEETGEN_PYTHON", sys.executable)

DEPOTS = [
    {"code": "AMS1", "tz": "Europe/Amsterdam", "cutoffHour": 18},
    {"code": "ORD2", "tz": "America/Chicago", "cutoffHour": 17},
    {"code": "SIN3", "tz": "Asia/Singapore", "cutoffHour": 20},
    {"code": "LHR1", "tz": "Europe/London", "cutoffHour": 16},
]

ENTRY_NAMES = {
    "charge_split": [
        "charge_handling_fee",
        "bill_split_fee",
        "charge_booking_share",
        "split_handling_charge",
        "charge_return_leg",
        "bill_shared_fee",
    ],
    "topup": ["take_topup", "credit_topup", "record_wallet_topup"],
    "refund_claim": ["refund_claim", "pay_claim", "settle_claim"],
    "charge_status": ["charge_state", "lookup_charge", "charge_status"],
    "depot_dates": ["parcel_dates", "stamp_parcel", "plan_parcel_day"],
    "oldest_open": ["next_waiting", "oldest_open_shipment", "head_of_queue"],
    "cancel_shipment": ["cancel_shipment", "withdraw_shipment", "drop_booking"],
    "bulk_close": ["close_batch", "close_season", "close_shipments"],
    "status_lookup": ["shipment_status", "track", "where_is"],
    "publish_status": [
        "announce_status",
        "publish_status",
        "broadcast_status",
        "post_status",
    ],
    "consumer": [
        "on_delivered",
        "record_delivery",
        "delivery_seen",
        "on_proof",
        "count_delivery",
    ],
    "lease_sweep": ["sweep_stale", "nightly_sweep", "expire_holds"],
    "refund_batch": ["refund_claims", "settle_batch", "pay_out_claims"],
    "cancel_branch": ["cancel_or_hold", "pull_shipment", "stop_shipment"],
    "multi_consumer": ["on_clearance", "on_gate_event", "track_handover"],
}
DATE_FIELDS = [
    ("dispatch_day", "report_day"),
    ("load_day", "sheet_day"),
    ("ship_day", "roster_day"),
    ("cutoff_day", "ledger_day"),
]
ACCOUNTS = ["receivables", "handling-fees", "split-fees", "linehaul-income"]
ENTITY_THING = {
    "order": "charge",
    "shipment": "booking",
    "claim": "payout",
    "charge": "refund",
}


def camel(key: str) -> str:
    head, *rest = key.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


# ---------------------------------------------------------------------------------------------
# Specs
# ---------------------------------------------------------------------------------------------


@dataclass
class Entry:
    op: object
    module: str
    step: str  # call, job or deliver
    mode: str = "direct"  # direct, table or gateway (see ops.Ctx)
    is_async: bool = False


@dataclass
class Spec:
    name: str
    pkg: str
    style: str
    wave: int
    entries: list[Entry]
    client: dict[str, Site]
    fleet: dict
    contracts: dict
    summary: str
    version: str
    filler: dict = field(default_factory=dict)

    def sites(self) -> dict[str, Site]:
        out = dict(self.client)
        for entry in self.entries:
            out.update(entry.op.sites)
        return out


def pick_phrase(rng, bank, group, label, **slots):
    """A statement of one intent. A bank either lists phrasings per label, or composes them
    (bank.compose), which may use the slots `thing`, `entity`, `other` and `ref`."""
    if hasattr(bank, "compose"):
        return bank.compose(rng, group, label, **slots)
    pool = getattr(bank, group)
    options = pool[label] if isinstance(pool, dict) else pool
    return rng.choice(options).format(**slots)


def carrier(rng, kinds=("docstring", "comment", "notes")) -> str:
    return rng.choice(kinds)


def code_only(rng, bank) -> bool:
    """Whether an intent that the service's code or tests can carry is stated nowhere else."""
    return rng.random() < getattr(bank, "CODE_ONLY", 0.0)


REASON_ACCOUNTS = {
    "CUSTOMER_REQUEST": "customer-bookings",
    "CONTRACT_TERMS": "contract-surcharges",
    "BILLING_CORRECTION": "rate-corrections",
    "SYSTEM_RECONCILE": "nightly-reconciliation",
    "DAMAGE_CLAIM": "damage-payouts",
    "FRAUD_HOLD": "risk-holds",
}


def i1_site(rng, bank, sid, options, gold, thing, subject, ref=None):
    """`ref`: the entity whose id the call already sends (its reference), if any. A creation
    with no key may be stated only by a test that the caller sees a timeout."""
    if gold == "none" and code_only(rng, bank):
        return Site(
            sid,
            "I1",
            gold,
            tuple(options),
            keep2="none",
            default3="none",
            carrier="test",
            phrase=None,
            subject=subject,
        )
    if gold == "none":
        other = next(o for o in options if o != "none")
        phrase = pick_phrase(
            rng, bank, "UNKEYED", None, thing=thing, entity=other, other=other, ref=ref
        )
    else:
        other = next(o for o in options if o not in (gold, "none"))
        phrase = pick_phrase(
            rng, bank, "KEYED", None, thing=thing, entity=gold, other=other, ref=ref
        )
    return Site(
        sid,
        "I1",
        gold,
        tuple(options),
        keep2="none",
        default3="none",
        carrier=carrier(rng),
        phrase=phrase,
        subject=subject,
    )


def reason_site(rng, bank, sid, gold, subject, named=False):
    """`named`: the call books to a ledger account, whose name can carry the reason instead of
    any prose (carrier "code")."""
    if named and code_only(rng, bank):
        return Site(
            sid, "I7", gold, REASONS, carrier="code", phrase=None, subject=subject
        )
    return Site(
        sid,
        "I7",
        gold,
        REASONS,
        carrier=carrier(rng),
        phrase=pick_phrase(rng, bank, "REASONS", gold),
        subject=subject,
    )


def reason_gold(rng, bank, key: str, usual: list[str]) -> str:
    """The audit reason of one site: one of `usual`, unless the bank names its own set for this
    operation and site (`bank.REASON_SETS["kind.site"]`)."""
    options = getattr(bank, "REASON_SETS", {}).get(key, usual)
    return options[0] if len(options) == 1 else rng.choice(options)


def account_for(site: Site, neutral: str) -> str:
    return REASON_ACCOUNTS[site.gold] if site.carrier == "code" else neutral


def two_distinct(rng, options):
    a = rng.choice(options)
    b = rng.choice([o for o in options if o != a])
    return a, b


def make_op(kind: str, name: str, rng, bank, ctx_info: dict):
    cls = OPS[kind]
    p = name
    if kind == "charge_split":
        rounding = ctx_info["rounding"]
        k1, k2 = two_distinct(rng, ["order", "shipment", "none"])
        pinned = rounding == "HALF_UP" and code_only(rng, bank)
        sites = [
            Site(
                f"{p}.round",
                "I2",
                rounding,
                ("HALF_EVEN", "HALF_UP", "DOWN"),
                keep2="HALF_UP",
                default3="HALF_EVEN",
                carrier="test" if pinned else carrier(rng),
                phrase=None if pinned else pick_phrase(rng, bank, "ROUNDING", rounding),
                subject="The fee split",
            ),
            i1_site(
                rng,
                bank,
                f"{p}.charge_key",
                ("order", "shipment", "none"),
                k1,
                "charge",
                "The charge",
                ref="order",
            ),
            reason_site(
                rng,
                bank,
                f"{p}.charge_reason",
                reason_gold(
                    rng,
                    bank,
                    "charge_split.charge_reason",
                    ["CUSTOMER_REQUEST", "CONTRACT_TERMS"],
                ),
                "The charge",
            ),
            i1_site(
                rng,
                bank,
                f"{p}.book_key",
                ("order", "shipment", "none"),
                k2,
                "ledger line",
                "The ledger line",
            ),
            reason_site(
                rng,
                bank,
                f"{p}.book_reason",
                reason_gold(
                    rng,
                    bank,
                    "charge_split.book_reason",
                    ["CUSTOMER_REQUEST", "CONTRACT_TERMS", "BILLING_CORRECTION"],
                ),
                "The ledger line",
                named=True,
            ),
        ]
        return cls(
            name, sites, {"account": account_for(sites[-1], rng.choice(ACCOUNTS))}
        )
    if kind == "topup":
        k1, k2 = two_distinct(rng, ["order", "shipment", "none"])
        sites = [
            i1_site(
                rng,
                bank,
                f"{p}.charge_key",
                ("order", "shipment", "none"),
                k1,
                "top-up",
                "The top-up charge",
                ref="order",
            ),
            reason_site(
                rng,
                bank,
                f"{p}.charge_reason",
                reason_gold(rng, bank, "topup.charge_reason", ["CUSTOMER_REQUEST"]),
                "The top-up charge",
            ),
            i1_site(
                rng,
                bank,
                f"{p}.sms_key",
                ("order", "shipment", "none"),
                k2,
                "text",
                "The text",
            ),
        ]
        return cls(name, sites, {})
    if kind == "refund_claim":
        key = rng.choice(["claim", "charge", "none"])
        sites = [
            Site(
                f"{p}.notfound",
                "R2",
                "notfound",
                ("notfound", "keyerror"),
                keep2="keyerror",
            ),
            i1_site(
                rng,
                bank,
                f"{p}.key",
                ("claim", "charge", "none"),
                key,
                "payout",
                "The refund",
                ref="charge",
            ),
            reason_site(
                rng,
                bank,
                f"{p}.reason",
                reason_gold(
                    rng,
                    bank,
                    "refund_claim.reason",
                    ["DAMAGE_CLAIM", "BILLING_CORRECTION", "FRAUD_HOLD"],
                ),
                "The refund",
            ),
        ]
        return cls(name, sites, {})
    if kind == "charge_status":
        return cls(
            name,
            [
                Site(
                    f"{p}.or_none", "R1", "replaced", ("replaced", "kept"), keep2="kept"
                )
            ],
            {},
        )
    if kind == "depot_dates":
        first, second = two_distinct(rng, ["business", "local"])
        fields = rng.choice(DATE_FIELDS)
        pins = [g == "business" and code_only(rng, bank) for g in (first, second)]
        sites = [
            Site(
                f"{p}.code",
                "D8",
                "insensitive",
                ("insensitive", "exact"),
                default3="exact",
            ),
            Site(
                f"{p}.first",
                "I3",
                first,
                ("business", "local", "utc"),
                keep2="business",
                default3="utc",
                carrier="test" if pins[0] else carrier(rng),
                phrase=None if pins[0] else pick_phrase(rng, bank, "DATES", first),
                subject=f"`{fields[0]}`",
            ),
            Site(
                f"{p}.second",
                "I3",
                second,
                ("business", "local", "utc"),
                keep2="business",
                default3="utc",
                carrier="test" if pins[1] else carrier(rng),
                phrase=None if pins[1] else pick_phrase(rng, bank, "DATES", second),
                subject=f"`{fields[1]}`",
            ),
            Site(f"{p}.stamp", "I3t", "utc", ("utc", "local"), keep2="local"),
        ]
        return cls(name, sites, {"fields": fields})
    if kind == "oldest_open":
        sites = [
            Site(f"{p}.order", "D2", "created", ("created", "-id"), default3="-id"),
            Site(f"{p}.size", "D3", "50", ("50", "100"), default3="100"),
        ]
        return cls(name, sites, {})
    if kind == "cancel_shipment":
        sites = [
            Site(f"{p}.gone", "R7", "include", ("include", "raise"), default3="raise"),
            Site(f"{p}.conflict", "R3", "both", ("both", "client"), default3="client"),
            reason_site(
                rng,
                bank,
                f"{p}.reason",
                reason_gold(
                    rng,
                    bank,
                    "cancel_shipment.reason",
                    ["CUSTOMER_REQUEST", "FRAUD_HOLD", "SYSTEM_RECONCILE"],
                ),
                "The cancellation",
            ),
        ]
        return cls(name, sites, {})
    if kind == "bulk_close":
        return cls(
            name,
            [
                Site(
                    f"{p}.bulk", "R4", "stop", ("stop", "continue"), default3="continue"
                )
            ],
            {},
        )
    if kind == "status_lookup":
        return cls(name, [], {})
    if kind == "publish_status":
        topic = ctx_info["topic"]
        sites = [
            Site(
                f"{p}.wire",
                "X",
                ctx_info["wire"],
                ("v2", "v3camel", "v3"),
                keep2="v2",
                default3="v3",
            ),
            Site(f"{p}.wait", "R5", "wait", ("wait", "nowait"), default3="nowait"),
        ]
        return cls(name, sites, {"topic": topic})
    if kind == "consumer":
        label = ctx_info["label"]
        gold = {"safe": "after", "unsafe": "after_dedup", "metrics": "before"}[label]
        silent = code_only(rng, bank)
        sites = [
            Site(
                f"{p}.ack",
                "I8",
                gold,
                ("after", "after_dedup", "before"),
                keep2="after_dedup",
                default3="before",
                carrier="code" if silent else carrier(rng),
                phrase=None if silent else pick_phrase(rng, bank, "CONSUMERS", label),
                subject="This consumer",
            )
        ]
        account = "delivery-fees"
        if label == "unsafe":
            sites.append(
                reason_site(
                    rng,
                    bank,
                    f"{p}.reason",
                    reason_gold(
                        rng,
                        bank,
                        "consumer.reason",
                        ["CONTRACT_TERMS", "SYSTEM_RECONCILE"],
                    ),
                    "The ledger line",
                    named=True,
                )
            )
            account = account_for(sites[-1], account)
        return cls(
            name,
            sites,
            {"listen": ctx_info["listen"], "label": label, "account": account},
        )
    if kind == "lease_sweep":
        return cls(
            name,
            [
                Site(
                    f"{p}.renew",
                    "R6",
                    "relative",
                    ("relative", "absolute"),
                    keep2="absolute",
                )
            ],
            {
                "lease": name.replace("_", "-"),
                "ttl": rng.choice([300, 600, 900]),
                "extend": rng.choice([120, 240, 480]),
            },
        )
    if kind == "refund_batch":
        key = rng.choice(["claim", "none"])
        sites = [
            i1_site(
                rng,
                bank,
                f"{p}.key",
                ("claim", "charge", "none"),
                key,
                "payout",
                "Each refund in the loop",
            ),
            reason_site(
                rng,
                bank,
                f"{p}.reason",
                reason_gold(
                    rng,
                    bank,
                    "refund_batch.reason",
                    ["DAMAGE_CLAIM", "BILLING_CORRECTION", "CUSTOMER_REQUEST"],
                ),
                "Each refund in the loop",
            ),
        ]
        return cls(name, sites, {})
    if kind == "cancel_branch":
        flagged = reason_gold(
            rng,
            bank,
            "cancel_branch.flagged_reason",
            ["FRAUD_HOLD", "CONTRACT_TERMS", "SYSTEM_RECONCILE"],
        )
        plain = reason_gold(
            rng,
            bank,
            "cancel_branch.plain_reason",
            ["CUSTOMER_REQUEST", "BILLING_CORRECTION"],
        )
        while plain == flagged:
            plain = reason_gold(
                rng, bank, "cancel_branch.plain_reason", ["CUSTOMER_REQUEST"]
            )
        sites = [
            reason_site(
                rng,
                bank,
                f"{p}.flagged_reason",
                flagged,
                "The cancellation of a flagged shipment",
            ),
            reason_site(
                rng, bank, f"{p}.plain_reason", plain, "Any other cancellation"
            ),
            Site(f"{p}.conflict", "R3", "both", ("both", "client"), default3="client"),
        ]
        return cls(name, sites, {})
    if kind == "multi_consumer":
        topic_a, topic_b = ctx_info["topics"]
        label_b = rng.choice(["safe", "metrics"])
        gold_b = {"safe": "after", "metrics": "before"}[label_b]
        silent = [code_only(rng, bank), code_only(rng, bank)]
        sites = [
            Site(
                f"{p}.ack_a",
                "I8",
                "after_dedup",
                ("after", "after_dedup", "before"),
                keep2="after_dedup",
                default3="before",
                carrier="code" if silent[0] else carrier(rng),
                phrase=None
                if silent[0]
                else pick_phrase(rng, bank, "CONSUMERS", "unsafe"),
                subject=f"On `{topic_a}`",
            ),
            Site(
                f"{p}.ack_b",
                "I8",
                gold_b,
                ("after", "after_dedup", "before"),
                keep2="after_dedup",
                default3="before",
                carrier="code" if silent[1] else carrier(rng),
                phrase=None
                if silent[1]
                else pick_phrase(rng, bank, "CONSUMERS", label_b),
                subject=f"On `{topic_b}`",
            ),
            reason_site(
                rng,
                bank,
                f"{p}.reason",
                reason_gold(
                    rng,
                    bank,
                    "multi_consumer.reason",
                    ["CONTRACT_TERMS", "SYSTEM_RECONCILE", "CUSTOMER_REQUEST"],
                ),
                "The clearance fee",
                named=True,
            ),
        ]
        return cls(
            name,
            sites,
            {
                "topic_a": topic_a,
                "topic_b": topic_b,
                "label_b": label_b,
                "listen": topic_a,
                "account": account_for(sites[-1], "clearance-fees"),
            },
        )
    raise ValueError(kind)


STYLE_MODULES = {
    "F1": {"handler": "handlers", "consumer": "consumers", "job": "jobs"},
    "F2": {"handler": "batch", "consumer": "consumers", "job": "jobs"},
    "F3": {"handler": "handlers", "consumer": "consumers", "job": "jobs"},
    "F5": {"handler": "desk", "consumer": "consumers", "job": "jobs"},
    "F6": {"handler": "handlers", "consumer": "consumers", "job": "jobs"},
    "F7": {"handler": "handlers", "consumer": "consumers", "job": "jobs"},
    "F8": {"handler": "actions", "consumer": "consumers", "job": "jobs"},
    "F9": {"handler": "handlers", "consumer": "consumers", "job": "jobs"},
}

STYLE_OPS = {
    "F1": [
        "charge_split",
        "charge_split",
        "depot_dates",
        "cancel_shipment",
        "publish_status",
        "refund_claim",
    ],
    "F2": ["charge_split", "charge_split", "topup", "refund_claim", "oldest_open"],
    "F3": [
        "consumer",
        "consumer",
        "consumer",
        "publish_status",
        "publish_status",
        "depot_dates",
    ],
    "F5": [
        "refund_claim",
        "charge_status",
        "topup",
        "cancel_shipment",
        "oldest_open",
        "charge_split",
        "charge_split",
    ],
    "F6": [
        "charge_split",
        "charge_split",
        "depot_dates",
        "topup",
        "publish_status",
        "cancel_shipment",
    ],
    "F8": [
        "refund_claim",
        "charge_status",
        "charge_split",
        "charge_split",
        "depot_dates",
        "publish_status",
        "oldest_open",
    ],
    "F9": [
        "charge_split",
        "charge_split",
        "consumer",
        "depot_dates",
        "publish_status",
        "topup",
        "refund_claim",
    ],
    "F7": [
        "charge_split",
        "refund_claim",
        "charge_split",
        "consumer",
        "depot_dates",
        "cancel_shipment",
        "publish_status",
    ],
}
# Shapes that only the rest of the fleet has; each of its services gets two of them.
PRIVATE_EXTRA = ["refund_batch", "cancel_branch", "multi_consumer"]
EXTRA_TOPICS = [
    "customs.cleared",
    "pallets.returned",
    "claims.approved",
    "seals.broken",
]


def entry_mode(rng, style: str, private: bool) -> tuple[str, bool]:
    """How one entry of a service reaches the platform, and whether a handler is async. F8 looks
    calls up in a table and F6 handlers are async; F7 imports each platform function by name from
    its module; F9 mixes direct calls, the table and thin wrappers, and sync and async handlers,
    entry by entry."""
    if style == "F8":
        return "table", False
    if style == "F6":
        return "direct", True
    if style == "F7":
        return "imported", False
    if style == "F9":
        return rng.choice(["direct", "table", "gateway"]), rng.random() < 0.5
    return "direct", False


def draw_spec(
    rng: random.Random,
    bank,
    name: str,
    style: str,
    wave: int,
    private: bool,
    peers: list[str],
) -> Spec:
    kinds = ["status_lookup", "bulk_close"] + list(STYLE_OPS[style])
    if private:
        kinds.append("lease_sweep")
        kinds += rng.sample(PRIVATE_EXTRA, 2)
    # A service that keys any write keys at least two, so that each key has a twin.
    keyed = {"charge_split": 2, "topup": 2, "refund_claim": 1, "refund_batch": 1}
    if sum(keyed.get(kind, 0) for kind in kinds) == 1:
        kinds.append("topup")
    used: set[str] = set()
    extra_topics = list(EXTRA_TOPICS)
    rng.shuffle(extra_topics)
    roundings = list(two_distinct(rng, ["HALF_EVEN", "HALF_UP", "DOWN"]))
    labels = ["safe", "unsafe", "metrics"]
    rng.shuffle(labels)
    listens = ["shipments.delivered", "proofs.signed", "linehaul.arrived"]
    rng.shuffle(listens)
    topics = [f"{name.split('-')[0]}.status", f"{name.split('-')[0]}.updates"]
    wires = list(two_distinct(rng, ["v2", "v3camel", "v3"]))
    entries = []
    fleet = {"service": name, "wave": wave, "publishes": {}}
    contracts = {}
    for kind in kinds:
        names = [n for n in ENTRY_NAMES[kind] if n not in used]
        fn = rng.choice(names)
        used.add(fn)
        info: dict = {}
        if kind == "charge_split":
            info["rounding"] = roundings.pop(0) if roundings else "HALF_EVEN"
        if kind == "consumer":
            info["label"] = labels.pop(0)
            info["listen"] = listens.pop(0)
        if kind == "multi_consumer":
            info["topics"] = (extra_topics.pop(0), extra_topics.pop(0))
        if kind == "publish_status":
            topic = topics.pop(0)
            wire = wires.pop(0)
            info.update(topic=topic, wire=wire)
            fleet["publishes"][topic] = fleet_for(rng, peers, wave, wire)
            contracts[topic] = {
                "topic": topic,
                "envelope": 2,
                "fields": {
                    "shipmentId": "string",
                    "status": "string",
                    "statusNote": "string, absent when there is none",
                },
                "field_names": "pinned" if wire == "v3camel" else "free",
            }
        op = make_op(kind, fn, rng, bank, info)
        if style == "F5" and op.entry_kind == "handler":
            module = "desk"
        else:
            module = STYLE_MODULES[style][op.entry_kind]
        step = {
            "handler": "job" if style == "F2" else "call",
            "consumer": "deliver",
            "job": "job",
        }[op.entry_kind]
        mode, is_async = entry_mode(rng, style, private)
        entries.append(
            Entry(op, module, step, mode, is_async and op.entry_kind == "handler")
        )
    client = {
        "client.retry": Site(
            "client.retry", "D1", "pinned", ("pinned", "default"), default3="default"
        ),
        "client.omit_none": Site(
            "client.omit_none",
            "D5",
            "pinned",
            ("pinned", "default"),
            default3="default",
        ),
        "client.case": Site(
            "client.case", "D6", "pinned", ("pinned", "default"), default3="default"
        ),
    }
    if any(k in kinds for k in ("charge_split", "topup", "refund_claim")):
        summary = rng.choice(
            [
                "books and charges freight for the depots it serves",
                "handles the money side of shipments: fees, top-ups and claims",
                "runs the claims desk and its payouts",
            ]
        )
    else:
        summary = rng.choice(
            [
                "tracks shipments from booking to proof of delivery",
                "keeps depot paperwork and the status feed in step",
            ]
        )
    cross_reference(rng, bank, entries)
    filler = {
        "bands": sorted(rng.sample(range(1, 60), 4)),
        "rates": [round(rng.uniform(3, 25), 2) for _ in range(4)],
        "prefix": rng.choice(["WL", "WF", "DK", "LH"]),
    }
    return Spec(
        name,
        name.replace("-", "_"),
        style,
        wave,
        entries,
        client,
        fleet,
        contracts,
        summary,
        f"{rng.randint(2, 7)}.{rng.randint(0, 12)}.{rng.randint(0, 9)}",
        filler,
    )


def cross_reference(rng, bank, entries: list[Entry]) -> None:
    """Some statements point at another one in the same service instead of repeating it: the
    same intent, with the same answer, stated at another operation (bank.crossref)."""
    if not hasattr(bank, "crossref"):
        return
    stated: list[tuple[Site, str]] = []
    for entry in entries:
        for site in entry.op.sites.values():
            if not site.phrase or site.kind not in ("I1", "I2", "I3", "I7"):
                continue
            peers = [
                (other, op_name)
                for other, op_name in stated
                if other.kind == site.kind
                and other.gold == site.gold
                and op_name != entry.op.name
            ]
            if peers and rng.random() < bank.CROSSREF:
                other, op_name = rng.choice(peers)
                site.phrase = bank.crossref(rng, site.kind, other.subject, op_name)
            else:
                stated.append((site, entry.op.name))


def fleet_for(rng, peers, wave, wire) -> list[dict]:
    consumers = []
    for peer in rng.sample(peers, 2):
        sdk = {1: 2, 2: 2, 3: 3} if rng.random() < 0.5 else {1: 2, 2: 3, 3: 3}
        consumers.append({"consumer": peer, "sdk": sdk})
    if wire == "v2":
        consumers[0]["sdk"] = {w: (2 if w <= wave else 3) for w in (1, 2, 3)}
    else:
        for consumer in consumers:
            consumer["sdk"] = {w: (2 if w < wave else 3) for w in (1, 2, 3)}
    return consumers


# ---------------------------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------------------------

MODULES2 = (
    "billing",
    "depots",
    "errors",
    "events",
    "leases",
    "ledger",
    "money",
    "notify",
    "paging",
    "shipments",
    "timeutil",
)
MODULES3 = (
    "billing",
    "depots",
    "errors",
    "events",
    "leases",
    "ledger",
    "notify",
    "paging",
    "shipments",
)


def imports(text: str, ver: str, extra: tuple[str, ...] = ()) -> list[str]:
    names = sorted(
        {
            m
            for m in (MODULES2 if ver == "2" else MODULES3)
            if re.search(rf"(?<![\w.]){m}\.", text)
        }
        | set(extra)
    )
    out = [f"from wharfline import {', '.join(names)}"] if names else []
    if ver == "3":
        audit = "AuditReason" in text
        money = [s for s in ("Money", "Rounding") if re.search(rf"\b{s}\b", text)]
        if audit:
            out.append("from wharfline.audit import AuditReason")
        if money:
            out.append(f"from wharfline.money import {', '.join(money)}")
    return out


def imported_names(ctx: Ctx, body: str) -> list[str]:
    """Platform functions a module imports by name (call style "imported")."""
    return [
        f"from wharfline.{module} import {fn} as {module}_{fn}"
        for module, fn in sorted(ctx.imported)
        if re.search(rf"(?<![\w.]){module}_{fn}\(", body)
    ]


def entry_code(spec: Spec, entry: Entry, ctx: Ctx, ver: str, choice: dict) -> list[str]:
    op = entry.op
    method = spec.style == "F5" and entry.module == "desk"
    ctx.in_method = method
    ctx.mode = entry.mode
    ind = "        " if method else "    "
    lines = []
    if op.entry_kind == "consumer":
        lines.append(op.decorator(choice, ver))
    elif entry.module not in ("desk", "actions"):
        lines.append(
            f'@SERVICE.{"job" if entry.step == "job" else "handler"}("{op.name}")'
        )
    args = op.args()
    if method:
        args = "self" + (", " + args if args else "")
        lines = [f"    def {op.name}({args}):"]
    else:
        prefix = "async def" if entry.is_async else "def"
        lines.append(f"{prefix} {op.name}({args}):")
    doc = op.docstring()
    if doc:
        lines.append(f'{ind}"""{doc}"""')
    op.placed = set()
    body = op.body(ctx, ver, choice, ind)
    lines += [f"{ind}# {text}" for text in op.loose_comments()]
    return lines + body


def render(spec: Spec, ver: str, choice: dict | None = None) -> dict[str, str]:
    choice = choice or {}
    pkg = spec.pkg
    files: dict[str, str] = {}
    ctx = Ctx(spec.name, pkg, spec.style)
    by_module: dict[str, list[Entry]] = {}
    for entry in spec.entries:
        by_module.setdefault(entry.module, []).append(entry)
    for module, entries in sorted(by_module.items()):
        blocks = [entry_code(spec, entry, ctx, ver, choice) for entry in entries]
        body = "\n\n".join("\n".join(block) for block in blocks)
        if module == "desk":
            text = class_module(spec, body, ver)
        else:
            head = imports(
                re.sub(r'PLATFORM\["[a-z]+\.[a-z_]+"\]', "", body), ver
            ) + imported_names(ctx, body)
            app = ["SERVICE"] if module not in ("actions",) else []
            if "CLIENT" in body:
                app.insert(0, "CLIENT")
            if "PLATFORM[" in body:
                app.append("PLATFORM")
            local = []
            if app:
                local.append(f"from .app import {', '.join(sorted(app))}")
            if "gateway." in body:
                local.append("from . import gateway")
            imp = head + ([""] if head and local else []) + sorted(local)
            text = (
                f'"""{MODULE_DOCS[module].format(name=spec.name)}"""\n\n'
                + "\n".join(imp)
                + "\n\n\n"
                + body.replace("\n\n@", "\n\n\n@")
                .replace("\n\ndef ", "\n\n\ndef ")
                .replace("\n\nasync def ", "\n\n\nasync def ")
                + "\n"
            )
            if module == "actions":
                table = ", ".join(f'"{e.op.name}": {e.op.name}' for e in entries)
                text += f"\n\nHANDLERS = {{{table}}}\n"
        files[f"{pkg}/{module}.py"] = text
    files[f"{pkg}/app.py"] = app_module(spec, ver, choice, ctx)
    if ctx.gateway:
        files[f"{pkg}/gateway.py"] = gateway_module(spec, ctx, ver)
    files[f"{pkg}/service.py"] = service_module(spec, sorted(by_module))
    files[f"{pkg}/__init__.py"] = f'"""{spec.name}: {spec.summary}."""\n'
    files[f"{pkg}/rules.py"] = rules_module(spec)
    if spec.style == "F5":
        files[f"{pkg}/handlers.py"] = f5_handlers(
            spec, [e for e in spec.entries if e.module == "desk"]
        )
    files.update(test_files(spec, by_module))
    files["pyproject.toml"] = pyproject(spec)
    files["README.md"] = readme(spec)
    files["fleet.yaml"] = fleet_yaml(spec)
    for topic, contract in spec.contracts.items():
        files[f"contracts/{topic}.json"] = json.dumps(contract, indent=2) + "\n"
    return files


def gateway_module(spec: Spec, ctx: Ctx, ver: str) -> str:
    """Thin wrappers, one per platform call some module of the service makes through them."""
    calls = sorted(ctx.gateway)
    mods = sorted({m for m, _ in calls})
    lines = [
        f'"""Platform calls of {spec.name}, wrapped in one place so that they can be traced."""',
        "",
        f"from wharfline import {', '.join(mods)}",
    ]
    for module, fn in calls:
        lines += [
            "",
            "",
            f"def {module}_{fn}(*args, **kwargs):",
            f"    return {module}.{fn}(*args, **kwargs)",
        ]
    return "\n".join(lines) + "\n"


MODULE_DOCS = {
    "handlers": "HTTP handlers of {name}.",
    "batch": "Batch commands of {name}, run by the scheduler or by hand.",
    "consumers": "Event consumers of {name}.",
    "jobs": "Scheduled jobs of {name}.",
    "actions": "Actions of {name}, dispatched by name from the service table.",
}


def class_module(spec: Spec, body: str, ver: str) -> str:
    head = imports(body, ver)
    return (
        f'"""The {spec.name} desk: the operations behind its handlers."""\n\n'
        + "\n".join(head)
        + "\n\n\nclass Desk:\n"
        + "    def __init__(self, client):\n        self.client = client\n\n"
        + body.replace("\n\n    def ", "\n\n    def ")
        + "\n"
    )


def f5_handlers(spec: Spec, entries: list[Entry]) -> str:
    lines = [
        f'"""HTTP handlers of {spec.name}; the work is done by the desk."""',
        "",
        "from .app import CLIENT, SERVICE",
        "from .desk import Desk",
        "",
        "DESK = Desk(CLIENT)",
    ]
    for entry in entries:
        name = entry.op.name
        lines += [
            "",
            "",
            f'@SERVICE.handler("{name}")',
            f"def {name}(**kwargs):",
            f"    return DESK.{name}(**kwargs)",
        ]
    return "\n".join(lines) + "\n"


def app_module(spec: Spec, ver: str, choice: dict, ctx: Ctx) -> str:
    lines = [
        f'"""Wiring for {spec.name}: the runtime service and its platform client."""',
        "",
    ]
    registry = sorted(ctx.registry)
    if ver == "2":
        mods = sorted({"http", "runtime"} | {m for m, _ in registry})
        lines.append(f"from wharfline import {', '.join(mods)}")
        lines += [
            "",
            f'SERVICE = runtime.Service("{spec.name}")',
            f'CLIENT = http.Client("{spec.name}")',
        ]
    else:
        mods = sorted({"runtime", "transport"} | {m for m, _ in registry})
        lines.append(f"from wharfline import {', '.join(mods)}")
        opts = []
        if choice.get("client.retry", "pinned") == "pinned":
            opts.append("retry=transport.Retry(attempts=3)")
        if choice.get("client.case", "pinned") == "pinned":
            opts.append('wire_case="camel"')
        if choice.get("client.omit_none", "pinned") == "pinned":
            opts.append("omit_none=True")
        extra = "".join(", " + o for o in opts)
        lines += [
            "",
            f'SERVICE = runtime.Service("{spec.name}")',
            f'CLIENT = transport.Client("{spec.name}"{extra})',
        ]
    if registry:
        lines += ["", "PLATFORM = {"]
        lines += [f'    "{m}.{f}": {m}.{f},' for m, f in registry]
        lines.append("}")
    return "\n".join(lines) + "\n"


def service_module(spec: Spec, modules: list[str]) -> str:
    regs = [m for m in modules if m != "desk"]
    if spec.style == "F5":
        regs = sorted(set(regs) | {"handlers"})
    lines = [
        f'"""Entry point of {spec.name}: importing the modules registers their handlers."""',
        "",
        "from .app import SERVICE",
    ]
    lines.append(f"from . import {', '.join(sorted(regs))}")
    if spec.style == "F8" and "actions" in regs:
        lines += [
            "",
            "for _name, _fn in actions.HANDLERS.items():",
            "    SERVICE.handler(_name)(_fn)",
        ]
    lines += [
        "",
        f'__all__ = ["SERVICE", {", ".join(repr(m) for m in sorted(regs))}]',
    ]
    return "\n".join(lines) + "\n"


def rules_module(spec: Spec) -> str:
    bands = spec.filler["bands"]
    rates = spec.filler["rates"]
    prefix = spec.filler["prefix"]
    table = ",\n".join(f"    ({b}, {r})" for b, r in zip(bands, rates))
    return f'''"""Tariff bands and input checks for {spec.name}. No platform calls here."""

WEIGHT_BANDS = [
{table},
]


def band_rate(weight_kg):
    """Rate per kilogram for a parcel of ``weight_kg``; the heaviest band applies above it."""
    rate = WEIGHT_BANDS[0][1]
    for floor, band in WEIGHT_BANDS:
        if weight_kg >= floor:
            rate = band
    return rate


def label_for(parcel_id, depot_code):
    """The text printed on a parcel label."""
    return "{prefix}-" + depot_code.upper() + "-" + parcel_id.split("_")[-1]


def check_reference(reference):
    if not reference or len(reference) > 40:
        raise ValueError("a reference is 1 to 40 characters")
    return reference.strip()
'''


def test_files(spec: Spec, by_module: dict[str, list[Entry]]) -> dict[str, str]:
    out = {}
    for module, entries in sorted(by_module.items()):
        lines = [
            '"""Tests for ' + module + '."""',
            "",
            "from wharfline import testing",
            "",
            f"from {spec.pkg}.service import SERVICE",
        ]
        for entry in entries:
            op = entry.op
            data = op.test_data() if hasattr(op, "test_data") else {}
            lines += ["", "", f"def test_{op.name}():"]
            if entry.step == "deliver":
                topic = op.params["listen"]
                data = {
                    "shipments": [
                        {
                            "id": "sh_0001",
                            "status": "in_transit",
                            "createdAt": "2026-03-01T08:00:00Z",
                        }
                    ]
                }
                event = {
                    "id": "ev_9001",
                    "type": topic,
                    "key": "sh_0001",
                    "data": {"shipmentId": "sh_0001", "feeCents": 300},
                }
                lines += [
                    f"    platform = testing.Platform(data={data!r})",
                    "    with testing.installed(platform):",
                    f"        outcomes = testing.deliver(SERVICE, {topic!r}, {event!r})",
                    "    assert outcomes[-1].status == 200, outcomes[-1].body",
                ]
                continue
            call = "run_job" if entry.step == "job" else "call"
            args = ", ".join(f"{k}={v!r}" for k, v in op.test_args().items())
            lines += [
                f"    platform = testing.Platform(data={data!r})",
                "    with testing.installed(platform):",
                f"        response = testing.{call}(SERVICE, {op.name!r}"
                + (f", {args})" if args else ")"),
                "    assert response.status == 200, response.body",
            ]
            for extra in op.extra_tests() if hasattr(op, "extra_tests") else []:
                args = ", ".join(f"{k}={v!r}" for k, v in extra["args"].items())
                clock = f"now={extra['now']!r}, " if extra["now"] else ""
                faults = f", faults={extra['faults']!r}" if extra.get("faults") else ""
                lines += [
                    "",
                    "",
                    f"def {extra['name']}():",
                    f"    platform = testing.Platform({clock}data={extra['data']!r}{faults})",
                    "    with testing.installed(platform):",
                    f"        response = testing.{call}(SERVICE, {op.name!r}"
                    + (f", {args})" if args else ")"),
                ]
                if extra.get("fails"):
                    lines.append("    assert response.status != 200, response.body")
                    continue
                lines.append("    assert response.status == 200, response.body")
                for key, value in extra["expect"].items():
                    lines.append(f"    assert response.body[{key!r}] == {value!r}")
        out[f"tests/test_{module}.py"] = "\n".join(lines) + "\n"
    return out


def pyproject(spec: Spec) -> str:
    return f'''[project]
name = "{spec.name}"
version = "{spec.version}"
description = "{spec.name} {spec.summary}"
requires-python = ">=3.12"

[tool.wharfline]
service = "{spec.pkg}.service:SERVICE"

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
'''


def readme(spec: Spec) -> str:
    notes = []
    for entry in spec.entries:
        notes += entry.op.notes()
    kinds = sorted({e.module for e in spec.entries})
    lines = [
        f"# {spec.name}",
        "",
        (
            f"{spec.name} {spec.summary}. It runs on the platform runtime "
            f"and talks to the platform through the shared client in `{spec.pkg}/app.py`."
        ),
        "",
        "## Layout",
        "",
    ]
    lines += [f"- `{spec.pkg}/{m}.py`" for m in kinds]
    lines += [
        f"- `{spec.pkg}/rules.py`: tariff bands and input checks",
        "",
        "## Operations notes",
        "",
    ]
    lines += [f"- {n}" for n in notes] or ["- Nothing out of the ordinary."]
    if spec.fleet["publishes"]:
        lines += [
            "",
            "## Events",
            "",
            "What we publish is described in `contracts/`; who reads it is in `fleet.yaml`.",
        ]
    return "\n".join(lines) + "\n"


def fleet_yaml(spec: Spec) -> str:
    lines = [f"service: {spec.name}", f"wave: {spec.wave}", "publishes:"]
    if not spec.fleet["publishes"]:
        lines[-1] = "publishes: {}"
    for topic, consumers in spec.fleet["publishes"].items():
        lines.append(f"  {topic}:")
        for consumer in consumers:
            sdk = ", ".join(f"wave{w}: {v}" for w, v in sorted(consumer["sdk"].items()))
            lines.append(f"    - consumer: {consumer['consumer']}")
            lines.append(f"      sdk_major: {{{sdk}}}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------------------------


class Strategy:
    """How scenarios for the staging cell are drawn: one fault at a time, a few clock positions."""

    def __init__(self, rng: random.Random, svc: str):
        self.rng = rng
        self.svc = svc
        self.counter = 0
        self.ids: dict[str, int] = {}
        self.out: list[dict] = []

    def ident(self, prefix: str) -> str:
        self.ids[prefix] = self.ids.get(prefix, 100 + self.rng.randint(0, 50)) + 1
        return f"{prefix}_{self.ids[prefix]:04d}"

    def fee(self) -> int:
        return self.rng.choice(range(800, 4000, 50))

    def half_cent_fees(self) -> list[int]:
        return [1025, 1027]

    def write_faults(self, match: str) -> list[list[dict]]:
        return [[{"match": match, "kind": "timeout_after_commit", "nth": 1}]]

    def fault_words(self, faults: list[dict]) -> str:
        words = []
        for fault in faults:
            what = fault["match"].split(" ", 1)[1].strip("/").replace("/", " ")
            kind = {
                "timeout_after_commit": "applied the request and then timed out",
                "unavailable": "answered 503",
                "timeout": "timed out before applying it",
                "nack": "refused the event",
            }[fault["kind"]]
            words.append(f"the platform ({what}) {kind}")
        return "; ".join(words)

    def depots(self) -> list[dict]:
        return DEPOTS

    def depot_code(self) -> str:
        return "AMS1"

    def depot_moments(self) -> list[tuple[str, str, str]]:
        return [
            ("AMS1", "2026-03-07T17:30:00Z", "booked after the Amsterdam cut-off"),
            ("AMS1", "2026-03-07T23:30:00Z", "booked just after midnight in Amsterdam"),
        ]

    def open_shipments(self) -> list[dict]:
        rows = []
        order = list(range(60))
        self.rng.shuffle(order)
        for created, ident in enumerate(order):
            rows.append(
                {
                    "id": f"sh_{3000 + ident:04d}",
                    "status": "open",
                    "createdAt": f"2026-03-0{1 + created // 20}T{8 + created % 10:02d}:"
                    f"{(created * 7) % 60:02d}:00Z",
                }
            )
        return rows

    def read_outage(self) -> int:
        return 3

    def delivery_patterns(self) -> list[tuple[str | None, int, str]]:
        return [
            (None, 2, "the event is delivered twice"),
            ("before_effects", 1, "the consumer dies before acting"),
            (
                "after_effects",
                1,
                "the consumer dies after acting, before acknowledging",
            ),
        ]

    def redelivery_gap(self) -> int:
        return 30

    def note(self) -> str:
        return "fragile goods"

    def _id(self) -> str:
        self.counter += 1
        return f"{self.svc}-{self.counter:03d}"

    def scenario(
        self,
        target,
        entry,
        args,
        *,
        data=None,
        faults=None,
        now=None,
        observe,
        condition,
    ) -> dict:
        step = {"op": entry.step, "name": entry.op.name, "args": args}
        return self.raw_scenario(
            target,
            [step],
            data=data,
            faults=faults,
            now=now,
            observe=observe,
            condition=condition,
        )

    def raw_scenario(
        self, target, steps, *, data=None, faults=None, now=None, observe, condition
    ) -> dict:
        return {
            "id": self._id(),
            "target": target,
            "now": now or "2026-03-07T12:00:00Z",
            "data": data or {},
            "faults": faults or [],
            "steps": steps,
            "observe": observe,
            "condition": condition,
        }


# ---------------------------------------------------------------------------------------------
# Recording and validation
# ---------------------------------------------------------------------------------------------


def write_tree(root: Path, files: dict[str, str]) -> None:
    if root.exists():
        shutil.rmtree(root)
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def env_for(sdk: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")}
    env.update(PYTHONPATH=str(sdk), PYTHONHASHSEED="0", TZ="UTC")
    return env


def replay(
    tree: Path, scenarios: list[dict], sdk: Path, ids: list[str] | None = None
) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
        json.dump({"scenarios": scenarios}, handle)
        traffic = handle.name
    try:
        proc = subprocess.run(
            [PYTHON, str(CELLRUN), str(tree), traffic, *(ids or [])],
            capture_output=True,
            text=True,
            env=env_for(sdk),
            timeout=600,
            check=False,
        )
    finally:
        os.unlink(traffic)
    out = {}
    for line in proc.stdout.splitlines():
        row = json.loads(line)
        out[row["id"]] = row["observed"]
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-2000:])
    return out


RUN_TESTS = r"""
import importlib.util, pathlib, sys, traceback
root = pathlib.Path(sys.argv[1]); sys.path.insert(0, str(root)); bad = 0
for path in sorted((root / "tests").glob("test_*.py")):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    for name in sorted(dir(module)):
        if name.startswith("test_"):
            try:
                getattr(module, name)()
            except Exception:
                bad += 1; print(path.name, name); traceback.print_exc()
sys.exit(1 if bad else 0)
"""


def own_tests(tree: Path, sdk: Path) -> tuple[bool, str]:
    proc = subprocess.run(
        [PYTHON, "-c", RUN_TESTS, str(tree)],
        capture_output=True,
        text=True,
        env=env_for(sdk),
        timeout=300,
        check=False,
    )
    return proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]


def unified(old: dict[str, str], new: dict[str, str]) -> str:
    out = []
    for rel in sorted(set(old) | set(new)):
        a = old.get(rel)
        b = new.get(rel)
        if a == b:
            continue
        out += difflib.unified_diff(
            [] if a is None else a.splitlines(keepends=True),
            [] if b is None else b.splitlines(keepends=True),
            fromfile="/dev/null" if a is None else f"a/{rel}",
            tofile="/dev/null" if b is None else f"b/{rel}",
        )
    return "".join(out)


def changed_lines(patch: str) -> int:
    return sum(
        1
        for line in patch.splitlines()
        if (line.startswith("+") and not line.startswith("+++"))
        or (line.startswith("-") and not line.startswith("---"))
    )


def fingerprint(files: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for rel in sorted(files):
        digest.update(rel.encode() + b"\0")
        digest.update(hashlib.sha256(files[rel].encode()).digest())
    return digest.hexdigest()


def count_calls(files: dict[str, str], pkg: str) -> int:
    """Platform call sites in the 2.x tree: SDK operations (called directly, by a name imported
    from their module, through the service's table of platform functions or through its
    wrappers), lease renewals and the client."""
    total = 0
    mods = r"(?:billing|ledger|notify|shipments|paging|depots|timeutil|events|leases)"
    ops = mods + r"\.\w+\("
    for rel, text in files.items():
        if not rel.startswith(pkg + "/"):
            continue
        names = re.findall(
            rf"^from wharfline\.{mods} import \w+ as (\w+)$", text, re.MULTILINE
        )
        for name in names:
            total += len(re.findall(rf"(?<![\w.]){name}\(", text))
        total += len(re.findall(r'PLATFORM\["', text))
        total += len(re.findall(r"(?<![\w.\"])" + ops, text))
        total += len(re.findall(r"\bgateway\.\w+\(", text))
        total += len(re.findall(r"\blease\.renew\(", text))
        total += len(re.findall(r"\bhttp\.Client\(", text))
    return total


FAMILY = {
    "I1": "I1",
    "I2": "I2",
    "I3": "I3",
    "I3t": "I3",
    "I7": "I7",
    "I8": "I8",
    "X": "X",
}
FAMILY_CAP = 0.25


def cap_families(checks: list[dict]) -> None:
    """No decision family (key, rounding, date, reason, acknowledgement, wire form) carries more
    than a quarter of a service's weight: a family over it has its checks scaled down together."""
    for _ in range(20):
        total = sum(c["kappa"] for c in checks)
        weights: dict[str, float] = {}
        for c in checks:
            family = FAMILY.get(c["kind"])
            if family:
                weights[family] = weights.get(family, 0.0) + c["kappa"]
        over = {f: w for f, w in weights.items() if w > FAMILY_CAP * total * 1.0005}
        if not over:
            return
        family, w = max(over.items(), key=lambda item: item[1])
        factor = FAMILY_CAP * (total - w) / (1 - FAMILY_CAP) / w
        for c in checks:
            if FAMILY.get(c["kind"]) == family:
                c["kappa"] = round(c["kappa"] * factor, 6)


@dataclass
class Built:
    spec: Spec
    v2: dict[str, str]
    gold: dict[str, str]
    patch: str
    scenarios: list[dict]
    expect: dict
    checks: list[dict]
    report: dict


RUFF = os.environ.get("FLEETGEN_RUFF", str(TASK.parents[4] / ".venv" / "bin" / "ruff"))


def formatted(files: dict[str, str]) -> dict[str, str]:
    """The tree as `ruff format` (default settings) writes it."""
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        write_tree(root / "t", files)
        for step in (
            ["check", "--fix", "--select", "I", "--quiet"],
            ["format", "--quiet"],
        ):
            subprocess.run([RUFF, *step, "--isolated", str(root / "t")], check=True)
        return {rel: (root / "t" / rel).read_text(encoding="utf-8") for rel in files}


def build(spec: Spec, strategy: Strategy, rng: random.Random, work: Path) -> Built:
    v2 = formatted(render(spec, "2"))
    gold = formatted(render(spec, "3"))
    sites = spec.sites()
    for entry in spec.entries:
        for scenario in entry.op.scenarios(entry, strategy):
            strategy.out.append(scenario)
    scenarios = strategy.out
    write_tree(work / "v2", v2)
    write_tree(work / "gold", gold)
    report: dict = {"service": spec.name, "problems": []}
    ok, log = own_tests(work / "v2", SDK2)
    if not ok:
        report["problems"].append("own tests fail on 2.x:\n" + log)
    ok, log = own_tests(work / "gold", SDK3)
    if not ok:
        report["problems"].append("own tests fail on the gold migration:\n" + log)
    expect = replay(work / "gold", scenarios, SDK3)
    original = replay(work / "v2", scenarios, SDK2)
    for scenario in scenarios:
        sid = scenario["id"]
        if "error" in expect.get(sid, {"error": "missing"}):
            report["problems"].append(
                f"{sid}: the gold migration fails: {expect.get(sid)}"
            )
        site = sites.get(scenario["target"])
        preserve = site is not None and (
            site.gold == site.keep2 or site.kind[0] in "DR"
        )
        if preserve and (
            "result" in scenario["observe"]
            and original[sid].get("result") != expect[sid].get("result")
        ):
            report.setdefault("differs_from_2x", []).append(
                f"{sid} ({scenario['target']})"
            )
    killed: dict[tuple[str, str], list[str]] = {}
    for sid_site, site in sites.items():
        targets = [s for s in scenarios if s["target"] == sid_site]
        if not targets:
            report["problems"].append(f"{sid_site}: no scenario exercises it")
            continue
        wrong = site.wrong()
        if len(wrong) > 3:
            keep = [w for w in (site.keep2, site.default3) if w in wrong]
            rest = [w for w in wrong if w not in keep]
            wrong = keep + rng.sample(rest, 3 - len(keep))
        for option in wrong:
            mutant = render(spec, "3", {sid_site: option})
            write_tree(work / "mutant", mutant)
            seen = replay(work / "mutant", targets, SDK3, [s["id"] for s in targets])
            for scenario in targets:
                got = seen.get(scenario["id"], {"error": "missing"})
                for key in scenario["observe"]:
                    if "error" in got or got.get(key) != expect[scenario["id"]].get(
                        key
                    ):
                        killed.setdefault((scenario["id"], key), []).append(option)
    checks = []
    for scenario in scenarios:
        site = sites.get(scenario["target"])
        for key in scenario["observe"]:
            if (scenario["id"], key) in killed:
                checks.append(
                    {
                        "scenario": scenario["id"],
                        "observe": key,
                        "site": scenario["target"],
                        "kind": site.kind,
                        "class": site.klass,
                        "decision": site.decision,
                        "kappa": KAPPA[site.klass],
                        "kills": killed[(scenario["id"], key)],
                    }
                )
    cap_families(checks)
    graded_sites = {c["site"] for c in checks}
    for sid_site in sites:
        if sid_site not in graded_sites:
            report["problems"].append(
                f"{sid_site}: no check catches a wrong migration of it"
            )
    patch = unified(v2, gold)
    calls = count_calls(v2, spec.pkg)
    limit = 150 + 6 * calls
    total = sum(c["kappa"] for c in checks)
    decision = sum(c["kappa"] for c in checks if c["decision"])
    families: dict[str, float] = {}
    for c in checks:
        family = FAMILY.get(c["kind"], c["kind"][0])
        families[family] = families.get(family, 0.0) + c["kappa"]
    decided = [site for site in sites.values() if site.decision]
    intents = [site for site in decided if site.kind.startswith("I")]
    report.update(
        calls=calls,
        limit=limit,
        changed=changed_lines(patch),
        checks=len(checks),
        kappa=round(total, 3),
        decision_share=round(decision / total, 3) if total else 0,
        family_share={k: round(v / total, 3) for k, v in sorted(families.items())},
        decision_sites=len(decided),
        unstated_sites=sum(1 for site in decided if not site.phrase),
        intent_sites=len(intents),
        unstated_intents=sum(1 for site in intents if not site.phrase),
        carriers={
            carrier_name: sum(1 for site in intents if site.carrier == carrier_name)
            for carrier_name in sorted({site.carrier for site in intents})
        },
        styles=sorted({(e.mode, e.is_async) for e in spec.entries}),
        lines=sum(t.count("\n") for r, t in v2.items() if r.endswith(".py")),
    )
    if report["changed"] > limit:
        report["problems"].append(
            f"the gold patch changes {report['changed']} lines > {limit}"
        )
    return Built(spec, v2, gold, patch, scenarios, expect, checks, report)
