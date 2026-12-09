"""A sync client's bucket state, kept the way the shipped client keeps it.

It applies checkpoint, checkpoint_diff, data, partial_checkpoint_complete and checkpoint_complete
lines; it checks bucket checksums as the client does (the sum, modulo 2^32, of the checksums of
every operation it holds since the bucket's last CLEAR); and it records, at every complete
checkpoint, the rows it then holds and the write checkpoint it was given. A watched object type
records when each of its rows was first held at a complete checkpoint.
"""

import hashlib
import json
import time

MASK = 0xFFFFFFFF
NUM = "\u0000n"


def _num(text):
    return NUM + text


def canon_json(value):
    """A row's data as canonical text: keys sorted, strings decoded, numbers kept as written."""
    try:
        if isinstance(value, str):
            obj = json.loads(
                value, parse_float=_num, parse_int=_num, parse_constant=_num
            )
        else:
            obj = value
        return json.dumps(
            obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
    except (ValueError, TypeError, RecursionError):
        return "!" + str(value)


def as_int(value):
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def as_u32(value):
    v = as_int(value)
    return None if v is None else v & MASK


class Bucket:
    __slots__ = ("after", "csum", "rows")

    def __init__(self):
        self.rows = {}
        self.csum = 0
        self.after = "0"


class Witness:
    def __init__(self):
        self.buckets = {}
        self.target = None
        self.target_op = None
        self.streams = []
        self.wc = None
        self.complete_wc = None
        self.completes = 0
        self.failures = []
        self.snapshots = []
        self.keep_snapshots = True
        self.watch_type = None
        self.pending = set()
        self.arrived = {}
        self.first_complete_at = None

    def resume_request(self):
        return [
            {"name": name, "after": b.after} for name, b in sorted(self.buckets.items())
        ]

    def _fail(self, text):
        if len(self.failures) < 50:
            self.failures.append(text)

    def _verify(self, names):
        for name in names:
            desc = self.target.get(name) if self.target else None
            if desc is None:
                continue
            want = as_u32(desc.get("checksum"))
            have = self.buckets[name].csum if name in self.buckets else 0
            if want is None or want != have:
                self._fail(
                    f"checksum mismatch in bucket {name!r}: have {have} want {want}"
                )
                return False
        return True

    def feed(self, line, pos):
        """Apply one parsed line received at harness position `pos`. True for a complete checkpoint."""
        if not isinstance(line, dict) or len(line) != 1:
            self._fail("unrecognised line")
            return False
        kind, body = next(iter(line.items()))
        if kind == "token_expires_in":
            return False
        if not isinstance(body, dict):
            self._fail("malformed " + kind)
            return False
        if kind == "checkpoint":
            buckets = body.get("buckets")
            if not isinstance(buckets, list):
                self._fail("checkpoint without buckets")
                return False
            self.target = {}
            for b in buckets:
                if isinstance(b, dict) and isinstance(b.get("bucket"), str):
                    self.target[b["bucket"]] = b
            self.streams = (
                body.get("streams") if isinstance(body.get("streams"), list) else []
            )
            self.target_op = str(body.get("last_op_id"))
            self.wc = as_int(body.get("write_checkpoint"))
            return False
        if kind == "checkpoint_diff":
            if self.target is None:
                self._fail("checkpoint_diff before checkpoint")
                return False
            for b in body.get("updated_buckets") or []:
                if isinstance(b, dict) and isinstance(b.get("bucket"), str):
                    self.target[b["bucket"]] = b
            for name in body.get("removed_buckets") or []:
                self.target.pop(name, None)
            self.target_op = str(body.get("last_op_id"))
            self.wc = as_int(body.get("write_checkpoint"))
            return False
        if kind == "data":
            name = body.get("bucket")
            ops = body.get("data")
            if not isinstance(name, str) or not isinstance(ops, list):
                self._fail("malformed data line")
                return False
            b = self.buckets.setdefault(name, Bucket())
            for op in ops:
                self._apply(b, op)
            return False
        if kind == "partial_checkpoint_complete":
            prio = as_int(body.get("priority"))
            if (
                self.target is None
                or str(body.get("last_op_id")) != self.target_op
                or prio is None
            ):
                self._fail("partial complete without a matching checkpoint")
                return False
            self._verify(
                [
                    n
                    for n, d in self.target.items()
                    if as_int(d.get("priority")) is not None
                    and as_int(d.get("priority")) <= prio
                ]
            )
            return False
        if kind == "checkpoint_complete":
            if self.target is None or str(body.get("last_op_id")) != self.target_op:
                self._fail("complete without a matching checkpoint")
                return False
            self._verify(list(self.target))
            for name in list(self.buckets):
                if name not in self.target:
                    del self.buckets[name]
            self.complete_wc = self.wc
            self.completes += 1
            now = time.monotonic()
            if self.first_complete_at is None:
                self.first_complete_at = now
            if self.pending:
                for oid in self.pending:
                    self.arrived.setdefault(oid, now)
                self.pending = set()
            if self.keep_snapshots:
                self.snapshots.append((pos, self.wc, self.state_key()))
            return True
        self._fail("unknown line kind " + kind)
        return False

    def _apply(self, b, op):
        if not isinstance(op, dict):
            self._fail("malformed operation")
            return
        kind = op.get("op")
        csum = as_u32(op.get("checksum"))
        if csum is None:
            self._fail("operation without checksum")
            csum = 0
        key = (
            str(op.get("object_type")),
            str(op.get("object_id")),
            str(op.get("subkey") or ""),
        )
        if kind == "PUT":
            b.rows[key] = op.get("data")
            b.csum = (b.csum + csum) & MASK
            if self.watch_type is not None and key[0] == self.watch_type:
                self.pending.add(key[1])
        elif kind == "REMOVE":
            b.rows.pop(key, None)
            b.csum = (b.csum + csum) & MASK
        elif kind == "MOVE":
            b.csum = (b.csum + csum) & MASK
        elif kind == "CLEAR":
            b.rows = {}
            b.csum = csum
        else:
            self._fail("unknown operation " + str(kind))
            return
        op_id = as_int(op.get("op_id"))
        if op_id is not None and op_id > (as_int(b.after) or 0):
            b.after = str(op_id)

    def rows(self):
        """Every row held, as sorted (object_type, object_id, canonical data) triples."""
        out = set()
        for b in self.buckets.values():
            for (otype, oid, _), data in b.rows.items():
                out.add((otype, oid, canon_json(data)))
        return sorted(out)

    def objects_digest(self):
        """(number of distinct (object_type, object_id) held, sha256 of their sorted list)."""
        objs = sorted(
            {(otype, oid) for b in self.buckets.values() for (otype, oid, _) in b.rows}
        )
        text = json.dumps(objs, ensure_ascii=False, separators=(",", ":"))
        return len(objs), hashlib.sha256(text.encode("utf-8")).hexdigest()

    def state_key(self):
        return hashlib.sha256(
            json.dumps(self.rows(), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
