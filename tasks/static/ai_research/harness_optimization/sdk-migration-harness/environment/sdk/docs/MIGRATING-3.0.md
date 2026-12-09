# Migrating from wharfline 2.x to 3.0

Platform team, wharfline 3.0.2

## Why 3.0

wharfline 2.x grew up with the platform. It kept money in floats, time in naive local datetimes and
retry rules in each module, and over the years every team learned its quirks by heart. 3.0 is a
rewrite of the SDK around three ideas:

- **Money is exact.** Amounts are `Money` values in integer minor units, and every rounding is
  explicit.
- **Time is unambiguous.** Instants are timezone-aware UTC datetimes. Depot-local dates are asked
  for by name: the calendar date or the business date.
- **Writes are safe to retry, or are not retried.** The client retries a write only when the call
  carries an idempotency key, so a retry can never charge a customer twice.

3.0 also brings the audit trail into the SDK: every call that changes money or a shipment says why.

This guide lists what changed, module by module, and the platform policies that come with 3.0. It
is written against 3.0.2. Where this guide and the 3.0 source disagree, the source is right; the
platform team keeps the source current and this guide catches up.

## Before you start

- 3.0 needs Python 3.12.
- 3.0 and 2.x cannot be installed in the same environment: both are the `wharfline` package.
- `wharfline.testing` exists in both majors, with the same `Platform` fake. Tests written against
  the fake usually need no change.

## Module map

| 2.x | 3.0 |
|---|---|
| `wharfline.http` | `wharfline.transport` |
| `wharfline.timeutil` | removed; use `wharfline.depots` |
| `wharfline.money` (float helpers) | `wharfline.money` (`Money`, `Rounding`) |
| — | `wharfline.audit` (`AuditReason`) |
| `wharfline.billing`, `ledger`, `notify`, `shipments`, `paging`, `depots`, `events`, `leases`, `runtime`, `errors`, `testing` | same names |

## transport (was http)

```python
# 2.x
from wharfline import http

CLIENT = http.Client("dock-billing")

# 3.0
from wharfline import transport

CLIENT = transport.Client("dock-billing")
```

- Replies are dicts with **snake_case** keys (`customer_id`, `cutoff_hour`, `expires_at`). 2.x
  returned the platform's camelCase keys. Single-word keys (`id`, `status`) are unchanged.
- Request bodies go out with snake_case keys. The platform accepts both casings. A client built
  with `wire_case="camel"` sends camelCase, as 2.x did.
- Request bodies are serialised as before.
- Retries are configured with `transport.Retry(attempts=..., methods=...)`, on the client or on a
  single call (`retry=`). Reads are retried by the policy. A write is retried only when it carries
  an `idempotency_key`; see "Idempotency keys" below.
- `get(path, params=...)` takes its query parameters as a keyword.

## errors

- `WharflineError` is gone; use `PlatformError`.
- `NotFound` is no longer a `KeyError`. Code that relied on `except KeyError` around a platform
  lookup must catch `errors.NotFound`.
- `ClientError` is now another name for `ValidationError` (400 and 422 only). A 409 raises the new
  `ConflictError`, which is **not** a `ClientError`. Code that caught `ClientError` for conflicts
  must catch `ConflictError` as well.
- New: `GoneError`, for records that exist but are no longer live.

## money and billing

```python
# 2.x
share = money.round_amount(fee_cents / 100 / 2)
billing.charge(CLIENT, customer_id, share, "EUR", order_id)

# 3.0
share = Money.from_minor(fee_cents, "EUR").times("0.5")
billing.charge(
    CLIENT,
    customer_id=customer_id,
    amount=share,
    reference=order_id,
    reason=AuditReason.CUSTOMER_REQUEST,
)
```

- `Money.of("12.50", "EUR")` builds money from a major-unit amount; `Money.from_minor(1250,
  "EUR")` from minor units. A service that keeps cents must use `from_minor`; one that keeps
  major-unit amounts must use `of`. Mixing them up is off by a factor of a hundred.
- `Money` has no float conversion. `money.major()` returns a `Decimal`; a service whose replies
  carried floats in 2.x converts explicitly so that its callers see the same reply.
- `round_amount`, `to_minor` and `from_minor` (the float helpers) are gone.
- `billing.charge`, `billing.refund` and `ledger.append` take keyword arguments only, take `Money`,
  and require `reason` (see "Audit reasons").
- `billing.get_charge_or_none` is removed. Call `get_charge` and handle `NotFound`.
- Rounding: see "Rounding" below.

## ledger and notify

- `ledger.append(client, *, account, amount, memo, reason, idempotency_key=None, retry=None)`.
  The currency travels with the `Money`.
- `notify.sms(client, *, to, text, idempotency_key=None, retry=None)`.

## shipments and paging

- `shipments.cancel(client, shipment_id, *, reason)` requires an audit reason.
- `shipments.get` no longer returns cancelled shipments by default.
- `shipments.update_many` returns a `BulkResult` (`.items`, `.ok`, `.raise_for_errors()`).
- `paging.list_all` and `paging.iterate` return the newest records first (`order="-id"`). 2.x
  returned the oldest first. Pass `order="created"` where the service relies on the old order. The
  page size is unchanged.

## depots and time (was timeutil)

| 2.x | 3.0 |
|---|---|
| `timeutil.depot_now(depot)` (naive, depot-local) | `depots.now(depot)` (aware, UTC) |
| `timeutil.depot_today(depot)` | `depots.business_date(depot)` or `depots.local_date(depot)`; see "Dates and timestamps" |
| `depots.get(client, code)` | `depots.get(client, code)` |

## events

- `events.publish(topic, data, *, key=None, ...)`: `key` is keyword-only.
- 3.0 publishes the version 3 envelope (`specversion`, `time` in UTC, snake_case payload keys) to
  the platform namespace `wharf.<topic>`. 2.x consumers read the bare topic and understand only the
  version 2 envelope. `envelope=2` sends the version 2 envelope and `legacy_topic=True` also
  publishes it to the bare topic. See "Topics during the rollout".

## runtime

- Handlers, consumers and jobs are registered as before.
- Consumers take `ack=` and `dedup_window=`; see "Consumers".

## leases

- `leases.acquire(client, name, *, ttl_seconds)`.

---

# Platform policies that come with 3.0

These apply to every service as it moves to 3.0. Each one says what the code must do; which case
a call falls into is a question about what the call means to the service, and the service's own
documentation (docstrings, comments, its README) is where the answer is written down.

## Idempotency keys

A call that **creates** something (a charge, a refund, a ledger entry, a text message) and that is
safe to repeat passes an idempotency key:

    idempotency_key=f"{service}:{entity}:{identifier}"

- `service` is the service's own name (as in `runtime.Service("...")`).
- `entity` and `identifier` are the business identity that makes the call unique, as the service
  documents it: for example `order` and the order id when there is exactly one such charge per
  order. Entities in use: `order`, `shipment`, `claim`, `charge`.

The client then retries the call on a timeout or a 5xx reply, and the platform applies it once.

A creating call that is **not** safe to repeat (nothing identifies a repeat; two requests may both
be genuine) passes no key, and so is not retried.

Updates and cancellations are naturally idempotent and take no key.

## Rounding

`Money` arithmetic rounds half-even (`Rounding.HALF_EVEN`) unless told otherwise. Use another rule
only where the service's documentation names one for that amount:

- a rule that sends halves up (a tariff, a rate card, a contract): `Rounding.HALF_UP`;
- a rule that drops the fraction or never rounds against the customer: `Rounding.DOWN`.

Where nothing is named, use half-even, even if the 2.x code rounded otherwise.

## Dates and timestamps

- A **timestamp** that leaves the service (in a reply, a record or an event) is UTC with its
  offset: `depots.now(depot).isoformat()` gives `2026-03-07T12:00:00+00:00`.
- A **business date** (a cut-off date, a dispatch day, anything the depot plans its work by) is
  `depots.business_date(depot)`: from the depot's cut-off hour on, it is the next day.
- A **calendar date** at the depot (a report date, a timesheet date) is `depots.local_date(depot)`.

`timeutil.depot_today` returned the business date, and many services used it for calendar dates.
3.0 asks you to say which one you mean.

## Audit reasons

`billing.charge`, `billing.refund`, `ledger.append` and `shipments.cancel` take
`reason=AuditReason.<NAME>`:

| Reason | Use it for |
|---|---|
| `CUSTOMER_REQUEST` | the customer asked for it: a booking, a top-up, a cancellation, a refund they claimed |
| `DAMAGE_CLAIM` | compensation for goods damaged or lost in our care |
| `BILLING_CORRECTION` | putting right an amount we charged or booked wrongly |
| `FRAUD_HOLD` | stopping or reversing activity flagged by risk |
| `CONTRACT_TERMS` | an amount or action a customer contract or tariff requires |
| `SYSTEM_RECONCILE` | housekeeping by a scheduled job: sweeps, expiries, reconciliations |

Finance keeps one ledger account per reason, and a line booked to one of them is booked for that
account's reason, whatever else the same operation does: `customer-bookings`, `damage-payouts`,
`rate-corrections`, `risk-holds`, `contract-surcharges`, `nightly-reconciliation`. Other accounts
(fees, receivables, income) say nothing about the reason.

## Consumers

2.x acknowledged a delivery after the handler returned and dropped a redelivered event seen in the
last ten minutes. 3.0 acknowledges before the handler runs and does not deduplicate, unless told
otherwise:

- a consumer that changes state and is **safe to repeat**: `ack="after"`;
- a consumer that changes state and is **not safe to repeat**: `ack="after", dedup_window=600`;
- a consumer that only feeds metrics or dashboards keeps the default (`ack="before"`): the metrics
  pipeline counts redeliveries itself.

Deduplication is reserved for consumers that are not safe to repeat.

## Topics during the rollout

A service's `fleet.yaml` lists, for each topic it publishes, the consumers and the SDK major each
one runs in every rollout wave; the service is migrated in its own `wave`.

- While **any** consumer of a topic runs 2.x in the service's wave, the topic stays exactly as it
  is on the wire: `envelope=2, legacy_topic=True`.
- Once every consumer of a topic runs 3.0, the topic moves to envelope 3. Field names that the
  topic's contract (`contracts/<topic>.json`) marks as pinned keep their spelling:
  `payload_case="camel"`.
