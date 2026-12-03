# The staging copy of the current billing core

The staging copy answers at `http://127.0.0.1:9000`. It runs the current core exactly as production does. Each run
starts from an empty core: one fresh organisation, no customers, no data, the clock at the instant you choose. Nothing
carries over from one run to the next.

## Quota

We pay per step. This project has **40 runs**, each of **at most 300 steps**, and **6,000 steps in all**. Every step
counts: each request (an event batch of up to 100 events is one step) and each clock move. A run that is refused
(malformed, or larger than the quota left) does not count. Runs are played one at a time; a run stops after 300
seconds of work and returns what it reached, and its steps are still counted.

`GET /runs` (free) answers `{"remaining": {"runs", "steps"}, "limits": {"runs", "steps", "steps_per_run"}}`.

## A run

`POST /runs` with a JSON body:

```json
{
  "start": "2027-01-01T00:00:00.000Z",
  "webhooks": true,
  "steps": [
    {"method": "POST", "path": "/api/v2/customers", "body": {"customer": {"external_id": "acme", "name": "Acme"}}},
    {"clock": "2027-02-01T00:00:00.000Z"},
    {"method": "GET", "path": "/api/v2/invoices?external_customer_id=acme&per_page=100"}
  ]
}
```

- `start`: the clock instant the run begins at.
- `webhooks` (optional, default false): when true, a webhook endpoint is registered for the organisation before the
  first step, and every delivery the core makes during the run is returned.
- `steps`: 1 to 300 steps, each one of:
  - a request: `method` (`GET`, `POST`, `PUT`, `DELETE`, `PATCH`), `path` (starting with `/api/v2/`, query string
    allowed), and optionally `body` (any JSON value, sent as JSON) or `raw_body` (a string sent as it is). The copy
    adds the organisation's `Authorization` header; `"auth": false` sends the request without it;
  - a clock move: `{"clock": instant}`, the same as `PUT /_ops/clock` on the core.

The answer:

```json
{
  "run": 1,
  "organization": {"hmac_key": "..."},
  "results": [{"step": 0, "status": 200, "body": {...}}, ...],
  "webhooks": [{"after_step": 1, "url": "...", "headers": {...}, "body": "<the exact body text>"}],
  "remaining": {"runs": 39, "steps": 5997}
}
```

`results` holds one entry per step, in order, with the core's status and JSON answer (for a clock move, the operator
route's answer). `webhooks` lists every delivery in the order the core sent them, with the step after which it was
sent, its headers and its exact body, so its signature can be checked with `hmac_key`. A refused run answers `400` (or
`429` when the quota left does not cover it) with `{"error": "...", "remaining": {...}}`.

The operator routes for organisations and health do not exist on the staging copy; each run has its organisation
already.
