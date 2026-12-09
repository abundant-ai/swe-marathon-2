# wharfline changelog

## 3.0.2

- transport: a write without an idempotency key is never retried.
- events: `legacy_topic=True` publishes the same envelope to the bare topic as well.

## 3.0.1

- depots: `local_now(depot)` for depot wall-clock time.
- shipments: `update_many(..., stop_on_error=True)`.

## 3.0.0

- New `transport` module replaces `http`.
- `Money` and `Rounding` replace the float helpers in `money`.
- `audit.AuditReason`; billing, ledger and shipment changes name a reason.
- `errors`: `ConflictError`, `GoneError`; `ClientError` is `ValidationError`; `NotFound` is no
  longer a `KeyError`; `WharflineError` removed.
- `timeutil` removed; `depots.now`, `depots.local_date`, `depots.business_date`.
- Paging returns newest first.
- Events: envelope 3, platform namespace.
- Consumers: `ack` and `dedup_window` options.
- Python 3.12 or later.

## 2.9.4

- Last 2.x release.
