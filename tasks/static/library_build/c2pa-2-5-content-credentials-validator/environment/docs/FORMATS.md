# Byte layouts the specification relies on

The C2PA text points to ISO 19566-5 (JUMBF) and ISO/IEC 18477-3 (JPEG XT) for the container layouts. Those standards
are not included here, so the parts this deployment needs are summarised below. All integers are big-endian.

## Boxes

A box is `LBox` (4 bytes, the box's total length including this header), `TBox` (4 ASCII bytes), then the payload.
`LBox = 1` means an 8-byte `XLBox` with the total length follows `TBox`; `LBox = 0` means the box runs to the end of
its container.

A JUMBF superbox has `TBox = "jumb"`. Its payload is a description box followed by zero or more content boxes or
nested superboxes.

The description box has `TBox = "jumd"` and holds:

| Field | Size | Notes |
|---|---|---|
| TYPE | 16 bytes | a UUID; C2PA types follow the pattern `XXXXXXXX-0011-0010-8000-00AA00389B71`, where the first four bytes are the ASCII of the type name (`c2pa`, `c2ma`, `c2um`, `c2as`, `c2cl`, `c2cs`, `cbor`, `json`, ...) |
| TOGGLES | 1 byte | bit 0 (0x01) requestable, bit 1 (0x02) label present, bit 2 (0x04) ID present, bit 3 (0x08) signature present, bit 4 (0x10) private box present |
| LABEL | variable | UTF-8, null-terminated, when bit 1 is set |
| ID | 4 bytes | when bit 2 is set |
| SIGNATURE | 32 bytes | when bit 3 is set |
| PRIVATE | a box | when bit 4 is set; C2PA uses a `c2sh` box holding a salt |

Content boxes used by C2PA:

| Superbox TYPE | Content box | Payload |
|---|---|---|
| `cbor` | `cbor` | one CBOR data item |
| `json` | `json` | UTF-8 JSON |
| `uuid` | `uuid` | a 16-byte UUID, then data |
| embedded file, `40CB0C32-BB8A-489D-A70B-2AD6F47F4369` | `bfdb` then `bidb` | `bfdb`: a toggle byte, a null-terminated media type and optional file name; `bidb`: the file bytes |

A redacted assertion may be a superbox whose content boxes have been replaced by one `uuid` box whose UUID is
`CAA98EEE-9D4D-F80E-86AD-4DFFCA263973` followed by zero bytes (14.10.3).

Hashing a JUMBF box for a hashed URI (9.4.2.3) covers the superbox's payload: the description box and everything
after it, but not the superbox's own `LBox`/`TBox` (or `XLBox`).

## JPEG: APP11 segments

The store is carried in one or more APP11 marker segments, each laid out as:

| Field | Size | Value |
|---|---|---|
| marker | 2 | `FF EB` |
| Le | 2 | segment length, counting `Le` itself and everything after it in the segment |
| CI | 2 | `4A 50` ("JP") |
| En | 2 | box instance number; all segments of one box share it |
| Z | 4 | packet sequence number, starting at 1 |
| box header | 8 (or 16) | the superbox's `LBox` and `TBox` (and `XLBox`), repeated in every segment |
| payload part | rest | the next part of the superbox's payload |

The superbox's payload is the concatenation of the payload parts in increasing `Z`. Other APP11 segments (other JPEG
systems that also use JUMBF) can be present and are not part of the store.

## PNG: the `caBX` chunk

The store is the data of a chunk of type `caBX`: `length` (4), `caBX` (4), the complete `jumb` superbox (with its own
header), and the chunk's CRC (4).

## CBOR and COSE

CBOR is RFC 8949 and COSE is RFC 9052 (`COSE_Sign1_Tagged` is CBOR tag 18 around
`[protected bstr, unprotected map, payload, signature]`). Claim signatures use detached payloads: the payload slot
is `nil`, and the signed payload is the claim box's CBOR content bytes exactly as stored.
