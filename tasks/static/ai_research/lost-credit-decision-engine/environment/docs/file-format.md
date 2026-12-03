# Application and bureau-file format

Every application is one JSON object: the application header and the bureau file pulled for it.
The same objects appear in the decision log, in the archive, and on the engine's input. The
bureau file is the credit union's own JSON rendering of the bureau's report. Its codes follow
Metro 2 usage, but it is not the packed Metro 2 record.

All dates are `YYYY-MM-DD` strings. All amounts are whole US dollars. A field shown as "or
null" may be `null`; every other field is always present.

## Application header

| Field | Type | Meaning |
|---|---|---|
| `application_id` | string | The application number, unique |
| `application_date` | date | The day the application was submitted |
| `pull_date` | date | The day the bureau file was pulled |
| `annual_income` | integer | The stated annual income, in dollars (0 or more) |
| `product` | string | The card applied for: `classic`, `rewards` or `student` |
| `bureau` | object | The bureau file, below |

`application_date` and `product` are recorded for information. The 2019 configuration dates
every window and age from the pull date (C1 of the model document) and decides every product
alike.

## Bureau file

| Field | Type | Meaning |
|---|---|---|
| `trades` | list | The tradelines (credit accounts), in no particular order |
| `inquiries` | list | Inquiries of the last 24 months, by date |
| `collections` | list | Collection accounts reported by collection agencies |
| `bankruptcies` | list | Bankruptcy filings |
| `alerts` | list of strings | File alerts (table F) |

### Trade

| Field | Type | Meaning |
|---|---|---|
| `creditor_type` | string | The kind of creditor (table A) |
| `portfolio_type` | string | The portfolio type (table B) |
| `account_type` | string | The account type (table C) |
| `ecoa` | string | The applicant's association with the account (table D) |
| `date_opened` | date | When the account was opened |
| `date_reported` | date | The date of the account information: the status, balance and amounts below are as of this date |
| `date_closed` | date or null | When the account was closed, when the creditor reports it |
| `date_first_delinquency` | date or null | The start of the delinquency that led to the current derogatory or past-due state |
| `date_last_payment` | date or null | The last payment received |
| `credit_limit` | integer or null | The credit limit of a revolving account or line |
| `highest_credit` | integer or null | The original loan amount, or the highest balance ever owed on a revolving account |
| `balance` | integer | The current balance |
| `amount_past_due` | integer | The amount past due |
| `scheduled_payment` | integer | The scheduled monthly payment as the creditor reports it |
| `terms` | string | The number of monthly payments, or `REV` for revolving, line-of-credit and open accounts |
| `account_status` | string | The account status (table E) |
| `payment_rating` | string or null | The status the account was in when it was closed or paid (table G) |
| `payment_profile` | string | 24 characters, one per month, most recent month first (table H) |
| `compliance_condition` | string or null | The compliance condition (table I) |
| `special_comment` | string or null | The special comment (table J) |

### Inquiry

| Field | Type | Meaning |
|---|---|---|
| `date` | date | The day the creditor pulled the file |
| `subscriber_type` | string | The kind of creditor that pulled it (table A, plus `UT`, a utility) |

### Collection

| Field | Type | Meaning |
|---|---|---|
| `original_creditor_class` | string | `medical`, `telecom`, `utility`, `financial` or `other` |
| `original_amount` | integer | The amount assigned for collection |
| `balance` | integer | The balance still owed |
| `status` | string | `unpaid`, `paid` (in full) or `settled` (for less than the full amount) |
| `date_first_delinquency` | date | The start of the delinquency on the original account |
| `date_assigned` | date | When the account was placed with the collection agency |
| `date_reported` | date | The date of the collection information |

### Bankruptcy

| Field | Type | Meaning |
|---|---|---|
| `chapter` | integer | 7 or 13 |
| `filed` | date | The filing date |
| `discharged` | date or null | The discharge date |
| `dismissed` | date or null | The dismissal date |

## Code tables

**A. Creditor type**

| Code | Creditor |
|---|---|
| BC | Bank |
| CU | Credit union |
| RT | Retailer |
| AU | Auto finance company |
| SL | Student lender |
| FN | Consumer finance company |
| MT | Mortgage lender |

**B. Portfolio type**

| Code | Portfolio |
|---|---|
| R | Revolving |
| I | Installment |
| M | Mortgage |
| C | Line of credit |
| O | Open account (balance due in full every month) |

**C. Account type**

| Code | Account |
|---|---|
| 00 | Auto loan |
| 01 | Unsecured loan |
| 07 | Charge account |
| 12 | Education loan |
| 15 | Line of credit |
| 18 | Credit card |
| 26 | Conventional real estate mortgage |
| 3A | Auto lease |
| 89 | Home equity line of credit |

**D. ECOA code**

| Code | Association |
|---|---|
| 1 | Individual account |
| 2 | Joint contractual liability |
| 3 | Authorised user |
| 5 | Co-maker |
| 7 | Maker |
| T | Association with the account terminated |

**E. Account status**

| Code | Status |
|---|---|
| 11 | Current |
| 13 | Paid or closed, zero balance |
| 61 | Paid in full, was a voluntary surrender |
| 62 | Paid in full, was a collection account |
| 63 | Paid in full, was a repossession |
| 64 | Paid in full, was a charge-off |
| 71 | 30-59 days past due |
| 78 | 60-89 days past due |
| 80 | 90-119 days past due |
| 82 | 120-149 days past due |
| 83 | 150-179 days past due |
| 84 | 180 days or more past due |
| 93 | Assigned to internal or external collections |
| 94 | Foreclosure completed |
| 95 | Voluntary surrender |
| 96 | Merchandise repossessed |
| 97 | Unpaid balance reported as a loss (charge-off) |

**F. File alerts**

| Code | Alert |
|---|---|
| fraud_initial | Initial fraud alert placed by the consumer |
| fraud_extended | Extended fraud alert placed by the consumer |
| active_duty | Active-duty military alert |
| consumer_statement | The consumer has added a statement to the file |

**G. Payment rating**

| Code | Rating |
|---|---|
| 0 | Current |
| 1 | 30-59 days past due |
| 2 | 60-89 days past due |
| 3 | 90-119 days past due |
| 4 | 120-149 days past due |
| 5 | 150-179 days past due |
| 6 | 180 days or more past due |
| G | Collection |
| J | Voluntary surrender |
| K | Repossession |
| L | Charge-off |

**H. Payment profile characters**

| Character | Month |
|---|---|
| 0 | Current |
| 1 | 30-59 days past due |
| 2 | 60-89 days past due |
| 3 | 90-119 days past due |
| 4 | 120-149 days past due |
| 5 | 150-179 days past due |
| 6 | 180 days or more past due |
| B | No history before this month (the account was not yet open) |
| D | No history reported for this month |
| E | Zero balance and current |
| G | Collection |
| H | Foreclosure |
| J | Voluntary surrender |
| K | Repossession |
| L | Charge-off |

**I. Compliance condition**

| Code | Condition |
|---|---|
| XA | Account closed at the consumer's request |
| XB | Account information disputed by the consumer; the creditor is investigating |
| XC | The creditor has completed its investigation; the consumer disagrees |
| XH | Account previously in dispute; the dispute is now resolved |

**J. Special comment**

| Code | Comment |
|---|---|
| AU | Account paid in full for less than the full balance |
| B | Payments managed by a financial counselling programme |
| CP | Account in forbearance |
| M | Account closed at the credit grantor's request |

## Consistency rules

Every file obeys these rules.
1. Every date is on or before the pull date, except the application date, which is on the pull
   date or up to 30 days after it.
2. For each trade: `date_opened` is on or before `date_reported`, and each of `date_closed`,
   `date_first_delinquency` and `date_last_payment`, when present, lies between them.
3. The payment profile has exactly 24 characters. Its first character is the calendar month of
   `date_reported`. Every position for a month before the month of `date_opened` is B.
4. `payment_rating` is present only on trades with a status of 13, 61, 62, 63, 64, 93 or 97.
5. The account status describes the account as of `date_reported`. A closed or paid status may
   be reported with or without a `date_closed`, and a charged-off or collection account may
   carry a `date_closed`.
6. `credit_limit` is null or 0 on installment, mortgage and open accounts, and on some revolving
   accounts. `terms` is `REV` exactly for portfolio types R, C and O.
7. For each collection: `date_first_delinquency` ≤ `date_assigned` ≤ `date_reported`; the
   balance is 0 unless the status is `unpaid`.
8. For each bankruptcy: at most one of `discharged` and `dismissed` is present, and it falls
   between the filing date and the pull date.
9. A file holds between 1 and 80 trades.
