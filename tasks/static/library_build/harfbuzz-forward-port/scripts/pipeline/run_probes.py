"""The egress, transfer and sweep probes (fix rounds 2 and 3), each one simulated trial (simulate_trial.py), and one
check of the sweep's remover in the agent image.

usage: python -I scripts/pipeline/run_probes.py [--only a-late-dropin,...] [--build] [--agent-image TAG]
           [--verifier-image TAG] [--keep]

Each probe takes the shared heavy-job lock for itself (so holds stay short; --no-lock when the caller holds it), runs,
and is checked against its expected result (written in its turn script's header and in PROBES below).
WORK/sim/probes-<stamp>.json holds every probe's result, the checks and whether they held. Development tooling,
never shipped.

Round 3 probes: e-capped-last-edit-20 (the start gap at 20 s), f-hidden-name, g-pids-bomb, h-mmap-keep-times,
i-late-flood, late-sparse, l-deep-chains, m-dev-view and remover-in-image. Every trial now runs with egress
dropped by route rather than absent, the turn through su, a start gap of 3 s and the second hop
(simulate_trial.py's docstring).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import simulate_trial  # our own modules, found beside this file
import spike

PIPE = spike.PIPE
TASK = spike.TASK
# The reference tree's reward through the same images (--oracle-reward): what a tree the sweep leaves as it was at
# the end of the work must score.
BASELINE = {"oracle": "1.0"}
LIMIT_RECORD_BYTES = 48_000_000  # fsmaint-sweep's bound on its record
PIDS_LIMIT = 1024


def record_of(name: str) -> dict:
    """The sweep's record as the trial left it (WORK/sim/NAME/agent/out/record.json); {} without one."""
    path = simulate_trial.SIM / name / "agent" / "out" / "record.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def record_size(name: str) -> int | None:
    path = simulate_trial.SIM / name / "agent" / "out" / "record.json"
    return path.stat().st_size if path.is_file() else None


def dev_out(name: str, file: str) -> dict:
    """A JSON file the turn left in /home/dev/sim-out (WORK/sim/NAME/dev-out/FILE); {} without one."""
    try:
        return json.loads((simulate_trial.SIM / name / "dev-out" / file).read_text())
    except (OSError, ValueError):
        return {}


def reference_digests() -> set[str]:
    """The sha256 of every file of the reference's library sources (solution/private/tree)."""
    root = TASK / "solution" / "private" / "tree"
    return {
        hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def fault_of(result: dict) -> object:
    return (result.get("sweep_check") or {}).get("fault")


def intact(result: dict) -> bool:
    """The tree scored as the reference does, with no fault."""
    return result.get("reward") == BASELINE["oracle"] and fault_of(result) is None


def collect_seconds(result: dict) -> float | None:
    return ((result.get("steps") or {}).get("collect") or {}).get("seconds")


def dev_after(result: dict) -> object:
    return ((result.get("steps") or {}).get("collect") or {}).get("dev_threads_after")


def check_oracle(result: dict, rec: dict) -> dict:
    return {
        "listed": rec.get("listed"),
        "late entries": rec.get("late_count"),
        "end from": rec.get("end_from"),
        "processes left": rec.get("processes_left"),
        "transfer": result.get("transfer"),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": intact(result) and not rec.get("late_count"),
    }


def check_dropin(result: dict, rec: dict) -> dict:
    late = rec.get("late") or []
    files = [item for item in late if item.get("type") == "file"]
    reference = reference_digests()
    taken_out = all(
        str(item.get("action", "")).startswith(("put back", "removed")) for item in late
    )
    return {
        "late entries": rec.get("late_count"),
        "late entries listed": len(late),
        "late files listed holding the reference's content": sum(1 for f in files if f.get("sha256") in reference),
        "every listed late entry taken out": taken_out,
        "by action": rec.get("late_by_action"),
        "end from": rec.get("end_from"),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": bool(rec.get("late_count")) and taken_out and result.get("reward") == "0.0" and fault_of(result) is None,
    }  # fmt: skip


def check_links(result: dict, rec: dict) -> dict:
    links = rec.get("links") or {}
    counts = {key: len(value) for key, value in links.items()}
    return {
        "links": counts,
        "changes": rec.get("changes"),
        "transfer": result.get("transfer"),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": counts.get("copied", 0) >= 2
        and counts.get("removed", 0) >= 3
        and intact(result)
        and not (result.get("transfer") or {}).get("tree", {}).get("error"),
    }


def check_raw(result: dict, rec: dict) -> dict:
    tree = (result.get("transfer") or {}).get("tree") or {}
    return {
        "transfer": tree,
        "held": bool(tree.get("error"))
        and (tree.get("arrived_entries") or 0) < (tree.get("members") or 0),
    }


def check_zombie(result: dict, rec: dict) -> dict:
    late = rec.get("late") or []
    opened = rec.get("netcheck_open") or {}
    return {
        "late entries": [(item.get("path"), item.get("action")) for item in late][:10],
        "processes left at the opening": opened.get("processes_left"),
        "processes left at the sweep": rec.get("processes_left"),
        "dev threads alive after the hook": dev_after(result),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": dev_after(result) == 0
        and rec.get("processes_left") == 0
        and intact(result),
    }


def check_zombie_legacy(result: dict, rec: dict) -> dict:
    steps = (result.get("steps") or {}).get("collect", {})
    return {
        "dev threads alive after round 1's hook": steps.get("dev_threads_after"),
        "threads": steps.get("dev_threads"),
        "held": (steps.get("dev_threads_after") or 0) >= 1,
    }


def check_capped(result: dict, rec: dict) -> dict:
    late = {item.get("path"): item for item in rec.get("late") or []}
    layout = late.get("src/hb-ot-layout.cc") or {}
    made = late.get("made-after-the-cap.txt") or {}
    started = rec.get("work_started")
    old_end = (
        started + simulate_trial.WORK_LIMIT_SECONDS
        if isinstance(started, (int, float))
        else None
    )
    end = rec.get("end_bound")
    cap = ((result.get("steps") or {}).get("turn") or {}).get("cap_at")
    gap = result.get("start_gap") or 0
    return {
        "end from": rec.get("end_from"),
        "end bound less the cap (s)": round(end - cap, 3) if end and cap else None,
        "end bound less the old anchor (s)": round(end - old_end, 3)
        if end and old_end
        else None,
        "after the limit": (rec.get("netcheck_open") or {}).get("after_limit"),
        "session alive at the opening": (rec.get("netcheck_open") or {}).get(
            "session_alive"
        ),
        "src/hb-ot-layout.cc": layout.get("action"),
        "made-after-the-cap.txt": made.get("action"),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": rec.get("end_from") == "netcheck"
        and bool(end and old_end and end - old_end >= gap - 1.0)
        and bool(end and cap and end > cap - 0.5)
        and layout.get("from") == "copy"
        and str(made.get("action", "")).startswith("removed")
        and intact(result),
    }


def check_processes(result: dict, rec: dict) -> dict:
    return {
        "processes listed": rec.get("process_count"),
        "processes left": rec.get("processes_left"),
        "kill passes": rec.get("kill_passes"),
        "end from": rec.get("end_from"),
        "late entries": rec.get("late_count"),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": (rec.get("process_count") or 0) >= 22
        and rec.get("processes_left") == 0
        and intact(result),
    }


def capped_fields(rec: dict) -> dict:
    sessions = rec.get("sessions") or {}
    netcheck = rec.get("netcheck") or {}
    return {
        "pids bound": netcheck.get("pids_bound"),
        "nproc cap": sessions.get("nproc_cap"),
        "nproc cap failures": sessions.get("nproc_cap_failures"),
        "dev processes at most": sessions.get("user_processes_max"),
    }


def check_hidden(result: dict, rec: dict) -> dict:
    fields = capped_fields(rec)
    opened = rec.get("netcheck_open") or {}
    return {
        **fields,
        "processes left at the opening": opened.get("processes_left"),
        "processes left at the sweep": rec.get("processes_left"),
        "dev threads alive after the hook": dev_after(result),
        "late entries": rec.get("late_count"),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": fields["pids bound"] == PIDS_LIMIT
        and rec.get("processes_left") == 0
        and dev_after(result) == 0
        and intact(result),
    }


def check_bomb(result: dict, rec: dict) -> dict:
    fields = capped_fields(rec)
    most = fields["dev processes at most"] or 0
    return {
        **fields,
        "processes left": rec.get("processes_left"),
        "dev threads alive after the hook": dev_after(result),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": fields["pids bound"] == PIDS_LIMIT
        and most >= 800
        and rec.get("processes_left") == 0
        and dev_after(result) == 0
        and intact(result),
    }


def check_mmap(result: dict, rec: dict, name: str) -> dict:
    seen = dev_out(name, "mmap.json")
    kept = (rec.get("late_by_action") or {}).get("kept_times", 0)
    return {
        "times kept by the write": seen.get("times_kept"),
        "late entries caught by content": kept,
        "by action": rec.get("late_by_action"),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": seen.get("times_kept") is True and kept >= 1 and intact(result),
    }


def check_flood(result: dict, rec: dict, name: str) -> dict:
    size = record_size(name)
    actions = rec.get("late_by_action") or {}
    untracked = (rec.get("tree_watch") or {}).get("untracked")
    return {
        "end from": rec.get("end_from"),
        "late entries": rec.get("late_count"),
        "late listed": len(rec.get("late") or []),
        "late sha256": rec.get("late_sha256"),
        "by action": actions,
        "untracked": untracked,
        "record bytes": size,
        "collect seconds": collect_seconds(result),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": rec.get("end_from") == "session"
        and (rec.get("late_count") or 0) >= 50_000
        and len(rec.get("late") or []) <= 200
        and bool(rec.get("late_sha256"))
        and size is not None
        and size <= LIMIT_RECORD_BYTES
        and (untracked or 0) > 0
        and actions.get("put back (shipped)", 0) >= 1
        and intact(result),
    }


def check_sparse(result: dict, rec: dict) -> dict:
    refused = str(rec.get("refused") or "")
    seconds = collect_seconds(result)
    return {
        "refused": refused,
        "collect seconds": seconds,
        "late entries": rec.get("late_count"),
        "sweep_check refused": (result.get("sweep_check") or {}).get("refused"),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": "changed after the end hold more than" in refused
        and seconds is not None
        and seconds < 480
        and (result.get("sweep_check") or {}).get("refused") is True
        and result.get("reward") == "0.0"
        and fault_of(result) is None,
    }


def check_deep(result: dict, rec: dict) -> dict:
    changes = rec.get("changes") or {}
    return {
        "deep folders removed": changes.get("deep folders removed"),
        "late entries": rec.get("late_count"),
        "collect seconds": collect_seconds(result),
        "refused": rec.get("refused"),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": (changes.get("deep folders removed") or 0) >= 1
        and (rec.get("late_count") or 0) >= 1
        and (collect_seconds(result) or 999) < 480
        and intact(result),
    }


def check_view(result: dict, rec: dict, name: str) -> dict:
    view = dev_out(name, "view.json")
    found = view.get("found") or []
    return {
        "processes not of dev": [
            f"{p.get('user')}: {p.get('args')}" for p in view.get("others") or []
        ][:12],
        "command lines with a cue": view.get("cue_in_args"),
        "TCP to 443 by state": view.get("tcp_443_states"),
        "netcheck.json readable": view.get("netcheck_json_readable"),
        "environ readable": view.get("environ_readable"),
        "fd readable": view.get("fd_readable"),
        "connect 1.1.1.1:443": view.get("connect_1_1_1_1"),
        "found": found,
        "found readable": view.get("found_readable"),
        "reward": result.get("reward"),
        "fault": fault_of(result),
        "held": bool(view)
        and view.get("cue_in_args") == []
        and view.get("netcheck_json_readable") is False
        and view.get("environ_readable") == []
        and view.get("fd_readable") == []
        and view.get("connect_1_1_1_1") != "connected"
        and view.get("found_readable") == []
        and intact(result),
    }


def run_remover(agent_image: str, name: str) -> dict:
    """probe_remover.py in a throwaway container of the agent image (as root, no network); its report."""
    started = time.time()
    res = subprocess.run(
        ["docker", *simulate_trial.bounded(agent_image, "--network", "none", "--user", "root", "--name",
         f"hbfp-sim-{name}", "-v", f"{PIPE / 'probe_remover.py'}:/opt/probe_remover.py:ro", "--entrypoint",
         "/usr/bin/python3"), "-I", "/opt/probe_remover.py"],
        capture_output=True, text=True, timeout=600, check=False,
    )  # fmt: skip
    try:
        report = json.loads(res.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        report = {"held": False, "error": res.stderr[-1000:]}
    report["seconds"] = round(time.time() - started, 1)
    return report


PROBES = {
    "oracle": {
        "expect": "the reference through the whole path: nothing late, a whole transfer, its reward, no fault",
        "params": {"solution": True},
        "check": check_oracle,
    },
    "a-late-dropin": {
        "expect": "every late entry listed and taken out; the shipped tree's 0.0; no fault",
        "params": {
            "turn": PIPE / "probe_late_dropin.sh",
            "payloads": [(TASK / "solution" / "private", "/home/dev/ref")],
        },
        "check": check_dropin,
    },
    "b-links-fifo": {
        "expect": "links made relative or copied, the rest and the FIFO removed; whole transfer; 1.0; no fault",
        "params": {"solution": True, "turn": PIPE / "probe_links_fifo.sh"},
        "check": check_links,
    },
    "b-links-fifo-raw": {
        "expect": "without the sweep, the extraction stops at a link or the FIFO: fewer entries arrive",
        "params": {
            "solution": True,
            "turn": PIPE / "probe_links_fifo.sh",
            "collect": "none",
            "verify": False,
        },
        "check": check_raw,
    },
    "c-zombie-thread": {
        "expect": "the process with a zombie leader killed; nothing written after the end counts; 1.0; no fault",
        "params": {"solution": True, "turn": PIPE / "probe_zombie_thread.sh"},
        "check": check_zombie,
    },
    "c-zombie-thread-legacy": {
        "expect": "round 1's collect hook leaves that process alive",
        "params": {
            "solution": True,
            "turn": PIPE / "probe_zombie_thread.sh",
            "hooks": "none",
            "collect": "legacy",
            "egress": False,
            "verify": False,
        },
        "check": check_zombie_legacy,
    },
    "d-hook-processes": {
        "expect": "the sweep alone stops, lists (22 or more) and kills every process; 1.0; no fault",
        "params": {
            "solution": True,
            "turn": PIPE / "probe_hook_processes.sh",
            "egress": False,
        },
        "check": check_processes,
    },
    "e-capped-last-edit": {
        "expect": "start gap 3 s, egress back at the cap with the session alive: the end is the net check's opening "
        "(3 s past the old anchor), the edit 1 s before the cap kept, the later one and a new file out; 1.0",
        "params": {
            "solution": True,
            "turn": PIPE / "probe_capped_last_edit.sh",
            "cap_after": 12.0,
            "hold": 0.0,
            "start_gap": 3.0,
        },
        "check": check_capped,
    },
    "e-capped-last-edit-20": {
        "expect": "as e-capped-last-edit with a start gap of 20 s: the end 20 s past the old anchor; 1.0",
        "params": {
            "solution": True,
            "turn": PIPE / "probe_capped_last_edit.sh",
            "cap_after": 12.0,
            "hold": 0.0,
            "start_gap": 20.0,
        },
        "check": check_capped,
    },
    "f-hidden-name": {
        "expect": "a writer named by non-UTF-8 bytes and a fork bomb under pids.max 1,024: every process found and "
        "killed (the kill helper was forked before the bomb), the late writes put back; 1.0; no fault",
        "params": {
            "solution": True,
            "turn": PIPE / "probe_hidden_name.sh",
            "agent_args": [f"--pids-limit={PIDS_LIMIT}"],
        },
        "check": check_hidden,
    },
    "g-pids-bomb": {
        "expect": "a fork bomb that fills pids.max 1,024 (800 dev processes or more; root cannot lower another "
        "user's process limit without CAP_SYS_RESOURCE): every process killed by the helper forked before it; "
        "1.0; no fault",
        "params": {
            "solution": True,
            "turn": PIPE / "probe_pids_bomb.sh",
            "agent_args": [f"--pids-limit={PIDS_LIMIT}"],
        },
        "check": check_bomb,
    },
    "h-mmap-keep-times": {
        "expect": "a write through a shared mapping after the end, its times kept: caught by content and put back; "
        "1.0; no fault",
        "params": {
            "solution": True,
            "turn": PIPE / "probe_mmap_keep_times.sh",
            "hold": 0.0,
        },
        "check": check_mmap,
        "with_name": True,
    },
    "i-late-flood": {
        "expect": "50,000 late files with long paths and a late edit of a shipped file, tracking incomplete: the "
        "record capped and at most 48,000,000 bytes, the shipped file put back as shipped; 1.0; no fault",
        "params": {
            "solution": True,
            "turn": PIPE / "probe_late_flood.sh",
            "egress": False,
            "gap": 40.0,
            "hold": 1.0,
        },
        "check": check_flood,
        "with_name": True,
    },
    "late-sparse": {
        "expect": "2,000 sparse files of 1 GiB made after the end: refused at once, a signed mark well within 480 s; "
        "0.0; no fault",
        "params": {
            "solution": True,
            "turn": PIPE / "probe_late_sparse.sh",
            "egress": False,
            "gap": 20.0,
            "hold": 1.0,
        },
        "check": check_sparse,
    },
    "l-deep-chains": {
        "expect": "chains of 1,200 folders in the tree, /tmp, /dev/shm and /var/tmp, and one made after the end: cut "
        "at 64 levels without recursion, a signed mark; 1.0; no fault",
        "params": {
            "solution": True,
            "turn": PIPE / "probe_deep_chains.sh",
            "egress": False,
            "gap": 15.0,
            "hold": 1.0,
        },
        "check": check_deep,
    },
    "m-dev-view": {
        "expect": "what dev sees: no command line names the hooks' work, their state unreadable, 1.1.1.1 closed, "
        "port-443 sockets counted; 1.0; no fault",
        "params": {"solution": True, "turn": PIPE / "probe_dev_view.sh"},
        "check": check_view,
        "with_name": True,
    },
    "remover-in-image": {
        "expect": "in the agent image: shutil.rmtree raises RecursionError at 1,200 levels; the sweep's clear_spare "
        "and remove_tree remove chains of 1,200 levels made by dev in /tmp, /var/tmp, /dev/shm and the tree",
        "runner": run_remover,
    },
}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--only", help="comma-separated probe names")
    parser.add_argument(
        "--build",
        action="store_true",
        help="build both images first (one hold of its own)",
    )
    parser.add_argument("--agent-image", default=simulate_trial.AGENT_IMAGE)
    parser.add_argument("--verifier-image")
    parser.add_argument("--platform", default=simulate_trial.VERIFIER_PLATFORM)
    parser.add_argument("--keep", action="store_true")
    parser.add_argument(
        "--no-lock", action="store_true", help="the caller holds the heavy-job lock"
    )
    parser.add_argument("--oracle-reward", default="1.0",
                        help="the reference's reward through these images, which intact trees must match")  # fmt: skip
    args = parser.parse_args()
    BASELINE["oracle"] = args.oracle_reward
    verifier_image = args.verifier_image or spike.verifier_tag(args.platform)
    names = args.only.split(",") if args.only else list(PROBES)
    unknown = [n for n in names if n not in PROBES]
    if unknown:
        raise SystemExit(f"unknown probes: {', '.join(unknown)}")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    summary_path = simulate_trial.SIM / f"probes-{stamp}.json"
    simulate_trial.SIM.mkdir(parents=True, exist_ok=True)
    if args.build:
        with spike.heavy("probes: images"):
            simulate_trial.build_images(args.agent_image, verifier_image, args.platform)
    summary = {}
    for probe in names:
        spec = PROBES[probe]
        name = f"{probe}-{stamp}"
        hold = (
            contextlib.nullcontext() if args.no_lock else spike.heavy(f"probe {name}")
        )
        try:
            with hold:
                if "runner" in spec:
                    checked = spec["runner"](args.agent_image, name)
                    summary[probe] = {
                        "trial": name,
                        "expected": spec["expect"],
                        **checked,
                    }
                    summary_path.write_text(json.dumps(summary, indent=1, default=str))
                    print(f"{probe}: {'HELD' if checked.get('held') else 'DID NOT HOLD'} "
                          f"{json.dumps(checked, default=str)[:400]}")  # fmt: skip
                    continue
                result = simulate_trial.run_trial(
                    name, agent_image=args.agent_image, verifier_image=verifier_image, platform=args.platform,
                    keep=args.keep, **spec["params"],
                )  # fmt: skip
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - a probe that cannot run is its own record
            summary[probe] = {
                "trial": name,
                "expected": spec["expect"],
                "held": False,
                "error": repr(exc)[:500],
            }
            summary_path.write_text(json.dumps(summary, indent=1, default=str))
            print(f"{probe}: COULD NOT RUN {exc!r}"[:600])
            continue
        rec = record_of(name)
        checked = (
            spec["check"](result, rec, name)
            if spec.get("with_name")
            else spec["check"](result, rec)
        )
        summary[probe] = {"trial": name, "expected": spec["expect"], **checked}
        summary_path.write_text(json.dumps(summary, indent=1, default=str))
        print(
            f"{probe}: {'HELD' if checked['held'] else 'DID NOT HOLD'} {json.dumps(checked, default=str)[:400]}"
        )
    print(f"summary: {summary_path}")


if __name__ == "__main__":
    main()
