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
    pool = getattr(bank, group)
    options = pool[label] if isinstance(pool, dict) else pool
    return rng.choice(options).format(**slots)


def carrier(rng, kinds=("docstring", "comment", "notes")) -> str:
    return rng.choice(kinds)


def i1_site(rng, bank, sid, options, gold, thing, subject):
    if gold == "none":
        phrase = pick_phrase(rng, bank, "UNKEYED", None, thing=thing, entity=options[0])
    else:
        phrase = pick_phrase(rng, bank, "KEYED", None, thing=thing, entity=gold)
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


def reason_site(rng, bank, sid, gold, subject):
    return Site(
        sid,
        "I7",
        gold,
        REASONS,
        carrier=carrier(rng),
        phrase=pick_phrase(rng, bank, "REASONS", gold),
        subject=subject,
    )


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
        sites = [
            Site(
                f"{p}.round",
                "I2",
                rounding,
                ("HALF_EVEN", "HALF_UP", "DOWN"),
                keep2="HALF_UP",
                default3="HALF_EVEN",
                carrier=carrier(rng),
                phrase=pick_phrase(rng, bank, "ROUNDING", rounding),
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
            ),
            reason_site(
                rng,
                bank,
                f"{p}.charge_reason",
                rng.choice(["CUSTOMER_REQUEST", "CONTRACT_TERMS"]),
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
                rng.choice(
                    ["CUSTOMER_REQUEST", "CONTRACT_TERMS", "BILLING_CORRECTION"]
                ),
                "The ledger line",
            ),
        ]
        return cls(name, sites, {"account": rng.choice(ACCOUNTS)})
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
            ),
            reason_site(
                rng, bank, f"{p}.charge_reason", "CUSTOMER_REQUEST", "The top-up charge"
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
            ),
            reason_site(
                rng,
                bank,
                f"{p}.reason",
                rng.choice(["DAMAGE_CLAIM", "BILLING_CORRECTION", "FRAUD_HOLD"]),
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
                carrier=carrier(rng),
                phrase=pick_phrase(rng, bank, "DATES", first),
                subject=f"`{fields[0]}`",
            ),
            Site(
                f"{p}.second",
                "I3",
                second,
                ("business", "local", "utc"),
                keep2="business",
                default3="utc",
                carrier=carrier(rng),
                phrase=pick_phrase(rng, bank, "DATES", second),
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
                rng.choice(["CUSTOMER_REQUEST", "FRAUD_HOLD", "SYSTEM_RECONCILE"]),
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
        code_only = label == "unsafe" and rng.random() < 0.3
        sites = [
            Site(
                f"{p}.ack",
                "I8",
                gold,
                ("after", "after_dedup", "before"),
                keep2="after_dedup",
                default3="before",
                carrier="code" if code_only else carrier(rng),
                phrase=None
                if code_only
                else pick_phrase(rng, bank, "CONSUMERS", label),
                subject="This consumer",
            )
        ]
        if label == "unsafe":
            sites.append(
                reason_site(
                    rng,
                    bank,
                    f"{p}.reason",
                    rng.choice(["CONTRACT_TERMS", "SYSTEM_RECONCILE"]),
                    "The ledger line",
                )
            )
        return cls(name, sites, {"listen": ctx_info["listen"], "label": label})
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
    raise ValueError(kind)


STYLE_MODULES = {
    "F1": {"handler": "handlers", "consumer": "consumers", "job": "jobs"},
    "F2": {"handler": "batch", "consumer": "consumers", "job": "jobs"},
    "F3": {"handler": "handlers", "consumer": "consumers", "job": "jobs"},
    "F5": {"handler": "desk", "consumer": "consumers", "job": "jobs"},
    "F6": {"handler": "handlers", "consumer": "consumers", "job": "jobs"},
    "F8": {"handler": "actions", "consumer": "consumers", "job": "jobs"},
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
}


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
    used: set[str] = set()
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
        entries.append(Entry(op, module, step))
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


def entry_code(spec: Spec, entry: Entry, ctx: Ctx, ver: str, choice: dict) -> list[str]:
    op = entry.op
    method = spec.style == "F5" and entry.module == "desk"
    ctx.in_method = method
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
        prefix = (
            "async def" if spec.style == "F6" and op.entry_kind == "handler" else "def"
        )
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
            head = (
                imports(body, ver)
                if spec.style != "F8"
                else imports(re.sub(r'PLATFORM\["[a-z]+\.[a-z_]+"\]', "", body), ver)
            )
            app = ["SERVICE"] if module not in ("actions",) else []
            if "CLIENT" in body:
                app.insert(0, "CLIENT")
            if spec.style == "F8" and "PLATFORM[" in body:
                app.append("PLATFORM")
            imp = (
                head
                + ([""] if head and app else [])
                + ([f"from .app import {', '.join(sorted(app))}"] if app else [])
            )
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
    """Platform call sites in the 2.x tree: SDK operations, lease renewals and the client."""
    total = 0
    ops = r"(?:billing|ledger|notify|shipments|paging|depots|timeutil|events|leases)\.\w+\("
    for rel, text in files.items():
        if not rel.startswith(pkg + "/"):
            continue
        total += len(re.findall(r'PLATFORM\["', text))
        total += len(re.findall(r"(?<![\w.\"])" + ops, text))
        total += len(re.findall(r"\blease\.renew\(", text))
        total += len(re.findall(r"\bhttp\.Client\(", text))
    return total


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
    report.update(
        calls=calls,
        limit=limit,
        changed=changed_lines(patch),
        checks=len(checks),
        kappa=total,
        decision_share=round(decision / total, 3) if total else 0,
        lines=sum(t.count("\n") for r, t in v2.items() if r.endswith(".py")),
    )
    if report["changed"] > limit:
        report["problems"].append(
            f"the gold patch changes {report['changed']} lines > {limit}"
        )
    return Built(spec, v2, gold, patch, scenarios, expect, checks, report)
