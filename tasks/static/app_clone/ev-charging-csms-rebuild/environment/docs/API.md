# Switchyard API and environment

## Environment

`start.sh` is started from `/app/switchyard` with these variables set:

| Variable | Meaning |
|---|---|
| `SWITCHYARD_DATA` | The folder for all of Switchyard's storage. It exists. It may hold data from an earlier run, which Switchyard recovers (R7). |
| `SWITCHYARD_OCPP_PORT` | The OCPP-J port on 127.0.0.1 (default 9000). |
| `SWITCHYARD_API_PORT` | The API port on 127.0.0.1 (default 8080): the operator API and the lab tick. |
| `SWITCHYARD_LABCLOCK` | The lab clock's base URL, for example `http://127.0.0.1:7400`. |

## Conventions

- Requests and answers are JSON (`Content-Type: application/json`).
- Times are RFC 3339 in UTC, for example `2031-10-26T01:35:00Z`.
- Money is a string with two decimals, for example `"7.32"`. Energy is a number of Wh and durations a number of
  seconds.
- Unknown resources answer 404. A `PUT` that is accepted answers 200 with the stored object.
- Lists may come in any order unless stated.

## The lab tick

`POST /lab/tick` with `{"now": "2031-10-26T01:40:00Z"}` sets lab time (R8). The answer is 200
`{"now": "<lab time>"}`, sent only when R8.2 holds. The lab clock itself answers `GET /now` with
`{"now": "<lab time>"}`.

## Registry

### Stations: `PUT /api/stations/{id}`

```json
{"password": "s3cret", "admission": "accepted", "heartbeat_interval": 300, "site": "AMS-01",
 "settings": [{"key": "MeterValueSampleInterval", "value": "60", "component": "SampledDataCtrlr"}]}
```

- `admission` is one of `accepted`, `pending` and `rejected` (R1.3).
- `settings` is the provisioning list (R1.4). `component` is used for 2.0.1 stations only.
- `site` may be null.

`GET /api/stations/{id}` answers:

```json
{"id": "CS-1", "online": true, "admission": "accepted", "last_boot": "Accepted",
 "last_seen": "2031-10-26T01:40:00Z", "protocol": "ocpp1.6",
 "connectors": [{"evse": 1, "connector": 1, "status": "Available"}]}
```

- `last_boot` is the status of the station's most recent BootNotification answer, or null.
- `last_seen` is the lab time it was last heard from (R2.1), or null. Example: a station sends a Heartbeat at
  10:00:00 and, at 10:05:00, a text message that is not JSON (answered with a CALLERROR, R10.1); at 10:06:00
  it sends a CALLRESULT whose id matches none of Switchyard's calls (ignored, not answered). Its `last_seen`
  is then 10:06:00.
- `protocol` is the subprotocol of its most recent connection, or null.
- `connectors` holds the latest status of each connector (R1.6), sorted by evse and then connector.

`GET /api/stations` lists every station in that form.

### Sites, groups and tokens

- `PUT /api/sites/{id}`: `{"time_zone": "Europe/Amsterdam", "tariff": "T-AMS"}`. `tariff` may be null.
- `PUT /api/groups/{id}`: `{"max_concurrent": 2}`.
- `PUT /api/tokens/{id}`:
  `{"status": "accepted", "valid_until": "2031-12-31T23:00:00Z", "group": "FLEET-7", "type": "ISO14443"}`.
  - `status` is `accepted` or `blocked`.
  - `valid_until` and `group` may be null.
  - `type` is the 2.0.1 IdTokenType used in remote starts (default `ISO14443`).

`GET /api/sites/{id}`, `/api/groups/{id}` and `/api/tokens/{id}` give back what was stored, with its `id`.

### Tariffs: `PUT /api/tariffs/{id}`

An OCPI 2.2.1 Tariff object. Switchyard reads the properties below and keeps the others as they came (R11).

```json
{"currency": "EUR",
 "min_price": {"excl_vat": 1.00, "incl_vat": 1.21},
 "elements": [
   {"price_components": [{"type": "ENERGY", "price": 0.30, "vat": 21, "step_size": 1}],
    "restrictions": {"start_time": "02:30", "end_time": "07:00", "day_of_week": ["SATURDAY", "SUNDAY"]}},
   {"price_components": [{"type": "ENERGY", "price": 0.24, "vat": 21, "step_size": 1},
                         {"type": "TIME", "price": 1.20, "vat": 21, "step_size": 300}]},
   {"price_components": [{"type": "FLAT", "price": 0.35, "vat": 21, "step_size": 1}],
    "restrictions": {"max_duration": 1800}}]}
```

- `price` excludes VAT: per kWh for ENERGY, per hour for TIME and PARKING_TIME, per session for FLAT.
- `vat` is a percentage and may be left out.
- `step_size` is in Wh for ENERGY and seconds for TIME and PARKING_TIME; it is not used for FLAT.
- Restrictions: `start_time`, `end_time` (`HH:MM`), `start_date`, `end_date` (`YYYY-MM-DD`), `min_kwh`,
  `max_kwh`, `min_current`, `max_current` (A), `min_power`, `max_power` (kW), `min_duration`, `max_duration`
  (s), `day_of_week` (MONDAY to SUNDAY) and `reservation`.
- `min_price` and `max_price` may be left out.

The answer is 200 with the stored tariff and its `id`, or 400 (R11):

```json
{"error": {"code": "range", "path": "/elements/1/price_components/0/step_size"}}
```

`GET /api/tariffs/{id}` gives back the stored tariff, with its `id`.

## Sessions and CDRs

`GET /api/sessions` lists sessions; `GET /api/sessions?station=CS-1` lists one station's; `GET /api/sessions/{id}`
gives one.

```json
{"id": "…", "station": "CS-1", "evse": 1, "token": "04A1B2C3", "transaction_id": 17,
 "started_at": "2031-10-25T23:10:00Z", "ended_at": null, "status": "active", "energy_wh": 4123,
 "cost": {"excl_vat": "3.12", "incl_vat": "3.78", "currency": "EUR"}}
```

- `transaction_id` is the 1.6 transactionId (a number) or the 2.0.1 transactionId (a string).
- `token` is null until the session has one (R3.5).
- `status` is `active` or `completed`.
- `energy_wh` follows R4.5.
- `cost` is null for a session that is not priced. Otherwise it holds the total cost: the running cost (R5.11)
  while the session is active, and the final cost once it has ended. Example: a session at a site whose tariff
  `T-AMS` is replaced at 10:30 by a new `PUT /api/tariffs/T-AMS` is listed at 10:40 with its running cost worked
  out over the whole session so far with the new `T-AMS` (R5.1). If its end arrives at 11:00 and the site is
  moved to another tariff at 11:10, the session's `cost` and its CDR keep the amounts worked out at 11:00 with
  the `T-AMS` of that moment.

`GET /api/cdrs` lists CDRs (R5.13), and `GET /api/cdrs?station=CS-1` lists one station's:

```json
{"id": "…", "session": "<session id>", "station": "CS-1", "token": "04A1B2C3", "tariff": "T-AMS",
 "start_date_time": "2031-10-25T23:10:00Z", "end_date_time": "2031-10-26T01:35:00Z", "currency": "EUR",
 "total_energy_wh": 8877, "total_time_s": 8700, "total_parking_time_s": 0,
 "total_cost": {"excl_vat": "5.91", "incl_vat": "7.15"},
 "total_energy_cost": {"excl_vat": "2.66", "incl_vat": "3.22"},
 "total_time_cost": {"excl_vat": "2.90", "incl_vat": "3.51"},
 "total_parking_cost": {"excl_vat": "0.00", "incl_vat": "0.00"},
 "total_fixed_cost": {"excl_vat": "0.35", "incl_vat": "0.42"},
 "charging_periods": [
   {"start_date_time": "2031-10-25T23:10:00Z", "dimensions": [{"type": "TIME", "volume": 4800}]},
   {"start_date_time": "2031-10-26T00:30:00Z", "dimensions": [{"type": "ENERGY", "volume": 4123},
                                                             {"type": "TIME", "volume": 900}]}]}
```

- `tariff` is the id of the tariff that priced the session.
- `total_energy_wh` is the session's energy (R4.5); `total_time_s` and `total_parking_time_s` are its charging
  and parking seconds (R5.6), before any step size.
- The five costs are the totals of R5.8, each rounded on its own (R5.9). A dimension with no cost shows
  `"0.00"`.
- `charging_periods` lists the periods of R5.2 in time order. Each lists ENERGY when its energy volume is not
  zero (in Wh), and its length as TIME or PARKING_TIME (in seconds). The example shows the first two periods of
  the session of R5.10.

## Commands

`POST /api/stations/{id}/commands`, with one of:

- `{"type": "remote_start", "evse": 1, "token": "04A1B2C3"}`
- `{"type": "remote_stop", "session": "<session id>"}`: the session must be an active session of that
  station, or the answer is 409 and nothing is queued.
- `{"type": "availability", "evse": 0, "operative": false}`

The answer is 202, with the command as it is listed below (status `queued`). An unknown station gets 404, and
an unknown type gets 400.

`GET /api/stations/{id}/commands` lists the station's commands **in the order they were accepted**:

```json
[{"id": "…", "type": "availability", "status": "accepted", "evse": 0, "operative": false},
 {"id": "…", "type": "remote_stop", "status": "sent", "session": "<session id>"}]
```

`status` follows R6.4.

## Alerts

`GET /api/alerts` lists alerts (R2.2): `[{"station": "CS-4", "kind": "offline", "at": "2031-10-26T01:40:00Z"}]`.
