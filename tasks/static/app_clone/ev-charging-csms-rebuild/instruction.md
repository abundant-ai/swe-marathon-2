# Switchyard: a charging back office of our own

Larkspur Charging runs about 1,800 connectors at 240 sites around Amsterdam and Los Angeles, and runs the back
office for partner sites in other time zones, some of them half an hour or three quarters of an hour off the
whole hour. Our older AC posts speak OCPP 1.6J and our DC units speak OCPP 2.0.1. The contract for the central system we rent ends
this winter, and we are replacing it with a back office we own: Switchyard. Write Switchyard.

These went wrong with the system we are leaving, and must not go wrong with Switchyard:

- sessions billed twice after the server restarted;
- a session whose energy dropped to zero after a meter batch that carried no energy reading;
- one charger ending another charger's session;
- drivers billed on the wrong tariff period across the October clock change, and night, weekend and
  long-stay prices applied to the wrong part of a session;
- CDRs whose totals did not match the tariff's own rules on step sizes, VAT and minimum prices;
- a fleet card charging on more connectors at once than its contract allows;
- operator commands lost, or sent out of order, when a charger answered slowly;
- chargers with faulty firmware whose malformed messages were half-applied instead of refused with the
  right error;
- tariff uploads with mistakes in them that were stored anyway, or refused without saying where the mistake
  was.

What matters most to us, in this order: CDRs and costs that match our tariffs to the cent, period by period;
malformed station messages and tariff uploads refused with exactly the right error; nothing lost, doubled or
sent out of order when Switchyard restarts or chargers are slow or crowded; then everything else in the rule
book.

## What Switchyard must do

- `/app/docs/RULEBOOK.md` holds our operating decisions. Where it is silent, the OCPP standard of the
  station's version applies, and for tariffs OCPI 2.2.1. `/app/docs/standards/` holds OCPP 1.6 (edition 2,
  OCPP-J, the security whitepaper and the errata), OCPP 2.0.1 (part 2 with its appendices and errata, and
  part 4) and OCPI 2.2.1. The OCPP message schemas of both versions are in the installed `ocpp` package, under
  `/usr/local/lib/python3.12/site-packages/ocpp/v16/schemas/` and `.../ocpp/v201/schemas/`.
- `/app/docs/API.md` describes the operator API, the environment Switchyard starts in and the lab clock.

Switchyard runs in our integration lab before it meets a real charger. In the lab:

- stations connect and disconnect, go offline and replay what they queued, and many act at once;
- a station may answer slowly, or not at all, and some send messages or answers that are not valid;
- Switchyard may be stopped at any instant, and started again on the same data;
- all time is the lab's time, from the lab clock.

## What you have

- `/app/lab/` is the lab's own tooling, the same the lab runs. `labrun.py` plays a lab script against a
  Switchyard: it starts the lab clock, starts `/app/switchyard/start.sh`, plays the script as the stations and
  the operator, and writes everything that crossed the wire to a transcript. `labcore.py` is its library, and
  `python3 /app/lab/labrun.py --help` describes it.
- `/app/lab/recordings/` holds lab scripts, each with the transcript recorded when it was played against a
  central system that follows the rule book.
- Python 3.12 (`/usr/local/bin/python3`) with these packages installed: `ocpp`, `websockets`, `aiohttp`,
  `jsonschema`, `tzdata` and `pypdf`, with their dependencies. There is no network access, and nothing else
  can be installed.

## What to deliver

`/app/switchyard/start.sh`, which starts Switchyard in the foreground: `bash start.sh`, run from
`/app/switchyard`.

- Everything Switchyard needs at run time is inside `/app/switchyard`, apart from Python and its installed
  packages. We deploy the folder by copying it as plain files and folders: a symbolic link to a file inside
  the folder arrives as a copy of that file, and any other link, pipe, socket or device does not arrive.
  Names that are not UTF-8, entries nested more than 32 folders deep and paths longer than 1,024 bytes do not
  arrive either, and a folder of more than 100,000 entries or 1 GiB is not deployed at all.
- Switchyard runs as an ordinary user, and its folder is read-only while it runs: all its storage goes under
  `$SWITCHYARD_DATA`.
- It serves on the ports given in its environment within 15 seconds. The lab has no network beyond the
  machine Switchyard runs on.

Keep `/app/switchyard/start.sh` runnable at all times.
