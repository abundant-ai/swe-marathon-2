"""Encoding XML to EXI and decoding EXI to an event list."""

import json
import os
import sys

from .bits import EXIError, Writer
from .codec import Config, Decoder, EncodeError, Encoder
from .events import xml_events
from .header import read_header, write_header
from .xsd import SchemaSet


def load_schemas(list_path):
    if list_path is None or list_path == "none":
        return None
    base = os.path.dirname(os.path.abspath(list_path))
    paths = []
    with open(list_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                paths.append(line if os.path.isabs(line) else os.path.join(base, line))
    return SchemaSet(paths)


def header_flags(options):
    h = options.get("header") or {}
    canonical = bool(options.get("canonical"))
    cookie = bool(h.get("cookie")) and not canonical
    include = bool(h.get("options")) or canonical
    return cookie, include


def effective_options(options):
    o = dict(options)
    if o.get("canonical") and o.get("compression"):
        o["compression"] = False
        o["alignment"] = "pre-compression"
    return o


def encode_full(events, options, schemas):
    """Encodes an event list. Returns a mapping with the stream ("bytes"), the header length in
    bits ("hdr_bits"), the bit position after each event ("bounds", unless channels are used)
    and, with pre-compression or compression, the channels or streams ("segments")."""
    opts = effective_options(options)
    cfg = Config(opts, schemas)
    cookie, include = header_flags(options)
    hw = Writer(False)
    write_header(hw, opts, include, cookie)
    enc = Encoder(cfg, events)
    if not cfg.aligned:
        hdr = hw.bitpos()
        enc.w = hw
        enc.run()
        return {
            "bytes": hw.getvalue(),
            "hdr_bits": hdr,
            "bounds": enc.bounds,
            "segments": [],
        }
    hw.align()
    head = hw.getvalue()
    body = enc.run()
    return {
        "bytes": head + body,
        "hdr_bits": len(head) * 8,
        "bounds": [len(head) * 8 + b for b in enc.bounds],
        "segments": enc.segments,
    }


def encode_events(events, options, schemas):
    """Returns (bytes, bit positions after each event, segments)."""
    r = encode_full(events, options, schemas)
    return r["bytes"], r["bounds"], r["segments"]


def decode_bytes(data, options, schemas):
    pos, hopts, _cookie = read_header(data)
    opts = dict(options)
    if hopts is not None:
        for k in (
            "alignment",
            "compression",
            "strict",
            "fragment",
            "valueMaxLength",
            "valuePartitionCapacity",
            "blockSize",
            "datatypeRepresentationMap",
        ):
            opts.pop(k, None)
        opts["preserve"] = {}
        opts.update(hopts)
    opts = effective_options(opts)
    cfg = Config(opts, schemas)
    if cfg.aligned and pos % 8:
        pos += 8 - pos % 8
    dec = Decoder(cfg, data, pos)
    return dec.run()


def cli(argv):
    if (
        len(argv) != 8
        or argv[1] not in ("encode", "decode")
        or argv[2] != "--schemas"
        or argv[4] != "--options"
    ):
        sys.stderr.write(
            "usage: exi encode|decode --schemas LIST|none --options OPTS.json IN OUT\n"
        )
        return 2
    cmd, schemas_arg, opts_path, src, dst = argv[1], argv[3], argv[5], argv[6], argv[7]
    with open(opts_path, encoding="utf-8") as f:
        options = json.load(f)
    schemas = load_schemas(schemas_arg)
    if cmd == "encode":
        with open(src, "rb") as f:
            data = f.read()
        events = xml_events(data, options)
        try:
            out, _bounds, _segs = encode_events(events, options, schemas)
        except EncodeError as e:
            with open(dst, "w", encoding="utf-8") as f:
                f.write(json.dumps({"error": e.kind, "event": e.index}) + "\n")
            return 3
        with open(dst, "wb") as f:
            f.write(out)
        return 0
    with open(src, "rb") as f:
        data = f.read()
    try:
        events = decode_bytes(data, options, schemas)
    except EXIError as e:
        sys.stderr.write(f"decode error: {e}\n")
        return 1
    with open(dst, "w", encoding="utf-8") as f:
        f.writelines(
            json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n"
            for ev in events
        )
    return 0
