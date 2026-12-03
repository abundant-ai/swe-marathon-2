# The nightly export and the change feed: what each record means

This is the customer-success team's record-keeping guide. It says what our source systems export,
how the records relate, and which facts the account graph must take from them. Where this guide
and the records seem to disagree, the guide is right about what the records mean.

Dates are `YYYY-MM-DD` and times UTC unless a source says otherwise. "On a day" means at any time
of that day; a period from one day to another includes both days.

Everything is decided on the records on file when the question is asked. A day in a question
only picks which dated facts apply (amendments, memos, rota rows, trading names, codenames); it
never brings back a record that has since been changed or deleted.

## 1. Layout of an export

```
crm/accounts.csv          crm_id,name,reg_no,website,postcode,created,manager
crm/name_history.csv      record_id,crm_id,former_name,changed_on
crm/trading_names.csv     record_id,crm_id,trading_name,since
crm/contacts.csv          contact_id,crm_id,name,email
contracts/contracts.csv   contract_no,crm_id,start,end,sla_tier,monthly_fee,services
contracts/amendments.csv  amendment_no,contract_no,effective,change,value
contracts/summaries/<contract_no>.txt
org/teams.csv             team_id,name
org/people.csv            employee_id,name,email,team_id
org/rota.csv              rota_id,team_id,employee_id,start,end
org/memos/<memo_id>.md
services/catalog.json
tickets/deskline.jsonl
tickets/tracewell.jsonl
incidents/<incident_id>.md
chat/<thread_id>.txt
```

Every record has an id (the first column, the file name without its extension, or the ticket id).
Ids are never reused for a different record.

## 2. Customers

### 2.1 CRM records

Sales staff create CRM records by hand, so one customer often has several: typed again by another
office, created for a trading name, or never cleaned up after a rename. A record carries:

- `name`: as typed. Case, punctuation, `&` versus `and`, and the legal form (`Ltd`, `Limited`,
  `plc`, `LLP`, `Inc`, `LLC`, `GmbH`) vary between records of the same company.
- `reg_no`: the company registration number, when the clerk had it. It is written in several ways:
  with spaces or hyphens, in lower case, or, for all-digit numbers, with leading zeros lost (a
  spreadsheet ate them; registration numbers that are all digits have eight). `08 412 337`,
  `8412337` and `0841-2337` are one number; so are `sc 104552` and `SC104552`.
- `website`: with or without the scheme, `www.`, a path or a trailing slash. The customer's web
  domain is what is left: `https://www.haldenfreight.co.uk/contact` is `haldenfreight.co.uk`.
- `postcode`: with or without the space, in any case.
- `created`: the day the record was created.

### 2.2 Which records are one customer

Records are compared on the normalised forms above. Names compare equal when they are equal after
case-folding, writing `&` as `and`, turning every run of other characters that are not letters or
digits into one space, and dropping one legal form from the end.

1. Records with the same registration number are one customer. Records with different numbers are
   different customers, however alike they look, unless the CRM merges them (2.4).
2. A record without a number belongs with the numbered customer whose records use its web domain,
   when exactly one numbered customer uses that domain. Group companies sometimes share a domain;
   a domain used by two or more numbered customers identifies none of them. Records without a
   number that share a domain no numbered customer uses are one customer.
3. A record that rules 1 and 2 leave without a numbered customer belongs with the customer that
   has a record with the same name and the same postcode, when exactly one numbered customer has
   one; if none does, it joins the customers without a number that have one. A postcode alone, or
   a name alone, never makes two records one customer: business parks hold many companies, and
   unrelated companies share names.
4. Contacts, contracts, tickets and the rest never decide who is the same customer; they only
   point at CRM records.

### 2.3 The customer's key

A customer's key is the `crm_id` of its oldest record still on file: the earliest `created`, and
among records created the same day, the smallest `crm_id`. Keys change when records are merged
away, deleted or added; the key is always the one in force when the question is asked.

### 2.4 Merges and deletions in the CRM

The change feed (section 8) can merge one CRM record into another. A merge is final: from then on
the two customers are one, and so is every record that belongs, or later comes to belong, to
either of them. The merged-away record is gone, but its id still stands for the record it was
merged into (and, if that record is merged in turn, for the one it went into) wherever it appears:
in requests, and in contacts, contracts and other records that point at it. Its name likewise
keeps naming the customer of the record it was merged into. Once that record is deleted, the
merged-away id and name name nothing.

A deleted CRM record is simply gone: its id names nothing, its name no longer names anyone, and
records that point at it (contacts, contracts, name history, trading names) belong to no customer
until a later change points them elsewhere.

### 2.5 Names that name a customer

People refer to customers by name in tickets, incidents and requests. On a given day, these name
a customer:

- the name of any of its CRM records on file;
- the name a merged-away record had when it was merged (2.4);
- a former name in `crm/name_history.csv` (people keep using old names after a rename);
- a trading name in `crm/trading_names.csv`, from its `since` day;
- a codename in force that day (section 7).

Names are compared as in 2.2. A name that names two or more customers on a day names none of
them that day, and neither does a name that names no customer.

## 3. Contracts

`contracts/contracts.csv` holds each contract's original terms: `start` and `end` (inclusive),
`sla_tier` (`Gold`, `Silver` or `Bronze`), `monthly_fee` in pounds (thousands may be separated by
commas) and `services`, the service ids it covers, separated by spaces. The contract belongs to
the customer of its `crm_id`.

`contracts/amendments.csv` changes terms from an `effective` day. `change` is one of `tier`,
`end`, `fee` (the new value), `add_service` or `remove_service` (a service id). The terms in force
on a day are the original terms with every amendment effective on or before that day applied in
order of `effective`, then `amendment_no`. A contract is active on a day when that day falls
between its `start` and the `end` in force on that day.

`contracts/summaries/` holds the prose summary sent to the customer when the contract was signed.
It describes the original terms only.

## 4. Teams, services and ownership

`org/teams.csv` gives each team's current name. `services/catalog.json` lists each service with
the team that owned it from the catalogue's `since` day; before that day nobody owned it.
Ownership has moved since: each memo in `org/memos/` either moves one service to another team or
renames a team. A memo's `Effective:` line says from which day it applies; its `Date:` line says
when it was written, and it names teams as they were called on that date. A service's owner on a
day is set by the latest change effective on or before that day (the catalogue, then memos by
`Effective`, then by memo id). Renames change only a team's name, never its id.

## 5. The on-call rota

`org/rota.csv` assigns an engineer to each team for a period from `start` (included) to `end`
(excluded). Weekly rows run Monday 09:00 to Monday 09:00; shorter rows inside a week are swaps.
Where rows of one team overlap, the row that starts later applies (between two rows that start
together, the larger `rota_id`). The engineer on call for a service at a time is the one the rota
assigns, at that time, to the team that owns the service on that day.

## 6. Tickets

Two tools. Deskline (older):

```
{"ticketId", "opened": "DD/MM/YYYY HH:MM" (UTC), "priority": "P1".."P4", "customer": typed name,
 "requester": email, "service": service id, "status"}
```

Tracewell (newer):

```
{"id", "created_at": ISO time, "severity": "sev1".."sev4" (sev1 is P1), "org": typed name,
 "reporter": {"email"}, "component": the service's catalogue name, "state"}
```

A ticket belongs to:

1. the customer of the contact whose `email` equals the requester's (ignoring case), when that
   contact belongs to a customer;
2. otherwise, the customer whose web domain is the requester's email domain, when exactly one
   customer uses that domain;
3. otherwise, the customer its typed name names on the day it was opened (2.5);
4. otherwise, nobody.

## 7. Incidents and the escalations chat

An incident post-mortem starts with header lines: `Incident:`, `Title:`, `Started:` and
`Resolved:` (`YYYY-MM-DD HH:MM UTC`), `Severity:` (`P1`..`P3`), `Services:` (ids, comma
separated) and `Customers affected:` (names, separated by `;`, as the incident manager typed them,
or `none known`). The incident affected each customer that one of those names names on the day it
started (2.5).

Codenames come from the chat bot. In `chat/`, each line is `[YYYY-MM-DD HH:MM] user: text`. When
someone assigns a codename, `codebot` posts `<Codename> now refers to <name>`; the codename then
names the customer that `<name>` names on the day of that line (2.5, without counting codenames),
from that line on, until the bot posts `<Codename> is retired` or assigns it again. If `<name>`
names no single customer on that day, the codename names nobody until it is assigned again. A
codename's state on a day is its state at the end of that day, taking the bot's lines from every
thread in time order (lines with the same time in order of thread id, then of their place in the
thread).

## 8. The change feed

Each night's changes arrive as `changes.jsonl` in a directory of their own, one change per line
in the order they happened (`seq`):

- `{"op": "put", "source": "<csv file or ticket file>", "record": {...}}` adds a record or replaces
  the record with the same id, with every field given.
- `{"op": "put", "source": "<directory>", "id": ..., "text": ...}` does the same for a text record
  (`org/memos`, `incidents`, `chat`, `contracts/summaries`).
- `{"op": "delete", "source": ..., "id": ...}` removes a record. Nothing else is removed with it:
  when a contract goes, its amendments and summary are deleted by their own lines.
- `{"op": "merge", "source": "crm/accounts.csv", "winner": crm_id, "loser": crm_id}` merges the
  loser into the winner (2.4).

A record deleted one night can be put back on a later night; it is then on file again from that
night. The export itself is not available when a change feed is applied.
