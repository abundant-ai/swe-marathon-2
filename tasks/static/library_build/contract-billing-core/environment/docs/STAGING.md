# The staging copy of the current billing core

The staging copy answers at `http://127.0.0.1:9000`. It runs the current core exactly as production does. Each run
starts from an empty core: one fresh organisation, no customers, no data, the clock at the instant you choose. Nothing
carries over from one run to the next.

## Quota

We pay per step. This project has **10 runs**, each costing **at most 150 steps**, and **1,500 steps in all**. The
contract bodies of one run may hold **at most 40 rate cards** in all. A run that is refused (malformed, over these
limits, or costing more than the quota left) costs nothing and is not played. Runs are played one at a time; a run
stops after 300 seconds of work and returns what it reached, and its whole cost is still counted.

The vendor prices a step by the work it asks for and by what it can return:

| entry | steps |
|---|---|
| a clock move | 1, plus 2 for every billing period it spans (a started period counts whole) of every rate card in the run's contract bodies before it; a card's period is its shortest interval, its phases' included (a month counts as 30 days, a year as 365) |
| any write (`POST`, `PUT`, `DELETE`, `PATCH`) | 5, plus the extras below |
| extras: `POST /api/v2/contracts`, `PUT /api/v2/contracts/{external_id}` | 1 per rate card in the body, 1 per rate after the first of each card, 1 per phase |
| extras: `POST /api/v2/customers` | 1 |
| extras: `POST /api/v2/events/batch` | 1 per 10 events (rounded up) |
| `GET /api/v2/invoices`, `GET /api/v2/credit_notes` (lists) | 1, plus 1 per row the page can hold (its `per_page`; 20 when not given) |
| any other read | 1 |

The rate cards a clock move is charged for are those in every contract create and replacement listed before it in the
run, whether or not the core accepted them. A run's cost is the sum over its entries, and is known before it is
played. `POST /runs/cost` with the body of a run answers `{"cost", "steps_per_run", "remaining"}` without playing it
or charging anything. `GET /runs` (free) answers `{"remaining": {"runs", "steps"}, "limits": {"runs", "steps",
"steps_per_run", "cards_per_run"}}`.

## A run

`POST /runs` with a JSON body:

```json
{
  "start": "2027-01-01T00:00:00.000Z",
  "webhooks": true,
  "steps": [
    {"method": "POST", "path": "/api/v2/customers", "body": {"customer": {"external_id": "acme", "name": "Acme"}}},
    {"clock": "2027-02-01T00:00:00.000Z"},
    {"method": "GET", "path": "/api/v2/invoices?external_customer_id=acme&per_page=10"}
  ]
}
```

- `start`: the clock instant the run begins at.
- `webhooks` (optional, default false): when true, a webhook endpoint is registered for the organisation before the
  first step, and every delivery the core makes during the run is reported.
- `steps`: a list of 1 to 150 entries, each one of:
  - a request: `method` (`GET`, `POST`, `PUT`, `DELETE`, `PATCH`), `path` (starting with `/api/v2/`, query string
    allowed), and optionally `body` (any JSON value, sent as JSON) or `raw_body` (a string sent as it is). The copy
    adds the organisation's `Authorization` header; `"auth": false` sends the request without it;
  - a clock move: `{"clock": instant}`, the same as `PUT /_ops/clock` on the core.

The answer:

```json
{
  "run": 1,
  "cost": 18,
  "results": [{"step": 0, "status": 200, "body": {...}}, ...],
  "webhooks": [{"after_step": 1, "webhook_type": "invoice.created", "object_type": "invoice", "id": "...",
                "number": "INV-000001"}],
  "remaining": {"runs": 9, "steps": 1482}
}
```

`results` holds one result per entry of `steps`, in order, with the core's status and JSON answer (for a clock move,
the operator route's answer). The example above costs 18 steps: 6 for the customer (5 for a write, 1 for a customer), 1 for a
clock move with no rate card before it, 11 for a list read of 10 rows. `webhooks` lists every delivery in the order
the core sent it, with the index of the entry after which it was sent, its `webhook_type` and `object_type`, and the
`id` and `number` of the object it carried (`number` is null for a contract); read the objects themselves through
the API. A refused run answers `400` (or `429` when the quota left does not cover it) with
`{"error": "...", "remaining": {...}}`.

The operator routes for organisations and health do not exist on the staging copy; each run has its organisation
already.
