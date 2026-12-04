# Meterhouse: our new billing core

Fenwick AI sells metered inference to enterprise customers on negotiated contracts: rate cards per product, prices
that change on agreed dates, ramped phases, minimum spends, and invoices with taxes and payment terms. Billing runs
today on a hosted billing core whose contract ends this quarter, and we cannot keep it. We need our own core,
Meterhouse, built to the behaviour described here, so that the five systems that talk to billing keep working
unchanged on cut-over day:

- the inference gateway, which sends usage events, one by one and in batches of up to 100;
- provisioning, which creates customers, taxes, billable metrics and contracts, appends rate changes and terminates
  contracts;
- the finance export, which pages through invoices and credit notes every night and books every amount as it reads it;
- dunning, which reads due dates and the overdue flag and marks invoices paid;
- the customer portal, which shows each contract's usage in the open period.

Those systems compare nothing by hand. Every amount, date, status, refusal and field listed in this brief and in
`/app/docs/API.md` must come out exactly as described, for every customer, over contracts that run for years.
A one-cent difference on one invoice is a refund, an escalation, or a write-off.

## What you deliver

- The service lives in `/app/server`. `start.sh` in that directory starts it in the foreground; it listens on the TCP
  port given in the environment variable `PORT` (8000 when unset), on all interfaces.
- It keeps all of its state under the directory named by `MH_DATA_DIR` (it exists and is empty on a first start; use
  `/var/tmp/meterhouse-data` when unset). It must start correctly on that directory again after it was stopped in any
  way, including a hard kill.
- This machine has Python 3.12 with its standard library (its `sqlite3` module included) and nothing else, and the
  machines we deploy to have the same and nothing more; there is no network, so nothing else can be installed. There
  is no `procps` either (no `ps`, `pgrep` or `pkill`).
- **How production runs it.** Production copies `/app/server` to another path on a machine of its own and makes the
  copy read-only. It runs the service there as a different unprivileged user, with that copy as the working
  directory, as `sh start.sh` (a POSIX shell reads the file; its first line is not used to pick an interpreter), and
  with only `PATH`, `HOME`, `LANG`, `PORT` and `MH_DATA_DIR` in the environment. The service may write only under
  `MH_DATA_DIR`. After a hard kill it is started again on the same port within seconds, so it must bind with address
  reuse. That machine has no network and no staging copy (described below; it exists only here): the service must
  not connect to `127.0.0.1:9000` or depend on anything outside its own tree and its data directory. All of its
  processes and threads together get at most 6 GiB of memory, measured as the sum of their proportional set sizes
  (`Pss` in `/proc/<pid>/smaps_rollup`), and at most 1,024 processes and threads; one file may grow to 8 GiB.
  `examples/replay.py` starts your service the same way.
- **What `/app/server` may hold** when your work ends: at most 100,000 files and folders, 1 GB of file contents in
  all, no path (relative to `/app/server`) longer than 1,000 bytes, and no file with more than 1,000 names (hard
  links). Links must be relative and stay inside the tree: a link that leads outside is replaced by a copy of what it
  points at, and pipes, sockets, devices and links to nothing are removed. A tree over these limits is not deployed
  at all. Keep data, logs and caches out of it.
- Requests and answers are JSON (`Content-Type: application/json` on every answer), UTF-8, HTTP/1.1 with keep-alive.

Reference material on this machine:

- `/app/docs/API.md`: every route, its request fields with their checks, and every answer's fields. It is part of
  this brief.
- `/app/docs/STAGING.md`: how to use the staging copy of the current core, described below.
- `/app/examples/`: recorded exchanges with the current core (requests, answers and webhook deliveries), and
  `replay.py`, which plays them against your service and says which ones match.

### The staging copy of the current core

Our vendor gives us a staging copy of the current core at `http://127.0.0.1:9000`. It is billed per step, and we
have bought 10 runs, each costing at most 150 steps, and 1,500 steps in all, for this project; a request or clock move
that asks for more work, or can return more, costs more steps (`STAGING.md` gives the price of each). A run starts
from an empty core with the clock at an instant you choose, plays the requests and clock moves you list, and returns
every answer and the kind of every webhook delivery. Use it for the rules below that this brief names as the current
core's behaviour, and where this brief leaves you unsure; `STAGING.md` has the details. Where this brief or
`API.md` states a behaviour, they decide; the staging copy decides only what they leave open, and there its answers
are the behaviour we need.

## Conventions

- **Instants** are written `YYYY-MM-DDTHH:MM:SS.sssZ` (UTC, always three decimals of seconds). Requests may send
  zero to three decimals; the service keeps milliseconds. **Dates** are `YYYY-MM-DD`, between 2000-01-01 and
  2099-12-31. A date used as an instant means 00:00:00.000 UTC of that date. Every time in the core is UTC.
- **Decimal strings** in requests (prices, amounts, units, rates) are plain digits with an optional point and up to
  10 decimals, at most 12 digits before the point, no sign and no exponent. In answers, decimals are written in their
  shortest form: no trailing zeros after the point and no point without decimals (`"2.50"` comes back as `"2.5"`,
  `"7.000"` as `"7"`, zero as `"0"`).
- **Money**: each contract has one currency: USD, EUR or GBP (2 decimals), JPY (0 decimals) or KWD (3 decimals).
  Fields named `*_cents` are integers in the currency's minor unit (cents, yen, fils). Fields named `precise_amount`
  are strings in major units with exactly six decimals.
- **Arithmetic is exact.** All amounts are computed in exact decimal arithmetic until the step that rounds them; the
  only inexact value anywhere is the proration ratio, which is defined below. Every rounding is half to even
  (banker's rounding): to six decimals for `precise_amount`, to the minor unit for `*_cents`.
- **Identifiers**: objects the core creates (contracts, invoices, credit notes, webhook endpoints, organisations)
  carry an `id`, any string unique within the service; our systems store and resend it but read nothing into it.
  Customers, contracts, metrics, taxes and rate cards are addressed by the keys we give them.
- **Created times**: an object created by a request carries the clock instant of that request in `created_at`; an
  object created by billing work carries the instant at which that work was due.

## Operator routes and the clock

These routes take no authentication.

- `POST /_ops/organizations` with `{"name": "..."}` creates an organisation and answers `200` with
  `{"organization": {"id", "name", "api_key", "hmac_key"}}`. The two keys are new random, non-empty strings, different
  from each other and from every other organisation's. Every `/api/v2` request authenticates with
  `Authorization: Bearer <api_key>` and sees and changes only its own organisation's data.
- `GET /_ops/clock` returns `{"now": instant}`. The clock starts at `2027-01-01T00:00:00.000Z` on a first start.
- `PUT /_ops/clock` with `{"now": instant}` moves the one clock of the whole service forward and answers
  `{"now": instant}` only when all billing work due at or before the new instant is done, in every organisation. The
  clock never moves back (`422`, see API.md); setting it to its current instant does nothing. The clock moves only
  through this route, never with wall time, and it survives restarts.
- `GET /_ops/health` answers `200 {"status": "ok"}` once the service is ready.

Every read reflects all work due at the current instant. Work due at one instant runs in this order, in each
organisation: contract activations, then contract ends and terminations (with their credit notes), then billing,
then overdue flags. Activations, ends and terminations run in the order the contracts were created; overdue flags
in invoice number order.

## Validation

Every write checks its request in three stages; a later stage runs only when the earlier ones found nothing:

1. **Shape**: each field on its own: presence, JSON type, format, range, allowed values.
2. **References and uniqueness**: the things the request names exist; keys that must be unique are free.
3. **Rules**: the checks that combine fields or depend on state.

A failing stage answers `422` with `{"status": 422, "error": "Unprocessable Entity", "code": "validation_errors",
"error_details": {...}}`. `error_details` maps each failing field's path to the list of its error codes. Paths join
keys and list positions with dots (`rate_cards.1.rates.0.effective_from`, `events.37.timestamp`). Within a stage
every failing field is reported; in stage 1 a field reports only the first of its checks that fails, in the order
API.md lists them; in stages 2 and 3 a field lists the codes of every rule it breaks, in the order API.md lists the
rules. A request whose body is not a JSON object, or lacks its root key with an object in it, answers `400`. API.md
gives each route's fields, checks, rules and the codes.

Shape codes: `value_is_mandatory` (missing or `null`), `invalid_type` (wrong JSON type: a number where a string is
expected, a decimal where an integer is, and so on), `invalid_format` (a string that does not match its format),
`invalid_value` (outside its range or its list of allowed values; a list with too few or too many items). Fields not
listed in API.md are ignored.

## The contract model

A **customer** may hold any number of **contracts**. A contract has a currency, a start date, an optional end date,
an optional billing anchor date, a payment term, optional tax codes, an invoice consolidation setting, and 1 to 20
**rate cards**. A rate card bills either a **fixed** amount per period or **metered** usage of one billable metric.
Each card has:

- a **timing**: `advance` (billed at the start of each period) or `arrears` (billed at its end). Metered cards are
  always billed in arrears;
- an **interval**: a unit (`day`, `week`, `month`, `year`) and a count from 1 to 12;
- an **effective_from** date (the contract's start date when not given) and an optional **effective_to** date;
- a list of **rates**, append-only, each with an `effective_from` date, a pricing **model** and its **properties**.
  All rates of a card use the same model;
- optional **phases**, which change prices, the minimum and the interval after a number of periods;
- `prorated` (default false), `units` (fixed cards only, default 1), a `minimum_amount` per period (metered cards
  only), `tax_codes`, and a `purchase_order`.

### Contract life

- A contract is `pending` until 00:00 of its start date and `active` from then on (`activated_at`). A contract whose
  start date is the current clock date is active as soon as it is created, with `activated_at` at 00:00 of that date,
  and anything due since then is billed before the request returns. The start date may not be before the clock's
  date.
- It ends (`terminated`, `terminated_at`) at 00:00 of its end date, or when it is terminated. A termination
  request ends an active contract now, or schedules its end at a later instant (`terminating_at`), which a later
  request may bring forward but not push back. Terminating a `pending` contract cancels it at once (`canceled`,
  `canceled_at`) and nothing is ever billed for it.
- While a contract is `pending`, its fields may be replaced; afterwards only rates can be appended to its cards. A
  new contract may reuse the external id of contracts that are terminated or canceled; at most one `pending` or
  `active` contract holds an external id at a time. Routes that address a contract by external id use the `pending`
  or `active` one, else the one created last.
- A card's **end** is the earliest of its `effective_to`, the contract's end date and the contract's termination
  instant (or its scheduled termination instant, once scheduled). Nothing is billed for a card at or after its end.

### Rulers and periods

Each card's periods ("cycles") follow a **ruler**, a series of boundaries at 00:00 UTC.

- The ruler's **origin** is the contract's `billing_anchor_date`, or its start date when there is none.
- Unit `day` (`week`) with count n: a boundary every n days (7n days) before and after the origin.
- Unit `month` (`year`) with count n: the k-th boundary falls k·n months (12·k·n months) from the origin's month, on
  the origin's day of the month, or on that month's last day when the month is shorter. Every boundary is counted
  from the origin, so a shortened month does not move later boundaries: an origin on 31 January gives 28 or 29
  February, 31 March, 30 April, 31 May.
- A card's first cycle starts at its `effective_from`. Every cycle ends at the first boundary after its start, or at
  the card's end if that comes first; the next cycle starts where it ends. The last cycle ends at the card's end.
- The **containing interval** of a cycle is the ruler interval (from one boundary to the next) that holds the cycle's
  start. For a first cycle that starts between boundaries, it is longer than the cycle.
- Cycles are numbered 0, 1, 2, ... from the card's first cycle.

### Phases

A card with phases divides its cycles among them in order: each phase but the last covers `cycles` cycles, and the
last phase has `cycles: null` and covers every remaining cycle. Which cycles count toward a phase's `cycles` (a
cycle cut short at the card's start, say) is the current core's behaviour, which the staging copy shows. A cycle's
phase decides:

- its **interval**: the phase's override interval, else the card's interval;
- its **prices**: each property in the phase's override properties replaces the rate's property of the same name, for
  whatever rate is in force (the model stays the rate's);
- its **minimum**: the phase's override minimum, else the card's.

When a phase's interval differs from the interval of the phase before it, the ruler does not carry on unchanged: where
the new interval's boundaries fall from then on is the current core's behaviour, which the staging copy shows. A
phase whose interval equals the one before keeps the ruler. A card without phases uses the card's interval
throughout.

### Rates in force and segments

A rate is in force from 00:00 UTC of its `effective_from` until the next rate's. Before a card's first rate there is
no rate in force: such stretches are **unpriced** and bill nothing, but their cycles still count for phases.

A cycle is split into **segments** at every instant strictly inside it where the rate in force changes; a cycle
without such an instant is one segment. Each segment is priced by its own rate.

A rate can only be appended with an `effective_from` after the current clock date, so it never changes a cycle that
is already billed.

### Days and the proration ratio

A **day belongs to a window** when its 00:00 UTC instant lies in the window (windows include their start and exclude
their end). A window from 2027-03-15T13:45 to 2027-04-01T00:00 holds 17 days (16 March to 31 March); a window from
2027-03-01T00:00 to 2027-03-15T13:45 holds 15 days (1 to 15 March).

The **ratio** of a segment (or cycle) is the number of its days divided by the number of days of its cycle's
containing interval. The division is done in IEEE-754 binary64 floating point, and the result becomes a decimal
through its shortest round-trip decimal representation (the digits that Python's `repr` and JavaScript's
`Number.prototype.toString` print): 10 days out of 31 give `0.3225806451612903`, 31 out of 31 give `1`. That decimal is
then used exactly.

### Fees

Each billed cycle of a card produces fees:

- **Fixed card, not prorated**: one fee for the whole cycle, at the rate in force at the cycle's billing instant (its
  start for advance cards; the last millisecond before its end for arrears cards), with `units` = the card's units
  and amount = units × the rate's `amount`. No fee when no rate is in force at that instant. A cycle cut short at the
  card's start or end is billed in full.
- **Fixed card, prorated**: one fee per segment that has a rate: `units` = the card's units × the segment's ratio;
  amount = those units × the rate's `amount`.
- **Metered card**: one fee per segment that has a rate. Its units aggregate the contract's events of the card's
  metric whose timestamp lies in the segment and that arrived before the cycle was billed (see "Late events"). On a
  prorated card the aggregated units are multiplied by the segment's ratio. The amount comes from the pricing model.
  Every segment prices from zero: tiers and packages start again at each segment, so usage before a rate change never
  counts toward the new rate's tiers.
- **Minimum**: for each cycle of a metered card with a minimum and at least one segment that has a rate, there is a
  floor in minor units: the minimum rounded to minor units for a cycle as long as its containing interval; for a
  shorter cycle, how the floor is set is the current core's behaviour, which the staging copy shows. When the sum of
  the cycle's fee amounts in minor units is below the floor, one more fee of kind `minimum_true_up` makes up the
  difference: its window is the cycle, its units `"1"`, its `amount_cents` the difference and its `precise_amount`
  that difference in major units.

A fee's `precise_amount` is its exact amount rounded to six decimals; its `amount_cents` is the exact amount rounded
to the minor unit (not the six-decimal figure). A fee's `units` is written as a decimal in shortest form. Its
`from_datetime` and `to_datetime` are its segment's (or cycle's) window.

### Aggregations and pricing models

Billable metrics aggregate the events of one contract and one metric code inside a window:

- `count`: the number of events;
- `sum`: the sum of the field's values;
- `max`: the largest value (0 when there are none);
- `unique_count`: the number of distinct string values;
- `latest`: the value of the event with the latest timestamp (among equal timestamps, the one received last; 0 when
  there are none).

Pricing models, for aggregated units u (decimal) in a segment:

- `fixed` (fixed cards only): `amount` per cycle, times the units described above.
- `standard`: u × `per_unit`.
- `graduated`: tiers in order, each covering the units above the previous tier's `up_to` (0 for the first) up to its
  own `up_to` (no limit for the last). Each tier that u enters (u above its lower bound) adds the units of u that fall
  inside it × its `per_unit`, plus its `flat` once.
- `volume`: the whole of u is priced in the tier that holds u (lower bound exclusive, `up_to` inclusive):
  u × that tier's `per_unit` + its `flat`. When u is 0 the amount is 0.
- `package`: units above `free_units` are billed in whole packages of `package_size`, rounding up:
  ceil((u − free_units) / package_size) × `amount`; 0 when u ≤ free_units.
- `percentage` (only with a `sum` metric): u × `rate` / 100 + the number of events counted × `per_event`.

### Late events

An event counts toward a segment only if it arrived while the clock was still before the end of that segment's
cycle, that is, before the cycle was billed. Events for windows that are already billed, and events after a card's
end or outside every cycle, are accepted and stored but never billed. Event timestamps may lie in the future; they
count when their cycle is billed.

### Invoices

- Fees are billed at their cycle's **billing instant**: its start for advance cards, its end for arrears cards (a
  cycle cut short by a termination is billed at the termination instant).
- Fees billed at the same instant go on one invoice per customer, currency, payment term and purchase order, except
  that the fees of a contract whose `consolidate_invoices` is false get one invoice per rate card.
- An invoice's `issuing_date` is the date of its billing instant. It lists its fees ordered by contract external id,
  then the card's position in its contract, then `from_datetime`, a `minimum_true_up` fee after the other fees of
  its cycle. Invoices with no fees are never made; invoices whose fees are all zero are.
- Invoices are numbered `INV-000001`, `INV-000002`, ... per organisation, in the order they are made. The order in
  which the invoices made at one instant are made, across customers and among one customer's several invoices, is
  the current core's behaviour, which the staging copy shows.
- **Taxes.** A fee's tax codes are the first non-empty list among its card's, its contract's and its customer's
  `tax_codes`. Each fee shows its own `taxes_amount_cents`: the sum over its tax codes of its `amount_cents` ×
  rate / 100, rounded once to the minor unit. The invoice lists one entry per tax code carried by any of its fees in
  `applied_taxes`, ordered by tax code, with a base (`base_amount_cents`) and a tax (`amount_cents`); how the base and
  the tax of an entry come from the invoice's fees, and where the rounding falls, is the current core's behaviour,
  which the staging copy shows. `taxes_amount_cents` is the sum of the entries' amounts, `fees_amount_cents` the sum
  of its fees, and `total_amount_cents` the two together.
- **Payment terms** give the `due_date` from the issuing date:

  | type | due date |
  |---|---|
  | `on_issue` | the issuing date (the default) |
  | `net` | issuing date + `days` |
  | `end_of_month` | the last day of the issuing date's month |
  | `end_of_next_month` | the last day of the following month |
  | `day_of_next_month` | day `day` of the following month, or its last day when it is shorter |
  | `net_weekday` | issuing date + `days`, moved forward to the next Monday when it falls on a Saturday or Sunday |

- **Payment status and overdue.** An invoice starts `pending`, or `succeeded` when its total is zero. Dunning sets it
  to `pending`, `succeeded` or `failed`. `payment_overdue` is true from 00:00 of the day after the due date for as
  long as the invoice is not `succeeded`: it becomes true when the clock reaches that instant, it turns false when
  the invoice is marked `succeeded`, and it turns true again at once when a later change leaves it unpaid after that
  instant. A zero-total invoice is never overdue.

### Termination and credit notes

When a contract is terminated (on request, at a scheduled instant, or at its end date), each card's current cycle
ends at the termination instant. Cards in arrears bill that last, shortened cycle at the termination instant.

For each fee already billed in advance on a **prorated** fixed card of that contract whose window ends after the
termination instant, the unused part is credited: the window from the termination instant (or the fee's start, when
later) to the fee's end, its days counted as above, its ratio = those days / the days of the fee's containing
interval, and its amount = the card's units × that ratio × the fee's price, rounded like a fee. The fee's price is the
per-unit amount it was billed at: the `amount` of its segment's rate with its cycle's phase overrides applied. Fees on
cards that are not prorated are never credited.

The credited items of each invoice form one **credit note** against it, numbered `CN-000001`, ... per organisation,
made in invoice number order, with reason `contract_terminated`, issued on the termination date. Its items follow the
fee order and carry the fees' tax codes. Its `applied_taxes` have the shape of an invoice's, one entry per tax code
ordered by code; how an entry's base and tax come from its items, and where the rounding falls, is the current
core's behaviour, which the staging copy shows. `taxes_amount_cents` is the sum of the entries' amounts and
`total_amount_cents` = `sub_total_amount_cents` + `taxes_amount_cents`. A credit note whose items sum to zero is not
made. Each credit note adds its total to its invoice's `credit_notes_amount_cents`. Credit notes are made
before the invoices billed at the same instant.

### Current usage

`GET /api/v2/contracts/{external_id}/current_usage` shows an active contract's metered cards in their open cycles.
For each metered card whose cycle holds the current clock instant, one line per segment of that cycle that has a
rate and has started (segment start at or before the clock): units aggregate the events with a timestamp from the
segment's start up to, not including, the current clock instant (or the segment's end, when earlier), whenever they
arrived; the amount is the pricing model's, with no proration and no minimum. The lines follow the card order and
then time; `amount_cents` is their sum.

## Webhooks

Webhook endpoints are registered per organisation (`POST /api/v2/webhook_endpoints`, at most 5). For each state
change below, every endpoint registered at the time of the change gets exactly one `POST` of a JSON body
`{"webhook_type": ..., "object_type": ..., <object_type>: <object>}`, where the object is what the matching read
route would return right after that change and before any later one. When one request or clock move causes several
changes, each gets its own delivery, in the order the changes happen. For example, an invoice set from `succeeded`
back to `pending` or `failed` after its overdue instant changes twice: first its status
(`invoice.payment_status_updated`, whose invoice still shows `payment_overdue` false), then its flag
(`invoice.payment_overdue`, showing it true).

| webhook_type | object_type | when |
|---|---|---|
| `contract.activated` | `contract` | a contract becomes active |
| `contract.terminated` | `contract` | a contract becomes terminated |
| `contract.canceled` | `contract` | a pending contract is canceled |
| `invoice.created` | `invoice` | an invoice is made |
| `invoice.payment_status_updated` | `invoice` | a payment status is set through the API |
| `invoice.payment_overdue` | `invoice` | `payment_overdue` turns true |
| `credit_note.created` | `credit_note` | a credit note is made |

- Headers: `Content-Type: application/json`; `X-Meterhouse-Signature`: the base64 encoding of the HMAC-SHA256 of the
  exact body bytes, keyed with the organisation's `hmac_key` (its UTF-8 bytes); `X-Meterhouse-Signature-Algorithm:
  hmac-sha256`; `X-Meterhouse-Unique-Key`: a string unique to that delivery.
- Each organisation's deliveries leave one at a time, in the order of the changes that caused them (the order of
  work at an instant is given above). A termination's credit notes are made, and delivered, before that contract's
  `contract.terminated`; invoices billed at the same instant follow both. A delivery is not repeated, whatever the
  receiver answers: our consumers book what they receive and cannot recognise a second copy, so an extra delivery
  costs more than a lost one.
- A delivery reaches its endpoint within 5 seconds of the answer to the request (or clock move) that caused it.

## Integrity

- Events are idempotent by `transaction_id` within an organisation: a second event with a used `transaction_id`
  is refused, also when both arrive at the same moment, and the first one alone is counted.
- A batch of events is all or nothing: if any event in it is refused, none is stored.
- At most one `pending` or `active` contract holds an external id, also under simultaneous creates: exactly one
  succeeds and the others are refused with nothing left behind.
- Once the service has answered a write with success, the write survives any crash, a hard kill included. A write
  that had not been answered when the service died is either fully applied or not at all.
- A clock move and concurrent writes behave as if they ran one after the other in some order.

## Scale

An organisation may hold 300 contracts with up to 50,000 events each; the service holds several such
organisations. At that size every request, a clock move over many billing instants included, answers within 30
seconds, and a restart on a full data directory answers its health route within 120 seconds.

Throughput matters too, because our cut-over replays history through the new core before it goes live:

- the replay of every organisation's history, about 40,000 requests and 8,000 clock moves sent one after another,
  must take the service at most 80 minutes in all;
- the cut-over checks that follow, about 3,000 requests (many of them at the same moment) and 12 restarts, must take
  it at most 20 minutes in all, its restarts included.

## Keep it runnable

Keep `/app/server` complete and runnable at all times as you work: `sh start.sh`, run in a read-only copy of that
directory the way production runs it, must start the service on a fresh `MH_DATA_DIR`. Keep anything your service
needs at run time inside `/app/server`, and nothing it writes.
