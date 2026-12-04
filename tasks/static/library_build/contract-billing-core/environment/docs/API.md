# Meterhouse API reference

Every `/api/v2` route needs `Authorization: Bearer <api_key>` of an organisation (see the brief for the operator
routes). Success is always `200` with a JSON object. Bodies of writes carry their fields under one root key (shown
for each route); fields not listed are ignored.

## Answers that are not a success

All have the body `{"status": <status>, "error": <reason phrase>, "code": <code>}`, plus `error_details` for `422`.

| status | error | code | when |
|---|---|---|---|
| 404 | Not Found | `route_not_found` | no route has this path |
| 405 | Method Not Allowed | `method_not_allowed` | the path exists for other methods only |
| 401 | Unauthorized | `unauthorized` | no `Bearer` key, or a key no organisation has |
| 404 | Not Found | `<thing>_not_found` | the object named in the path does not exist (codes below) |
| 400 | Bad Request | `bad_request` | the body is not valid JSON, not an object, or lacks its root key holding an object |
| 422 | Unprocessable Entity | `validation_errors` | a check failed; `error_details` maps field paths to codes |

These are decided in that order: route, method, key, the objects in the path, the body, then the route's own checks.
Path ids are matched exactly after percent-decoding.

## Checks: how to read the tables

Stage 1 (shape) lists, for each field, its type and constraints; a field reports only the first failing check in
this order: `value_is_mandatory` (required and missing or `null`), `invalid_type`, `invalid_format`,
`invalid_value`. Optional fields may be missing or `null`. Formats:

- **code**: `[a-z0-9_]{1,40}`; **external id**: `[A-Za-z0-9_.:-]{1,64}`; a mismatch is `invalid_format`.
- **text**: a string of 1 to 200 characters (`invalid_value` otherwise), unless another length is given.
- **date**, **instant**: as in the brief; a malformed or impossible value, or a date outside 2000-2099, is
  `invalid_format`.
- **price**: a decimal string as in the brief (`invalid_format` otherwise); a stated maximum gives `invalid_value`.
- **integer**: a JSON integer (`true`, `1.0` and `"1"` are `invalid_type`), within its range (`invalid_value`).
- **boolean**: `true` or `false`.
- **enum**: a string (`invalid_type`) from the listed values (`invalid_value`).
- **list**: a JSON array (`invalid_type`) with a length in range (`invalid_value`); when the list itself fails, its
  items are not checked. A **code list** is a list of 0 to 10 codes; an item repeating an earlier one reports
  `value_already_exist` at its own path.
- **object**: a JSON object (`invalid_type`); when it fails, its fields are not checked.

Stage 2 (references, uniqueness) and stage 3 (rules) list rules in order; a field lists every rule it breaks, in
that order, except where a rule says "otherwise".

## Taxes

`POST /api/v2/taxes`, root `tax`

| field | stage 1 |
|---|---|
| `code` | required code |
| `name` | required text |
| `rate` | required price, at most 100 (a percentage) |

Stage 2: `code` already used in the organisation: `value_already_exist`.

`GET /api/v2/taxes/{code}` (404 `tax_not_found`). Both answer `{"tax": {"code", "name", "rate", "created_at"}}`.

## Customers

`POST /api/v2/customers`, root `customer`

| field | stage 1 |
|---|---|
| `external_id` | required external id |
| `name` | required text |
| `tax_codes` | optional code list |

Stage 2: `external_id` already used: `value_already_exist`; each `tax_codes.N` that is not a tax: `tax_not_found`.

`GET /api/v2/customers/{external_id}` (404 `customer_not_found`). Both answer
`{"customer": {"external_id", "name", "tax_codes", "created_at"}}`; `tax_codes` is `[]` when none were given.

## Billable metrics

`POST /api/v2/billable_metrics`, root `billable_metric`

| field | stage 1 |
|---|---|
| `code` | required code |
| `name` | required text |
| `aggregation_type` | required enum: `count`, `sum`, `max`, `unique_count`, `latest` |
| `field_name` | optional code |

Stage 2: `code` already used: `value_already_exist`.
Stage 3: `field_name` given for `count`: `value_not_allowed`; missing for the others: `value_is_mandatory`.

`GET /api/v2/billable_metrics/{code}` (404 `billable_metric_not_found`). Both answer
`{"billable_metric": {"code", "name", "aggregation_type", "field_name", "created_at"}}`.

## Contracts

`POST /api/v2/contracts`, root `contract`

| field | stage 1 |
|---|---|
| `external_id` | required external id |
| `external_customer_id` | required external id |
| `currency` | required string `[A-Z]{3}` (`invalid_format`), one of USD, EUR, GBP, JPY, KWD (`invalid_value`) |
| `start_date` | required date |
| `end_date` | optional date |
| `billing_anchor_date` | optional date |
| `consolidate_invoices` | optional boolean, default `true` |
| `payment_term` | optional object, default `{"type": "on_issue"}` |
| `payment_term.type` | required enum: `on_issue`, `net`, `end_of_month`, `end_of_next_month`, `day_of_next_month`, `net_weekday` |
| `payment_term.days` | optional integer 1-120 |
| `payment_term.day` | optional integer 1-31 |
| `tax_codes` | optional code list |
| `rate_cards` | required list of 1-20 objects |

Each `rate_cards.N`:

| field | stage 1 |
|---|---|
| `code` | required code |
| `name` | optional text |
| `kind` | required enum: `fixed`, `metered` |
| `billable_metric_code` | optional code |
| `timing` | required enum: `advance`, `arrears` |
| `prorated` | optional boolean, default `false` |
| `units` | optional price |
| `interval` | required object |
| `interval.unit` | required enum: `day`, `week`, `month`, `year` |
| `interval.count` | required integer 1-12 |
| `effective_from` | optional date |
| `effective_to` | optional date |
| `minimum_amount` | optional price (major units) |
| `tax_codes` | optional code list |
| `purchase_order` | optional text of 1-64 characters |
| `rates` | required list of 1-12 objects |
| `phases` | optional list of 0-6 objects |

Each `rates.M`:

| field | stage 1 |
|---|---|
| `effective_from` | required date |
| `model` | required enum: `fixed`, `standard`, `graduated`, `volume`, `package`, `percentage` |
| `properties` | required object, checked only when `model` passed; its fields depend on the model (below) |

Properties by model (fields of other models are ignored):

| model | fields |
|---|---|
| `fixed` | `amount`: required price |
| `standard` | `per_unit`: required price |
| `graduated`, `volume` | `tiers`: required list of 1-10 objects, each `up_to` optional integer 1-10^12 (missing or `null`: no upper limit), `per_unit` required price, `flat` optional price (default 0) |
| `package` | `package_size`: required integer 1-1,000,000; `amount`: required price; `free_units`: optional integer 0-10^9 (default 0) |
| `percentage` | `rate`: required price, at most 100; `per_event`: optional price (default 0) |

Each `phases.K`:

| field | stage 1 |
|---|---|
| `cycles` | optional integer 1-120 (`null`: open-ended) |
| `overrides` | optional object |
| `overrides.properties` | optional object; each key must be one of `amount`, `per_unit`, `tiers`, `package_size`, `free_units`, `rate`, `per_event` (`value_not_allowed` at `overrides.properties.<key>` otherwise), and its value is checked as in the models table (each key given is required to hold a valid value) |
| `overrides.interval` | optional object with `unit` and `count` as above |
| `overrides.minimum_amount` | optional price |

Stage 2, in order:

1. `external_id`: a `pending` or `active` contract already holds it: `value_already_exist`.
2. `external_customer_id`: no such customer: `customer_not_found`.
3. `tax_codes.N`: no such tax: `tax_not_found`.
4. For each card: `rate_cards.N.billable_metric_code` (when given): no such metric: `billable_metric_not_found`;
   `rate_cards.N.tax_codes.M`: no such tax: `tax_not_found`.

Stage 3, in order (the clock's date is the date of the current clock instant):

1. `start_date` before the clock's date: `start_date_in_past`.
2. `end_date` not after `start_date`: `end_date_not_after_start_date`.
3. `payment_term.days`: missing for `net` and `net_weekday`: `value_is_mandatory`; given for any other type:
   `value_not_allowed`.
4. `payment_term.day`: missing for `day_of_next_month`: `value_is_mandatory`; given for any other type:
   `value_not_allowed`.
5. For each card N, at `rate_cards.N.`:
   1. `code` equal to an earlier card's: `value_already_exist`;
   2. `billable_metric_code`: missing on a metered card: `value_is_mandatory`; given on a fixed card:
      `value_not_allowed`;
   3. `units` given on a metered card: `value_not_allowed`;
   4. `timing` `advance` on a metered card: `advance_not_allowed_for_metered`;
   5. `prorated` true on a metered card whose metric aggregates `count`, `sum` or `unique_count`:
      `proration_not_allowed`;
   6. `minimum_amount` given on a fixed card: `value_not_allowed`;
   7. `effective_from` before the contract's `start_date`: `before_contract_start`;
   8. `effective_to` not after the card's effective_from (given or defaulted): `not_after_effective_from`;
   9. for each rate M, at `rates.M.`:
      - `effective_from`: for the first rate, before the card's effective_from: `before_card_start`; for later
        rates, not after the previous rate's: `not_after_previous_rate`;
      - `model`: a `fixed` model on a metered card, or another model on a fixed card: `model_not_allowed`;
        otherwise, a model different from the first rate's: `model_mismatch`; otherwise `percentage` on a card
        whose metric does not aggregate `sum`: `percentage_requires_sum`;
      - for `graduated` and `volume`, at `properties.tiers.J.up_to`: the first that applies of: no upper limit on a
        tier that is not the last: `open_tier_not_last`; an upper limit on the last tier:
        `last_tier_must_be_open`; not above the previous tier's limit: `not_increasing`;
   10. for each phase K, at `phases.K.`:
      - `cycles`: `null` on a phase that is not the last: `open_phase_not_last`; set on the last phase:
        `last_phase_must_be_open`;
      - `overrides.properties.<key>`: a key that is not a property of the card's model (the model of its first
        rate): `value_not_allowed`; the tier rules above for `overrides.properties.tiers`;
      - `overrides.minimum_amount` on a fixed card: `value_not_allowed`.

`GET /api/v2/contracts/{external_id}` (404 `contract_not_found`) and every contract write answer
`{"contract": <contract>}`:

```
{
  "id", "external_id", "external_customer_id", "currency",
  "status": "pending" | "active" | "terminated" | "canceled",
  "start_date", "end_date" (or null), "billing_anchor_date" (or null), "consolidate_invoices",
  "payment_term": {"type", "days" (only when set), "day" (only when set)},
  "tax_codes": [...],
  "activated_at", "terminated_at", "canceled_at", "terminating_at" (each an instant or null),
  "created_at",
  "rate_cards": [{
    "code", "name" (or null), "kind", "billable_metric_code" (or null), "timing", "prorated",
    "units" (fixed cards: a decimal, "1" by default; metered cards: null),
    "interval": {"unit", "count"},
    "effective_from" (the default filled in), "effective_to" (or null),
    "minimum_amount" (decimal or null), "tax_codes": [...], "purchase_order" (or null),
    "rates": [{"effective_from", "model", "properties", "created_at"}],
    "phases": [{"cycles", "overrides": {...only the overrides given...}}]
  }]
}
```

Rate `properties` come back with every field of the model, defaults filled in, decimals in shortest form and keys in
alphabetical order; tiers come back as `{"up_to", "per_unit", "flat"}` with `up_to` `null` when open. A phase's
`overrides` hold only the overrides given (`properties` with only the keys given, written the same way; `interval`;
`minimum_amount`), and are `{}` when none were. A rate's `created_at` is the clock instant of the request that added
it. `tax_codes` lists are `[]` when none were given. `terminating_at` is set while a termination is scheduled and is
`null` again once the contract has ended; `terminated_at` and `canceled_at` are set when the contract ends or is
canceled.

`PUT /api/v2/contracts/{external_id}`, root `contract` (404 `contract_not_found`). Only a `pending` contract can be
changed: otherwise `422` with `{"contract": ["contract_not_pending"]}`. The fields `start_date`, `end_date`,
`billing_anchor_date`, `consolidate_invoices`, `payment_term`, `tax_codes` and `rate_cards` given in the body replace
the current ones; every other field keeps its current value as the contract read shows it (a card's defaulted
`effective_from` included). The result is checked like a new contract (the contract itself does not count as holding
its external id) and replaces the contract; all rates get the request's instant as `created_at`.

`POST /api/v2/contracts/{external_id}/terminate`, with an optional body `{"contract": {"terminated_at": instant}}`
(404 `contract_not_found`). A body that is not a JSON object, or whose `contract` is not an object, is `400`;
`terminated_at` is an optional instant (stage 1). Then:

- a `pending` contract is canceled now (`terminated_at` is not used);
- a contract that is neither `pending` nor `active`: `422` with `{"contract": ["contract_not_active"]}`;
- for an `active` contract, at `terminated_at` (default: the current clock instant): before the clock: `in_past`;
  at or after 00:00 of the end date: `after_end_date`; later than an already scheduled termination:
  `after_scheduled_termination`. When it equals the clock instant, the contract ends now; otherwise its end is
  scheduled for that instant.

`POST /api/v2/contracts/{external_id}/rate_cards/{code}/rates`, root `rate` (404 `contract_not_found`, then 404
`rate_card_not_found`). A contract that is not `pending` or `active`: `422` with
`{"contract": ["contract_not_active"]}`. Stage 1 checks `rate.effective_from`, `rate.model` and `rate.properties` as
for `rates.M` above. Stage 3, at `rate.`:

- `model` different from the card's model: `model_mismatch`; otherwise the tier rules above;
- `effective_from` not after the card's last rate's: `not_after_previous_rate`; its 00:00 not after the current
  clock instant: `not_in_future`; at or after the card's end: `after_card_end`.

The rate is added after the card's other rates; the answer is the contract.

`GET /api/v2/contracts/{external_id}/current_usage` (404 `contract_not_found`; a contract that is not `active`:
`422` with `{"contract": ["contract_not_active"]}`) answers:

```
{"usage": {"external_contract_id", "currency", "amount_cents",
           "fees": [{"rate_card_code", "from_datetime", "to_datetime", "units", "precise_amount", "amount_cents"}]}}
```

where `from_datetime` and `to_datetime` are the segment's window.

## Events

`POST /api/v2/events`, root `event`; `POST /api/v2/events/batch`, root `events` holding a list of 1-100 event objects
(a non-list is `invalid_type` and a wrong length `invalid_value` at `events`; an item that is not an object is
`invalid_type` at `events.N`). In a batch, every path below is prefixed with `events.N.`.

| field | stage 1 |
|---|---|
| `transaction_id` | required string of 1-128 characters |
| `external_contract_id` | required external id |
| `code` | required code |
| `timestamp` | required instant |
| `properties` | optional object |

Stage 2: `external_contract_id` names no contract of the organisation (in any status): `contract_not_found`; `code`
is not a billable metric: `billable_metric_not_found`; `transaction_id` was used by an earlier event of the
organisation, or by an earlier event of the same batch: `value_already_exist`.

Stage 3, for metrics other than `count`, at `properties.<field_name>`: missing or `null`: `value_is_mandatory`.
For `unique_count`, the value must be a string (`invalid_type`) of 1-200 characters (`invalid_value`). For `sum`,
`max` and `latest`, it must be a JSON number or a string (`invalid_type` otherwise) whose text is a non-negative
decimal with at most 12 digits before the point and at most 6 after it, without sign or exponent (`invalid_format`
otherwise). Other properties are ignored.

An event is filed under the contract its external id names at the time it arrives (the `pending` or `active` one,
else the one created last). A batch stores all its events or none.

Answers: `{"event": <event>}` and `{"events": [<event>, ...]}` in request order, where an event is
`{"transaction_id", "external_contract_id", "code", "timestamp", "created_at"}`.

## Invoices

`GET /api/v2/invoices?external_customer_id=&page=&per_page=` lists the organisation's invoices in number order,
optionally only one customer's (an unknown customer gives an empty list). `page` (default 1, at most 1,000,000) and
`per_page` (default 20, at most 100) must be positive integers written in digits, else `422` with
`{"page": ["invalid_value"]}` or `{"per_page": ["invalid_value"]}`. The answer is
`{"invoices": [...], "meta": {"current_page", "next_page", "prev_page", "total_pages", "total_count"}}`, where
`total_pages` = ceil(total_count / per_page), `next_page` is null on or after the last page, and `prev_page` is null
on page 1. Pages past the end are empty.

`GET /api/v2/invoices/{id}` (404 `invoice_not_found`) answers `{"invoice": <invoice>}`:

```
{
  "id", "number", "external_customer_id", "currency", "issuing_date", "due_date",
  "payment_term": {...as on the contract...}, "purchase_order" (or null), "external_contract_ids": [sorted],
  "payment_status": "pending" | "succeeded" | "failed", "payment_overdue",
  "fees_amount_cents", "taxes_amount_cents", "total_amount_cents", "credit_notes_amount_cents",
  "applied_taxes": [{"tax_code", "tax_name", "tax_rate", "base_amount_cents", "amount_cents"}],
  "created_at",
  "fees": [{
    "external_contract_id", "rate_card_code", "kind": "fixed" | "metered" | "minimum_true_up",
    "from_datetime", "to_datetime", "units", "precise_amount", "amount_cents", "taxes_amount_cents",
    "tax_codes": [...], "in_advance"
  }]
}
```

A fee's `in_advance` is true when its card is billed in advance. A `minimum_true_up` fee has `units` `"1"`.

`PUT /api/v2/invoices/{id}`, root `invoice` (404 `invoice_not_found`): `payment_status` is a required enum
`pending`, `succeeded`, `failed`. The answer is the invoice after the change.

## Credit notes

`GET /api/v2/credit_notes?external_customer_id=&page=&per_page=` lists them in number order, paged like invoices,
as `{"credit_notes": [...], "meta": {...}}`. `GET /api/v2/credit_notes/{id}` (404 `credit_note_not_found`) answers
`{"credit_note": <credit note>}`:

```
{
  "id", "number", "invoice_number", "external_customer_id", "currency", "issuing_date",
  "reason": "contract_terminated",
  "items": [{"external_contract_id", "rate_card_code", "from_datetime", "to_datetime", "precise_amount",
             "amount_cents", "tax_codes"}],
  "applied_taxes": [{"tax_code", "tax_name", "tax_rate", "base_amount_cents", "amount_cents"}],
  "sub_total_amount_cents", "taxes_amount_cents", "total_amount_cents", "created_at"
}
```

## Webhook endpoints

`POST /api/v2/webhook_endpoints`, root `webhook_endpoint`: `url` is a required string matching
`https?://` followed by 1-500 non-space characters (`invalid_format`). Stage 2: the organisation already has this
url: `value_already_exist`; otherwise, it already has 5 endpoints: `too_many_endpoints`. The answer is
`{"webhook_endpoint": {"id", "url", "created_at"}}`.

`GET /api/v2/webhook_endpoints` answers `{"webhook_endpoints": [...]}` in creation order.

## Operator routes

- `POST /_ops/organizations`: a body that is not a JSON object is `400 bad_request`; `name` missing or `null`,
  not a string, or not 1-200 characters gives `422` with `error_details` `{"name": [code]}` (`value_is_mandatory`,
  `invalid_type`, `invalid_value`).
- `PUT /_ops/clock`: a body that is not a JSON object is `400`; `now` missing (`value_is_mandatory`), not a string
  (`invalid_type`), not an instant (`invalid_format`) or before the current clock (`clock_cannot_move_back`) gives
  `422` with `{"now": [code]}`.
- Other methods on these paths answer `405 method_not_allowed`; other `/_ops/` paths `404 route_not_found`.
