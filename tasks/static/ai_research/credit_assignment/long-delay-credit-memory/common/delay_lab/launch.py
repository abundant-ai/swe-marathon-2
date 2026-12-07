"""Run one training run in one quarter of the machine and report time and memory.

    python -m delay_lab.launch --agent delay_agent --instance delayed_tmaze/m5-c100-marked-s0.5 --seed 0
    python -m delay_lab.launch --agent ddqn_lstm --instance passive_tmaze/L100 --slot 1 --gpu

A run gets one slot: two CPU cores (slot ``k`` uses cores ``2k`` and
``2k+1`` when they exist), two threads per numerical library, and with
``--gpu`` a quarter of the GPU's compute and 18 GB of its memory through
CUDA MPS (an MPS control daemon must be running; see the README). Without
``--gpu`` the GPU is not visible to the run. The training run is stopped at its
time limit, 1 minute plus 4 minutes per 1,000 steps of ``max_episode_steps``,
and the trained policy is then evaluated on 1,000 episodes.

The report (printed, and written to ``--out`` if given) holds the normalized
return, the exact quantities, wall time, peak resident memory of the run's
processes, peak GPU memory when PyTorch used the GPU, and the median
``Policy.step`` time for 256 copies.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

SLOT_RAM_BYTES = 16 * 2**30
SLOT_GPU_MEMORY = "18G"
SLOT_GPU_PERCENT = 25


def slot_environment(slot: int, gpu: bool) -> dict[str, str]:
    """Environment variables that confine a run to its slot."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("CUDA_MPS")}
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        env[name] = "2"
    if gpu:
        env["CUDA_MPS_ACTIVE_THREAD_PERCENTAGE"] = str(SLOT_GPU_PERCENT)
        env["CUDA_MPS_PINNED_DEVICE_MEM_LIMIT"] = f"0={SLOT_GPU_MEMORY}"
    else:
        env["CUDA_VISIBLE_DEVICES"] = ""
    return env


def slot_cores(slot: int) -> set[int]:
    """The two cores of ``slot``, or every available core if the machine has fewer."""
    available = sorted(os.sched_getaffinity(0))
    wanted = {2 * slot, 2 * slot + 1} & set(available)
    return wanted or set(available)


def _peak_rss(pid: int) -> int:
    """Peak resident memory, in bytes, of a process and its descendants still running."""
    total = 0
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            stat = Path(f"/proc/{entry.name}/stat").read_text()
            if int(stat[stat.rindex(")") + 2:].split()[2]) != pid:  # process group
                continue
            for line in Path(f"/proc/{entry.name}/status").read_text().splitlines():
                if line.startswith("VmHWM:"):
                    total += int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError):
            continue
    return total


def _child(args: argparse.Namespace) -> int:
    """Inside the slot: train, evaluate, write the report."""
    import numpy as np

    from delay_lab.catalog import get
    from delay_lab.driver import train_and_evaluate
    from delay_lab.instance import Instance
    from delay_lab.references import load_agent

    instance = get(args.instance) if not args.instance.startswith("{") else Instance.from_dict(
        json.loads(args.instance))
    train = load_agent(args.agent)
    result = train_and_evaluate(train, instance, args.seed, episodes=args.episodes)
    gpu_peak = None
    if "torch" in sys.modules:
        torch = sys.modules["torch"]
        if torch.cuda.is_available() and torch.cuda.is_initialized():
            gpu_peak = int(torch.cuda.max_memory_allocated())
    ev = result.evaluation
    report: dict[str, Any] = {
        "agent": args.agent, "instance": instance.to_dict(), "seed": args.seed,
        "exact": asdict(instance.exact()), "train_seconds": result.train_seconds,
        "episodes_used": result.episodes_used, "normalized_return": ev.normalized_return,
        "normalized_stderr": ev.normalized_stderr, "mean_return": ev.mean_return,
        "decision_accuracy": ev.decision_accuracy, "accuracy_by_cue": ev.accuracy_by_cue,
        "value_gap": ev.value_gap, "exact_gap": ev.exact_gap,
        "median_step_seconds": float(np.median(ev.step_seconds)) if ev.step_seconds else None,
        "gpu_peak_bytes": gpu_peak}
    Path(args.report).write_text(json.dumps(report, default=float))
    return 0


def launch(agent: str, instance: str, seed: int, slot: int = 0, gpu: bool = False,
           episodes: int = 1000) -> dict[str, Any]:
    """Run one training run in a slot and return its report.

    Args:
        agent: ``delay_agent`` (imported from ``PYTHONPATH``) or a reference agent name.
        instance: A public instance name, or an instance as JSON (``Instance.to_dict``).
        seed: Training seed.
        slot: Slot index 0-3.
        gpu: Give the run a quarter of the GPU through MPS; otherwise hide the GPU.
        episodes: Evaluation episodes.

    Returns:
        The report; ``status`` is ``ok``, ``time_limit``, ``memory_limit``, or ``error``.
    """
    from delay_lab.catalog import get
    from delay_lab.driver import run_time_limit
    from delay_lab.instance import Instance

    inst = get(instance) if not instance.startswith("{") else Instance.from_dict(json.loads(instance))
    limit = run_time_limit(inst.max_episode_steps)
    with tempfile.TemporaryDirectory() as tmp:
        report_path = Path(tmp) / "report.json"
        cmd = [sys.executable, "-m", "delay_lab.launch", "--child", "--agent", agent, "--instance", instance,
               "--seed", str(seed), "--episodes", str(episodes), "--report", str(report_path)]
        cores = slot_cores(slot)
        start = time.monotonic()
        proc = subprocess.Popen(cmd, env=slot_environment(slot, gpu), process_group=0,
                                preexec_fn=lambda: os.sched_setaffinity(0, cores))
        status, peak = "ok", 0
        # The evaluation after training gets a generous allowance of its own.
        deadline = start + limit + 120.0 + 0.05 * inst.max_episode_steps
        while proc.poll() is None:
            peak = max(peak, _peak_rss(proc.pid))
            if peak >= SLOT_RAM_BYTES:
                status = "memory_limit"
            elif time.monotonic() > deadline:
                status = "time_limit"
            if status != "ok":
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                break
            time.sleep(0.5)
        report: dict[str, Any] = {"status": status, "time_limit_seconds": limit, "peak_rss_bytes": peak,
                                  "wall_seconds": time.monotonic() - start}
        if status == "ok":
            if proc.returncode != 0 or not report_path.exists():
                report["status"] = "error"
            else:
                report.update(json.loads(report_path.read_text()))
                if report["train_seconds"] > limit:
                    report["status"] = "time_limit"
    return report


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent", required=True)
    parser.add_argument("--instance", required=True)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--slot", type=int, default=0)
    parser.add_argument("--gpu", action="store_true")
    parser.add_argument("--episodes", type=int, default=1000)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--report", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        return _child(args)
    report = launch(args.agent, args.instance, args.seed, args.slot, args.gpu, args.episodes)
    text = json.dumps(report, indent=1, default=float)
    print(text)
    if args.out:
        args.out.write_text(text)
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
