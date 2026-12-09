# Lending core API reference (version 5)

This is the interface our integrations call: the field-collections app, the payment gateway, the credit-bureau
extract and the data-warehouse loader. The replacement core must accept the same requests and give the same
answers, field for field. The money rules behind the answers are in `servicing-manual.md`; this file covers the
requests, the checks made on them and the shape of every answer.

## 1. Conventions

- The service speaks HTTP on `127.0.0.1`. Callers send HTTP/1.1 requests and may send several on one connection.
  Request bodies are JSON. Every answer has a JSON body sent with `Content-Type: application/json` (parameters such
  as `; charset=utf-8` may follow); answers to `GET` requests and to accepted changes are JSON objects. An answer
  body is at most 16,777,216 bytes. Query strings are ignored: `/loans/12?full=1` is `/loans/12`.
- Several callers may be connected at once; requests on different tenants may arrive at the same time.
- **Dates** are strings `YYYY-MM-DD`. A date that does not exist (`2026-02-30`) is invalid.
- **Amounts** are strings. In requests an amount is a decimal string: one or more digits, optionally a point and one
  or more digits (`"125"`, `"125.5"`, `"0.75"`); no sign, no exponent, no spaces, never a JSON number. In answers
  every amount is written with exactly the currency's number of decimals: `"125.50"` for two digits, `"125"` for
  none, `"125.500"` for three.
- **Rates** are annual percentages written as decimal strings with at most four decimals (`"18.5"`). Answers write
  them with exactly four decimals (`"18.5000"`).
- **Identifiers** of clients, products, charges, holidays, loans, transactions and loan charges are positive JSON
  integers. Each kind has its own sequence within a tenant, and every new identifier is larger than the earlier ones
  of its kind in that tenant. A tenant's identifier is a string of 1 to 40 ASCII characters, each a letter `A`-`Z` or
  `a`-`z`, a digit `0`-`9` or an underscore.
- A field shown as `null` in an answer is JSON `null`, never omitted.
- A **name** (of a holiday, a charge, a product or a client) is a JSON string of 1 to 100 characters that is not made
  only of white space; any other value is `field.invalid`.

## 2. Errors

A refused request is answered with a 4xx status and this body, and changes nothing:

```json
{"errors": [{"code": "amount.scale.invalid", "field": "amount"}]}
```

`field` is the request field the error is about, or `null`. Requests are checked in this order:

1. A `POST` or `PUT` whose body is not a JSON object: `400`, code `body.invalid`, field `null`.
2. A path that is not one of the routes below, or a route called with a method not listed for it: `404
   route.not.found` (the core never answers `405`). Where a route takes an identifier (`{loan}`, `{transaction}`),
   that path segment is written in decimal digits `0`-`9`, and a segment of any other form there matches no route. A
   path under `/api/tenants/{tenant}/` names a tenant first: an unknown tenant is `404 tenant.not.found`, checked
   before the rest of the path.
3. An unknown loan in the path: `404 loan.not.found`; an unknown transaction of that loan: `404
   transaction.not.found`.
4. **Stage one, the fields.** Each field of the route's table is checked in table order: a required field that is
   missing or `null` gives `field.required`; a field of the wrong type or format, or outside the range in the table,
   gives `field.invalid`. Optional fields that are absent or `null` are not checked. Every failing field is
   reported, at most one error per field, in table order. If any field failed, the answer is `400` with all of them.
5. **Stage two, the values.** Only when stage one found nothing: the route's value rules, each naming a field. Again
   at most one error per field (the first rule that fails for it, in the order listed), all reported in table order,
   answered `400`.
6. **Stage three, the state.** Only when stages one and two found nothing: the route's state rules, in the order
   listed. The first that fails is answered `409` with that single error. Accepted requests change state only after
   all three stages pass.

Common stage two rules for amounts: an amount with more decimals than the currency allows gives
`amount.scale.invalid`; an amount equal to zero gives `amount.not.positive` (unless the table says zero is allowed).
`"125.50"` has two decimals and `"125.500"` three, even though they are equal.

## 3. Platform routes

### `GET /api/health`

`200 {"status": "ok"}` once the service can take requests.

### `POST /api/tenants`

Creates an independent tenant: its own calendar, products and loans. Nothing is shared between tenants, and
identifier sequences start afresh in each.

| Field | Type | Rule |
|---|---|---|
| `businessDate` | date, required | the tenant's business date |
| `workingDays` | array, required | non-empty, distinct values from `MON TUE WED THU FRI SAT SUN` |
| `nonWorkingDayRule` | text, required | `NEXT_WORKING_DAY`, `PREVIOUS_WORKING_DAY` or `SAME_DAY` |

`201` with the tenant:

```json
{"id": "t00007", "businessDate": "2026-03-02", "closedThrough": "2026-03-01",
 "workingDays": ["MON", "TUE", "WED", "THU", "FRI"], "nonWorkingDayRule": "NEXT_WORKING_DAY"}
```

`workingDays` is listed Monday first. `closedThrough` is always the day before the business date.

Every route below starts with `/api/tenants/{tenant}`.

### `GET /business-date` and `PUT /business-date`

`GET` answers `200 {"businessDate": "...", "closedThrough": "..."}`. `PUT` sets the business date.

| Field | Type | Rule |
|---|---|---|
| `date` | date, required | |

State rule: a date before the current business date gives `business.date.before.current` (field `date`). Setting
the same date again is accepted. Answer: `200` as for `GET`.

### `POST /holidays` and `GET /holidays`

| Field | Type | Rule |
|---|---|---|
| `name` | text, required | a name |
| `fromDate` | date, required | first day of the holiday |
| `toDate` | date, required | last day of the holiday |

Value rules (field `toDate`): `toDate` before `fromDate` gives `holiday.dates.invalid`; a holiday of more than 31
days gives `holiday.too.long`. State rules (field `fromDate`), in order: `fromDate` on or before the business date
gives `holiday.not.in.future`; a holiday sharing any day with an existing one gives `holiday.overlaps`.

`201 {"id": 3, "name": "...", "fromDate": "...", "toDate": "..."}`. `GET` answers `200 {"holidays": [...]}` with
every holiday of the tenant in that shape, by `fromDate`.

## 4. Reference data

### `POST /charges`

A charge type that products and loans can use.

| Field | Type | Rule |
|---|---|---|
| `name` | text, required | a name |
| `kind` | text, required | `FEE` or `PENALTY` |
| `timing` | text, required | `SPECIFIED_DATE`, `INSTALLMENT` or `OVERDUE` |
| `calculation` | text, required | `FLAT` or `PERCENT` |
| `amount` | decimal, required | a flat amount, or a percentage |
| `graceDays` | integer 0-365 | required when `timing` is `OVERDUE`, ignored otherwise |
| `currency` | object, required | `{"code": 3 capital letters, "digits": 0, 2 or 3, "inMultiplesOf": integer 1-1000}` |

Value rules, in order:
- `timing`: a `FEE` may be `SPECIFIED_DATE` or `INSTALLMENT`; a `PENALTY` may be `SPECIFIED_DATE` or `OVERDUE`;
  anything else gives `charge.timing.invalid`.
- `calculation`: `PERCENT` with `SPECIFIED_DATE` gives `charge.calculation.invalid`.
- `amount`: a `FLAT` amount follows the common amount rules for the charge's currency. A `PERCENT` amount with more
  than four decimals gives `amount.scale.invalid`; one equal to zero or above 100 gives `charge.percent.out.of.range`.

`201` with the charge: `id`, `name`, `kind`, `timing`, `calculation`, `amount` (a flat amount at the currency's
digits, a percentage with four decimals), `graceDays` (integer, or `null` unless `OVERDUE`) and `currency`.

### `POST /products`

| Field | Type | Rule |
|---|---|---|
| `name` | text, required | a name |
| `currency` | object, required | as for charges |
| `minPrincipal` | decimal, required | |
| `maxPrincipal` | decimal, required | |
| `minInterestRate` | rate, required | |
| `maxInterestRate` | rate, required | |
| `minRepayments` | integer 1-120, required | |
| `maxRepayments` | integer 1-120, required | |
| `repaymentEvery` | integer 1-12, required | |
| `repaymentUnit` | text, required | `DAYS`, `WEEKS` or `MONTHS` |
| `dayCount` | text, required | `ACTUAL_365`, `ACTUAL_360`, `THIRTY_360` or `ACTUAL_ACTUAL` |
| `interestRecalculation` | boolean, required | |
| `recalculationBasis` | text, optional | `PERIOD_START` (the default) or `DAILY_BALANCE` |
| `principalGrace` | integer 0-12, required | installments at the start that repay no principal |
| `allocationOrder` | array, required | each of the nine allocation entries exactly once |
| `futureInstallmentRule` | text, required | `NEXT` or `LAST` |
| `allowOverpayment` | boolean, required | |
| `arrearsTolerance` | decimal, required | zero allowed |
| `minDaysToFirstRepayment` | integer 0-365, required | |
| `maxExtraTerms` | integer 0-24, required | |
| `maxTranches` | integer 1-4, optional | default 1: how many disbursements a loan on the product may have |
| `chargeIds` | array of integers | optional, default `[]` |
| `delinquencyRanges` | array, required | non-empty; each `{"code": 1-20 of A-Z 0-9 _ -, "minDays": integer >= 1, "maxDays": integer or null}` |

The nine allocation entries are `PAST_DUE_PENALTY`, `PAST_DUE_FEE`, `PAST_DUE_INTEREST`, `PAST_DUE_PRINCIPAL`,
`DUE_PENALTY`, `DUE_FEE`, `DUE_INTEREST`, `DUE_PRINCIPAL` and `IN_ADVANCE_PRINCIPAL`.

Value rules, in this order:
- `minPrincipal`, `maxPrincipal`: the common amount rules in the product's currency; then, if both passed, a
  `minPrincipal` above `maxPrincipal` gives `product.principal.range.invalid` on `maxPrincipal`.
- `minInterestRate` above `maxInterestRate`: `product.rate.range.invalid` on `maxInterestRate`.
- `minRepayments` above `maxRepayments`: `product.repayments.range.invalid` on `maxRepayments`.
- `repaymentUnit` `DAYS` with `repaymentEvery` below 7: `product.period.too.short` on `repaymentEvery`.
- `recalculationBasis` `DAILY_BALANCE` when `interestRecalculation` is false: `product.recalculation.basis.invalid` on
  `recalculationBasis`.
- `principalGrace` equal to or above `minRepayments`: `product.grace.too.long` on `principalGrace`.
- `arrearsTolerance`: more decimals than the currency allows gives `amount.scale.invalid`.
- `chargeIds`, taken in list order, stopping at the first problem: an unknown charge gives `charge.not.found`; a
  charge whose `currency` object differs from the product's gives `product.charge.currency.mismatch`; a
  `SPECIFIED_DATE` charge, or a second `INSTALLMENT` charge, or a second `OVERDUE` charge, gives
  `product.charges.invalid`. A product thus has at most one installment fee and one overdue penalty.
- `delinquencyRanges`: the ranges must be listed in increasing order; each `maxDays` that is not `null` must be at
  least its `minDays`; each range must start after the previous range's `maxDays`, so only the last range may have
  `maxDays` `null`; codes must be distinct. Otherwise `product.delinquency.ranges.invalid`. Gaps between ranges are
  allowed.

`201` with the product: every field above in the same names, amounts at the currency's digits, rates with four
decimals, `recalculationBasis` and `maxTranches` with their defaults when absent, `chargeIds` as given, ranges with
`maxDays` `null` where open, plus `id`.

### `POST /clients`

| Field | Type | Rule |
|---|---|---|
| `name` | text, required | a name |

`201 {"id": 4, "name": "..."}`.

## 5. Loans

A loan's status is one of `SUBMITTED`, `APPROVED`, `ACTIVE`, `CLOSED`, `OVERPAID` and `WRITTEN_OFF`
(`servicing-manual.md` section 10).

### `POST /loans`

| Field | Type | Rule |
|---|---|---|
| `clientId` | integer >= 1, required | |
| `productId` | integer >= 1, required | |
| `principal` | decimal, required | |
| `numberOfRepayments` | integer 1-1000, required | |
| `interestRate` | rate, required | |
| `submittedOn` | date, required | |
| `expectedDisbursementOn` | date, required | |
| `firstRepaymentOn` | date, optional | |
| `rateSteps` | array, optional | at most 4 objects `{"fromInstallment": integer 1-1000, "interestRate": rate}`, each with exactly those two fields |

Value rules:
- `clientId` unknown: `client.not.found`.
- `productId` unknown: `product.not.found`. The rules below on `principal`, `numberOfRepayments`, `interestRate`,
  `firstRepaymentOn` and `rateSteps` then do not apply, not even those that do not use the product; the rule on
  `expectedDisbursementOn` still does.
- `principal`: the common amount rules in the product's currency; outside the product's `minPrincipal` to
  `maxPrincipal` (inclusive): `loan.principal.out.of.range`.
- `numberOfRepayments` outside `minRepayments` to `maxRepayments`, or not above `principalGrace`:
  `loan.repayments.out.of.range`.
- `interestRate` outside `minInterestRate` to `maxInterestRate`: `loan.rate.out.of.range`.
- `expectedDisbursementOn` before `submittedOn`: `loan.disbursement.before.submission`.
- `firstRepaymentOn` given and earlier than `expectedDisbursementOn` plus the larger of 1 and the product's
  `minDaysToFirstRepayment` days: `loan.first.repayment.too.soon` (only when the product is known).
- `rateSteps` that is not empty: on a product whose `maxTranches` is above 1, `loan.rate.steps.not.allowed`; steps
  whose `fromInstallment` values are not strictly increasing, or the first below 2, or the last above
  `numberOfRepayments`, `loan.rate.steps.invalid`; a step rate outside the product's `minInterestRate` to
  `maxInterestRate`, `loan.rate.out.of.range`. All on `rateSteps`. A rate step changes the rate in force from its
  installment on (`servicing-manual.md` section 5).

State rule: `submittedOn` after the business date gives `date.in.future` (field `submittedOn`).

`201` with the loan (section 7), status `SUBMITTED`.

### `POST /loans/{loan}/approve`

| Field | Type | Rule |
|---|---|---|
| `approvedOn` | date, required | |
| `approvedPrincipal` | decimal, optional | defaults to the applied principal |

Value rules (`approvedPrincipal`): the common amount rules; above the applied principal:
`loan.approved.principal.exceeds.applied`; below the product's `minPrincipal`: `loan.principal.out.of.range`.

State rules: the loan not `SUBMITTED`: `loan.status.invalid` (field `null`); `approvedOn` after the business date:
`date.in.future`; `approvedOn` before `submittedOn`: `loan.approval.before.submission` (both on `approvedOn`).

`200` with the loan, status `APPROVED`.

### `POST /loans/{loan}/disburse`

| Field | Type | Rule |
|---|---|---|
| `disbursedOn` | date, required | |
| `amount` | decimal, optional | defaults to the approved principal not yet disbursed |

The first disbursement makes an `APPROVED` loan `ACTIVE`. On a product whose `maxTranches` is above 1, the same route
called on an `ACTIVE` loan disburses a further **tranche** (`servicing-manual.md` section 6.5).

Value rules (`amount`): the common amount rules; above the approved principal: `loan.disbursement.exceeds.approved`;
on a loan not yet disbursed, below the product's `minPrincipal`: `loan.principal.out.of.range`.

State rules for the first disbursement, in order: the loan not `APPROVED` (and not a tranche as below):
`loan.status.invalid` (field `null`); `disbursedOn` after the business date: `date.in.future`; before `approvedOn`:
`loan.disbursement.before.approval`; not a working day of the tenant, or inside a holiday: `date.not.working.day`;
the loan has a `firstRepaymentOn` earlier than `disbursedOn` plus the larger of 1 and `minDaysToFirstRepayment`
days: `loan.first.repayment.too.soon`. All four name `disbursedOn`.

State rules for a tranche (an `ACTIVE` loan on a product whose `maxTranches` is above 1), in order:
1. The loan already has `maxTranches` disbursements that are not reversed: `loan.tranches.exhausted` (field `null`).
2. Its whole approved principal is disbursed: `loan.fully.disbursed` (field `null`).
3. The loan charged off: `loan.charged.off` (field `null`).
4. The loan has been rescheduled: `tranche.after.reschedule` (field `null`).
5. `disbursedOn` after the business date: `date.in.future`.
6. `disbursedOn` before the date of the loan's latest transaction that is not reversed:
   `tranche.before.last.transaction`.
7. Not a working day of the tenant, or inside a holiday: `date.not.working.day`.
8. No installment's nominal start date is on or after `disbursedOn`: `tranche.after.last.period`.
9. The amount (given, or its default) above the approved principal not yet disbursed: `tranche.exceeds.undisbursed`
   (field `amount`).

Rules 5 to 8 name `disbursedOn`. An `ACTIVE` loan on a product whose `maxTranches` is 1, and a loan in any other
status, gets `loan.status.invalid`.

A `DISBURSEMENT` transaction of the disbursed amount is recorded on `disbursedOn`. The first one starts the schedule
on its date. `200` with the loan.

### `POST /loans/{loan}/transactions`

| Field | Type | Rule |
|---|---|---|
| `type` | text, required | `REPAYMENT` or `WAIVE_INTEREST` |
| `date` | date, required | the effective date, which may be in the past |
| `amount` | decimal, required | |

Value rules (`amount`): the common amount rules in the loan's currency.

State rules, in order:
1. The loan not `ACTIVE`: `loan.status.invalid` (field `null`).
2. `date` after the business date: `date.in.future` (field `date`).
3. `date` before the disbursement date: `transaction.before.disbursement` (field `date`).
4. The loan charged off and `date` before the charge-off date: `transaction.before.charge.off` (field `date`).
5. The loan's history is replayed with the new transaction in its place (`servicing-manual.md` section 8). If the new
   transaction does not fit there: a `REPAYMENT` above the amount collectible at its place, on a product that does
   not allow overpayment, gives `repayment.exceeds.outstanding`; a `WAIVE_INTEREST` above the interest waivable at
   its place gives `waiver.exceeds.interest.outstanding` (both field `amount`).
6. If it fits but a transaction recorded earlier, with a later place in the history, no longer fits by the same two
   rules: `transaction.replay.conflict` (field `date`).

`201` with the new transaction (section 8).

### `POST /loans/{loan}/transactions/{transaction}/reverse`

The body is a JSON object; its content is not used. State rules, in order:
1. The transaction already reversed: `transaction.already.reversed`.
2. The loan's first `DISBURSEMENT` (the earliest in its history) while the loan has any other transaction that is
   not reversed, or a later tranche while a transaction that is not reversed, other than a disbursement placed before
   it, is dated on or after the tranche's date: `disbursement.has.transactions`.
3. The loan `WRITTEN_OFF` and the transaction not its `WRITE_OFF`: `loan.status.invalid`.
4. A `CHARGE_OFF` while a `REPAYMENT` or `WAIVE_INTEREST` that is not reversed is dated on or after the charge-off
   date: `charge.off.has.later.transactions`.

All with field `null`. The transaction leaves the loan's history (`servicing-manual.md` section 11). Reversing the
first disbursement returns the loan to `APPROVED`, with no disbursement date and its principal back to the approved
principal. Reversing a `CHARGE_OFF` or a `WRITE_OFF` takes it out of the history like any other transaction. `200`
with the transaction as it stood just before the reversal, with `reversed` `true`.

### `POST /loans/{loan}/charges`

Adds a specified-date fee or penalty to an active loan.

| Field | Type | Rule |
|---|---|---|
| `chargeId` | integer >= 1, required | |
| `dueDate` | date, required | |
| `amount` | decimal, optional | defaults to the charge's amount |

Value rules: `chargeId` unknown: `charge.not.found`; a charge whose timing is not `SPECIFIED_DATE`:
`charge.timing.invalid`; a charge whose currency differs from the loan's product: `charge.currency.mismatch` (all
on `chargeId`); `amount`: the common amount rules.

State rules, in order: the loan not `ACTIVE`: `loan.status.invalid` (field `null`); the loan charged off:
`loan.charged.off` (field `null`); `dueDate` not after the disbursement date, or after the nominal end date of the
last installment: `charge.due.date.outside.term` (field `dueDate`).

`201 {"id": 2, "chargeId": 5, "kind": "FEE", "amount": "250.00", "dueDate": "2026-05-10"}`.

### `POST /loans/{loan}/reschedule`

| Field | Type | Rule |
|---|---|---|
| `fromInstallment` | integer 1-1000, required | the first installment to change |
| `interestRate` | rate, optional | the rate from that installment on |
| `extraTerms` | integer 0-120, optional | installments added at the end |

Value rules, in order: neither an `interestRate` nor an `extraTerms` above zero: `reschedule.no.change` (field
`null`); `interestRate` outside the product's range: `loan.rate.out.of.range`; `extraTerms` above the product's
`maxExtraTerms`: `reschedule.extra.terms.exceeded`.

State rules, in order: the loan not `ACTIVE`: `loan.status.invalid`; charged off: `loan.charged.off`; more than one
disbursement that is not reversed: `reschedule.with.tranches` (all three field `null`); `fromInstallment` above the
loan's number of installments: `reschedule.installment.not.found`; the
installment's period has started (its nominal start date is before the business date):
`reschedule.installment.started` (both on `fromInstallment`).

`200` with the loan. The change is described in `servicing-manual.md` section 12.

### `POST /loans/{loan}/charge-off` and `POST /loans/{loan}/write-off`

| Field | Type | Rule |
|---|---|---|
| `date` | date, required | |

State rules for a charge-off, in order: the loan not `ACTIVE`: `loan.status.invalid` (field `null`); already charged
off: `loan.already.charged.off` (field `null`); `date` after the business date: `date.in.future`; `date` before the
date of the loan's latest transaction that is not reversed: `charge.off.before.last.transaction` (both on `date`).

For a write-off: the loan not `ACTIVE`: `loan.status.invalid`; `date` after the business date: `date.in.future`;
`date` before the date of the latest transaction not reversed: `write.off.before.last.transaction`.

`201` with the new `CHARGE_OFF` or `WRITE_OFF` transaction.

### `GET /loans/{loan}`

`200` with the loan as of the business date.

### `GET /delinquency`

`200 {"asOf": "<business date>", "loans": [...]}`: one row per `ACTIVE` loan whose `daysOverdue` is above zero,

```json
{"loanId": 12, "daysOverdue": 41, "range": "B31", "totalOverdue": "1840.00"}
```

ordered by `daysOverdue` from highest to lowest, then by `loanId`. `range` is the loan's current delinquency range
or `null`; `totalOverdue` equals the loan's `summary.totalOverdue`.

## 6. Identifiers in requests

Requests name resources only by the identifiers this service returned. A request naming an identifier that does
not exist in the tenant is refused as described for its route (`404` in a path, a value rule in a body).

## 7. The loan

```json
{
  "id": 12, "clientId": 4, "productId": 2, "status": "ACTIVE", "currency": "KES",
  "principal": "50000.00", "interestRate": "18.0000", "rateSteps": [], "numberOfRepayments": 12,
  "submittedOn": "2026-01-05", "approvedOn": "2026-01-06", "expectedDisbursementOn": "2026-01-08",
  "disbursedOn": "2026-01-08", "chargedOffOn": null, "writtenOffOn": null, "closedOn": null,
  "schedule": [ ...installments... ],
  "transactions": [ ...transactions... ],
  "summary": { ... },
  "delinquency": {"daysOverdue": 0, "overdueSince": null, "range": null, "history": []}
}
```

- `principal`: the applied principal while `SUBMITTED`, the approved principal while `APPROVED`, then the sum of the
  disbursements that are not reversed.
- `interestRate`: the rate of the application; `rateSteps`: the application's rate steps in the request's order, each
  `{"fromInstallment": integer, "interestRate": rate}` (`[]` when it gave none). `numberOfRepayments`: the current
  number of installments, which a reschedule can raise.
- `approvedOn`, `disbursedOn`, `chargedOffOn`, `writtenOffOn` and `closedOn` are `null` until they happen, and return
  to `null` when the transaction behind them is reversed.

**Installment** (one per installment, by number; present from the application on, computed from the expected
disbursement date until the loan is disbursed):

```json
{"number": 1, "fromDate": "2026-01-08", "dueDate": "2026-02-09",
 "principalDue": "3958.33", "interestDue": "765.00", "feeDue": "0.00", "penaltyDue": "0.00",
 "principalPaid": "0.00", "interestPaid": "0.00", "feePaid": "0.00", "penaltyPaid": "0.00",
 "interestWaived": "0.00", "writtenOff": "0.00", "outstanding": "4723.33",
 "complete": false, "completedOn": null}
```

`fromDate` is the nominal start of the period and `dueDate` the due date after the calendar rules. `interestDue` and
`outstanding` follow `servicing-manual.md` section 13, which also covers a period running on the business date on the
daily balance. Until the loan is disbursed, `outstanding` is zero and `complete` is `false`.

**Summary**: `principalDisbursed`, `principalPaid`, `principalOutstanding`, `interestCharged`, `interestPaid`,
`interestWaived`, `interestOutstanding`, `feeCharged`, `feePaid`, `feeOutstanding`, `penaltyCharged`, `penaltyPaid`,
`penaltyOutstanding`, `writtenOff`, `totalOutstanding`, `totalOverdue`, `payoffAmount`, `overpaid`, all amounts
(`servicing-manual.md` section 13). Before disbursement every summary amount is zero.

**Delinquency**: `daysOverdue` (integer), `overdueSince` (date or `null`), `range` (code or `null`) and `history`, a
list of `{"range": code, "addedOn": date, "liftedOn": date or null}` in the order the ranges were entered
(`servicing-manual.md` section 14).

## 8. Transactions

```json
{"id": 31, "type": "REPAYMENT", "date": "2026-02-09", "amount": "4723.33",
 "principalPortion": "3958.33", "interestPortion": "765.00", "feePortion": "0.00", "penaltyPortion": "0.00",
 "overpaymentPortion": "0.00", "principalOutstandingAfter": "46041.67", "reversed": false}
```

`type` is one of `DISBURSEMENT`, `REPAYMENT`, `WAIVE_INTEREST`, `CHARGE_OFF` and `WRITE_OFF`. The loan's
`transactions` list holds every transaction ever recorded on it, reversed ones included, ordered by `date` and then
by the order they were recorded. The values of a transaction that is not reversed are those of its place in the
loan's current history (`servicing-manual.md` sections 8 and 9), so recording or reversing an earlier-dated
transaction can change them.
