# Example from the craftax-teacher task. Its --train mode trains a tiny learner;
# do not offer that mode to reviewers (quick checks only). Adapt, do not copy.
"""Run a teacher folder through the task's real gate code, locally, at tiny size.

    JAX_PLATFORMS=cpu <TASK>/experiment/venv/bin/python <QA>/run_gate.py TEACHER_DIR [--train]

Prints one JSON object: every gate step with its outcome, and K. With --train
it also trains one tiny learner on CPU with the teacher (a few thousand steps,
three generation rounds), applies the two after-training conditions, and
prints the learner's raw score on a handful of worlds.

What this does NOT reproduce of the real evaluation: it runs as the current
user (the real one runs submitted code as a separate unprivileged user), on
macOS (the real one is Linux, where the generate process also loses all
network access), at toy sizes, with a stand-in language model, and with no
private seeds or reference scores, so no final reward is computed.
"""

import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("JAX_PLATFORMS", "cpu")
TASK = Path("<TASK>")
sys.path[:0] = [str(TASK / "common"), str(TASK / "tests")]

import relay
from craftax_teacher import train
from craftax_teacher.teacher_api import GENERATE_FAILURE_SHARE
from craftax_teacher.trainer import Config
from jax import export
from verifier import gate

REPLY = json.dumps(
    {"description": "practice", "level": {"goal": ["COLLECT_WOOD"], "horizon": 256}}
)


class Upstream(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        data = json.dumps({"content": [{"type": "text", "text": REPLY}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def main():
    teacher = Path(sys.argv[1]).resolve()
    do_train = "--train" in sys.argv[2:]
    config = Config(
        num_envs=8,
        num_steps=8,
        window_updates=2,
        block_windows=1,
        num_windows=6,
        capacity=64,
        num_minibatches=2,
    )
    steps, passed, blob = [], True, b""

    def note(step, problem):
        steps.append(
            {
                "step": step,
                "outcome": "failed" if problem else "passed",
                "detail": problem,
            }
        )
        return not problem

    work = Path(tempfile.mkdtemp(prefix="gate", dir="/tmp"))
    staged = work / "staged"
    passed = note("files", gate.check_files(teacher))
    if passed:
        gate.stage(teacher, staged)
        blob, problem = gate.export_score(staged, 1, config.capacity)
        passed = note("score_traces", problem)
    if passed:
        _, problem = gate.load_score(blob, 1, config.capacity)
        passed = note("score_returns_weights", problem)
    url = None
    if passed:
        upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        relay.PROVIDERS["relace"] = f"http://127.0.0.1:{upstream.server_address[1]}"
        service = relay.serve(
            work / "model.sock",
            "relace",
            "stand-in-key",
            "stand-in",
            work / "ledger.jsonl",
        )
        url = relay.address_of(service)
        passed = note("generate_runs", gate.dry_generate(staged, url))
    result = {"steps": steps, "K_before_training": int(passed)}
    if passed and do_train:
        program = export.deserialize(bytearray(blob))
        weights = lambda stats, ctx: tuple(program.call(tuple(stats), tuple(ctx)))
        out = train.run_training(
            config,
            weights,
            [1],
            teacher=staged,
            model_urls=[url],
            ceiling=60,
            log=lambda line: None,
        )
        shard = {
            "levels": [len(a) for a in out["archives"]],
            "generate_calls": out["calls"],
            "failed_generate_calls": out["failed_calls"],
        }
        idle = gate.idle_runs([shard])
        failing = gate.failing_runs([shard], GENERATE_FAILURE_SHARE)
        steps.append(
            {
                "step": "generate_adds_levels",
                "outcome": "failed" if idle else "passed",
                "detail": "",
            }
        )
        steps.append(
            {
                "step": "generate_calls_succeed",
                "outcome": "failed" if failing else "passed",
                "detail": "",
            }
        )
        scored = train.report_outcome(out["params"], 1, 8, 200, 5)
        ledger = work / "ledger.jsonl"
        result.update(
            K=int(idle == 0 and failing == 0),
            levels_in_archive=shard["levels"][0],
            generate_calls=out["calls"][0],
            failed_generate_calls=out["failed_calls"][0],
            problems=out["problems"][0],
            model_requests=len(ledger.read_text().splitlines())
            if ledger.exists()
            else 0,
            raw_score=scored[0]["outcome"],
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
