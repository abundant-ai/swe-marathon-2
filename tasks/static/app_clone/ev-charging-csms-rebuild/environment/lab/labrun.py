"""labrun: play a lab script against Switchyard and write what crossed the wire.

usage:
  python3 /app/lab/labrun.py play SCRIPT [--app DIR] [--data DIR] [--out FILE]
                                        [--ocpp-port N] [--api-port N] [--clock-port N] [--attach]
  python3 /app/lab/labrun.py clock --now TIME [--clock-port N]

play   Starts the lab clock at the script's "start" time, starts `bash start.sh` in --app (default:
       /app/switchyard)
       with SWITCHYARD_DATA (default: a new empty folder), SWITCHYARD_OCPP_PORT, SWITCHYARD_API_PORT and
       SWITCHYARD_LABCLOCK set, waits up to 15 s for both ports, plays the script, writes the transcript
       (default: stdout) and stops the service. With --attach it starts no service: one must already be
       running on the given ports and reading the lab clock on --clock-port, which this run serves.
clock  Serves the lab clock alone, standing at --now, until interrupted.

A lab script is JSON: {"start": TIME, "steps": [STEP, ...]}. Each STEP is one of
  {"api": METHOD, "path": PATH, "body": JSON}          an operator API request
  {"connect": ID, "protocol": "ocpp1.6"|"ocpp2.0.1", "password": PW}
                                                       the station opens its connection, then sends what it
                                                       queued while it had none, in order
  {"disconnect": ID}                                   the station closes its connection
  {"send": ID, "action": ACTION, "payload": JSON, "bind": NAME}
                                                       the station sends a call and waits for the answer;
                                                       without a connection the call is queued. "bind" keeps
                                                       a StartTransaction's transactionId as NAME
  {"raw": ID, "text": TEXT, "wait": false}             the station sends TEXT as one text message, as it is,
                                                       and waits for a CALLRESULT or CALLERROR (not with
                                                       "wait": false)
  {"answers": ID, "set": {ACTION: ANSWER, ...}}        how the station answers Switchyard's calls from now on.
                                                       ANSWER is a payload, {"$callerror": CODE} for a CALLERROR,
                                                       {"$frame": [X, ...]} for the CALLRESULT [3, id, X, ...]
                                                       as it is, or {"$per_call": [ANSWER, ...]} for one answer
                                                       per call in turn (the last one repeats)
  {"tick": TIME}                                       the lab clock moves to TIME and POST /lab/tick is sent
Inside payloads, {"$bound": NAME} is replaced by the bound value, and
{"$session": {"station": ID, "tx": TX}} by the id of that station's session with that transaction_id.

After every step the lab waits for quiet: it repeats POST /lab/tick at the current lab time until two ticks
in a row bring no new frame from Switchyard. Stations answer Switchyard's calls at once, from their answer
table (default: status Accepted; SetVariables: every item Accepted; CostUpdated: empty).
Recorded frames the station sent with "raw" appear as {"raw": TEXT}.

The transcript lists each step with its result and the frames of that step, in arrival order:
"d": "out" is station to Switchyard, "d": "in" is Switchyard to station.
"""

import argparse
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import labcore


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    ap = argparse.ArgumentParser(prog="labrun.py")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("play")
    p.add_argument("script")
    p.add_argument("--app", default="/app/switchyard")
    p.add_argument("--data")
    p.add_argument("--out")
    p.add_argument("--ocpp-port", type=int, default=9000)
    p.add_argument("--api-port", type=int, default=8080)
    p.add_argument("--clock-port", type=int, default=7400)
    p.add_argument("--attach", action="store_true")
    c = sub.add_parser("clock")
    c.add_argument("--now", required=True)
    c.add_argument("--clock-port", type=int, default=7400)
    a = ap.parse_args()
    if a.cmd == "clock":
        clk = labcore.LabClock(a.clock_port, a.now)
        print(f"lab clock on 127.0.0.1:{a.clock_port} at {a.now}", flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            clk.close()
        return 0
    with open(a.script, encoding="utf-8") as h:
        script = json.load(h)
    lab = labcore.Lab(a.ocpp_port, a.api_port, a.clock_port)
    lab.clock = labcore.LabClock(a.clock_port, script["start"])
    svc = None
    if not a.attach:
        data = a.data or tempfile.mkdtemp(prefix="switchyard-data-")
        svc = labcore.Service(
            os.path.abspath(a.app),
            os.path.abspath(data),
            a.ocpp_port,
            a.api_port,
            a.clock_port,
        )
        if not svc.start():
            print(
                "labrun: the service did not serve on both ports within 15 s",
                file=sys.stderr,
            )
            svc.stop()
            lab.clock.close()
            return 2
    try:
        steps = lab.play(script)
    finally:
        lab.close()
        if svc is not None:
            svc.stop()
        lab.clock.close()
    out = json.dumps({"start": script["start"], "steps": steps}, indent=1)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as h:
            h.write(out + "\n")
    else:
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
