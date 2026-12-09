"""An in-memory Wharfline platform: billing, ledger, notifications, shipments, depots, leases and
the event broker, with a virtual clock, deterministic ids and scripted faults.

Every request a service sends is journalled exactly as it arrived (method, path, body, idempotency
key), every published event is kept with its envelope, and the platform's own records can be read
back at the end. The platform speaks camelCase JSON in its responses and accepts request bodies in
either casing, as the production platform does.
"""

from __future__ import annotations

import copy
import datetime as _dt
from decimal import ROUND_HALF_UP, Decimal

UTC = _dt.UTC


class PlatformTimeout(Exception):
    """The request left the client and no reply came back in time."""


class PublishNack(Exception):
    """The broker refused an event."""


def parse_instant(text: str) -> _dt.datetime:
    value = _dt.datetime.fromisoformat(text)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _snake(key: str) -> str:
    out = []
    for ch in key:
        if ch.isupper():
            out.append("_")
            out.append(ch.lower())
        else:
            out.append(ch)
    return "".join(out)


def _camel(key: str) -> str:
    head, *rest = key.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


def camel_keys(value):
    if isinstance(value, dict):
        return {_camel(k): camel_keys(v) for k, v in value.items()}
    if isinstance(value, list):
        return [camel_keys(v) for v in value]
    return value


def _field(body: dict, name: str, default=None):
    """Read a request field sent in either casing."""
    if name in body:
        return body[name]
    camel = _camel(name)
    if camel in body:
        return body[camel]
    return default


def _to_minor(amount) -> tuple[int, str | None]:
    """Amounts arrive as major-unit numbers (2.x clients) or as {minor, currency} (3.0 clients)."""
    if isinstance(amount, dict):
        return int(amount["minor"]), amount.get("currency")
    if isinstance(amount, str):
        amount = Decimal(amount)
    major = Decimal(repr(amount)) if isinstance(amount, float) else Decimal(amount)
    return int((major * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)), None


class Platform:
    """One platform instance per scenario. Collections are plain lists of camelCase records."""

    COLLECTIONS = (
        "depots",
        "charges",
        "refunds",
        "ledger",
        "sms",
        "shipments",
        "leases",
        "orders",
    )

    def __init__(
        self,
        *,
        now: str = "2026-03-07T12:00:00Z",
        data: dict | None = None,
        faults: list[dict] | None = None,
    ):
        self.now = parse_instant(now)
        self.calls: list[dict] = []
        self.events: list[dict] = []
        self.data = {name: [] for name in self.COLLECTIONS}
        for name, rows in copy.deepcopy(data or {}).items():
            self.data[name] = rows
        self.faults = [dict(f) for f in faults or []]
        self._seen: dict[str, int] = {}
        self._ids: dict[str, int] = {}
        self._keys: dict[str, tuple[int, object]] = {}

    # -- clock and ids -------------------------------------------------------------------------

    def advance(self, seconds: float) -> None:
        self.now = self.now + _dt.timedelta(seconds=seconds)

    def next_id(self, prefix: str) -> str:
        self._ids[prefix] = self._ids.get(prefix, 0) + 1
        return f"{prefix}_{self._ids[prefix]:04d}"

    def _stamp(self) -> str:
        return self.now.strftime("%Y-%m-%dT%H:%M:%SZ")

    # -- faults ----------------------------------------------------------------------------------

    def _fault(self, match: str) -> str | None:
        self._seen[match] = self._seen.get(match, 0) + 1
        seen = self._seen[match]
        for fault in self.faults:
            if fault["match"] != match:
                continue
            first = int(fault.get("nth", 1))
            count = int(fault.get("count", 1))
            if first <= seen < first + count:
                return fault["kind"]
        return None

    # -- requests --------------------------------------------------------------------------------

    def request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        params: dict | None = None,
        key: str | None = None,
    ):
        """Serve one request. Returns (status, body) or raises PlatformTimeout."""
        self.calls.append(
            {
                "method": method,
                "path": path,
                "params": copy.deepcopy(params) if params else None,
                "body": copy.deepcopy(body),
                "key": key,
            }
        )
        template = self._template(method, path)
        kind = self._fault(f"{method} {template}")
        if kind == "unavailable":
            return 503, {"error": "unavailable"}
        if kind == "timeout":
            raise PlatformTimeout(path)
        if kind == "conflict":
            return 409, {"error": "conflict"}
        if key is not None and method != "GET" and key in self._keys:
            status, out = self._keys[key]
            result = (status, copy.deepcopy(out))
        else:
            result = self._route(method, path, dict(body or {}), dict(params or {}))
            if key is not None and method != "GET":
                self._keys[key] = (result[0], copy.deepcopy(result[1]))
        if kind == "timeout_after_commit":
            raise PlatformTimeout(path)
        return result

    def publish(self, topic: str, envelope: dict) -> None:
        kind = self._fault(f"PUBLISH {topic}")
        if kind == "nack":
            raise PublishNack(topic)
        self.events.append({"topic": topic, "envelope": copy.deepcopy(envelope)})

    @staticmethod
    def _template(method: str, path: str) -> str:
        parts = path.strip("/").split("/")
        if parts[0] in ("billing",) and len(parts) == 3:
            return f"/billing/{parts[1]}/{{id}}"
        if parts[0] in ("shipments", "depots") and len(parts) >= 2:
            return (
                "/"
                + parts[0]
                + "/{id}"
                + ("/" + "/".join(parts[2:]) if len(parts) > 2 else "")
            )
        if parts[0] == "leases" and len(parts) >= 2:
            return "/leases/{name}" + (
                "/" + "/".join(parts[2:]) if len(parts) > 2 else ""
            )
        return path

    def _find(self, name: str, ident: str):
        for row in self.data[name]:
            if row.get("id") == ident or (
                name == "depots" and row.get("code") == ident
            ):
                return row
        return None

    def _route(self, method: str, path: str, body: dict, params: dict):
        parts = path.strip("/").split("/")
        head = parts[0]
        if head == "depots" and method == "GET" and len(parts) == 2:
            row = self._find("depots", parts[1])
            return (200, copy.deepcopy(row)) if row else (404, {"error": "not found"})
        if head == "billing":
            return self._billing(method, parts, body)
        if head == "ledger" and method == "POST":
            amount, currency = _to_minor(_field(body, "amount"))
            row = {
                "id": self.next_id("le"),
                "account": _field(body, "account"),
                "amountMinor": amount,
                "currency": currency or _field(body, "currency"),
                "memo": _field(body, "memo"),
                "reason": _field(body, "reason"),
                "at": self._stamp(),
            }
            self.data["ledger"].append(row)
            return 201, copy.deepcopy(row)
        if head == "notify" and method == "POST":
            row = {
                "id": self.next_id("sms"),
                "to": _field(body, "to"),
                "text": _field(body, "text"),
            }
            self.data["sms"].append(row)
            return 201, copy.deepcopy(row)
        if head == "shipments":
            return self._shipments(method, parts, body, params)
        if head == "leases":
            return self._leases(method, parts, body)
        return 404, {"error": "no such route"}

    def _billing(self, method: str, parts: list[str], body: dict):
        if parts[1:] == ["charges"] and method == "POST":
            amount, currency = _to_minor(_field(body, "amount"))
            if amount <= 0:
                return 422, {"error": "amount must be positive"}
            row = {
                "id": self.next_id("ch"),
                "customerId": _field(body, "customer_id"),
                "amountMinor": amount,
                "currency": currency or _field(body, "currency"),
                "reference": _field(body, "reference"),
                "reason": _field(body, "reason"),
                "status": "captured",
                "refundedMinor": 0,
            }
            self.data["charges"].append(row)
            return 201, copy.deepcopy(row)
        if parts[1] == "charges" and len(parts) == 3 and method == "GET":
            row = self._find("charges", parts[2])
            return (200, copy.deepcopy(row)) if row else (404, {"error": "not found"})
        if parts[1:] == ["refunds"] and method == "POST":
            charge = self._find("charges", _field(body, "charge_id"))
            if charge is None:
                return 404, {"error": "no such charge"}
            amount, _ = _to_minor(_field(body, "amount"))
            if (
                charge["status"] == "void"
                or amount + charge["refundedMinor"] > charge["amountMinor"]
            ):
                return 409, {"error": "refund exceeds charge"}
            charge["refundedMinor"] += amount
            row = {
                "id": self.next_id("rf"),
                "chargeId": charge["id"],
                "amountMinor": amount,
                "reason": _field(body, "reason"),
            }
            self.data["refunds"].append(row)
            return 201, copy.deepcopy(row)
        return 404, {"error": "no such route"}

    def _shipments(self, method: str, parts: list[str], body: dict, params: dict):
        if len(parts) == 1 and method == "GET":
            rows = [
                r
                for r in self.data["shipments"]
                if params.get("status") in (None, r.get("status"))
            ]
            order = params.get("order", "created")
            if order == "created":
                rows.sort(key=lambda r: (r.get("createdAt", ""), r["id"]))
            elif order == "-id":
                rows.sort(key=lambda r: r["id"], reverse=True)
            else:
                return 400, {"error": "bad order"}
            limit = int(params.get("limit", 50))
            start = int(params.get("cursor") or 0)
            page = rows[start : start + limit]
            nxt = str(start + limit) if start + limit < len(rows) else None
            return 200, {"items": copy.deepcopy(page), "next": nxt}
        row = self._find("shipments", parts[1])
        if row is None:
            return 404, {"error": "not found"}
        if len(parts) == 2 and method == "GET":
            return 200, copy.deepcopy(row)
        if len(parts) == 2 and method == "PATCH":
            if row["status"] in ("delivered", "cancelled"):
                return 409, {"error": "shipment is closed"}
            for name, value in body.items():
                row[_camel(name)] = value
            return 200, copy.deepcopy(row)
        if parts[2:] == ["cancel"] and method == "POST":
            if row["status"] in ("delivered", "cancelled"):
                return 409, {"error": "shipment is closed"}
            row["status"] = "cancelled"
            row["cancelReason"] = _field(body, "reason")
            return 200, copy.deepcopy(row)
        return 404, {"error": "no such route"}

    def _leases(self, method: str, parts: list[str], body: dict):
        name = parts[1]
        now = int(self.now.timestamp())
        row = next((r for r in self.data["leases"] if r["name"] == name), None)
        if len(parts) == 2 and method == "POST":
            if row is not None and row["expiresAt"] > now:
                return 409, {"error": "lease held"}
            ttl = int(_field(body, "ttl_seconds"))
            if row is None:
                row = {"name": name, "id": self.next_id("ls")}
                self.data["leases"].append(row)
            row["expiresAt"] = now + ttl
            return 201, copy.deepcopy(row)
        if parts[2:] == ["renew"] and method == "POST" and row is not None:
            if _field(body, "extend_seconds") is not None:
                row["expiresAt"] = now + int(_field(body, "extend_seconds"))
            else:
                row["expiresAt"] = int(_field(body, "expires_at"))
            return 200, copy.deepcopy(row)
        return 404, {"error": "no such lease"}

    # -- read-back -------------------------------------------------------------------------------

    def snapshot(self, name: str) -> list[dict]:
        return copy.deepcopy(self.data[name])
