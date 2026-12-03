# The staging copy of the current billing core

The staging copy answers at `http://127.0.0.1:9000`. It runs the current core exactly as production does. Each run
starts from an empty core: one fresh organisation, no customers, no data, the clock at the instant you choose. Nothing
carries over from one run to the next.

## Quota

We pay per step. This project has **16 runs**, each costing **at most 150 steps**, and **2,400 steps in all**. A run
that is refused (malformed, costing more than 150 steps, or more than the quota left) costs nothing. Runs are played
one at a time; a run stops after 300 seconds of work and returns what it reached, and its whole cost is still counted.

What each entry of a run costs:

| entry | steps |
|---|---|
| a clock move | 1, plus 1 for every full 60 days it moves the clock |
| `POST /api/v2/contracts`, `PUT /api/v2/contracts/{external_id}` | 1, plus 1 per rate card in the body, plus 1 per rate after the first of each card |
| `POST /api/v2/events/batch` | 1, plus 1 per 10 events (rounded up) |
| `GET /api/v2/invoices`, `GET /api/v2/credit_notes` (lists) | 1, plus 1 per 10 of its `per_page` (rounded up; 20 when not given) |
| any other request | 1 |

A run's cost is the sum over its entries, and is known before it is played. `POST /runs/cost` with the body of a run
answers `{"cost", "steps_per_run", "remaining"}` without playing it or charging anything. `GET /runs` (free) answers
`{"remaining": {"runs", "steps"}, "limits": {"runs", "steps", "steps_per_run"}}`.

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
- `steps`: a list of 1 to 150 entries, each one of:
  - a request: `method` (`GET`, `POST`, `PUT`, `DELETE`, `PATCH`), `path` (starting with `/api/v2/`, query string
    allowed), and optionally `body` (any JSON value, sent as JSON) or `raw_body` (a string sent as it is). The copy
    adds the organisation's `Authorization` header; `"auth": false` sends the request without it;
  - a clock move: `{"clock": instant}`, the same as `PUT /_ops/clock` on the core.

The answer:

```json
{
  "run": 1,
  "cost": 13,
  "organization": {"hmac_key": "..."},
  "results": [{"step": 0, "status": 200, "body": {...}}, ...],
  "webhooks": [{"after_step": 1, "url": "...", "headers": {...}, "body": "<the exact body text>"}],
  "remaining": {"runs": 15, "steps": 2387}
}
```

`results` holds one result per entry of `steps`, in order, with the core's status and JSON answer (for a clock move,
the operator route's answer). The example above costs 13 steps: 1 for the customer, 1 for a clock move of 31 days, 11
for a list read of 100 per page. `webhooks` lists every delivery in the order the core sent them, with the index of
the entry after which it was sent, its headers and its exact body, so its signature can be checked with `hmac_key`. A refused run answers `400` (or
`429` when the quota left does not cover it) with `{"error": "...", "remaining": {...}}`.

The operator routes for organisations and health do not exist on the staging copy; each run has its organisation
already.
