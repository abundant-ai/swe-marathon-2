# Console requests, answers and the graph export

The staff console sends requests as JSON lines, `{"id", "kind", "args"}`. The service answers each
with one JSON line:

```
{"id": "<the request's id>", "value": <answer or null>, "evidence": ["<record id>", ...], "abstain": false}
```

Terms used below are those of `RECORDS.md` and its rulings. A customer is always reported by its
key (2.3). A `crm_id` in a request stands for the customer of that record (a merged-away id for the
record it was merged into, 2.4). Lists are sorted ascending and hold no duplicates; an object maps
each key to its value, with `null` where there is none; money is pounds with exactly two decimals
(`"1250.00"`); days are `YYYY-MM-DD`; times are `YYYY-MM-DDTHH:MM:SSZ`.

## When to abstain

Set `"abstain": true` and `"value": null` when the records on file do not establish an answer: the
id in the request names nothing on file (it never existed, or it was deleted), a name names no
single customer on that day, a ticket belongs to nobody, a contract is not active on the day asked,
or the day or time is
before the facts start (before a service had an owner, or a time the rota does not cover). Our
staff act on these answers: a wrong answer costs us as much as a right one saves, and an
abstention costs nothing and saves nothing. An empty list, a zero count or `false` is an answer,
not an abstention.

## Evidence

`evidence` lists the ids of the records the answer rests on, at most five of them, each on file
when the request is answered. For each kind below, "cite" says which. Where that would be more
than five records, cite the first five ids in sorted order. Kinds marked "no evidence" take an
empty list. For any kind, evidence that would name a merged-away record names the record it was
merged into (the one it stands for now, 2.4).

## Kinds

| kind | args | value | cite |
| --- | --- | --- | --- |
| `customer` | `name`, `on` (day) | the key of the customer the name names on that day | the record that carries the name: a CRM record, a name-history or trading-name record, the chat thread whose bot line set the codename; for a name kept from a merged-away record, the record it was merged into |
| `ticket_customer` | `ticket` | the key of the customer the ticket belongs to (RECORDS 6) | the ticket, and what decided it: the contact, a CRM record with that web site, or the record that carries the typed name (as for `customer`) |
| `contracts` | `crm_id`, `on` | the contract numbers of the customer's contracts active on that day | each contract |
| `tier` | `contract`, `on` | the SLA tier in force that day, when the contract is active that day | the contract, and the amendment that set that tier, if one did |
| `monthly_fees` | `crm_id`, `on` | the sum of the monthly fees in force that day over the customer's contracts active that day | each contract |
| `owner` | `service`, `on` | the `team_id` owning the service that day | the service id (for the catalogue's owner) or the memo that set the owner |
| `on_call` | `service`, `at` (time) | the `employee_id` on call for the service at that time | the service id or memo that decided the owner, and the rota row |
| `incident_customers` | `incident` | the keys of the customers the incident affected | the incident |
| `customer_incidents` | `crm_id`, `from`, `to`, `severity` | the ids of incidents that affected the customer, started on a day from `from` to `to`, with that severity | each incident |
| `ticket_count` | `crm_id`, `from`, `to`, `priority` | how many of the customer's tickets were opened on a day from `from` to `to` with that priority (Tracewell `sevN` is `PN`) | no evidence |
| `gold_breach` | `from`, `to` | the keys of customers with at least two P1 tickets opened from `from` to `to` such that, on the day each was opened, the customer had an active contract whose tier that day was `Gold` and whose services that day included the ticket's service | no evidence |
| `same_customer` | `crm_a`, `crm_b` | whether the two records belong to one customer | no evidence |
| `ticket_escalation` | `ticket` | an object for the ticket's customer at the time it was opened: `customer` (its key), `contract` and `tier` (the contract covering the ticket's service on the day opened, and that contract's tier that day: among the customer's contracts active that day whose services that day include it, the one with the best tier, `Gold` before `Silver` before `Bronze`, then the smallest contract number; both `null` when none covers it), `team` (the team owning the service that day, `null` before it had an owner) and `on_call` (the engineer on call for the service at the time opened, `null` when the rota covers nobody); abstain when the ticket belongs to nobody | no evidence |
| `customer_services` | `name`, `on` | an object mapping each service covered that day by the active contracts of the customer the name names, to the team owning that service that day (`{}` when it has no active contract) | no evidence |
| `incident_gold_customers` | `incident` | the keys of the customers the incident affected that, on the day it started, had an active contract whose tier that day was `Gold` and whose services that day included one of the incident's services | no evidence |

## The graph export

`acctgraph export --index INDEX --out DIR` writes two files for the graph explorer, describing the
records on file at the time:

`DIR/customers.jsonl`, one line per customer: `{"key": <key>, "records": [<crm_id>, ...]}`, the
customer's CRM records on file, sorted.

`DIR/edges.jsonl`, one line per edge: `{"type", "from", "to", "from_date", "to_date"}`, dates
inclusive, `null` where the type has none or the period is open-ended:

| type | from | to | period |
| --- | --- | --- | --- |
| `holds` | customer key | contract number | the contract's `start` to the `end` it has once all its amendments apply; only for contracts whose customer is known |
| `tier` | contract number | tier | one edge per stretch of days, within the contract's life (as for `holds`), over which the tier in force stays the same |
| `covers` | contract number | service id | one edge per stretch of days, within the contract's life, over which the service is covered |
| `owns` | team id | service id | one edge per stretch over which the team owns the service, from the catalogue's `since`; the last one open-ended |
| `raised` | ticket id | customer key | none; only tickets that belong to a customer |
| `affected` | incident id | customer key | none |

A stretch starts on the day a change takes effect and ends the day before the next change of that
fact (or at the end of the contract's life); consecutive days with the same fact are one stretch.

Every line of either file holds exactly the fields shown. Each customer is one line and each edge is
one line, never repeated, and every CRM record on file appears in exactly one customer's line.

For example (made-up ids), a customer and two of its edges:

```
{"key": "CRM-000001", "records": ["CRM-000001", "CRM-000002"]}
{"type": "holds", "from": "CRM-000001", "to": "MSA-2020-0001", "from_date": "2020-01-01", "to_date": "2020-12-31"}
{"type": "raised", "from": "DL-000001", "to": "CRM-000001", "from_date": null, "to_date": null}
```
