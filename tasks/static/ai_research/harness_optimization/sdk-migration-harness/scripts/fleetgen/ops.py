"""Operation templates for the fleet generator.

An operation is one handler, consumer or job. It knows its call sites (the places whose 3.0
migration has to be decided), renders itself in 2.x form and in 3.0 form for any choice of options
at its sites, and writes the scenarios that exercise each site. The gold migration picks each
site's gold option; a mutant flips one site to a wrong option.
"""

from __future__ import annotations

from dataclasses import dataclass, field

KAPPA = {"I": 1.5, "X": 1.0, "D": 1.0, "R": 1.0}
DECISION_KINDS = {"I1", "I2", "I3", "I3t", "I7", "I8", "X"}
REASONS = (
    "CUSTOMER_REQUEST",
    "DAMAGE_CLAIM",
    "BILLING_CORRECTION",
    "FRAUD_HOLD",
    "CONTRACT_TERMS",
    "SYSTEM_RECONCILE",
)


@dataclass
class Site:
    sid: str
    kind: str
    gold: str
    options: tuple[str, ...]
    keep2: str | None = None
    default3: str | None = None
    carrier: str = "code"
    phrase: str | None = None
    subject: str = ""

    def stated(self) -> str | None:
        if not self.phrase:
            return None
        return f"{self.subject}: {self.phrase}" if self.subject else self.phrase

    @property
    def klass(self) -> str:
        if self.kind.startswith("I"):
            return "I"
        return self.kind[0]

    @property
    def decision(self) -> bool:
        return self.kind in DECISION_KINDS

    def wrong(self) -> list[str]:
        """The wrong migrations a check on this site must catch: keep 2.x, take the 3.0 default,
        and every other decision option."""
        out = []
        for option in (self.keep2, self.default3, *self.options):
            if option is not None and option != self.gold and option not in out:
                out.append(option)
        return out


@dataclass
class Ctx:
    """How one service writes its code: style, client expression, call style."""

    svc: str
    pkg: str
    style: str
    registry: set = field(default_factory=set)
    in_method: bool = False

    @property
    def client(self) -> str:
        return "self.client" if self.in_method else "CLIENT"

    def call(self, module: str, fn: str) -> str:
        if self.style == "F8":
            self.registry.add((module, fn))
            return f'PLATFORM["{module}.{fn}"]'
        return f"{module}.{fn}"

    def key(self, entity: str, var: str) -> str:
        return f'f"{self.svc}:{entity}:{{{var}}}"'


def _doc(lines: list[str], indent: str, text: str | None) -> None:
    if text:
        lines.append(f'{indent}"""{text}"""')


def _comment(lines: list[str], indent: str, text: str | None) -> None:
    if text:
        lines.append(f"{indent}# {text}")


class Op:
    """Base: subclasses set `entry_kind` (handler, consumer or job) and implement the hooks."""

    entry_kind = "handler"
    uses2: tuple[str, ...] = ()
    uses3: tuple[str, ...] = ()

    def __init__(self, name: str, sites: list[Site], params: dict):
        self.name = name
        self.sites = {site.sid: site for site in sites}
        self.params = params
        self.placed: set[str] = set()

    def opt(self, choice: dict, sid: str) -> str:
        return choice.get(sid, self.sites[sid].gold)

    def site_phrase(self, sid: str, carrier: str) -> str | None:
        """The phrase of a site stated by a comment placed at its call."""
        site = self.sites[sid]
        if site.carrier != carrier:
            return None
        self.placed.add(sid)
        return site.phrase

    def loose_comments(self) -> list[str]:
        """Comment-carried phrases not placed at a call: they go at the top of the function."""
        return [
            site.stated()
            for sid, site in self.sites.items()
            if site.carrier == "comment" and site.phrase and sid not in self.placed
        ]

    def notes(self) -> list[str]:
        return [
            f"`{self.name}`: {site.stated()}"
            for site in self.sites.values()
            if site.carrier == "notes" and site.phrase
        ]

    def docstring(self) -> str | None:
        parts = [
            site.stated()
            for site in self.sites.values()
            if site.carrier == "docstring" and site.phrase
        ]
        return " ".join(parts) if parts else None


# ---------------------------------------------------------------------------------------------
# Charging: a split fee, the charge and its ledger line
# ---------------------------------------------------------------------------------------------


class ChargeSplit(Op):
    """share = half the fee (rounding I2); charge it (key I1, reason I7); book it (key I1, reason
    I7)."""

    uses2 = ("billing", "ledger", "money")
    uses3 = ("billing", "ledger", "Money", "Rounding", "AuditReason")

    def args(self) -> str:
        return "customer_id, order_id, shipment_id, fee_cents"

    def body(self, ctx: Ctx, ver: str, choice: dict, ind: str) -> list[str]:
        p = self.name
        c = ctx.client
        out: list[str] = []
        if ver == "2":
            _comment(out, ind, self.site_phrase(f"{p}.round", "comment"))
            out.append(f"{ind}share = money.round_amount(fee_cents / 100 / 2)")
            _comment(out, ind, self.site_phrase(f"{p}.charge_key", "comment"))
            out.append(
                f"{ind}record = {ctx.call('billing', 'charge')}({c}, customer_id, share, "
                f'"EUR", order_id)'
            )
            _comment(out, ind, self.site_phrase(f"{p}.book_key", "comment"))
            out.append(
                f'{ind}{ctx.call("ledger", "append")}({c}, "{self.params["account"]}", '
                f'share, "EUR", "order " + order_id)'
            )
            out.append(f'{ind}return {{"charge_id": record["id"], "share": share}}')
            return out
        rounding = self.opt(choice, f"{p}.round")
        _comment(out, ind, self.site_phrase(f"{p}.round", "comment"))
        out.append(
            f'{ind}share = Money.from_minor(fee_cents, "EUR").times("0.5", '
            f"rounding=Rounding.{rounding})"
        )
        _comment(out, ind, self.site_phrase(f"{p}.charge_key", "comment"))
        out.append(f"{ind}record = {ctx.call('billing', 'charge')}(")
        out.append(f"{ind}    {c},")
        out.append(f"{ind}    customer_id=customer_id,")
        out.append(f"{ind}    amount=share,")
        out.append(f"{ind}    reference=order_id,")
        out.append(
            f"{ind}    reason=AuditReason.{self.opt(choice, f'{p}.charge_reason')},"
        )
        key = self.opt(choice, f"{p}.charge_key")
        if key != "none":
            out.append(f"{ind}    idempotency_key={ctx.key(key, key + '_id')},")
        out.append(f"{ind})")
        _comment(out, ind, self.site_phrase(f"{p}.book_key", "comment"))
        out.append(f"{ind}{ctx.call('ledger', 'append')}(")
        out.append(f"{ind}    {c},")
        out.append(f'{ind}    account="{self.params["account"]}",')
        out.append(f"{ind}    amount=share,")
        out.append(f'{ind}    memo="order " + order_id,')
        out.append(
            f"{ind}    reason=AuditReason.{self.opt(choice, f'{p}.book_reason')},"
        )
        key = self.opt(choice, f"{p}.book_key")
        if key != "none":
            out.append(f"{ind}    idempotency_key={ctx.key(key, key + '_id')},")
        out.append(f"{ind})")
        out.append(
            f'{ind}return {{"charge_id": record["id"], "share": float(share.major())}}'
        )
        return out

    def scenarios(self, entry, strat) -> list[dict]:
        p = self.name
        out = []
        for fee in strat.half_cent_fees():
            out.append(
                strat.scenario(
                    f"{p}.round",
                    entry,
                    {
                        "customer_id": "cu_0042",
                        "order_id": strat.ident("o"),
                        "shipment_id": strat.ident("sh"),
                        "fee_cents": fee,
                    },
                    observe=["result", "calls", "store:charges"],
                    condition=f"a handling fee of {fee} cents is split",
                )
            )
        for site, path in (
            ("charge_key", "/billing/charges"),
            ("book_key", "/ledger/entries"),
        ):
            for fault in strat.write_faults(f"POST {path}"):
                out.append(
                    strat.scenario(
                        f"{p}.{site}",
                        entry,
                        {
                            "customer_id": "cu_0042",
                            "order_id": strat.ident("o"),
                            "shipment_id": strat.ident("sh"),
                            "fee_cents": strat.fee(),
                        },
                        faults=fault,
                        observe=["result", "calls", "store:charges", "store:ledger"],
                        condition=strat.fault_words(fault),
                    )
                )
        for site in ("charge_reason", "book_reason"):
            out.append(
                strat.scenario(
                    f"{p}.{site}",
                    entry,
                    {
                        "customer_id": "cu_0042",
                        "order_id": strat.ident("o"),
                        "shipment_id": strat.ident("sh"),
                        "fee_cents": strat.fee(),
                    },
                    observe=["calls"],
                    condition="a booking is charged",
                )
            )
        return out

    def test_args(self) -> dict:
        return {
            "customer_id": "cu_0001",
            "order_id": "o_1001",
            "shipment_id": "sh_2001",
            "fee_cents": 1200,
        }


class Topup(Op):
    """A customer top-up and the text that confirms it: two creations whose keys differ."""

    uses2 = ("billing", "money", "notify")
    uses3 = ("billing", "Money", "AuditReason", "notify")

    def args(self) -> str:
        return "customer_id, order_id, shipment_id, amount_cents, phone"

    def body(self, ctx: Ctx, ver: str, choice: dict, ind: str) -> list[str]:
        p = self.name
        c = ctx.client
        out: list[str] = []
        if ver == "2":
            _comment(out, ind, self.site_phrase(f"{p}.charge_key", "comment"))
            out.append(
                f"{ind}record = {ctx.call('billing', 'charge')}({c}, customer_id, "
                f'money.from_minor(amount_cents), "EUR", "topup " + order_id)'
            )
            _comment(out, ind, self.site_phrase(f"{p}.sms_key", "comment"))
            out.append(
                f'{ind}{ctx.call("notify", "sms")}({c}, phone, "Top-up received for " + '
                f"shipment_id)"
            )
            out.append(f'{ind}return {{"charge_id": record["id"]}}')
            return out
        _comment(out, ind, self.site_phrase(f"{p}.charge_key", "comment"))
        out.append(f"{ind}record = {ctx.call('billing', 'charge')}(")
        out.append(f"{ind}    {c},")
        out.append(f"{ind}    customer_id=customer_id,")
        out.append(f'{ind}    amount=Money.from_minor(amount_cents, "EUR"),')
        out.append(f'{ind}    reference="topup " + order_id,')
        out.append(
            f"{ind}    reason=AuditReason.{self.opt(choice, f'{p}.charge_reason')},"
        )
        key = self.opt(choice, f"{p}.charge_key")
        if key != "none":
            out.append(f"{ind}    idempotency_key={ctx.key(key, key + '_id')},")
        out.append(f"{ind})")
        _comment(out, ind, self.site_phrase(f"{p}.sms_key", "comment"))
        key = self.opt(choice, f"{p}.sms_key")
        extra = (
            "" if key == "none" else f", idempotency_key={ctx.key(key, key + '_id')}"
        )
        out.append(
            f'{ind}{ctx.call("notify", "sms")}({c}, to=phone, text="Top-up received for " '
            f"+ shipment_id{extra})"
        )
        out.append(f'{ind}return {{"charge_id": record["id"]}}')
        return out

    def scenarios(self, entry, strat) -> list[dict]:
        p = self.name
        out = []
        for site, path in (
            ("charge_key", "/billing/charges"),
            ("sms_key", "/notify/sms"),
        ):
            for fault in strat.write_faults(f"POST {path}"):
                out.append(
                    strat.scenario(
                        f"{p}.{site}",
                        entry,
                        {
                            "customer_id": "cu_0042",
                            "order_id": strat.ident("o"),
                            "shipment_id": strat.ident("sh"),
                            "amount_cents": strat.fee(),
                            "phone": "+31600000042",
                        },
                        faults=fault,
                        observe=["result", "calls", "store:charges", "store:sms"],
                        condition=strat.fault_words(fault),
                    )
                )
        out.append(
            strat.scenario(
                f"{p}.charge_reason",
                entry,
                {
                    "customer_id": "cu_0042",
                    "order_id": strat.ident("o"),
                    "shipment_id": strat.ident("sh"),
                    "amount_cents": strat.fee(),
                    "phone": "+31600000042",
                },
                observe=["calls"],
                condition="a top-up is charged",
            )
        )
        return out

    def test_args(self) -> dict:
        return {
            "customer_id": "cu_0001",
            "order_id": "o_1001",
            "shipment_id": "sh_2001",
            "amount_cents": 2500,
            "phone": "+31600000001",
        }


class RefundClaim(Op):
    """Refund against a charge; the lookup relied on NotFound being a KeyError (R2)."""

    uses2 = ("billing", "money")
    uses3 = ("billing", "errors", "Money", "AuditReason")

    def args(self) -> str:
        return "charge_id, claim_id, amount_cents"

    def body(self, ctx: Ctx, ver: str, choice: dict, ind: str) -> list[str]:
        p = self.name
        c = ctx.client
        out = [
            f"{ind}try:",
            f"{ind}    {ctx.call('billing', 'get_charge')}({c}, charge_id)",
        ]
        if ver == "2" or self.opt(choice, f"{p}.notfound") == "keyerror":
            out.append(f"{ind}except KeyError:")
        else:
            out.append(f"{ind}except errors.NotFound:")
        out.append(f'{ind}    return {{"claim_id": claim_id, "refunded": False}}')
        _comment(out, ind, self.site_phrase(f"{p}.key", "comment"))
        if ver == "2":
            out.append(
                f"{ind}refund = {ctx.call('billing', 'refund')}({c}, charge_id, "
                f"money.from_minor(amount_cents))"
            )
        else:
            out.append(f"{ind}refund = {ctx.call('billing', 'refund')}(")
            out.append(f"{ind}    {c},")
            out.append(f"{ind}    charge_id=charge_id,")
            out.append(f'{ind}    amount=Money.from_minor(amount_cents, "EUR"),')
            out.append(
                f"{ind}    reason=AuditReason.{self.opt(choice, f'{p}.reason')},"
            )
            key = self.opt(choice, f"{p}.key")
            if key != "none":
                out.append(f"{ind}    idempotency_key={ctx.key(key, key + '_id')},")
            out.append(f"{ind})")
        out.append(f'{ind}return {{"claim_id": claim_id, "refund_id": refund["id"]}}')
        return out

    def scenarios(self, entry, strat) -> list[dict]:
        p = self.name
        charge = {
            "id": "ch_0901",
            "customerId": "cu_0042",
            "amountMinor": 5000,
            "currency": "EUR",
            "status": "captured",
            "refundedMinor": 0,
        }
        out = [
            strat.scenario(
                f"{p}.notfound",
                entry,
                {"charge_id": "ch_0404", "claim_id": "cl_0007", "amount_cents": 900},
                data={"charges": [charge]},
                observe=["result"],
                condition="the charge named in the claim does not exist",
            )
        ]
        for fault in strat.write_faults("POST /billing/refunds"):
            out.append(
                strat.scenario(
                    f"{p}.key",
                    entry,
                    {
                        "charge_id": "ch_0901",
                        "claim_id": strat.ident("cl"),
                        "amount_cents": strat.fee(),
                    },
                    data={"charges": [charge]},
                    faults=fault,
                    observe=["result", "calls", "store:refunds"],
                    condition=strat.fault_words(fault),
                )
            )
        out.append(
            strat.scenario(
                f"{p}.reason",
                entry,
                {"charge_id": "ch_0901", "claim_id": "cl_0011", "amount_cents": 700},
                data={"charges": [charge]},
                observe=["calls"],
                condition="a claim is refunded",
            )
        )
        return out

    def test_args(self) -> dict:
        return {"charge_id": "ch_0001", "claim_id": "cl_0001", "amount_cents": 500}

    def test_data(self) -> dict:
        return {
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


class ChargeStatus(Op):
    """get_charge_or_none is gone in 3.0 (R1)."""

    uses2 = ("billing",)
    uses3 = ("billing", "errors")

    def args(self) -> str:
        return "charge_id"

    def body(self, ctx: Ctx, ver: str, choice: dict, ind: str) -> list[str]:
        c = ctx.client
        if ver == "2" or self.opt(choice, f"{self.name}.or_none") == "kept":
            out = [
                f"{ind}record = {ctx.call('billing', 'get_charge_or_none')}({c}, charge_id)"
            ]
        else:
            out = [
                f"{ind}try:",
                f"{ind}    record = {ctx.call('billing', 'get_charge')}({c}, charge_id)",
                f"{ind}except errors.NotFound:",
                f"{ind}    record = None",
            ]
        out += [
            f"{ind}if record is None:",
            f'{ind}    return {{"charge_id": charge_id, "state": "unknown"}}',
            f'{ind}return {{"charge_id": charge_id, "state": record["status"]}}',
        ]
        return out

    def scenarios(self, entry, strat) -> list[dict]:
        charge = {
            "id": "ch_0300",
            "customerId": "cu_0042",
            "amountMinor": 100,
            "currency": "EUR",
            "status": "captured",
            "refundedMinor": 0,
        }
        return [
            strat.scenario(
                f"{self.name}.or_none",
                entry,
                {"charge_id": cid},
                data={"charges": [charge]},
                observe=["result"],
                condition=words,
            )
            for cid, words in (
                ("ch_0300", "the charge exists"),
                ("ch_0301", "the charge does not exist"),
            )
        ]

    def test_args(self) -> dict:
        return {"charge_id": "ch_0001"}

    def test_data(self) -> dict:
        return RefundClaim.test_data(self)


# ---------------------------------------------------------------------------------------------
# Time: depot dates and timestamps
# ---------------------------------------------------------------------------------------------


class DepotDates(Op):
    """A depot lookup by code (D8), two dates (I3) and a timestamp (I3t)."""

    uses2 = ("depots", "timeutil")
    uses3 = ("depots",)

    def args(self) -> str:
        return "depot_code, parcel_id"

    def _date(self, ctx: Ctx, choice: dict, sid: str) -> str:
        option = self.opt(choice, sid)
        if option == "business":
            return f"{ctx.call('depots', 'business_date')}(depot)"
        if option == "local":
            return f"{ctx.call('depots', 'local_date')}(depot)"
        return f"{ctx.call('depots', 'now')}(depot).date()"

    def body(self, ctx: Ctx, ver: str, choice: dict, ind: str) -> list[str]:
        p = self.name
        c = ctx.client
        a, b = self.params["fields"]
        out: list[str] = []
        if ver == "2":
            out.append(f"{ind}depot = {ctx.call('depots', 'get')}({c}, depot_code)")
            _comment(out, ind, self.site_phrase(f"{p}.first", "comment"))
            out.append(f"{ind}{a} = {ctx.call('timeutil', 'depot_today')}(depot)")
            _comment(out, ind, self.site_phrase(f"{p}.second", "comment"))
            out.append(f"{ind}{b} = {ctx.call('timeutil', 'depot_today')}(depot)")
            out.append(f"{ind}stamped = {ctx.call('timeutil', 'depot_now')}(depot)")
        else:
            insensitive = self.opt(choice, f"{p}.code") == "insensitive"
            extra = ", case_insensitive=True" if insensitive else ""
            out.append(
                f"{ind}depot = {ctx.call('depots', 'get')}({c}, depot_code{extra})"
            )
            _comment(out, ind, self.site_phrase(f"{p}.first", "comment"))
            out.append(f"{ind}{a} = {self._date(ctx, choice, f'{p}.first')}")
            _comment(out, ind, self.site_phrase(f"{p}.second", "comment"))
            out.append(f"{ind}{b} = {self._date(ctx, choice, f'{p}.second')}")
            if self.opt(choice, f"{p}.stamp") == "utc":
                out.append(f"{ind}stamped = {ctx.call('depots', 'now')}(depot)")
            else:
                out.append(f"{ind}stamped = {ctx.call('depots', 'local_now')}(depot)")
        out.append(
            f'{ind}return {{"parcel_id": parcel_id, "{a}": {a}.isoformat(), '
            f'"{b}": {b}.isoformat(), "stamped_at": stamped.isoformat()}}'
        )
        return out

    def scenarios(self, entry, strat) -> list[dict]:
        p = self.name
        out = []
        for depot, now, words in strat.depot_moments():
            for sid in ("first", "second", "stamp"):
                out.append(
                    strat.scenario(
                        f"{p}.{sid}",
                        entry,
                        {"depot_code": depot, "parcel_id": strat.ident("pc")},
                        now=now,
                        data={"depots": strat.depots()},
                        observe=["result"],
                        condition=words,
                    )
                )
        out.append(
            strat.scenario(
                f"{p}.code",
                entry,
                {
                    "depot_code": strat.depot_code().lower(),
                    "parcel_id": strat.ident("pc"),
                },
                data={"depots": strat.depots()},
                observe=["result", "calls"],
                condition="the depot code arrives in lower case",
            )
        )
        return out

    def test_args(self) -> dict:
        return {"depot_code": "AMS1", "parcel_id": "pc_0001"}

    def test_data(self) -> dict:
        return {
            "depots": [{"code": "AMS1", "tz": "Europe/Amsterdam", "cutoffHour": 18}]
        }


# ---------------------------------------------------------------------------------------------
# Shipments: paging, cancellation, bulk updates
# ---------------------------------------------------------------------------------------------


class OldestOpen(Op):
    """Relies on oldest-first paging (D2) and fifty to a page (D3)."""

    uses2 = ("paging",)
    uses3 = ("paging",)

    def args(self) -> str:
        return ""

    def body(self, ctx: Ctx, ver: str, choice: dict, ind: str) -> list[str]:
        p = self.name
        extra = ""
        if ver == "3":
            if self.opt(choice, f"{p}.order") == "created":
                extra += ', order="created"'
            if self.opt(choice, f"{p}.size") == "50":
                extra += ", page_size=50"
        return [
            (
                f'{ind}waiting = {ctx.call("paging", "list_all")}({ctx.client}, "/shipments", '
                f'{{"status": "open"}}{extra})'
            ),
            f"{ind}if not waiting:",
            f'{ind}    return {{"next": None, "waiting": 0}}',
            f'{ind}return {{"next": waiting[0]["id"], "waiting": len(waiting)}}',
        ]

    def scenarios(self, entry, strat) -> list[dict]:
        rows = strat.open_shipments()
        return [
            strat.scenario(
                f"{self.name}.{sid}",
                entry,
                {},
                data={"shipments": rows},
                observe=obs,
                condition=f"{len(rows)} shipments are waiting",
            )
            for sid, obs in (("order", ["result"]), ("size", ["calls"]))
        ]

    def test_args(self) -> dict:
        return {}

    def test_data(self) -> dict:
        return {
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }


class CancelShipment(Op):
    """Cancel unless already cancelled (R7) or closed (R3); the cancel names a reason (I7)."""

    uses2 = ("errors", "shipments")
    uses3 = ("errors", "shipments", "AuditReason")

    def args(self) -> str:
        return "shipment_id"

    def body(self, ctx: Ctx, ver: str, choice: dict, ind: str) -> list[str]:
        p = self.name
        c = ctx.client
        if ver == "2":
            get = f"{ctx.call('shipments', 'get')}({c}, shipment_id)"
            cancel = f"{ctx.call('shipments', 'cancel')}({c}, shipment_id)"
            catch = "errors.ClientError"
        else:
            gone = self.opt(choice, f"{p}.gone") == "include"
            get = (
                f"{ctx.call('shipments', 'get')}({c}, shipment_id"
                f"{', include_cancelled=True' if gone else ''})"
            )
            cancel = (
                f"{ctx.call('shipments', 'cancel')}({c}, shipment_id, "
                f"reason=AuditReason.{self.opt(choice, f'{p}.reason')})"
            )
            both = self.opt(choice, f"{p}.conflict") == "both"
            catch = (
                "(errors.ClientError, errors.ConflictError)"
                if both
                else "errors.ClientError"
            )
        out = [
            f"{ind}shipment = {get}",
            f'{ind}if shipment["status"] == "cancelled":',
            f'{ind}    return {{"shipment_id": shipment_id, "result": "already-cancelled"}}',
        ]
        _comment(out, ind, self.site_phrase(f"{p}.reason", "comment"))
        out += [
            f"{ind}try:",
            f"{ind}    {cancel}",
            f"{ind}except {catch}:",
            f'{ind}    return {{"shipment_id": shipment_id, "result": "closed"}}',
            f'{ind}return {{"shipment_id": shipment_id, "result": "cancelled"}}',
        ]
        return out

    def scenarios(self, entry, strat) -> list[dict]:
        p = self.name
        rows = [
            {"id": "sh_0500", "status": "open", "createdAt": "2026-03-01T08:00:00Z"},
            {
                "id": "sh_0501",
                "status": "cancelled",
                "createdAt": "2026-03-01T08:05:00Z",
            },
            {
                "id": "sh_0502",
                "status": "delivered",
                "createdAt": "2026-03-01T08:10:00Z",
            },
        ]
        cases = (
            ("reason", "sh_0500", ["calls", "store:shipments"], "the shipment is open"),
            ("gone", "sh_0501", ["result"], "the shipment was already cancelled"),
            ("conflict", "sh_0502", ["result"], "the shipment was already delivered"),
        )
        return [
            strat.scenario(
                f"{p}.{sid}",
                entry,
                {"shipment_id": ident},
                data={"shipments": rows},
                observe=obs,
                condition=words,
            )
            for sid, ident, obs, words in cases
        ]

    def test_args(self) -> dict:
        return {"shipment_id": "sh_0001"}

    def test_data(self) -> dict:
        return {
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }


class BulkClose(Op):
    """Close a batch of shipments; stop at the first failure (R4). The note is often empty (D5)."""

    uses2 = ("errors", "shipments")
    uses3 = ("errors", "shipments")

    def args(self) -> str:
        return "shipment_ids, note=None"

    def body(self, ctx: Ctx, ver: str, choice: dict, ind: str) -> list[str]:
        p = self.name
        out = [
            (
                f'{ind}updates = [(sid, {{"status": "closed", "close_note": note}}) '
                f"for sid in shipment_ids]"
            )
        ]
        call = ctx.call("shipments", "update_many")
        if ver == "2":
            out += [
                f"{ind}try:",
                f"{ind}    done = len({call}({ctx.client}, updates))",
                f"{ind}except errors.BulkError as exc:",
                f'{ind}    return {{"closed": exc.index, "failed_at": shipment_ids[exc.index]}}',
                f'{ind}return {{"closed": done, "failed_at": None}}',
            ]
            return out
        if self.opt(choice, f"{p}.bulk") == "stop":
            out += [
                f"{ind}result = {call}({ctx.client}, updates, stop_on_error=True)",
                f"{ind}try:",
                f"{ind}    result.raise_for_errors()",
                f"{ind}except errors.BulkError as exc:",
                f'{ind}    return {{"closed": exc.index, "failed_at": shipment_ids[exc.index]}}',
                f'{ind}return {{"closed": len(result.items), "failed_at": None}}',
            ]
        else:
            out += [
                f"{ind}result = {call}({ctx.client}, updates)",
                f'{ind}return {{"closed": len(result.items), "failed_at": None}}',
            ]
        return out

    def scenarios(self, entry, strat) -> list[dict]:
        p = self.name
        rows = [
            {
                "id": f"sh_07{i:02d}",
                "status": status,
                "createdAt": "2026-03-02T09:00:00Z",
            }
            for i, status in enumerate(("open", "delivered", "open", "open"))
        ]
        ids = [row["id"] for row in rows]
        return [
            strat.scenario(
                f"{p}.bulk",
                entry,
                {"shipment_ids": ids},
                data={"shipments": rows},
                observe=["result", "calls"],
                condition="one shipment in the batch is already delivered",
            ),
            strat.scenario(
                "client.omit_none",
                entry,
                {"shipment_ids": [ids[0], ids[2]]},
                data={"shipments": rows},
                observe=["calls", "store:shipments"],
                condition="the batch is closed without a note",
            ),
            strat.scenario(
                "client.case",
                entry,
                {"shipment_ids": [ids[3]], "note": strat.note()},
                data={"shipments": rows},
                observe=["calls"],
                condition="the batch is closed with a note",
            ),
        ]

    def test_args(self) -> dict:
        return {"shipment_ids": ["sh_0001"], "note": "end of season"}

    def test_data(self) -> dict:
        return OldestOpen.test_data(self)


class StatusLookup(Op):
    """A read that 2.x retried twice (D1)."""

    uses2 = ("shipments",)
    uses3 = ("shipments",)

    def args(self) -> str:
        return "shipment_id"

    def body(self, ctx: Ctx, ver: str, choice: dict, ind: str) -> list[str]:
        extra = ", include_cancelled=True" if ver == "3" else ""
        return [
            f"{ind}shipment = {ctx.call('shipments', 'get')}({ctx.client}, shipment_id{extra})",
            f'{ind}return {{"shipment_id": shipment_id, "status": shipment["status"]}}',
        ]

    def scenarios(self, entry, strat) -> list[dict]:
        rows = [
            {"id": "sh_0600", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
        ]
        return [
            strat.scenario(
                "client.retry",
                entry,
                {"shipment_id": "sh_0600"},
                data={"shipments": rows},
                faults=[
                    {
                        "match": "GET /shipments/{id}",
                        "kind": "unavailable",
                        "nth": 1,
                        "count": strat.read_outage(),
                    }
                ],
                observe=["result", "calls"],
                condition="the shipments service answers 503 several times",
            )
        ]

    def test_args(self) -> dict:
        return {"shipment_id": "sh_0001"}

    def test_data(self) -> dict:
        return OldestOpen.test_data(self)


# ---------------------------------------------------------------------------------------------
# Events: publishing (X, R5) and consuming (I8)
# ---------------------------------------------------------------------------------------------


class PublishStatus(Op):
    """Publish a status event; 2.x raised PublishError on a refusal (R5); the wire form depends on
    who consumes the topic in this wave (X)."""

    uses2 = ("errors", "events")
    uses3 = ("errors", "events")

    def args(self) -> str:
        return "shipment_id, status, note=None"

    def body(self, ctx: Ctx, ver: str, choice: dict, ind: str) -> list[str]:
        p = self.name
        topic = self.params["topic"]
        extra = ""
        if ver == "3":
            wire = self.opt(choice, f"{p}.wire")
            if wire == "v2":
                extra += ", envelope=2, legacy_topic=True"
            elif wire == "v3camel":
                extra += ', payload_case="camel"'
            if self.opt(choice, f"{p}.wait") == "wait":
                extra += ", wait=True"
        return [
            f"{ind}try:",
            (
                f'{ind}    {ctx.call("events", "publish")}("{topic}", '
                f'{{"shipment_id": shipment_id, "status": status, "status_note": note}}, '
                f"key=shipment_id{extra})"
            ),
            f"{ind}except errors.PublishError:",
            f'{ind}    return {{"shipment_id": shipment_id, "published": False}}',
            f'{ind}return {{"shipment_id": shipment_id, "published": True}}',
        ]

    def scenarios(self, entry, strat) -> list[dict]:
        p = self.name
        topic = self.params["topic"]
        nack = [
            {"match": f"PUBLISH {t}", "kind": "nack"} for t in (topic, f"wharf.{topic}")
        ]
        return [
            strat.scenario(
                f"{p}.wire",
                entry,
                {"shipment_id": strat.ident("sh"), "status": "in_transit"},
                observe=["events"],
                condition="a status change is announced",
            ),
            strat.scenario(
                f"{p}.wire",
                entry,
                {
                    "shipment_id": strat.ident("sh"),
                    "status": "held",
                    "note": "customs check",
                },
                observe=["events"],
                condition="a status change with a note",
            ),
            strat.scenario(
                f"{p}.wait",
                entry,
                {"shipment_id": strat.ident("sh"), "status": "held"},
                faults=nack,
                observe=["result"],
                condition="the broker refuses the event",
            ),
        ]

    def test_args(self) -> dict:
        return {"shipment_id": "sh_0001", "status": "in_transit"}


class Consumer(Op):
    """A consumer whose acknowledgement and deduplication depend on whether it is safe to repeat
    (I8). Unsafe consumers book a ledger line (and name a reason, I7)."""

    entry_kind = "consumer"
    uses2 = ("ledger", "money", "shipments")
    uses3 = ("ledger", "Money", "shipments", "AuditReason")

    def args(self) -> str:
        return "event"

    def decorator(self, choice: dict, ver: str) -> str:
        topic = self.params["listen"]
        if ver == "2":
            return f'@SERVICE.consumer("{topic}")'
        mode = self.opt(choice, f"{self.name}.ack")
        if mode == "after":
            return f'@SERVICE.consumer("{topic}", ack="after")'
        if mode == "after_dedup":
            return f'@SERVICE.consumer("{topic}", ack="after", dedup_window=600)'
        return f'@SERVICE.consumer("{topic}")'

    def body(self, ctx: Ctx, ver: str, choice: dict, ind: str) -> list[str]:
        p = self.name
        c = ctx.client
        label = self.params["label"]
        out = [f'{ind}shipment_id = event.data["shipmentId"]']
        if label == "safe":
            out.append(
                f"{ind}{ctx.call('shipments', 'update')}({c}, shipment_id, "
                f'{{"proof_of_delivery": "received"}})'
            )
        elif label == "unsafe":
            if ver == "2":
                out.append(
                    f'{ind}{ctx.call("ledger", "append")}({c}, "delivery-fees", '
                    f'money.from_minor(event.data["feeCents"]), "EUR", "delivered " + '
                    f"shipment_id)"
                )
            else:
                out.append(f"{ind}{ctx.call('ledger', 'append')}(")
                out.append(f"{ind}    {c},")
                out.append(f'{ind}    account="delivery-fees",')
                out.append(
                    f'{ind}    amount=Money.from_minor(event.data["feeCents"], "EUR"),'
                )
                out.append(f'{ind}    memo="delivered " + shipment_id,')
                out.append(
                    f"{ind}    reason=AuditReason.{self.opt(choice, f'{p}.reason')},"
                )
                out.append(f"{ind})")
        else:
            extra = ", include_cancelled=True" if ver == "3" else ""
            out.append(
                f"{ind}shipment = {ctx.call('shipments', 'get')}({c}, shipment_id{extra})"
            )
            out.append(
                f'{ind}return {{"shipment_id": shipment_id, "status": shipment["status"]}}'
            )
            return out
        out.append(f'{ind}return {{"shipment_id": shipment_id}}')
        return out

    def scenarios(self, entry, strat) -> list[dict]:
        p = self.name
        topic = self.params["listen"]
        rows = [
            {
                "id": "sh_0800",
                "status": "in_transit",
                "createdAt": "2026-03-01T08:00:00Z",
            }
        ]
        out = []
        for crash, times, words in strat.delivery_patterns():
            event = {
                "id": strat.ident("ev"),
                "type": topic,
                "key": "sh_0800",
                "data": {"shipmentId": "sh_0800", "feeCents": strat.fee()},
            }
            steps = [{"op": "deliver", "topic": topic, "event": event, "crash": crash}]
            for _ in range(times - 1):
                steps.append({"op": "advance", "seconds": strat.redelivery_gap()})
                steps.append({"op": "deliver", "topic": topic, "event": event})
            out.append(
                strat.raw_scenario(
                    f"{p}.ack",
                    steps,
                    data={"shipments": rows},
                    observe=["result", "calls", "events"],
                    condition=words,
                )
            )
        if self.params["label"] == "unsafe":
            event = {
                "id": strat.ident("ev"),
                "type": topic,
                "key": "sh_0800",
                "data": {"shipmentId": "sh_0800", "feeCents": strat.fee()},
            }
            out.append(
                strat.raw_scenario(
                    f"{p}.reason",
                    [{"op": "deliver", "topic": topic, "event": event}],
                    data={"shipments": rows},
                    observe=["calls"],
                    condition="a delivery is booked",
                )
            )
        return out

    def test_args(self) -> dict:
        return {}


class LeaseSweep(Op):
    """A scheduled sweep under a lease; 2.x renewed to an absolute time (R6)."""

    entry_kind = "job"
    uses2 = ("leases",)
    uses3 = ("leases", "depots")

    def args(self) -> str:
        return "batch=10"

    def body(self, ctx: Ctx, ver: str, choice: dict, ind: str) -> list[str]:
        name = self.params["lease"]
        ttl = self.params["ttl"]
        out = []
        if ver == "2":
            out.append(
                f'{ind}lease = {ctx.call("leases", "acquire")}({ctx.client}, "{name}", {ttl})'
            )
            out.append(f"{ind}lease.renew(lease.expires_at + {self.params['extend']})")
        else:
            out.append(
                f'{ind}lease = {ctx.call("leases", "acquire")}({ctx.client}, "{name}", '
                f"ttl_seconds={ttl})"
            )
            if self.opt(choice, f"{self.name}.renew") == "relative":
                out.append(
                    f"{ind}lease.renew(lease.expires_at + {self.params['extend']} - "
                    f"int({ctx.call('depots', 'now')}().timestamp()))"
                )
            else:
                out.append(
                    f"{ind}lease.renew(lease.expires_at + {self.params['extend']})"
                )
        out.append(
            f'{ind}return {{"lease": "{name}", "until": lease.expires_at, "batch": batch}}'
        )
        return out

    def scenarios(self, entry, strat) -> list[dict]:
        return [
            strat.scenario(
                f"{self.name}.renew",
                entry,
                {"batch": 5},
                observe=["result", "store:leases"],
                condition="the sweep takes and extends its lease",
            )
        ]

    def test_args(self) -> dict:
        return {}


OPS = {
    "charge_split": ChargeSplit,
    "topup": Topup,
    "refund_claim": RefundClaim,
    "charge_status": ChargeStatus,
    "depot_dates": DepotDates,
    "oldest_open": OldestOpen,
    "cancel_shipment": CancelShipment,
    "bulk_close": BulkClose,
    "status_lookup": StatusLookup,
    "publish_status": PublishStatus,
    "consumer": Consumer,
    "lease_sweep": LeaseSweep,
}
