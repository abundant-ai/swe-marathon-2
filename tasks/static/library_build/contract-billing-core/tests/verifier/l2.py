"""Integrity at the HTTP boundary: duplicate events, racing creates, clock moves racing events and reads, a clock
move at scale and a restart on its data, kills, webhooks to several endpoints, keys and tenancy.

Each scenario runs in organisations of its own, in its own stretch of time after the timelines. A scenario's score is
its passed units over its fixed unit count; the weights are in SCENARIO_WEIGHTS. Where a unit only shows that writes
were refused (duplicates, racing creates), it counts only when the scenario's billed outcome is also right, so a
service that refuses without billing earns nothing. Requests sent at the same moment (a burst) are judged together:
a burst that gets no answer at all counts once toward the run of silent requests after which a scenario stops.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import compare
from .l1 import SILENT_LIMIT, quote
from .service import PORT, REAPER, REQUEST_SEC, NoAnswer, Service, parse, read_body

SCENARIO_WEIGHTS = {
    "I1": 0.12,
    "I2": 0.08,
    "I3": 0.17,
    "I4": 0.15,
    "I5": 0.18,
    "I6": 0.18,
    "I7": 0.12,
}
DELIVERY_SEC = 5.0
SINK_PORT = 8790
SINK_BODY_LIMIT = 4 << 20
KILL_JITTER = 0.015  # seconds; a kill lands this long, at most, after the counted acknowledgements


class Sink:
    """Receives webhook deliveries on 127.0.0.1:SINK_PORT/<tag>, keeps those for the webhook scenario's endpoints
    with their arrival time, and answers 500 on the paths named failing."""

    def __init__(self):
        self.items: list[dict] = []
        self.failing: set[str] = set()
        self.lock = threading.Lock()
        sink = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_POST(self):
                try:
                    size = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    size = 0
                raw = self.rfile.read(max(0, min(size, SINK_BODY_LIMIT)))
                if self.path.startswith("/i6"):
                    with sink.lock:
                        if len(sink.items) < 10_000:
                            sink.items.append(
                                {
                                    "path": self.path,
                                    "at": time.monotonic(),
                                    "raw": raw,
                                    "headers": {
                                        k.lower(): v for k, v in self.headers.items()
                                    },
                                }
                            )
                code = 500 if self.path in sink.failing else 200
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", SINK_PORT), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def take(self) -> list[dict]:
        with self.lock:
            mine, self.items = self.items, []
        return mine


def unit_counts(g: dict) -> dict[str, int]:
    """Each scenario's fixed number of units, from the recorded scenarios."""
    i6 = g["I6"]
    return {
        "I1": len(g["I1"]["rounds"]) + 2,
        "I2": len(g["I2"]["rounds"]) + 1,
        "I3": 3 * len(g["I3"]["stages"]),
        "I4": len(g["I4"]["invoices"]) + 2,
        "I5": len(g["I5"]["writes"]) + len(g["I5"]["kills"]) + 1,
        "I6": sum(len(step) for step in i6["expected"]) * len(i6["receivers"]) + 2,
        "I7": len(g["I7"]["checks"]) + 3,
    }


def body_is(want, status, got, code=200) -> bool:
    return status == code and compare.same(want, compare.clean(got))


def recorded(want: dict, answer) -> bool:
    status, got = answer
    return body_is(want["body"], status, got, want["status"])


class L2:
    def __init__(self, svc: Service, golden: dict, deadline: float, sink: Sink):
        self.svc = svc
        self.g = golden["l2"]
        self.deadline = deadline
        self.sink = sink
        self.notes: list[str] = []
        self.units: dict[str, list[bool]] = {name: [] for name in SCENARIO_WEIGHTS}
        self.expected = unit_counts(self.g)
        self.silent = 0
        self.restart = threading.Lock()
        self.rng = random.Random(20271)
        self.timed_out = False
        self.metrics: dict = {}

    # helpers ----------------------------------------------------------------------------------------------------
    def over(self) -> bool:
        if time.monotonic() > self.deadline:
            self.timed_out = True
            return True
        return self.silent >= SILENT_LIMIT

    def ask(
        self,
        method,
        path,
        body=None,
        key=None,
        raw=None,
        timeout=None,
        auth=None,
        quiet=False,
    ):
        """One request; `quiet` requests (in a burst) leave the silence count to the burst as a whole."""
        if self.over():
            return None, None
        try:
            answer = self.svc.request(
                method,
                path,
                body,
                key=key,
                raw=raw,
                timeout=timeout or REQUEST_SEC,
                auth=auth,
            )
        except NoAnswer:
            if not quiet:
                self.silent += 1
            self.revive()
            return None, None
        if not quiet:
            self.silent = 0
        return answer

    def revive(self) -> None:
        with self.restart:
            if not self.svc.alive() and not self.over():
                self.notes.append("the service stopped; started again")
                if self.svc.start():
                    self.silent = 0

    def org(self, name: str):
        status, body = self.ask("POST", "/_ops/organizations", {"name": name})
        if (
            status == 200
            and isinstance(body, dict)
            and isinstance(body.get("organization"), dict)
        ):
            return body["organization"]
        return None

    @staticmethod
    def key_of(org) -> str | None:
        key = (org or {}).get("api_key")
        return key if isinstance(key, str) and key else None

    def clock(self, text: str) -> bool:
        status, _ = self.ask("PUT", "/_ops/clock", {"now": text})
        return status == 200

    def prelude(self, key, steps) -> None:
        for method, path, body in steps:
            if self.over():
                return
            self.ask(method, path, body, key=key)

    def invoices(self, key, customer):
        out = []
        for page in range(1, 50):
            status, body = self.ask(
                "GET",
                f"/api/v2/invoices?external_customer_id={customer}&page={page}&per_page=100",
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

    def credit_notes(self, key, customer):
        status, body = self.ask(
            "GET",
            f"/api/v2/credit_notes?external_customer_id={customer}&per_page=100",
            key=key,
        )
        if status != 200 or not isinstance(body, dict):
            return None
        return body.get("credit_notes")

    @staticmethod
    def same_list(want: list, got) -> bool:
        return isinstance(got, list) and compare.same(want, compare.clean(got))

    def unit(self, name: str, ok: bool, note: str) -> None:
        self.units[name].append(bool(ok))
        if not ok:
            self.notes.append(f"{name}: {note}")

    def together(self, calls: list) -> list:
        """Run the calls at the same moment, behind a barrier; their answers in order. The burst counts once toward
        the silence count: as silent when nothing in it was answered."""
        barrier = threading.Barrier(len(calls))
        answers = [(None, None)] * len(calls)

        def run(index, call):
            try:
                barrier.wait(timeout=30)
            except threading.BrokenBarrierError:
                pass
            answers[index] = call()

        threads = [
            threading.Thread(target=run, args=(i, c), daemon=True)
            for i, c in enumerate(calls)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(max(1.0, min(120.0, self.deadline - time.monotonic())))
        if all(a[0] is None for a in answers):
            self.silent += 1
        else:
            self.silent = 0
        return answers

    def quick(self, method, path, body=None, key=None, auth=None):
        return lambda: self.ask(method, path, body, key=key, auth=auth, quiet=True)

    # scenarios --------------------------------------------------------------------------------------------------
    def run(self) -> dict:
        for name in SCENARIO_WEIGHTS:
            self.silent = 0
            if self.over():
                self.notes.append(f"{name}: not played, time ran out or no answers")
                continue
            try:
                getattr(self, name.lower())(self.g[name])
            except Exception as exc:  # noqa: BLE001 - a scenario the service breaks scores what it reached
                self.notes.append(f"{name}: stopped ({type(exc).__name__})")
        return self.scores()

    def scores(self) -> dict:
        out = {}
        for name, results in list(self.units.items()):
            total = self.expected[name]
            out[name] = min(1.0, sum(results) / total) if total else 0.0
        return out

    def i1(self, s: dict) -> None:
        self.clock(f"{s['base']}T00:00:00.000Z")
        key = self.key_of(self.org("Integrity I1"))
        self.prelude(key, s["prelude"])
        rounds_ok = []
        for rnd in s["rounds"]:
            calls, roles = [], []
            for n in range(rnd["copies"]):
                if n % 2 == 0:
                    calls.append(
                        self.quick("POST", "/api/v2/events", {"event": rnd["dup"]}, key)
                    )
                    roles.append(("dup", "single"))
                else:
                    calls.append(
                        self.quick(
                            "POST",
                            "/api/v2/events/batch",
                            {"events": [rnd["dup"]]},
                            key,
                        )
                    )
                    roles.append(("dup", "batch"))
            for j, pair in enumerate(rnd["pairs"]):
                for side in ("a", "b"):
                    calls.append(
                        self.quick(
                            "POST", "/api/v2/events/batch", {"events": pair[side]}, key
                        )
                    )
                    roles.append(("pair", j, side))
            for i, single in enumerate(rnd["singles"]):
                calls.append(
                    self.quick("POST", "/api/v2/events", {"event": single}, key)
                )
                roles.append(("single", i))
            answers = self.together(calls)
            dup_winners, ok = 0, True
            pair_winners = [0] * len(rnd["pairs"])
            for role, (status, body) in zip(roles, answers):
                if role[0] == "dup":
                    if status == 200:
                        dup_winners += 1
                        ok &= body_is(rnd[f"dup_ok_{role[1]}"], status, body)
                    else:
                        ok &= body_is(rnd[f"dup_no_{role[1]}"], status, body, 422)
                elif role[0] == "pair":
                    pair = rnd["pairs"][role[1]]
                    if status == 200:
                        pair_winners[role[1]] += 1
                        ok &= body_is(pair[f"ok_{role[2]}"], status, body)
                    else:
                        ok &= body_is(pair["no"], status, body, 422)
                else:
                    ok &= body_is(rnd["singles_ok"][role[1]], status, body)
            rounds_ok.append(
                ok and dup_winners == 1 and all(w == 1 for w in pair_winners)
            )
        self.clock(s["usage_at"])
        status, body = self.ask(
            "GET", "/api/v2/contracts/con_main/current_usage", key=key
        )
        usage_ok = body_is(s["usage"], status, body)
        self.unit("I1", usage_ok, "usage after duplicates")
        for k, ok in enumerate(rounds_ok):
            self.unit(
                "I1",
                ok and usage_ok,
                f"round {k}: duplicates, colliding batches or distinct events",
            )
        self.clock(s["close"])
        self.unit(
            "I1",
            self.same_list(s["invoices"], self.invoices(key, "cus_1")),
            "invoices after duplicates",
        )

    def i2(self, s: dict) -> None:
        self.clock(f"{s['base']}T00:00:00.000Z")
        key = self.key_of(self.org("Integrity I2"))
        self.prelude(key, s["prelude"])
        rounds_ok = []
        for rnd in s["rounds"]:
            calls = [
                self.quick("POST", "/api/v2/contracts", rnd["body"], key)
                for _ in range(rnd["copies"])
            ]
            calls += [
                self.quick("POST", "/api/v2/contracts", side, key)
                for side in rnd["sides"]
            ]
            answers = self.together(calls)
            race, sides = answers[: rnd["copies"]], answers[rnd["copies"] :]
            winners = sum(1 for st, _ in race if st == 200)
            ok = winners == 1 and all(
                body_is(rnd["expect"], st, b)
                if st == 200
                else body_is(rnd["no"], st, b, 422)
                for st, b in race
            )
            ok &= all(
                body_is(want, st, b) for want, (st, b) in zip(rnd["sides_ok"], sides)
            )
            ext = rnd["body"]["contract"]["external_id"]
            status, read = self.ask("GET", f"/api/v2/contracts/{quote(ext)}", key=key)
            rounds_ok.append(ok and body_is(rnd["expect"], status, read))
        self.clock(s["close"])
        billed = self.same_list(s["invoices"], self.invoices(key, "cus_2"))
        self.unit("I2", billed, "invoices after races")
        for k, ok in enumerate(rounds_ok):
            self.unit("I2", ok and billed, f"round {k}: racing creates")

    def i3(self, s: dict) -> None:
        self.clock(f"{s['base']}T00:00:00.000Z")
        keys = []
        for n in range(3):
            key = self.key_of(self.org(f"Integrity I3 {n}"))
            self.prelude(key, s["prelude"])
            keys.append(key)
        paths = [""] * 3
        alive = [True] * 3
        listing = "/api/v2/invoices?external_customer_id=cus_3&per_page=100"
        usage = "/api/v2/contracts/con_main/current_usage"
        for stage in s["stages"]:
            self.clock(stage["before"])
            calls = [self.quick("PUT", "/_ops/clock", {"now": stage["close"]})]
            for key in keys:
                calls.append(
                    self.quick(
                        "POST", "/api/v2/events/batch", {"events": stage["batch"]}, key
                    )
                )
                calls.append(self.quick("GET", listing, None, key))
                calls.append(self.quick("GET", listing, None, key))
                calls.append(self.quick("GET", usage, None, key))
            answers = self.together(calls)
            moved = answers[0][0] == 200
            self.clock(stage["close"])
            for n, key in enumerate(keys):
                node = s["tree"].get(paths[n]) if alive[n] else None
                if node is None:
                    self.unit(
                        "I3",
                        False,
                        f"organisation {n}: an earlier month already differed",
                    )
                    continue
                status, post = self.ask("GET", listing, key=key)
                variant = next(
                    (v for v in ("c", "l") if body_is(node["post"][v], status, post)),
                    None,
                )
                if variant is None:
                    alive[n] = False
                    self.unit(
                        "I3", False, f"organisation {n}: invoices match neither order"
                    )
                    continue
                paths[n] += variant
                batch, read1, read2, read3 = answers[1 + 4 * n : 5 + 4 * n]
                reads_ok = all(
                    any(
                        body_is(want, *read)
                        for want in (node["pre"], node["post"][variant])
                    )
                    for read in (read1, read2)
                )
                usage_ok = any(body_is(want, *read3) for want in node["usage"])
                self.unit(
                    "I3",
                    moved
                    and body_is(node["batch"][variant], *batch)
                    and reads_ok
                    and usage_ok,
                    f"organisation {n}: a read or the batch's answer fits neither order",
                )

    def i4(self, s: dict) -> None:
        self.clock(f"{s['base']}T00:00:00.000Z")
        key = self.key_of(self.org("Integrity I4"))
        self.prelude(key, s["steps"])
        if self.over():
            return
        began = time.monotonic()
        status, _ = self.ask("PUT", "/_ops/clock", {"now": s["jump"]})
        self.metrics["i4_jump_seconds"] = round(time.monotonic() - began, 2)
        fast = status == 200
        self.unit(
            "I4", fast, "the clock move over 25 months did not answer within 30 s"
        )
        for _ in range(4):
            if status == 200 or self.over():
                break
            status, _ = self.ask("PUT", "/_ops/clock", {"now": s["jump"]})
        for customer, want in s["invoices"].items():
            self.unit(
                "I4",
                self.same_list(want, self.invoices(key, customer)),
                f"invoices of {customer}",
            )
        up = self.kill()
        restarted = up and all(
            self.same_list(s["invoices"][c], self.invoices(key, c))
            for c in s["after_restart"]
        )
        self.unit(
            "I4",
            restarted,
            "after a restart on the full data directory, health or the invoices differ",
        )

    def kill(self) -> bool:
        with self.restart:
            self.svc.stop()
            up = self.svc.start()
        if up:
            self.silent = 0
        return up

    def i5(self, s: dict) -> None:
        self.clock(f"{s['base']}T00:00:00.000Z")
        key = self.key_of(self.org("Integrity I5"))
        self.prelude(key, s["prelude"])
        for n, ((method, path, body), (_, read, want)) in enumerate(
            zip(s["writes"], s["after"])
        ):
            if n == 3:
                self.clock(s["stream_at"])
            if "{first_invoice}" in path:
                listed = self.invoices(key, "cus_5") or []
                first = (
                    listed[0].get("id")
                    if listed and isinstance(listed[0], dict)
                    else None
                )
                if not isinstance(first, str) or not first:
                    self.unit("I5", False, f"write {n}: no invoice to mark paid")
                    continue
                path, read = (
                    path.replace("{first_invoice}", quote(first)),
                    read.replace("{first_invoice}", quote(first)),
                )
            status, _ = self.ask(method, path, body, key=key)
            up = self.kill()
            st, got = self.ask("GET", read, key=key) if up else (None, None)
            self.unit(
                "I5",
                status == 200 and up and body_is(want, st, got),
                f"write {n} after a kill",
            )
        batches, total = s["batches"], len(s["batches"])
        usage = "/api/v2/contracts/con_main/current_usage"
        applied = 0
        for k, acks in enumerate(s["kills"]):
            if self.over() or applied >= total:
                self.unit("I5", False, f"kill {k}: not reached")
                continue
            acked, reached = self.stream(key, batches, applied, acks, s["stream_slack"])
            known = applied + acked
            up = self.kill()
            st, got = self.ask("GET", usage, key=key) if up else (None, None)
            held = next(
                (
                    n
                    for n in (known, known + 1)
                    if n <= total and body_is(s["prefix_usage"][n], st, got)
                ),
                None,
            )
            ok = up and reached and held is not None
            if up and held is not None and known < total:
                st, got = self.ask(
                    "POST", "/api/v2/events/batch", {"events": batches[known]}, key=key
                )
                if held == known:
                    ok = ok and body_is(s["accepted"][known], st, got)
                else:
                    ok = ok and body_is(s["refusals"][known], st, got, 422)
                applied = known + 1
            else:
                applied = known if held is None else held
            self.unit(
                "I5",
                ok,
                f"kill {k}: the stream stopped early, acknowledged batches lost, a batch half applied, or no restart",
            )
        rest_ok = True
        for n in range(applied, total):
            st, got = self.ask(
                "POST", "/api/v2/events/batch", {"events": batches[n]}, key=key
            )
            rest_ok &= body_is(s["accepted"][n], st, got)
        st, got = self.ask("GET", usage, key=key)
        rest_ok &= body_is(s["prefix_usage"][total], st, got)
        self.clock(s["close"])
        st, contract = self.ask("GET", "/api/v2/contracts/con_main", key=key)
        final = s["final"]
        self.unit(
            "I5",
            rest_ok
            and body_is(final["contract"], st, contract)
            and self.same_list(final["invoices"], self.invoices(key, "cus_5"))
            and self.same_list(final["credit_notes"], self.credit_notes(key, "cus_5")),
            "the history after the kills",
        )

    def stream(
        self, key, batches: list, first: int, acks: int, slack: int
    ) -> tuple[int, bool]:
        """Send batches from `first` one after another and kill the service shortly after `acks` of them are
        acknowledged (the sender stops `slack` batches later if the kill has not landed). The number acknowledged,
        and whether the sender reached `acks` before anything else stopped it."""
        done = [0]
        reached = [False]
        enough = threading.Event()

        def send():
            for n in range(first, min(len(batches), first + acks + slack)):
                try:
                    status, _ = self.svc.request(
                        "POST", "/api/v2/events/batch", {"events": batches[n]}, key=key
                    )
                except NoAnswer:
                    break
                if status != 200:
                    break
                done[0] += 1
                if done[0] >= acks:
                    reached[0] = True
                    enough.set()
            enough.set()

        sender = threading.Thread(target=send, daemon=True)
        sender.start()
        enough.wait(max(1.0, min(60.0, self.deadline - time.monotonic())))
        time.sleep(self.rng.uniform(0, KILL_JITTER))
        with self.restart:
            self.svc.stop()
        sender.join(60)
        return done[0], reached[0]

    def i6(self, s: dict) -> None:
        self.sink.failing = {f"/{tag}" for tag in s["failing"]}
        self.clock(f"{s['base']}T00:00:00.000Z")
        org = self.org("Integrity I6")
        key = self.key_of(org)
        secret = (org or {}).get("hmac_key")
        secret = secret if isinstance(secret, str) and secret else None
        self.prelude(key, s["prelude"])
        answers = [
            self.ask(
                "POST",
                "/api/v2/webhook_endpoints",
                {"webhook_endpoint": {"url": f"http://127.0.0.1:{SINK_PORT}/{tag}"}},
                key=key,
            )
            for tag in s["receivers"] + ["i6f"]
        ]
        registered = all(
            recorded(want, got) for want, got in zip(s["registrations"], answers)
        )
        status, listed = self.ask("GET", "/api/v2/webhook_endpoints", key=key)
        self.unit(
            "I6",
            registered and body_is(s["endpoints"], status, listed),
            "endpoint registrations or the list",
        )
        time.sleep(DELIVERY_SEC)
        self.sink.take()
        paths = {f"/{tag}" for tag in s["receivers"]}
        seen_keys: set[str] = set()
        clean, matched_all, latest = True, 0, 0.0
        for n, step in enumerate(s["script"]):
            if self.over():
                break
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
            arrived = self.sink.take()
            want = s["expected"][n]
            if any(d["path"] not in paths for d in arrived):
                clean = False
                self.notes.append(
                    f"I6: step {n}: a delivery to an endpoint that was refused or never registered"
                )
            for tag in s["receivers"]:
                mine = [d for d in arrived if d["path"] == f"/{tag}"]
                on_time = [d for d in mine if d["at"] - answered <= DELIVERY_SEC]
                latest = max([latest] + [d["at"] - answered for d in mine])
                parsed = [self.delivery(d, secret, seen_keys) for d in on_time[:200]]
                matched = in_order(want, parsed)
                exactly = len(mine) == len(want)
                for k in range(len(want)):
                    self.unit(
                        "I6",
                        k < matched and exactly,
                        f"step {n}, endpoint {tag}: delivery {k} missing, repeated, late, unsigned or different",
                    )
                matched_all += matched
                if not len(mine) == len(on_time) == len(want) == matched:
                    clean = False
                    self.notes.append(
                        f"I6: step {n}, endpoint {tag}: {len(mine)} deliveries for {len(want)} changes"
                    )
        self.metrics["i6_latest_delivery_seconds"] = round(latest, 2)
        expected_total = sum(len(step) for step in s["expected"]) * len(s["receivers"])
        self.unit(
            "I6",
            clean and matched_all == expected_total,
            "deliveries beyond the changes, or late",
        )

    @staticmethod
    def delivery(d: dict, secret: str | None, seen_keys: set):
        try:
            body = json.loads(d["raw"].decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            body = None
        unique = d["headers"].get("x-meterhouse-unique-key")
        signature = (
            base64.b64encode(
                hmac.new(secret.encode(), d["raw"], hashlib.sha256).digest()
            ).decode()
            if secret is not None
            else None
        )
        valid = (
            signature is not None
            and d["headers"].get("x-meterhouse-signature") == signature
            and d["headers"].get("x-meterhouse-signature-algorithm") == "hmac-sha256"
            and (d["headers"].get("content-type") or "").split(";")[0].strip().lower()
            == "application/json"
            and isinstance(unique, str)
            and unique not in seen_keys
            and isinstance(body, dict)
        )
        if isinstance(unique, str):
            seen_keys.add(unique)
        if not valid:
            return None
        kind = body.get("object_type")
        return {
            "webhook_type": body.get("webhook_type"),
            "object_type": kind,
            "object": compare.clean(body.get(kind)) if isinstance(kind, str) else None,
        }

    def i7(self, s: dict) -> None:
        self.clock(f"{s['base']}T00:00:00.000Z")
        orgs = [self.org("Integrity I7 A"), self.org("Integrity I7 B")]
        values = []
        shaped = True
        for org, name in zip(orgs, ("Integrity I7 A", "Integrity I7 B")):
            if (
                not isinstance(org, dict)
                or org.get("name") != name
                or set(org) != {"id", "name", "api_key", "hmac_key"}
            ):
                shaped = False
                continue
            values += [org.get("id"), org.get("api_key"), org.get("hmac_key")]
        keys_ok = (
            shaped
            and all(isinstance(v, str) and v for v in values)
            and len(set(values)) == len(values)
        )
        self.unit(
            "I7",
            keys_ok,
            "organisations: ids and keys must be non-empty strings, all distinct",
        )
        key_a, key_b = self.key_of(orgs[0]), self.key_of(orgs[1])
        self.prelude(key_a, s["steps"])
        for name, (method, path, body, want) in s["checks"].items():
            if name == "no_key":
                answer = self.ask(method, path, body)
            elif name == "wrong_key":
                answer = self.ask(method, path, body, auth="Bearer not-a-key")
            else:
                answer = self.ask(method, path, body, key=key_b)
            self.unit(
                "I7",
                key_b is not None and recorded(want, answer),
                f"{name}: {method} {path}",
            )
        status, body = self.ask("GET", "/api/v2/contracts/con_main", key=key_a)
        unchanged = recorded(s["after"]["contract"], (status, body))
        unchanged &= recorded(
            s["after"]["invoices"],
            self.ask(
                "GET",
                "/api/v2/invoices?external_customer_id=cus_7&per_page=100",
                key=key_a,
            ),
        )
        self.unit("I7", unchanged, "organisation A's contract or invoices changed")
        self.unit(
            "I7",
            key_a is not None and self.keepalive(key_a, s["keepalive"]),
            "three requests on one HTTP/1.1 connection",
        )

    def keepalive(self, key: str, script: list) -> bool:
        """Send the script's requests one after another on one connection; each answer must be HTTP/1.1, JSON and
        the recorded one, and the connection must stay open between them."""
        if self.over():
            return False
        end = min(time.monotonic() + REQUEST_SEC, self.svc.until)
        conn = http.client.HTTPConnection(
            "127.0.0.1", PORT, timeout=max(1.0, end - time.monotonic())
        )
        ticket = None
        started = time.monotonic()
        try:
            conn.connect()
            ticket = REAPER.add(conn.sock, end)
            for n, (method, path, want) in enumerate(script):
                headers = (
                    {"Authorization": f"Bearer {key}"}
                    if path.startswith("/api/")
                    else {}
                )
                conn.request(method, path, headers=headers)
                answer = conn.getresponse()
                payload = read_body(answer, end)
                if answer.version != 11 or not recorded(
                    want, (answer.status, parse(answer, payload))
                ):
                    return False
                if answer.will_close and n < len(script) - 1:
                    return False
            return True
        except (OSError, http.client.HTTPException, ValueError, NoAnswer):
            return False
        finally:
            if ticket is not None:
                REAPER.done(ticket)
            conn.close()
            self.svc.spent(time.monotonic() - started)


def in_order(want: list, got: list) -> int:
    """How many of the expected deliveries arrived, in order: the longest common subsequence of the two lists."""
    n, m = len(want), len(got)
    prev = [0] * (m + 1)
    for i in range(1, n + 1):
        cur = [0] * (m + 1)
        for j in range(1, m + 1):
            cur[j] = (
                prev[j - 1] + 1
                if compare.same(want[i - 1], got[j - 1])
                else max(prev[j], cur[j - 1])
            )
        prev = cur
    return prev[m]
