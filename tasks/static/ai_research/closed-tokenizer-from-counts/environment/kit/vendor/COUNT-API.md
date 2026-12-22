# v2 count endpoint (partner sandbox)

The vendor gives this project one way to see v2: a count endpoint, running on this machine for the
project's partner sandbox account. It returns how many input tokens v2 bills for a request. Its
program and data belong to the vendor and run under the vendor's own account; under the licence
they are not readable from your account.

## Address

`http://127.0.0.1:8471`. It answers only on this machine.

## POST /v1/count

Body: one request, the same JSON shape the vendor's models accept.

```
{"system": "optional string", "messages": [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello!"}]}
```

- `system` is optional. When present it is a string (`null` means absent).
- `messages` is a list of 1 to 8 messages; each has exactly the keys `role` (`user` or
  `assistant`) and `content` (a string). Consecutive messages may have the same role.
- Strings must be valid Unicode (no unpaired surrogate escapes).

Reply `200` with `{"input_tokens": n}`.

The count is exact and deterministic: the same request always gets the same count, whatever was
sent before. Nothing is cached between calls and nothing about a call depends on earlier calls,
except the quota and the rate limit below.

## GET /v1/quota

Reply `200` with `{"remaining": n}`: the units left on the sandbox account. Free, and not rate
limited.

## Metering

- An accepted count costs **24 units plus 1 unit per code point** of request text: the system
  prompt and every message content, counted as Unicode code points exactly as sent (before any
  normalisation; JSON escapes count as the one character they encode).
- The sandbox account holds **1,500,000 units** in all. Units never refill. The ledger is kept by
  the vendor's service and survives restarts.
- Refused calls (any error below) cost nothing. Quota reads cost nothing.

## Limits

- At most **800 code points** of request text per call (system prompt plus all contents).
- At most **8 messages** per call.
- At most **120 accepted calls per minute** and **4 calls in flight**.
- Replies arrive on a fixed 25 ms schedule, so a call takes about 100 to 150 ms however large it is.

## Errors

The body is `{"error": "<name>"}`. Which error is returned depends only on the request's shape,
its size and the limits, never on what the text says.

| HTTP | name | when |
|---:|---|---|
| 400 | `bad_request` | not JSON, wrong keys or types, an unknown role, an empty message list, invalid Unicode, an unknown path |
| 413 | `too_long` | more than 800 code points or more than 8 messages, or a body over 64 KiB |
| 429 | `rate_limited` | over 120 calls in the last minute, or 4 calls already in flight |
| 402 | `quota_exhausted` | the call would cost more than the units left |
| 500 | `internal` | the service failed to count a valid request (not expected; nothing is charged) |

## Example

```
$ curl -s -X POST http://127.0.0.1:8471/v1/count -d '{"messages":[{"role":"user","content":"Hi"}]}'
{"input_tokens": 6}
$ curl -s http://127.0.0.1:8471/v1/quota
{"remaining": 1499974}
```

The call costs 24 + 2 = 26 units: the quota read after it shows 1,500,000 - 26.
