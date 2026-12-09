# Card origination decision model: model document, 2019 (surviving pages)

Prepared by the decision-engine vendor's implementation consultants for the credit union's
credit-card programme, version 1.0, approved by the credit committee in October 2019. The model
has run unchanged since then.

The credit union's copy of this document survives only in part. The surviving pages are
reproduced below as sections M1 to M5. The list of missing pages is at the end.

---

## M1. Attribute index

The engine computes the 64 attributes below from the bureau file and the application. This index
gives each attribute's code, its one-line description and its type. The full specification of
each attribute (which trades and records it counts, and how) was on the missing pages.

Types: **count** (a whole number of trades, records or months), **months** (a whole number of
months), **percent** (a whole percent, see C2), **dollars** (whole dollars), **flag** (0 or 1),
**level** (a whole-number payment-status level, higher is worse).

| Code | Description | Type |
|---|---|---|
| AT01 | Number of trades | count |
| AT02 | Number of open trades | count |
| AT03 | Number of trades opened in the last 6 months | count |
| AT04 | Number of trades opened in the last 12 months | count |
| AT05 | Months since the oldest trade was opened | months |
| AT06 | Months since the most recent trade was opened | months |
| AT07 | Average age of open trades | months |
| AT08 | Number of satisfactory trades | count |
| AT09 | Percent of trades never delinquent | percent |
| AT10 | Number of open installment trades | count |
| AT11 | Number of open mortgage trades | count |
| AT12 | Number of closed trades | count |
| BC01 | Number of open bank cards | count |
| BC02 | Number of bank cards opened in the last 24 months | count |
| BC03 | Total balance of open bank cards | dollars |
| BC04 | Total credit limit of open bank cards | dollars |
| BC05 | Utilisation of open bank cards | percent |
| BC06 | Highest utilisation of an open bank card | percent |
| BC07 | Number of open bank cards over 75% utilisation | count |
| BC08 | Months since the most recent bank card was opened | months |
| BC09 | Number of open bank cards with a balance | count |
| BC10 | Average balance of open bank cards with a balance | dollars |
| RV01 | Number of open revolving trades | count |
| RV02 | Total balance of open revolving trades | dollars |
| RV03 | Utilisation of open revolving trades | percent |
| RV04 | Number of open revolving trades with a balance | count |
| RV05 | Number of open retail trades | count |
| RV06 | Number of open revolving trades at 50% utilisation or more | count |
| IN01 | Total balance of open installment trades | dollars |
| IN02 | Percent of the original amount still owed on open installment trades | percent |
| IN03 | Total scheduled monthly payment of open trades | dollars |
| IN04 | Number of open auto trades | count |
| IN05 | Number of open student-loan trades | count |
| IN06 | Months since the most recent installment trade was opened | months |
| DL01 | Number of trades currently 30 or more days past due | count |
| DL02 | Number of trades 30 or more days past due in the last 12 months | count |
| DL03 | Number of trades 60 or more days past due in the last 24 months | count |
| DL04 | Number of trades ever 90 or more days past due | count |
| DL05 | Months since the most recent month 30 or more days past due | months |
| DL06 | Months since the most recent month 90 or more days past due or derogatory | months |
| DL07 | Worst payment status in the last 24 months | level |
| DL08 | Total amount past due | dollars |
| DL09 | Number of trades with a major derogatory event | count |
| DL10 | Number of months 30 days past due in the last 24 months | count |
| DL11 | Percent of open trades currently satisfactory | percent |
| CO01 | Number of collections | count |
| CO02 | Number of collections in the last 24 months | count |
| CO03 | Total unpaid collection balance | dollars |
| CO04 | Months since the most recent collection | months |
| PR01 | Number of bankruptcies | count |
| PR02 | Months since the most recent bankruptcy | months |
| PR03 | Bankruptcy in the last 24 months | flag |
| IQ01 | Number of inquiries in the last 6 months | count |
| IQ02 | Number of inquiries in the last 12 months | count |
| IQ03 | Months since the most recent inquiry | months |
| IQ04 | Number of bank-card inquiries in the last 12 months | count |
| FL01 | Disputed trade on file | flag |
| FL02 | Identity alert on file | flag |
| FL03 | Only authorised-user trades on file | flag |
| TR01 | Number of trades reported in the last 6 months | count |
| TR02 | Total balance of open trades | dollars |
| TR03 | Total credit limits and loan amounts of open trades | dollars |
| TR04 | Scheduled monthly payments as a percent of monthly income | percent |
| TR05 | Number of open trades with a balance | count |

---

## M2. Segments and the unscorable rule

Each scorable application is assigned to one of six segments, each with its own scorecard. The
segments are checked in the order below, and the first whose criteria the application meets
applies. The last segment takes every application the others do not. The segment criteria were
on the missing pages.

1. Recent serious delinquency
2. Earlier delinquency
3. Thin file
4. Young file
5. Revolving user
6. Established

**Unscorable rule (credit policy, stated in full).** A bureau file is unscorable when, leaving out
trades whose ECOA code is T (terminated), it has no trade opened at least 6 months before the
pull date, or no trade reported in the last 6 months. Every other trade counts towards both
conditions, whatever its ECOA code. "Opened at least 6 months before" means an age of 6 months
or more, and "in the last 6 months" is read as in C1.

---

## M3. Conventions

**C1. Dates.** The pull date of the bureau file is the reference date for every window and every
age, never the application date.
- "In the last N months" means on or after the date N calendar months before the pull date. That
  date keeps the pull date's day, clamped to the end of its month: one month before 31 March is
  28 February (29 February in a leap year).
- The age of a date in months is the largest whole number N for which the date is on or before
  the date N months before the pull date. A trade opened exactly 12 months before the pull date
  is 12 months old, and was opened in the last 12 months; one opened the day before is also 12
  months old, and was not.
- Payment-profile position 1 is the calendar month of the trade's date reported, position 2 the
  month before, and so on to position 24. A profile month lies in the last N months when its
  calendar month is not earlier than the calendar month of the date N months before the pull date.
  The months since a profile month are the calendar months from it to the pull date's month.

**C2. Utilisation and percentages.**
- A trade's utilisation is its balance divided by its credit limit. When the credit limit is 0 or
  missing, the highest credit is used instead. When both are 0 or missing, the trade is left out
  of every utilisation attribute.
- Every percentage is computed exactly in whole-number arithmetic and rounded half up to a whole
  percent (2.5% becomes 3%). A comparison with a percentage, such as "over 75%" or a bin edge,
  uses the rounded whole percent.

**C3. Score.** Points are whole numbers. Each attribute of the applied segment's scorecard falls
in exactly one of its bins, and an attribute with no value falls in a bin of its own. The score is
the segment's constant plus the points of every attribute of its scorecard, limited to the range
300 to 850.

**C4. Reasons.**
- Each attribute of the applied scorecard is ranked by how many points it falls short of that
  attribute's maximum points (the highest points of any of its bins), largest shortfall first.
- Equal shortfalls follow the order of the reason table (M4).
- An attribute at its maximum gives no reason.
- Several attributes share a reason code. A code appears once, at its first rank.
- At most four codes are returned. Fewer are returned when fewer attributes fall short.
- On a policy decline the policy code comes first and up to three scorecard reasons follow. An
  unscorable file gets its single code, U1, unless a policy rule declines it, in which case the
  policy code is its only reason.

**C5. Decision.**
- The policy rules (M5) are checked first. When one or more apply, the application is declined,
  and the first of them in M5's order gives the policy code.
- Then the unscorable rule (M2): an unscorable file is declined, with no score.
- Otherwise the segment's scorecard gives the score. Each segment has an approve cut-off and a
  lower refer cut-off: a score at or above the approve cut-off approves, a score at or above the
  refer cut-off refers, and a lower score declines. The cut-offs were on the missing pages.
- A policy decline of a scorable file reports its score. A policy decline of an unscorable file
  has no score.

**C6. Line.**
- Refers and declines get a line of 0.
- An approval's line starts from a table of score bands by stated-annual-income bands.
- It is capped by the payment headroom. The monthly income is the stated annual income divided by
  12, rounded down to the dollar. The headroom is the monthly income times the headroom ratio,
  rounded down to the dollar, less the total scheduled monthly payment of open trades (IN03). A
  card line's minimum payment is 4% of the line, so the cap is 25 times the headroom, and 0 when
  the headroom is 0 or less.
- The line is the lower of the table's line and the cap, rounded down to a multiple of $100.
- An approval whose line comes out below $500 becomes a refer, with a line of 0.
- The score bands, the income bands, the table and the headroom ratio were on the missing pages.

---

## M4. Reason table

Codes in priority order. The first 32 are scorecard reasons, with the attributes each one
covers. The policy codes and U1 follow.

| Code | Statement | Attributes |
|---|---|---|
| 01 | Serious delinquency | DL06, DL04 |
| 02 | Account charged off, repossessed, foreclosed or placed for collection | DL09 |
| 03 | Number of accounts currently past due | DL01 |
| 04 | Amount past due on accounts | DL08 |
| 05 | Collection account on file | CO01, CO02, CO03, CO04 |
| 06 | Bankruptcy on file | PR01, PR02, PR03 |
| 07 | Proportion of balances to credit limits on bank card accounts is too high | BC05, BC06, BC07 |
| 08 | Proportion of balances to credit limits on revolving accounts is too high | RV03, RV06 |
| 09 | Level of delinquency on accounts | DL07, DL03 |
| 10 | Time since delinquency is too recent or unknown | DL05 |
| 11 | Number of accounts with recent late payments | DL02, DL10 |
| 12 | Number of recent inquiries | IQ01, IQ02, IQ04 |
| 13 | Length of time accounts have been established | AT05, AT07 |
| 14 | Too few accounts paid as agreed | DL11, AT08, AT09 |
| 15 | Number of accounts with balances | TR05, RV04, BC09 |
| 16 | Amount owed on revolving accounts is too high | RV02, BC03, BC10 |
| 17 | Too many accounts recently opened | AT03, AT04, BC02 |
| 18 | Time since most recent account opening is too short | AT06, BC08, IN06 |
| 19 | Limited credit experience | AT01, TR01, RV01 |
| 20 | Amount owed on accounts is too high | TR02, IN01 |
| 21 | Proportion of loan balances to loan amounts is too high | IN02 |
| 22 | Payments are high relative to income | TR04, IN03 |
| 23 | Lack of bank card account information | BC01, BC04 |
| 24 | Time since most recent inquiry is too short | IQ03 |
| 25 | Lack of installment loan information | AT10, IN04, IN05 |
| 26 | Number of retail accounts | RV05 |
| 27 | Lack of mortgage loan information | AT11 |
| 28 | Too few active accounts | AT02 |
| 29 | Number of closed accounts | AT12 |
| 30 | Credit history consists of authorised-user accounts | FL03 |
| 31 | Credit available on accounts is too low | TR03 |
| 32 | Disputed or unverified file information | FL01, FL02 |
| K1 | Bankruptcy filed in the last 24 months | policy rule 1 |
| K2 | Two or more accounts currently past due | policy rule 2 |
| K3 | Total amount past due is too high | policy rule 3 |
| K4 | Unpaid collection balance is too high | policy rule 4 |
| K5 | Payments are too high relative to income | policy rule 5 |
| K6 | Identity alert on the credit file | policy rule 6 |
| K7 | Stated income is below the programme minimum | policy rule 7 |
| U1 | Insufficient credit history | unscorable rule |

---

## M5. Policy rules

Checked in this order, before the unscorable rule. Each declines the application with its code.

| Order | Rule | Code |
|---|---|---|
| 1 | PR03 (bankruptcy in the last 24 months) is 1 | K1 |
| 2 | DL01 (trades currently 30 or more days past due) is 2 or more | K2 |
| 3 | DL08 (total amount past due) is $2,500 or more | K3 |
| 4 | CO03 (total unpaid collection balance) is $1,000 or more | K4 |
| 5 | TR04 (scheduled monthly payments as a percent of monthly income) is 65% or more; TR04 has no value when the monthly income is 0 | K5 |
| 6 | FL02 (identity alert on file) is 1 | K6 |
| 7 | The stated annual income is below the programme minimum of $10,000 | K7 |

---

## Missing pages

The following pages are lost, and no other copy is held by the credit union:
- pages 5-8: the attribute specifications behind M1;
- pages 12-16: the segment criteria, the six scorecards (attributes, bins and points) and the
  segment constants;
- page 20: the approve and refer cut-offs of each segment;
- pages 21-22: the line table, its score and income bands, and the headroom ratio.
