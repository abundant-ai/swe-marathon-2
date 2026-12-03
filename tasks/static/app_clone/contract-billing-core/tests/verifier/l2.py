"""Integrity at the HTTP boundary: duplicate events, racing creates, a clock move racing events, kills, webhooks.

Each scenario runs in organisations of its own, in its own stretch of time after the timelines. A scenario's score is
the share of its units that pass; the weights are in SCENARIO_WEIGHTS.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import compare
from .l1 import quote
from .service import NoAnswer, Service

SCENARIO_WEIGHTS = {"I1": 0.20, "I2": 0.15, "I3": 0.20, "I5": 0.20, "I6": 0.25}
DELIVERY_SEC = 5.0
SINK_PORT = 8790


class Sink:
    """Receives webhook deliveries on 127.0.0.1:SINK_PORT/<tag> and keeps them with their arrival time."""

    def __init__(self):
        self.items: list[dict] = []
        self.lock = threading.Lock()
        sink = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_POST(self):
                try:
                    size = min(int(self.headers.get("Content-Length") or 0), 16 << 20)
                except ValueError:
                    size = 0
                raw = self.rfile.read(size)
                with sink.lock:
                    sink.items.append(
                        {
                            "path": self.path,
                            "at": time.monotonic(),
                            "raw": raw,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                        }
                    )
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", SINK_PORT), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def take(self, tag: str) -> list[dict]:
        with self.lock:
            mine = [i for i in self.items if i["path"] == f"/{tag}"]
            self.items = [i for i in self.items if i["path"] != f"/{tag}"]
        return mine


class L2:
    def __init__(self, svc: Service, golden: dict, deadline: float):
        self.svc = svc
        self.g = golden["l2"]
        self.deadline = deadline
        self.notes: list[str] = []
        self.units: dict[str, list[bool]] = {name: [] for name in SCENARIO_WEIGHTS}
        self.i6_total = sum(len(step) for step in self.g["I6"]["expected"]) + 1
        self.expected = {"I1": 8, "I2": 5, "I3": 3, "I5": 5, "I6": self.i6_total}
        self.sink = None

    # helpers ----------------------------------------------------------------------------------------------------
    def ask(self, method, path, body=None, key=None, raw=None):
        try:
            return self.svc.request(method, path, body, key=key, raw=raw)
        except NoAnswer:
            if not self.svc.alive():
                self.notes.append("the service stopped; started again")
                self.svc.start()
            return None, None

    def org(self, name: str):
        status, body = self.ask("POST", "/_ops/organizations", {"name": name})
        try:
            return body["organization"] if status == 200 else None
        except (TypeError, KeyError):
            return None

    def clock(self, text: str) -> bool:
        status, _ = self.ask("PUT", "/_ops/clock", {"now": text})
        return status == 200

    def prelude(self, key, steps) -> None:
        for method, path, body in steps:
            self.ask(method, path, body, key=key)

    def invoices(self, key, customer):
        out = []
        for page in range(1, 50):
            status, body = self.ask(
                "GET",
                f"/api/v2/invoices?external_customer_id={customer}&page={page}"
                f"&per_page=100",
                key=key,
            )
            if (
                status != 200
                or not isinstance(body, dict)
                or not isinstance(body.get("invoices"), list)
            ):
                return None
            out += body["invoices"]
            meta = body.get("meta")
            if not isinstance(meta, dict) or meta.get("next_page") is None:
                return out
        return out

    def same_invoices(self, want: list, got) -> bool:
        if not isinstance(got, list) or len(got) != len(want):
            return False
        return all(compare.invoice_score(w, g) == 1.0 for w, g in zip(want, got))

    def unit(self, name: str, ok: bool, note: str) -> None:
        self.units[name].append(bool(ok))
        if not ok:
            self.notes.append(f"{name}: {note}")

    def together(self, calls: list) -> list:
        """Run the calls at the same moment, behind a barrier; their answers in order."""
        barrier = threading.Barrier(len(calls))
        answers = [None] * len(calls)

        def run(index, call):
            try:
                barrier.wait(timeout=30)
            except threading.BrokenBarrierError:
                pass
            answers[index] = call()

        threads = [
            threading.Thread(target=run, args=(i, c)) for i, c in enumerate(calls)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        return answers

    # scenarios --------------------------------------------------------------------------------------------------
    def run(self) -> dict:
        for name in ("I1", "I2", "I3", "I5", "I6"):
            if time.monotonic() > self.deadline:
                self.notes.append(f"{name}: not played, time ran out")
                continue
            try:
                getattr(self, name.lower())(self.g[name])
            except Exception as exc:  # noqa: BLE001 - a scenario the service breaks scores what it reached
                self.notes.append(f"{name}: stopped ({type(exc).__name__})")
        scores = {}
        for name, results in self.units.items():
            total = self.expected[name]
            scores[name] = sum(results) / total if total else 0.0
        return scores

    def i1(self, s: dict) -> None:
        self.clock(f"{s['base']}T00:00:00.000Z")
        org = self.org("Integrity I1")
        key = org and org["api_key"]
        self.prelude(key, s["prelude"])
        for k, rnd in enumerate(s["rounds"]):
            ev = rnd["event"]
            calls = []
            for n in range(rnd["copies"]):
                if n % 2 == 0:
                    calls.append(
                        lambda ev=ev: self.ask(
                            "POST", "/api/v2/events", {"event": ev}, key=key
                        )
                    )
                else:
                    calls.append(
                        lambda ev=ev: self.ask(
                            "POST", "/api/v2/events/batch", {"events": [ev]}, key=key
                        )
                    )
            answers = self.together(calls)
            ok_count = sum(1 for status, _ in answers if status == 200)
            refused_ok = all(
                status == 200
                or (
                    status == 422
                    and isinstance(body, dict)
                    and body.get("error_details")
                    in (
                        {"transaction_id": ["value_already_exist"]},
                        {"events.0.transaction_id": ["value_already_exist"]},
                    )
                )
                for status, body in answers
            )
            self.unit(
                "I1", ok_count == 1 and refused_ok, f"round {k}: {ok_count} accepted"
            )
        self.clock(s["usage_at"])
        status, body = self.ask(
            "GET", "/api/v2/contracts/con_main/current_usage", key=key
        )
        self.unit(
            "I1",
            status == 200 and compare.same(s["usage"], compare.strip_ids(body)),
            "usage after duplicates",
        )
        self.clock(s["close"])
        self.unit(
            "I1",
            self.same_invoices(s["invoices"], self.invoices(key, "cus_1")),
            "invoices after duplicates",
        )

    def i2(self, s: dict) -> None:
        self.clock(f"{s['base']}T00:00:00.000Z")
        org = self.org("Integrity I2")
        key = org and org["api_key"]
        self.prelude(key, s["prelude"])
        for k, rnd in enumerate(s["rounds"]):
            body = rnd["body"]
            answers = self.together(
                [
                    lambda body=body: self.ask(
                        "POST", "/api/v2/contracts", body, key=key
                    )
                    for _ in range(rnd["copies"])
                ]
            )
            winners = [b for st, b in answers if st == 200]
            refused_ok = all(
                st == 200
                or (
                    st == 422
                    and isinstance(b, dict)
                    and b.get("error_details")
                    == {"external_id": ["value_already_exist"]}
                )
                for st, b in answers
            )
            status, read = self.ask(
                "GET",
                f"/api/v2/contracts/{quote(body['contract']['external_id'])}",
                key=key,
            )
            ok = (
                len(winners) == 1
                and refused_ok
                and compare.same(rnd["expect"], compare.strip_ids(winners[0]))
                and status == 200
                and compare.same(rnd["expect"], compare.strip_ids(read))
            )
            self.unit("I2", ok, f"round {k}: {len(winners)} accepted")
        self.clock(s["close"])
        self.unit(
            "I2",
            self.same_invoices(s["invoices"], self.invoices(key, "cus_2")),
            "invoices after races",
        )

    def i3(self, s: dict) -> None:
        self.clock(f"{s['base']}T00:00:00.000Z")
        keys = []
        for n in range(3):
            org = self.org(f"Integrity I3 {n}")
            key = org and org["api_key"]
            self.prelude(key, s["prelude"])
            keys.append(key)
        self.clock(s["before"])
        calls = [lambda: self.ask("PUT", "/_ops/clock", {"now": s["close"]})]
        for key in keys:
            calls.append(
                lambda key=key: self.ask(
                    "POST", "/api/v2/events/batch", {"events": s["batch"]}, key=key
                )
            )
        self.together(calls)
        self.clock(s["close"])
        for n, key in enumerate(keys):
            got = self.invoices(key, "cus_3")
            ok = any(self.same_invoices(want, got) for want in s["outcomes"])
            self.unit("I3", ok, f"organisation {n}: invoices match neither order")

    def kill(self) -> bool:
        self.svc.stop()
        return self.svc.start()

    def i5(self, s: dict) -> None:
        self.clock(f"{s['base']}T00:00:00.000Z")
        org = self.org("Integrity I5")
        key = org and org["api_key"]
        self.prelude(key, s["prelude"])
        checks = [
            ("GET", "/api/v2/contracts/con_main"),
            None,
            ("GET", "/api/v2/contracts/con_main"),
        ]
        for n, step in enumerate(s["steps"]):
            if "kill_after" in step:
                method, path, body = step["kill_after"]
                status, _ = self.ask(method, path, body, key=key)
                up = self.kill()
                if checks[n] is not None:
                    st, read = self.ask(*checks[n], key=key) if up else (None, None)
                    want = s["variants"][0]["contract"]
                    if n == 0:
                        ok = (
                            st == 200
                            and isinstance(read, dict)
                            and isinstance(read.get("contract"), dict)
                            and read["contract"].get("external_id") == "con_main"
                        )
                    else:
                        ok = st == 200 and compare.same(want, compare.strip_ids(read))
                    self.unit(
                        "I5", status == 200 and up and ok, f"write {n} after a kill"
                    )
            else:
                method, path, body = step["kill_during"]
                sender = threading.Thread(
                    target=self.ask, args=(method, path, body), kwargs={"key": key}
                )
                sender.start()
                time.sleep(0.002)
                self.svc.stop()
                sender.join(60)
                self.svc.start()
        self.clock(s["usage_at"])
        status, usage = self.ask(
            "GET", "/api/v2/contracts/con_main/current_usage", key=key
        )
        variant = next(
            (
                v
                for v in s["variants"]
                if status == 200 and compare.same(v["usage"], compare.strip_ids(usage))
            ),
            None,
        )
        self.unit(
            "I5",
            variant is not None,
            "usage after the kills matches no complete history",
        )
        self.clock(s["close"])
        got = self.invoices(key, "cus_5")
        self.unit(
            "I5",
            variant is not None and self.same_invoices(variant["invoices"], got),
            "invoices after the kills",
        )
        st, read = self.ask("GET", "/api/v2/contracts/con_main", key=key)
        self.unit(
            "I5",
            st == 200
            and any(
                compare.same(v["contract"], compare.strip_ids(read))
                for v in s["variants"]
            ),
            "contract after the kills",
        )

    def i6(self, s: dict) -> None:
        self.sink = self.sink or Sink()
        self.clock(f"{s['base']}T00:00:00.000Z")
        org = self.org("Integrity I6")
        key = org and org["api_key"]
        secret = (org or {}).get("hmac_key") or ""
        self.prelude(key, s["prelude"])
        self.ask(
            "POST",
            "/api/v2/webhook_endpoints",
            {"webhook_endpoint": {"url": f"http://127.0.0.1:{SINK_PORT}/i6"}},
            key=key,
        )
        time.sleep(DELIVERY_SEC)
        self.sink.take("i6")
        seen_keys = set()
        clean, matched_all = True, 0
        for n, step in enumerate(s["script"]):
            if step[0] == "req":
                self.ask(step[1], step[2], step[3], key=key)
            elif step[0] == "clock":
                self.clock(step[1])
            else:
                got = self.invoices(key, "cus_6") or []
                if (
                    step[1] < len(got)
                    and isinstance(got[step[1]], dict)
                    and isinstance(got[step[1]].get("id"), str)
                ):
                    self.ask(
                        "PUT",
                        f"/api/v2/invoices/{quote(got[step[1]]['id'])}",
                        {"invoice": {"payment_status": step[2]}},
                        key=key,
                    )
            answered = time.monotonic()
            time.sleep(DELIVERY_SEC + 0.5)
            arrived = self.sink.take("i6")
            on_time = [d for d in arrived if d["at"] - answered <= DELIVERY_SEC]
            want = s["expected"][n]
            parsed = []
            for d in on_time:
                try:
                    body = json.loads(d["raw"].decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    body = None
                signature = base64.b64encode(
                    hmac.new(secret.encode(), d["raw"], hashlib.sha256).digest()
                ).decode()
                unique = d["headers"].get("x-meterhouse-unique-key")
                valid = (
                    d["headers"].get("x-meterhouse-signature") == signature
                    and d["headers"].get("x-meterhouse-signature-algorithm")
                    == "hmac-sha256"
                    and isinstance(unique, str)
                    and unique not in seen_keys
                    and isinstance(body, dict)
                )
                if isinstance(unique, str):
                    seen_keys.add(unique)
                if valid:
                    ot = body.get("object_type")
                    parsed.append(
                        {
                            "webhook_type": body.get("webhook_type"),
                            "object_type": ot,
                            "object": compare.strip_ids(body.get(ot))
                            if isinstance(ot, str)
                            else None,
                        }
                    )
                else:
                    parsed.append(None)
            matched = round(
                compare.lcs_share(want, parsed) * max(len(want), len(parsed))
            )
            for k in range(len(want)):
                self.unit(
                    "I6",
                    k < matched,
                    f"step {n}: delivery {k} missing, late, unsigned or different",
                )
            matched_all += matched
            if not len(arrived) == len(on_time) == len(want) == matched:
                clean = False
                self.notes.append(
                    f"I6: step {n}: {len(arrived)} deliveries for {len(want)} changes"
                )
        expected_total = sum(len(step) for step in s["expected"])
        self.unit(
            "I6",
            clean and matched_all == expected_total,
            "deliveries beyond the changes, or late",
        )
