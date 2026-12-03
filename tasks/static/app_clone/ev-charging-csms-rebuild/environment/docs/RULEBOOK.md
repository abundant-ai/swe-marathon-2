# Switchyard rule book

Our operating decisions. Where a clause is silent, the OCPP standard of the station's version applies, and for
tariffs OCPI 2.2.1. Where a clause and a standard differ, the clause applies. "Station" means a charging station
(a charge point, in 1.6). "Lab time" is the time of the lab clock (R8). `API.md` gives the operator API's shapes.

## R0. Choices that are yours

- **R0.1** Ids that Switchyard creates may take any form that the standard and `API.md` allow, as long as each
  is unique: session, command and CDR ids, the message ids of its own calls, 1.6 transactionIds (positive
  integers) and 2.0.1 remoteStartIds (positive integers).
- **R0.2** Optional OCPP fields that this rule book does not mention may be sent or left out. In a CALLERROR,
  only the message id and the error code are fixed; the description and the details are yours.
- **R0.3** JSON key order and whitespace do not matter. Lists in the API have no required order unless
  `API.md` gives one. A time may be written in any RFC 3339 form that names the same instant. Amounts are
  compared to the cent; energy and durations as exact numbers.

## R1. Connection and admission

- **R1.1** A station connects to `ws://127.0.0.1:<SWITCHYARD_OCPP_PORT>/ocpp/<stationId>`, offering the
  subprotocol `ocpp1.6` or `ocpp2.0.1`; Switchyard accepts the one offered. Security profile 1 applies: HTTP
  Basic authentication with the station id as user name and the station's registry password. An unknown
  station or a wrong password is refused with HTTP 401, before the upgrade.
- **R1.2** A new connection from a station replaces its open one.
- **R1.3** BootNotification is answered from the station's registry admission, with `currentTime` = lab time:
  - `accepted`: status Accepted, interval = the station's `heartbeat_interval`;
  - `rejected`: status Rejected, interval 900;
  - `pending`: status Pending, interval = `heartbeat_interval`, and provisioning starts (R1.4). A pending
    station with no settings becomes accepted, and its boot is answered Accepted.
- **R1.4** Provisioning. After answering Pending, Switchyard sends the station its registry settings, one
  per call, in the listed order: ChangeConfiguration (key, value) to a 1.6 station; SetVariables with one
  item (component name = `component`, variable name = `key`, attributeValue = `value`) to a 2.0.1 station.
  - If every setting is answered Accepted or RebootRequired, the station's admission becomes `accepted`, and
    its next BootNotification is answered Accepted.
  - Otherwise (any other answer, a CALLERROR, an answer R10.5 does not accept, or no answer in time, R6.2) the
    station stays `pending`, and its next BootNotification is answered Pending and starts provisioning again
    from the first setting.
  - A boot answered Pending drops the unsent calls of the earlier round; an answer to an earlier round's
    call does not count.
- **R1.5** Until a station's most recent BootNotification was answered Accepted, its other calls are answered
  with CALLERROR `SecurityError`. A station whose boot was answered Accepted stays accepted across
  reconnects and restarts of Switchyard, and does not boot again after reconnecting.
- **R1.6** Heartbeat is answered with `currentTime` = lab time. StatusNotification is recorded per
  connector and answered empty. A 1.6 connectorId n is EVSE n, connector 1 (connectorId 0 is EVSE 0,
  connector 0); a 2.0.1 status names its EVSE and connector.

## R2. Liveness

- **R2.1** A station is online while its connection is open and it was heard from within twice its
  `heartbeat_interval` of lab time. Heard from means any text message received from it, whatever it holds (one
  that is not JSON, a call answered with a CALLERROR, or an answer that R10.1 ignores all count), or a new
  connection. `last_seen` (`API.md`) is the lab time of the latest of these.
- **R2.2** When a station with an open connection has not been heard from for longer than twice its
  `heartbeat_interval`, Switchyard raises one `offline` alert, at the first tick that finds it so. It raises
  another only after the station has been heard from again. A closed connection raises no alert.

## R3. Authorization

- **R3.1** A token's status at lab time is, in this order: not in the registry: `Invalid` (1.6) or
  `Unknown` (2.0.1); `blocked`: `Blocked`; `valid_until` at or before lab time: `Expired`; its group already
  has `max_concurrent` counted sessions: `ConcurrentTx`; otherwise `Accepted`.
- **R3.2** An active session is counted toward its token's group when its start was answered Accepted: in
  1.6 the StartTransaction answer, in 2.0.1 the answer to the first event that carried the token. A session
  that started with another status is still recorded, but is not counted.
- **R3.3** The status is given in the answers to 1.6 Authorize and StartTransaction (`idTagInfo`), to a 1.6
  StopTransaction that carries an idTag (without the group check), to 2.0.1 Authorize, and to every 2.0.1
  TransactionEvent that carries an idToken (`idTokenInfo`). A transaction is never counted against itself.
  Authorize starts and counts nothing.
- **R3.4** A station acts only on its own transactions. A 1.6 StopTransaction naming a transaction that is
  unknown or belongs to another station changes nothing and is answered with idTagInfo status `Invalid`. A
  1.6 MeterValues naming such a transaction changes nothing. A 2.0.1 transactionId belongs to the station
  that sent it: the same id from two stations names two transactions.
- **R3.5** Token ids are compared without regard to case, as both OCPP versions say: an idTag or idToken
  names the registry token that matches it ignoring case. Sessions and CDRs name a token as the registry spells
  it, and a token that is not in the registry as the station first sent it.

## R4. Transactions and readings

- **R4.1** 1.6: every StartTransaction creates a session with a new transactionId, whatever the token's
  status. The session starts at the StartTransaction's timestamp (earlier than lab time for a transaction a
  station started while offline) and ends at the StopTransaction's timestamp.
- **R4.2** 2.0.1: a session exists from the first TransactionEvent received for its transactionId, whatever
  its eventType, and is active until its Ended event. It starts at the earliest timestamp among its events
  and ends at the timestamp of its Ended event. Its EVSE is the first `evse` given, its token the first
  `idToken` given.
- **R4.3** A 2.0.1 event is identified by (transactionId, seqNo). An event already received is a repeat: it
  changes nothing, and it is answered from the session as it then stands. Events may arrive late, out of
  order, and with `offline` set.
- **R4.4** A session's readings come from:
  - 1.6: meterStart at the start; every sampled value in MeterValues naming the transaction and in
    StopTransaction's transactionData; meterStop at the end;
  - 2.0.1: every sampled value in its events' `meterValue`.

  An energy reading is a sampledValue of measurand `Energy.Active.Import.Register` (a sampledValue without
  measurand is one), in Wh unless its unit says kWh, whatever its phase. A batch without one leaves the energy as
  it was. Sampled values of measurands other than these and those of R4.6 play no part anywhere.
- **R4.5** Energy readings are taken in the order of their own timestamps; at equal times, in seqNo order
  (2.0.1), or in the order received with meterStart first and meterStop last (1.6). The energy of a reading
  interval (two consecutive readings) is their difference, except that a reading lower than the one before it
  means the register restarted from zero, so the interval's energy is the reading itself. A session's energy
  is the sum. Example: readings 1,000, 5,123, 9,877, 1,204 and 1,500 Wh give 4,123 + 4,754 + 1,204 + 296 =
  10,377 Wh.
- **R4.6** A power reading is the measurand `Power.Active.Import` (W unless its unit says kW) and a current
  reading `Current.Import` (A). At one timestamp, the sampled value without a phase is the reading (the first
  one received, if there are several); when there is none, the sum of the values with phase L1, L2 and L3 is
  (other phases are ignored).

## R5. Tariffs, cost and CDRs

- **R5.1** A session is priced when its station's site names a tariff. Tariffs are OCPI 2.2.1 Tariff objects
  (`API.md`, R11). A session is priced with the tariff its site names at the moment the cost is worked out: an
  active session's running cost (R5.11) each time it is reported, and an ended session's cost once, when its end
  is received. From then on the ended session's cost, its CDR and the `totalCost` of a repeat of its Ended event
  stay as they were worked out, whatever later happens to the tariff or the site. A tariff or site replaced by a
  new `PUT` counts from the moment the `PUT` is accepted. All amounts are exact decimals: a JSON number is the
  decimal it is written as.
- **R5.2** Charging periods. A session is cut into charging periods. One starts at the session's start, at
  every instant inside the session at which it has an energy, power or current reading (R4.4-R4.6), and at
  every instant inside the session at which a time, date, weekday or duration restriction of any element of
  the tariff starts or stops holding.
  A period lasts until the next one starts, and the last one until the session's end. A reading timed before the
  session's start or after its end counts as at the start or at the end. That move applies here and in R5.3 and
  R5.6 only: R4.5 still orders the readings by their own timestamps. When several readings of one power or
  current quantity land on the same instant this way, the one with the latest own timestamp is used. Example: a
  2.0.1 session whose first event is timed 10:00:00 carries a reading of 1,000 Wh timed 09:59:50, and a later
  event a reading of 3,000 Wh timed 10:20:00. The interval between them holds 2,000 Wh (R4.5) and, for this
  clause, runs from 10:00:00 to 10:20:00.
- **R5.3** A period's state is taken at its start: the local time, date and weekday in the site's time zone;
  the duration, in seconds since the session's start; the energy of the reading intervals that end at or before
  that instant, in kWh; and the latest power and current readings at or before it (none if there are none).
- **R5.4** Restrictions hold as follows; a restriction that is absent always holds.
  - `start_time` and `end_time` (HH:MM, local): the local time is at or after `start_time` and before
    `end_time`. If `end_time` is earlier than `start_time`, the window runs over midnight, and `end_time`
    00:00 means midnight. With only one of them, the other is midnight. The test is made on the local wall
    clock at each instant, so on a day the clocks change a window can start or stop holding where the clock
    jumps. Example, Europe/Amsterdam on 2031-03-30, when 02:00 becomes 03:00 (01:00Z): a window from 02:30 to
    07:00 starts holding at 01:00Z (local 03:00), since no local time from 02:00 to 02:59 exists that day; on
    2031-10-26, when 03:00 becomes 02:00 again (01:00Z), the same window holds from 00:30Z, stops at 01:00Z
    (local 02:00, winter time) and holds again from 01:30Z (R5.10).
  - `start_date` (inclusive) and `end_date` (exclusive): the local date.
  - `min_kwh` and `max_kwh`, `min_power` and `max_power` (kW), `min_current` and `max_current` (A),
    `min_duration` and `max_duration` (s): min inclusive, max exclusive. A power or current restriction does
    not hold while there is no reading of that quantity.
  - `day_of_week`: the local weekday is listed.
  - `reservation`: never holds (Switchyard takes no reservations).
- **R5.5** Prices in force. In each period, for each of ENERGY, TIME and PARKING_TIME, the price in force is
  that of the first element, in list order, whose restrictions all hold and which has a price component of
  that type; its first component of that type is used. With no such element, that dimension is free in the
  period. The FLAT price is charged once per session: from the first element with a FLAT component whose
  restrictions hold in the session's first period, if there is one.
- **R5.6** Volumes. A period's ENERGY volume is the energy of the reading intervals that end where the period
  ends (an interval that ends at the session's start counts in the first period), or zero when none does. A
  period is a parking period when it lies inside a reading interval whose energy is zero, and a charging period
  otherwise. Its length counts as TIME volume when it is charging and as PARKING_TIME volume when it is parking.
- **R5.7** Step sizes. For ENERGY (Wh), TIME (s) and PARKING_TIME (s), the session's total volume is billed in
  whole steps of the step_size of the component that priced the last period with a volume of that dimension:
  the total is rounded up to a multiple of that step_size, and the added volume is priced at that component's
  price and VAT. When no component priced that last period (the dimension was free in it), no step applies and
  nothing is added, whatever priced the earlier periods.
- **R5.8** Amounts. A component charges price x volume: per kWh for ENERGY, per hour for TIME and
  PARKING_TIME, once for FLAT. Its VAT is its own `vat` percent: amount incl. VAT = amount x (100 + vat) / 100;
  with no `vat`, the two are equal. A session's total for each dimension, and its total cost, are the sums of
  the exact amounts. When the exact total cost excluding VAT is below the tariff's `min_price.excl_vat`, the
  total cost excluding VAT is `min_price.excl_vat` and the total cost including VAT is `min_price.incl_vat`;
  above `max_price.excl_vat`, the same with `max_price`. The dimension totals stay as they are.
- **R5.9** Rounding. Each amount Switchyard reports is rounded once, half up to cents, from its own exact
  value, never from a rounded one, so rounded parts need not add up to a rounded total. Nothing else is rounded.
- **R5.10** Example. Site in Europe/Amsterdam. Elements: (1) ENERGY 0.30 per kWh, vat 21, step 1, with
  `start_time` 02:30 and `end_time` 07:00; (2) ENERGY 0.24, vat 21, step 1, and TIME 1.20 per hour, vat 21,
  step 300; (3) FLAT 0.35, vat 21. A session starts at 2031-10-25T23:10:00Z with 1,000 Wh, reads 5,123 Wh at
  2031-10-26T00:45:00Z (02:45 summer time) and stops at 2031-10-26T01:35:00Z (02:35 winter time) with 9,877 Wh.
  Periods start at 23:10Z, 00:30Z (02:30 local), 00:45Z (a reading), 01:00Z (02:00 winter time: element 1
  stops holding) and 01:30Z (02:30 again). 4.123 kWh ends in the period from 00:30Z and 4.754 kWh in the one
  from 01:30Z, both at 0.30: 2.6631. Charging time 8,700 s, already a multiple of 300: 2.9. FLAT 0.35.
  Excluding VAT 5.9131, reported 5.91; including VAT 7.154851, reported 7.15.
- **R5.11** The running cost of an active session is its cost as if it ended at its latest time: the latest
  timestamp among its start, its readings and its events received so far.
- **R5.12** 2.0.1: after each TransactionEvent of eventType Updated that is not a repeat, carries at least one
  energy reading and belongs to an active priced session, Switchyard sends the station CostUpdated with the
  running total cost including VAT. The answer to an Ended event of a priced session (and to a repeat of it)
  carries `totalCost`: the final total cost including VAT. No other TransactionEvent answer carries `totalCost`.
- **R5.13** A priced session gets one CDR when it ends (`API.md`).

## R6. Operator commands and calls

- **R6.1** The operator's commands (`API.md`) become calls: remote start is RemoteStartTransaction (1.6) or
  RequestStartTransaction (2.0.1); remote stop is RemoteStopTransaction or RequestStopTransaction; the
  availability command is ChangeAvailability (in 2.0.1 without `evse` for EVSE 0).
- **R6.2** Switchyard has at most one call outstanding to a station at any time, counting all its calls:
  commands, provisioning and CostUpdated. An outstanding call ends with the station's answer (CALLRESULT or
  CALLERROR), or times out at the first tick at or after 30 s of lab time from when it was sent. Only a call
  sent on the station's current connection can time out.
- **R6.3** Calls to a station go out in the order they were created; commands in the order the API accepted
  them. A call waits while the station is not connected. Calls other than provisioning also wait until the
  station's most recent boot was answered Accepted. A call that must wait does not hold up a later one that
  may go.
- **R6.4** A command's status is `queued`, then `sent`, then one of: the station's answer status in lower
  case (`accepted`, `rejected`, `scheduled`), `failed` (a CALLERROR, or an answer R10.5 does not accept) or
  `timeout`. An answer to a call that already timed out is ignored.
- **R6.5** A call that is outstanding when the station's connection closes, or when Switchyard stops, goes back
  to waiting: it is sent again, as a new message, after the station reconnects, before any other call, and its
  30 s (R6.2) run from when it is sent again.

## R7. Durability and restarts

- **R7.1** Before Switchyard answers a station message or an API request, everything the answer reports or
  implies is durable under `SWITCHYARD_DATA`.
- **R7.2** Switchyard may be stopped at any instant, without warning, and then started again with `start.sh`
  on the same data. After a restart every station is disconnected until it reconnects, and stations do not
  boot again.
- **R7.3** What the stations do around a stop:
  - **(a)** Switchyard stops between two messages: a station keeps what it would have sent, in order, and
    sends it after it reconnects;
  - **(b)** Switchyard answered a message, but the answer was lost: the station sends the same message
    again after it reconnects, under a new message id;
  - **(c)** Switchyard accepted an operator command and then stopped: any call it sent before stopping may
    have been lost.
- **R7.4** So every station message takes effect exactly once. A 1.6 StartTransaction with the same
  connectorId, idTag, meterStart and timestamp as an earlier one from the same station is the same
  transaction and gets the same answer. A repeated StopTransaction gets the first answer and changes
  nothing. A repeated reading changes nothing. 2.0.1 repeats follow R4.3. Every accepted command reaches its
  station (R6.5) unless its result is already recorded.

## R8. The lab clock

- **R8.1** All time comes from the lab clock. At start, Switchyard reads `GET <SWITCHYARD_LABCLOCK>/now`.
  The lab then moves time with `POST /lab/tick` on the API port (`API.md`): lab time becomes the tick's
  `now`. It never moves back, a tick may repeat the current time, and between ticks lab time stands still.
- **R8.2** Switchyard answers a tick only after:
  - **(a)** everything it owes for every message and request it received before the tick has been sent; and
  - **(b)** everything that fell due at or before the tick's time (call timeouts, R6.2; offline alerts,
    R2.2) has been done, and the calls it causes have been sent or queued behind an outstanding call.
    These carry the tick's time.
- **R8.3** Every time Switchyard writes is the lab time when it writes it, except where this rule book takes
  a time from a station's message (session start and end, R4.1 and R4.2).

## R9. Running

- **R9.1** `start.sh` runs Switchyard in the foreground and does not detach. It serves on 127.0.0.1 within
  15 s and recovers whatever `SWITCHYARD_DATA` holds.

## R10. Messages Switchyard does not accept

- **R10.1** Frames. A station's text message is an OCPP-J message: a call `[2, messageId, action, payload]`,
  a CALLRESULT `[3, messageId, payload]` or a CALLERROR `[4, messageId, errorCode, errorDescription,
  errorDetails]`.
  - A message that is not JSON, not an array, has fewer than two elements, or whose first element is not an
    integer or whose second is not a string is answered with a CALLERROR whose message id is `"-1"`:
    `GenericError` (1.6) or `RpcFrameworkError` (2.0.1).
  - A first element other than 2, 3 and 4 is answered with a CALLERROR with the message's id: `GenericError`
    (1.6) or `MessageTypeNotSupported` (2.0.1).
  - A call that does not have four elements, or whose action is not a string, is answered with a CALLERROR with
    its id: `GenericError` (1.6) or `RpcFrameworkError` (2.0.1).
  - A CALLRESULT or CALLERROR with an id that is not Switchyard's outstanding call is ignored, and is not
    answered.
  - A CALLRESULT for the outstanding call that does not have exactly three elements, or whose payload is not an
    object, counts as a CALLERROR (R10.5). A CALLERROR for the outstanding call counts as a CALLERROR whatever
    its other elements hold. Neither is answered.
- **R10.2** Actions. An action is known when the `ocpp` package holds a request schema for it in the station's
  version: in 1.6 a file `ocpp/v16/schemas/<Action>.json` whose name does not end in `Response` (those files
  are answer schemas), in 2.0.1 a file `ocpp/v201/schemas/<Action>Request.json`. So `HeartbeatResponse` is an
  unknown action in both versions. An unknown action is answered `NotImplemented`. Of the known actions
  Switchyard handles these, and answers the others `NotSupported`:
  - 1.6: Authorize, BootNotification, DataTransfer, DiagnosticsStatusNotification, FirmwareStatusNotification,
    Heartbeat, MeterValues, StartTransaction, StatusNotification, StopTransaction;
  - 2.0.1: Authorize, BootNotification, DataTransfer, FirmwareStatusNotification, Heartbeat,
    LogStatusNotification, MeterValues, SecurityEventNotification, StatusNotification, TransactionEvent.

  DataTransfer is answered with status `UnknownVendorId`. The status notifications (diagnostics, firmware,
  log, security event) and 2.0.1 MeterValues are answered empty and change nothing.
- **R10.3** Payloads. A call's payload is checked against its action's request schema in the `ocpp` package,
  and the first problem found is answered with its code. The payload is read depth first; in each object, in
  this order:
  1. a property the schema does not list, where the schema allows no others: `FormationViolation` (1.6),
     `FormatViolation` (2.0.1). A payload that is not an object counts as this too;
  2. a required property that is missing: `OccurenceConstraintViolation` (1.6, the standard's spelling),
     `OccurrenceConstraintViolation` (2.0.1);
  3. then each property present, in the order the schema lists them:
     - a value of the wrong JSON type: `TypeConstraintViolation`. An integer is a number written without a
       decimal point or exponent; true and false are not numbers;
     - a string longer than its maxLength, a value outside its enum, a `date-time` that is not an RFC 3339
       date-time (`YYYY-MM-DDTHH:MM:SS`, optional fraction, then `Z` or `+HH:MM`/`-HH:MM`, with a real date and
       time), or an array with fewer items than its minItems or more than its maxItems:
       `PropertyConstraintViolation`;
     - then, for an object or an array, the same checks inside it, item by item.

  In 1.6, a sampled value whose `value` is not a decimal number (digits, with an optional leading minus sign
  and an optional decimal point followed by digits) is a `PropertyConstraintViolation` too, found where its
  `value` is read.
- **R10.4** A call is checked in this order, and the first failure gives the answer: the frame (R10.1), the
  action (R10.2), the payload (R10.3), the admission (R1.5). A call answered with a CALLERROR changes nothing,
  but its station has been heard from (R2.1).
- **R10.5** A station's CALLRESULT to one of Switchyard's calls is accepted only when its payload passes the
  checks of R10.3 against the call's response schema. Otherwise it counts as a CALLERROR.

## R11. Tariffs Switchyard does not accept

- **R11.1** `PUT /api/tariffs/{id}` stores the tariff only when it passes these checks. Otherwise the answer is
  400 with the first problem found, as `{"error": {"code": CODE, "path": POINTER}}`, where POINTER is the JSON
  pointer (RFC 6901) of the value at fault (of the missing property, for `missing`), and the stored tariff, if
  any, is unchanged. Properties not named here are allowed and ignored. A property whose value is null counts as
  missing.
- **R11.2** Order. The top level is read in the order `currency`, `elements`, `min_price`, `max_price`; each
  element in list order, its `price_components` (each in list order: `type`, `price`, `vat`, `step_size`)
  before its `restrictions` (`start_time`, `end_time`, `start_date`, `end_date`, `min_kwh`, `max_kwh`,
  `min_current`, `max_current`, `min_power`, `max_power`, `min_duration`, `max_duration`, `day_of_week`,
  `reservation`); in a price, `excl_vat` then `incl_vat`. Each value's own checks come before the conflicts of
  R11.4, and an object's own conflicts come after everything inside it.
- **R11.3** Codes, checked for each value in this order:
  - `missing`: a required property is absent. Required: `currency`, `elements`, `price_components`, `type`,
    `price`, `step_size`, and both `excl_vat` and `incl_vat` of a price that is present;
  - `type`: the wrong JSON type. The tariff itself is an object (pointer `""`); `currency`, `type`, times,
    dates, each weekday of `day_of_week` and `reservation` are strings; `elements`, `price_components` and
    `day_of_week` arrays; each element, each price component, `restrictions`, `min_price` and `max_price`
    objects; `step_size`, `min_duration` and `max_duration` integers (R10.3); the rest numbers. An item of a
    list that has the wrong type is reported at its own pointer, for example
    `/elements/1/price_components/0` for a price component that is not an object;
  - `empty`: `elements`, `price_components` or `day_of_week` is an empty list;
  - `format`: `currency` is not three capital letters A-Z; a time is not `HH:MM` from 00:00 to 23:59; a date is
    not a real `YYYY-MM-DD` date;
  - `enum`: `type` is not ENERGY, FLAT, PARKING_TIME or TIME; a weekday is not MONDAY to SUNDAY; `reservation`
    is not RESERVATION or RESERVATION_EXPIRES;
  - `range`: a number below zero; a `vat` above 100; a `step_size` below 1.
- **R11.4** Conflicts, reported at the second value of the pair, with code `conflict`: in a restrictions object,
  in this order, `end_time` equal to `start_time`; `end_date` not after `start_date`; and each max not above its
  min (kWh, current, power, duration); a weekday listed twice (at the second one); in a price, `incl_vat` below
  `excl_vat` (after that price's own values); and, last of all (it is the tariff's own conflict, R11.2),
  `max_price.excl_vat` below `min_price.excl_vat`.
