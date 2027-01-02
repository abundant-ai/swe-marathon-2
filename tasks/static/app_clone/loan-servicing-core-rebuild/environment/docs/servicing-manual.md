# Servicing manual

How the lending core computes a loan's schedule, splits money between its parts, ages arrears and closes loans.
Every value in a loan's answer (`api-reference.md` section 7) follows from these rules, the loan's terms, its
recorded transactions, the tenant's calendar and the business date.

## 1. Time

- Each tenant has a **business date**, moved forward by `PUT /business-date`. Every day before it is **closed**;
  the business date itself is open. A loan's answers are always as of its tenant's business date.
- Transactions carry an **effective date**, which may be earlier than the business date (a backdated posting) but
  never later. A loan's state is the result of its whole history (section 8), so a backdated posting or a reversal
  changes everything after its date, exactly as if the history had always been that way.
- Some things happen at the **end of a closed day**: interest and fees of a period are fixed (section 6) and overdue
  penalties are charged (section 7). They happen for every closed day, whether or not anyone read the loan that day,
  and they are re-derived whenever the history changes.

## 2. Arithmetic and rounding

All amounts are computed exactly (as fractions, never in floating point) and rounded only where this manual says.
**Rounding** to a step goes to the nearest multiple of the step, and a value exactly halfway between two multiples
goes to the even multiple, the one that is an even number of steps. With the step `0.01`, `10.125` becomes `10.12`
and `10.135` becomes `10.14`; with the step `0.05`, `10.125` (202.5 steps) becomes `10.10` and `10.175` (203.5
steps) becomes `10.20`; with the step `10` and no digits, `125` becomes `120` and `135` becomes `140`. "Rounded"
below means rounded this way to the currency's smallest unit (`1` with no digits, `0.01` with two, `0.001` with
three), unless another step is named.

Rates are annual percentages. A period's interest on a balance `B` at annual rate `r` over a year fraction `f`
(section 5) is `B × r / 100 × f`, computed exactly, then rounded once.

## 3. The calendar

A tenant has a set of **working days** of the week, a **non-working-day rule**, and **holidays** (inclusive date
ranges). A day is a *business day* when its weekday is a working day and it is in no holiday.

A due date is adjusted from its nominal date `n`:
1. If `n` falls in a holiday, it moves to the first business day after that holiday's last day.
2. Otherwise, if `n`'s weekday is not a working day: under `NEXT_WORKING_DAY` it moves to the next business day,
   under `PREVIOUS_WORKING_DAY` to the closest earlier business day, and under `SAME_DAY` it stays.
3. Otherwise it stays.

Holidays can only be created for future dates, so they move only due dates that have not passed. Adjusting changes
only the due date: interest is always computed between nominal dates. A disbursement must fall on a business day.

## 4. Installment dates

A loan has `N` installments. Their nominal end dates come from the **anchor**: the first repayment date when the
application gave one, otherwise the disbursement date.
- Without a first repayment date, installment `k` ends `k` periods after the disbursement date.
- With one, installment `k` ends `k − 1` periods after the first repayment date.

A period is `repaymentEvery` days, weeks or months. Adding months keeps the anchor's day of the month, or uses the
month's last day when the month is shorter: from 31 January, one month is 28 or 29 February and two months is
31 March.

Installment `k`'s **period** runs from the day after its **nominal start** (the nominal end of installment `k − 1`;
the disbursement date for the first) up to and including its **nominal end**. Its **due date** is its nominal end
adjusted by the calendar. Until disbursement the expected disbursement date stands in for the disbursement date.
On a loan disbursed in tranches (section 6.5) the first disbursement's date is the disbursement date.

## 5. Year fractions and rates

The year fraction `f` of a period from nominal start `s` to nominal end `e` depends on the product's `dayCount`:
- `ACTUAL_365`: days from `s` to `e`, divided by 365.
- `ACTUAL_360`: days from `s` to `e`, divided by 360.
- `THIRTY_360`: with `s = Y1-M1-D1` and `e = Y2-M2-D2`, first replace `D1` by 30 when it is 31, then replace `D2` by
  30 when it is 31 and `D1` is now 30; then `f = (360 × (Y2 − Y1) + 30 × (M2 − M1) + (D2 − D1)) / 360`.
- `ACTUAL_ACTUAL`: each day after `s` up to and including `e` counts `1/366` if it lies in a leap year and `1/365`
  otherwise; `f` is the sum.

A **single day** of a period counts `1/365` under `ACTUAL_365`, `1/360` under `ACTUAL_360`, `1/366` or `1/365` by its
own year under `ACTUAL_ACTUAL`, and under `THIRTY_360` the period's `f` divided by the number of days in the period.
The days of a period always add up to its `f`.

The **rate in force** for installment `k`, `r_k`, is the application's `interestRate`, replaced from each rate step's
`fromInstallment` on by that step's rate, unless a reschedule changed it (section 12). The **period rate** of
installment `k` is `q_k = r_k / 100 × f_k`.

## 6. Principal and interest of each installment

### 6.1 The level installment and the principal schedule

The principal of every installment is fixed at the first disbursement, and changed only by a later tranche (6.5) or
a reschedule (section 12). With principal `P` (the first disbursement's amount, or before disbursement the approved
principal, or before approval the applied one), `N` installments, period rates `q_1 … q_N` and `g` grace installments
(`principalGrace`):

1. The **level installment** `A*` is the amount that, paid at the end of each of installments `g + 1 … N` while
   installments `1 … g` pay only their interest, repays `P` exactly at the period rates:
   `A* = P × Π(1 + q_k) / Σ_j Π_{k > j}(1 + q_k)`, where the product and the sum run over the amortizing
   installments `k, j = g + 1 … N` and an empty product is 1. With every period rate zero, `A* = P / (N − g)`.
2. `A*` is rounded to a multiple of the product's **step**: `inMultiplesOf` units of the currency's smallest unit
   (with two digits and `inMultiplesOf` 5, the step is `0.05`). Call it `A`.
3. Starting from `B = P`, for `k = 1 … N` in turn: the scheduled interest is `I_k = B × q_k`, rounded; the principal
   of installment `k` is zero for a grace installment, `B` for the last installment, and otherwise `A − I_k` held
   between zero and `B`; then `B` falls by that principal.

### 6.2 Interest

A product computes interest in one of three ways: without recalculation, with recalculation at the start of each
period (`interestRecalculation` true, `recalculationBasis` `PERIOD_START`), or with recalculation on the daily
balance (`recalculationBasis` `DAILY_BALANCE`).

An installment's period has **started** once its nominal start date is closed. Its fees, and its interest unless
interest is recalculated on the daily balance, are **fixed** at the end of that day; until then they are a
projection.

- **Without recalculation**, the interest of installment `k` is its scheduled interest `I_k` (6.1, or 6.5 after a
  tranche).
- **With recalculation at the start of each period**, the interest of a started installment is its period rate
  applied to the loan's **principal outstanding at the end of its nominal start date** (after every transaction
  dated that day or earlier), rounded. It does not change afterwards unless the history before that day changes.
  Principal paid late keeps earning interest in later periods; principal paid early stops earning it.
- **With recalculation on the daily balance**, each day of a period earns its single-day share of a year (section
  5) at the rate in force for that period, on the loan's principal outstanding at the end of the day before.
  Interest a day earns belongs to the installment whose period holds the day. The interest **accrued** by an
  installment at a point in the history is the exact sum of what its days up to and including that point's date
  have earned, rounded once; what an installment owes in interest at a point is its accrued interest there. A
  repayment of principal therefore lowers the interest of the days after its date, in the same period and later
  ones. Days after the last installment's nominal end earn nothing.
- With either kind of recalculation, the interest of an installment that has not started is projected: its period
  rate applied to the unpaid principal of that installment and all later installments, rounded.

The principal of each installment never changes with recalculation; only interest does, so the last installment
absorbs the difference.

### 6.3 Installments that start with nothing left to repay

An installment whose period starts while the loan's principal outstanding is zero carries no fees (neither its
installment fee nor any specified-date charge belonging to it) and, unless interest is recalculated on the daily
balance, no interest. The same holds for the projection of an installment that has not started while the principal
outstanding is zero. On the daily balance, its interest is whatever its days earn.

### 6.4 After a charge-off

An installment whose nominal start date is on or after the charge-off date carries no interest. Without recalculation
or with recalculation at the start of each period, the installment whose period contains the charge-off date keeps
its full interest. On the daily balance, no day after the charge-off date earns interest, so that installment's
interest is what it had accrued by the end of the charge-off date. Installment fees and specified-date charges still
apply.

### 6.5 Tranches

A product's `maxTranches` is how many disbursements a loan on it may have. On a product that allows more than one,
an active loan can receive further disbursements (**tranches**) until its approved principal has been disbursed. A
tranche never changes the dates or the number of installments. At its place in the history:

1. Let `j` be the first installment whose nominal start date is on or after the tranche's date (the API refuses a
   tranche when there is none).
2. `R` is the principal still unpaid of installments `j … N` (each one's principal due minus what has been paid of
   it), plus the tranche's amount.
3. Installments `j … N` are amortized again as in 6.1 for `R` over those installments, at their period rates, with no
   grace. Each one's new principal due is what had already been paid of its principal plus its new principal; its
   scheduled interest is the new `I_k`, and its installment fee follows its new principal due.
4. The loan's principal outstanding rises by the tranche's amount. A tranche placed after the loan closed reopens it:
   its status is `ACTIVE` again and `closedOn` is `null` until it closes again.

Installments before `j` do not change. A backdated repayment placed before a tranche changes what had been paid of
those installments at the tranche's place, and so the principal the tranche leaves on each of them.

## 7. Fees and penalties

- **Installment fee** (the product's `INSTALLMENT` charge): each installment's fee is the flat amount, or the
  percentage of that installment's principal due, rounded.
- **Specified-date charges** (`POST /loans/{loan}/charges`): a fee or a penalty of a given amount belongs to the
  installment whose period contains its due date (the day after the nominal start up to and including the nominal
  end). It is added to that installment's `feeDue` or `penaltyDue` when the installment's interest and fees are fixed,
  so one dated in a period that has already started counts from that period's start.
- **Overdue penalty** (the product's `OVERDUE` charge with `graceDays` `G`): each installment is checked once, at the
  end of the closed day `G + 1` days after its due date. If the installment's unpaid principal plus unpaid interest
  is above zero at that moment (after that day's transactions), a penalty is added to its `penaltyDue`: the flat
  amount, or the percentage of that unpaid principal plus interest, rounded. An installment is never checked again,
  whatever happens later. No penalty is charged for a check day after a charge-off date, nor after a write-off.

## 8. The history

A loan's **history** is its transactions that are not reversed, ordered by effective date and, within a date, by the
order they were recorded. Its **place** in the history is a transaction's position in that order.

Every value the core shows must be what the history gives when it is lived through one day at a time, from the
disbursement date to the business date:
- each transaction finds the loan exactly as the transactions placed before it and the ends of the earlier closed
  days left it, and nothing placed after it;
- on the daily balance, a day's interest is earned before that day's transactions;
- the end of a closed day (fixing interest and fees, then the overdue penalty checks, sections 6 and 7) sees every
  transaction dated that day, and none dated later;
- the business date itself is open: nothing is fixed or charged at its end.

A transaction recorded later with an earlier date therefore changes everything placed after it, and a reversal
changes everything placed after the reversed transaction.

### 8.1 Categories on a date

For a transaction effective on date `D`, each installment is in one category:
- **PAST_DUE** when its due date is before `D`;
- **DUE** when its due date is on or after `D` and its nominal start date is before `D`;
- **IN_ADVANCE** when its nominal start date is on or after `D`.

Only principal can be paid in advance. An installment's interest and fees can be paid once its category is DUE or
PAST_DUE.

### 8.2 Allocating a repayment

The product's `allocationOrder` lists nine entries, each a category and a part (`PENALTY`, `FEE`, `INTEREST` or
`PRINCIPAL`). A repayment is spent entry by entry, in that order. Within an entry it pays the installments of that
category, oldest first, each up to what it still owes in that part, until the repayment is used up. For
`IN_ADVANCE_PRINCIPAL` under `futureInstallmentRule` `LAST`, the installments are taken newest first instead.

What an installment **owes** in a part is its due minus what was paid, and for interest also minus what was waived,
and minus what was written off; on the daily balance its interest due here is what it has accrued (6.2). The
portions of a repayment are what it paid in each part. Whatever is left after all nine entries is its
**overpayment**, which raises the loan's `overpaid`.

The amount **collectible** on a date `D` (at a place in the history) is everything owed by PAST_DUE and DUE
installments plus the principal owed by IN_ADVANCE installments. On a product that does not allow overpayment, a
repayment above the amount collectible at its place in the history is refused (`api-reference.md`, transactions,
rules 5 and 6).

### 8.3 Waiving interest

A `WAIVE_INTEREST` transaction waives interest owed by PAST_DUE and DUE installments, oldest first. The interest
**waivable** at its place is the sum of that interest. Its portions are its amount, all as interest.

### 8.4 Values of each transaction

- A `DISBURSEMENT`'s amount and principal portion are the disbursed amount, a tranche's included.
- `principalOutstandingAfter` is the loan's principal outstanding just after the transaction in the history.
- A `CHARGE_OFF` records, at its place, the principal owed by every installment, the interest and fees owed by
  installments started before its date, and the penalties owed by every installment, as its portions; its amount is
  their sum. It moves no money.
- A `WRITE_OFF` writes off everything owed (section 9); its portions and amount are what it wrote off.

## 9. Charge-off and write-off

- A **charge-off** marks the loan as charged off from its date: interest stops (6.4), overdue penalties stop
  (section 7), the loan's status stays `ACTIVE`, and repayments dated on or after the charge-off date are still
  accepted. `chargedOffOn` is its date.
- A **write-off** closes the loan. At its place in the history every installment whose period has not started gets
  zero interest and has its installment fee and its specified-date fees and penalties fixed (unless 6.3 cancels
  them); on the daily balance a started installment keeps what it has accrued, and no later day earns interest. Then
  every amount still owed, in every part of every installment, is written off and shown in the installment's
  `writtenOff`. The loan becomes `WRITTEN_OFF` with `writtenOffOn` and `closedOn` equal to its date.

## 10. Status

- `SUBMITTED` after the application, `APPROVED` after approval, `ACTIVE` from the first disbursement.
- A loan is **closed** at the first repayment or waiver after which its principal outstanding is zero and every
  installment that has started by that transaction's date owes nothing. It becomes `CLOSED`, or `OVERPAID` when its
  `overpaid` is above zero, and `closedOn` is that transaction's date. A later repayment in the history (possible
  only on a product that allows overpayment) adds to `overpaid` and makes the status `OVERPAID`; `closedOn` stays.
- `WRITTEN_OFF` after a write-off.
- Reversing a transaction can reopen a closed loan, and so can a tranche placed after it closed (6.5): the status is
  always that of the current history.

## 11. Reversal

A reversed transaction leaves the history, and the loan is recomputed without it. The reversed transaction stays in
the loan's `transactions` list with `reversed` `true`, and keeps forever the values it showed just before it was
reversed.

## 12. Reschedule

A reschedule from installment `k` replaces installments `k` onwards:
- The principal to repay is the sum of the principal due of installments `k … N` under the current terms.
- The number of installments becomes `N + extraTerms`; the new ones continue the same date sequence (section 4).
- Installments from `k` on use the new rate when one is given, otherwise the rate in force for installment `k`; rate
  steps after `k` no longer apply.
- The level installment and the principal of installments `k` onwards are computed as in 6.1 for that principal
  over those installments, with no grace, and so is their scheduled interest.
- Installment fees follow the new principal. Specified-date charges belong to installments by their dates again.

Earlier installments do not change. Several reschedules apply in the order they were accepted, each to the terms the
previous ones left. A loan that has received a tranche after its first disbursement cannot be rescheduled, and a
rescheduled loan takes no further tranche (`api-reference.md`).

## 13. Installment and summary values

For each installment: `principalDue`, `interestDue`, `feeDue` (installment fee plus its specified-date fees),
`penaltyDue` (overdue penalty plus its specified-date penalties), the paid amounts per part, `interestWaived`,
`writtenOff` (the sum over all parts), and `outstanding`, which is everything due minus everything paid, waived and
written off. `complete` is `true` when `outstanding` is zero (after disbursement); `completedOn` is then the effective
date of the latest transaction that paid, waived or wrote off any amount of it, and `null` otherwise.

`interestDue` is the fixed interest of a started installment and the projection (6.2) of one that has not started.
On the daily balance, an installment whose period is running on the business date (started, its nominal end after
the business date) shows what it has accrued through the business date plus, while the loan is not charged off or
written off, the rest of its days at the principal outstanding at the end of the business date and the rate in force,
the sum rounded once; one whose period has ended shows what it accrued.

The summary adds up the installments: `principalDisbursed` (every disbursement in the history); `principalPaid`,
`principalOutstanding`; `interestCharged` (the sum of `interestDue`), `interestPaid`, `interestWaived`,
`interestOutstanding` (the sum of `interestDue` minus interest paid, waived and written off); `feeCharged`,
`feePaid`, `feeOutstanding`; `penaltyCharged`, `penaltyPaid`, `penaltyOutstanding`; `writtenOff`;
`totalOutstanding` (the sum of `outstanding`); `totalOverdue` (the sum of `outstanding` over installments whose due
date is before the business date); `payoffAmount`, the amount collectible on the business date (section 8.2, with
interest as owed there, not as projected) while the loan is `ACTIVE`, otherwise zero; and `overpaid`.

## 14. Delinquency

Delinquency is worked out for each day `d` after the disbursement date up to the business date, from what is owed
after that day's transactions (penalties and fixed interest of earlier days included; on the daily balance, interest
accrued through `d`):
- The **overdue installments** are those whose due date is before `d` and that still owe something.
- If there are none, or what they owe adds up to no more than the product's `arrearsTolerance`, the loan is not
  overdue on `d`.
- Otherwise its **days overdue** is the number of days from the earliest due date among them to `d`, and
  `overdueSince` is that due date.
- Its **range** is the product's delinquency range whose `minDays` to `maxDays` contains the days overdue (no upper
  bound when `maxDays` is `null`), or none.

The loan's `delinquency` shows `daysOverdue`, `overdueSince` and `range` for the business date, and `history` lists
each stretch of consecutive days spent in the same range: `addedOn` is its first day and `liftedOn` the first day
after it (or `null` when it lasts to the business date). Moving straight from one range to another lifts the first
and adds the second on the same day. Days with no range end a stretch. Like everything else, the history is that of
the current transactions, so a backdated payment can rewrite it.
