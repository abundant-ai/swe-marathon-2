"""Integrity at the HTTP boundary: duplicate events, racing creates, clock moves racing events and reads, a clock
move at scale, kills, webhooks.

Each scenario runs in organisations of its own, in its own stretch of time after the timelines. A scenario's score is
its passed units over its fixed unit count; the weights are in SCENARIO_WEIGHTS. Where a unit only shows that writes
were refused (duplicates, racing creates), it counts only when the scenario's billed outcome is also right, so a
service that refuses without billing earns nothing.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import compare
from .l1 import SILENT_LIMIT, quote
from .service import NoAnswer, Service

SCENARIO_WEIGHTS = {
    "I1": 0.15,
    "I2": 0.10,
    "I3": 0.20,
    "I4": 0.15,
    "I5": 0.20,
    "I6": 0.20,
}
DELIVERY_SEC = 5.0
SINK_PORT = 8790
KILL_JITTER = 0.015  # seconds; a kill lands this long, at most, after the counted acknowledgements
STREAM_SLACK = 8  # batches a round may send past its count before the kill lands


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


def body_is(want, status, got, code=200) -> bool:
    return status == code and compare.same(want, compare.clean(got))


class L2:
    def __init__(self, svc: Service, golden: dict, deadline: float):
        self.svc = svc
        self.g = golden["l2"]
        self.deadline = deadline
        self.notes: list[str] = []
        self.units: dict[str, list[bool]] = {name: [] for name in SCENARIO_WEIGHTS}
        i6_total = sum(len(step) for step in self.g["I6"]["expected"]) + 1
        self.expected = {
            "I1": len(self.g["I1"]["rounds"]) + 2,
            "I2": len(self.g["I2"]["rounds"]) + 1,
            "I3": 3 * len(self.g["I3"]["stages"]),
            "I4": len(self.g["I4"]["invoices"]),
            "I5": len(self.g["I5"]["writes"]) + len(self.g["I5"]["kills"]) + 1,
            "I6": i6_total,
        }
        self.sink = None
        self.silent = 0
        self.restart = threading.Lock()
        self.rng = random.Random(20271)

    # helpers ----------------------------------------------------------------------------------------------------
    def over(self) -> bool:
        return time.monotonic() > self.deadline or self.silent >= SILENT_LIMIT

    def ask(self, method, path, body=None, key=None, raw=None, timeout=None):
        if self.over():
            return None, None
        try:
            if timeout is None:
                answer = self.svc.request(method, path, body, key=key, raw=raw)
            else:
                answer = self.svc.request(
                    method, path, body, key=key, raw=raw, timeout=timeout
                )
        except NoAnswer:
            self.silent += 1
            with self.restart:
                if not self.svc.alive() and not self.over():
                    self.notes.append("the service stopped; started again")
                    self.svc.start()
            return None, None
        self.silent = 0
        return answer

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
            if self.over():
                return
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
        """Run the calls at the same moment, behind a barrier; their answers in order."""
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
        return answers

    # scenarios --------------------------------------------------------------------------------------------------
    def run(self) -> dict:
        for name in SCENARIO_WEIGHTS:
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
        org = self.org("Integrity I1")
        key = org and org["api_key"]
        self.prelude(key, s["prelude"])
        rounds_ok = []
        for rnd in s["rounds"]:
            calls, roles = [], []
            for n in range(rnd["copies"]):
                if n % 2 == 0:
                    calls.append(
                        lambda ev=rnd["dup"]: self.ask(
                            "POST", "/api/v2/events", {"event": ev}, key=key
                        )
                    )
                    roles.append(("dup", "single"))
                else:
                    calls.append(
                        lambda ev=rnd["dup"]: self.ask(
                            "POST", "/api/v2/events/batch", {"events": [ev]}, key=key
                        )
                    )
                    roles.append(("dup", "batch"))
            for j, pair in enumerate(rnd["pairs"]):
                for side in ("a", "b"):
                    calls.append(
                        lambda b=pair[side]: self.ask(
                            "POST", "/api/v2/events/batch", {"events": b}, key=key
                        )
                    )
                    roles.append(("pair", j, side))
            for i, single in enumerate(rnd["singles"]):
                calls.append(
                    lambda ev=single: self.ask(
                        "POST", "/api/v2/events", {"event": ev}, key=key
                    )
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
        org = self.org("Integrity I2")
        key = org and org["api_key"]
        self.prelude(key, s["prelude"])
        rounds_ok = []
        for rnd in s["rounds"]:
            calls = [
                lambda body=rnd["body"]: self.ask(
                    "POST", "/api/v2/contracts", body, key=key
                )
                for _ in range(rnd["copies"])
            ]
            calls += [
                lambda body=side: self.ask("POST", "/api/v2/contracts", body, key=key)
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
            org = self.org(f"Integrity I3 {n}")
            key = org and org["api_key"]
            self.prelude(key, s["prelude"])
            keys.append(key)
        paths = [""] * 3
        alive = [True] * 3
        listing = "/api/v2/invoices?external_customer_id=cus_3&per_page=100"
        usage = "/api/v2/contracts/con_main/current_usage"
        for stage in s["stages"]:
            self.clock(stage["before"])
            calls = [
                lambda close=stage["close"]: self.ask(
                    "PUT", "/_ops/clock", {"now": close}
                )
            ]
            for key in keys:
                calls.append(
                    lambda key=key, b=stage["batch"]: self.ask(
                        "POST", "/api/v2/events/batch", {"events": b}, key=key
                    )
                )
                calls.append(lambda key=key: self.ask("GET", listing, key=key))
                calls.append(lambda key=key: self.ask("GET", listing, key=key))
                calls.append(lambda key=key: self.ask("GET", usage, key=key))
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
        org = self.org("Integrity I4")
        key = org and org["api_key"]
        self.prelude(key, s["steps"])
        if self.over():
            return
        status, _ = self.ask("PUT", "/_ops/clock", {"now": s["jump"]})
        fast = status == 200
        if not fast:
            self.notes.append(
                "I4: the clock move over 25 months did not answer within 30 s"
            )
        for customer, want in s["invoices"].items():
            got = self.invoices(key, customer)
            self.unit(
                "I4",
                fast and self.same_list(want, got),
                f"invoices of {customer} after the long move",
            )

    def kill(self) -> bool:
        with self.restart:
            self.svc.stop()
            return self.svc.start()

    def i5(self, s: dict) -> None:
        self.clock(f"{s['base']}T00:00:00.000Z")
        org = self.org("Integrity I5")
        key = org and org["api_key"]
        self.prelude(key, s["prelude"])
        for n, ((method, path, body), (_, read, want)) in enumerate(
            zip(s["writes"], s["after"])
        ):
            if n == 3:
                self.clock(s["stream_at"])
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
            acked = self.stream(key, batches, applied, acks)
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
            ok = up and held is not None
            if ok and known < total:
                st, got = self.ask(
                    "POST", "/api/v2/events/batch", {"events": batches[known]}, key=key
                )
                if held == known:
                    ok = body_is(s["accepted"][known], st, got)
                else:
                    ok = body_is(s["refusals"][known], st, got, 422)
                applied = known + 1
            else:
                applied = known if held is None else held
            self.unit(
                "I5",
                ok,
                f"kill {k}: acknowledged batches lost, a batch half applied, or no restart",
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

    def stream(self, key, batches: list, first: int, acks: int) -> int:
        """Send batches from `first` one after another and kill the service shortly after `acks` of them are
        acknowledged (the sender stops STREAM_SLACK batches later if the kill has not landed); the number
        acknowledged."""
        done = [0]
        enough = threading.Event()

        def send():
            for n in range(first, min(len(batches), first + acks + STREAM_SLACK)):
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
                    enough.set()
            enough.set()

        sender = threading.Thread(target=send, daemon=True)
        sender.start()
        enough.wait(max(1.0, min(60.0, self.deadline - time.monotonic())))
        time.sleep(self.rng.uniform(0, KILL_JITTER))
        with self.restart:
            self.svc.stop()
        sender.join(60)
        return done[0]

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
            arrived = self.sink.take("i6")
            on_time = [d for d in arrived if d["at"] - answered <= DELIVERY_SEC]
            want = s["expected"][n]
            parsed = []
            for d in on_time[:200]:
                try:
                    body = json.loads(d["raw"].decode("utf-8"))
                except (UnicodeDecodeError, ValueError, RecursionError):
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
                            "object": compare.clean(body.get(ot))
                            if isinstance(ot, str)
                            else None,
                        }
                    )
                else:
                    parsed.append(None)
            matched = in_order(want, parsed)
            # a step's deliveries count only when the step sent exactly as many as it caused (each change once)
            exactly = len(arrived) == len(want)
            for k in range(len(want)):
                self.unit(
                    "I6",
                    k < matched and exactly,
                    f"step {n}: delivery {k} missing, repeated, late, unsigned or different",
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
