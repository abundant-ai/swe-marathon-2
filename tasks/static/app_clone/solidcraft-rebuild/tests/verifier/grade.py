"""Live-gold A/B differential grader for solidcraft-rebuild.

Security & isolation invariants:
- `/data` and `/opt/gold-cargo` remain `0700 root:root`; `/opt/gold` is `0750 root:goldcmp`.
- Per-case minimal input staging: `/data/cases` and `/data/assets` are NEVER copied into a
  world-readable tree. Only the specific fixture files referenced by a single case are staged
  into a per-case directory owned `root:<sub_uid>` mode `0750` and deleted after that case.
- Exclusive UID leasing: each concurrent worker thread leases a unique unprivileged UID from
  `SUB_WORKER_UIDS` via a `Queue` and returns it only after `kill_user(sub_uid)` and cleanup.
- Per-invocation authenticated Xvfb displays: Gold and Submission NEVER share an X display.
  Each GUI run gets its own fresh `Xvfb` with a random `-auth` cookie (`0600` owned by root
  for Gold, or by `sub_uid` for Submission) and fresh `openbox`, torn down in `finally`.
- Fail-closed manifest verification: `/data/cases/manifest.json` must match the exact total
  case count, family set, per-family counts, and unique case IDs before grading begins.
- Strict Gold A/B gate: enforces declared `expect_rc` and mandatory presence of every declared
  output on BOTH Gold A and Gold B; fails closed with `EvaluationError` on any violation.
- Calibrated performance (`kind == "perf"`): checks output correctness first, then compares
  median wall-clock time across 3 runs of Gold vs Submission against a relative budget.
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import queue
import re
import secrets
import shutil
import stat
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any

from .compare import compare_output_file, extract_urdf_mesh_refs
from .contracts import EvaluationError, VerificationContext
from .harness import NETNS, kill_user, netns_works, reset_shared_paths, setarch_prefix

SUB_WORKER_UIDS = (10001, 10003, 10004, 10005)
MAX_STAGE_BYTES = 64 * 1024 * 1024
CASE_TIMEOUT_S = 240
PERF_REPEATS = 3
_ASSET_REF_RE = re.compile(r"\{ASSETS_DIR\}/([A-Za-z0-9_./+-]+)")


def validate_manifest(cases_root: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Load and validate all case.json files against manifest.json; fail closed on any mismatch."""
    manifest_path = cases_root / "manifest.json"
    if not manifest_path.is_file():
        raise EvaluationError(f"missing manifest.json under {cases_root}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    declared_total = int(manifest.get("total", -1))
    declared_fams: dict[str, int] = {str(k): int(v) for k, v in (manifest.get("families") or {}).items()}
    if declared_total <= 0 or not declared_fams or sum(declared_fams.values()) != declared_total:
        raise EvaluationError("invalid manifest.json totals or families")

    case_files = sorted(cases_root.glob("*/*/case.json"))
    actual_fams: dict[str, int] = {}
    seen_ids: set[str] = set()
    loaded: list[tuple[Path, dict[str, Any]]] = []
    for cf in case_files:
        spec = json.loads(cf.read_text(encoding="utf-8"))
        fam = str(spec["family"])
        cid = f"{fam}__{spec['id']}"
        if cf.parent.parent.name != fam or cf.parent.name != spec["id"]:
            raise EvaluationError(f"case path mismatch for {cf}: declared {cid}")
        if cid in seen_ids:
            raise EvaluationError(f"duplicate case id: {cid}")
        seen_ids.add(cid)
        actual_fams[fam] = actual_fams.get(fam, 0) + 1
        loaded.append((cf, spec))

    if len(loaded) != declared_total or actual_fams != declared_fams:
        raise EvaluationError(
            f"manifest mismatch: declared {declared_total} ({declared_fams}) "
            f"vs discovered {len(loaded)} ({actual_fams})"
        )
    return loaded


def stage_regular_file_safe(root: Path, rel: str, dest: Path) -> tuple[bool, str]:
    """Copy `root/rel` to `dest` using component-by-component dir_fd + O_NOFOLLOW."""
    if not rel or rel.startswith("/") or ".." in Path(rel).parts:
        return False, "invalid relative path"
    parts = Path(rel).parts
    dir_fd = -1
    fd = -1
    try:
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = nxt
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return False, "not a regular file"
        if st.st_size > MAX_STAGE_BYTES:
            return False, f"file exceeds {MAX_STAGE_BYTES} bytes"
        dest.parent.mkdir(parents=True, exist_ok=True)
        total = 0
        with dest.open("wb") as out:
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_STAGE_BYTES:
                    return False, "file grew past size cap"
                out.write(chunk)
        return True, "ok"
    except OSError as e:
        return False, f"os error: {e.strerror or e}"
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if dir_fd >= 0:
            try:
                os.close(dir_fd)
            except OSError:
                pass


def _expand(text: str, case_dir: Path, work_dir: Path, assets_dir: Path) -> str:
    return (
        text.replace("{CASE_DIR}", str(case_dir))
        .replace("{WORK_DIR}", str(work_dir))
        .replace("{ASSETS_DIR}", str(assets_dir))
    )


def _stage_case_inputs(
    spec: dict[str, Any],
    src_case_dir: Path,
    src_assets_dir: Path,
    stage_root: Path,
    *,
    uid: int | None,
) -> tuple[Path, Path]:
    """Stage ONLY the input files referenced by this single case into a private per-case folder."""
    if stage_root.exists():
        shutil.rmtree(stage_root)
    staged_case = stage_root / "case"
    staged_assets = stage_root / "assets"
    staged_case.mkdir(parents=True, exist_ok=True)
    staged_assets.mkdir(parents=True, exist_ok=True)

    # Copy only input data files from src_case_dir (never case.json metadata)
    for child in src_case_dir.iterdir():
        if child.name == "case.json" or child.is_symlink():
            continue
        dest = staged_case / child.name
        if child.is_dir():
            shutil.copytree(child, dest, symlinks=False)
        elif child.is_file():
            shutil.copy2(child, dest)

    # Discover all `{ASSETS_DIR}/<rel>` references in args, script, or input JSON files
    blobs: list[str] = []
    for a in spec.get("args", []):
        blobs.append(str(a))
    if isinstance(spec.get("script"), str):
        blobs.append(spec["script"])
    for fn in ("script.json", "part.json"):
        p = src_case_dir / fn
        if p.is_file():
            blobs.append(p.read_text(encoding="utf-8", errors="replace"))

    refs: set[str] = set()
    for blob in blobs:
        for m in _ASSET_REF_RE.finditer(blob):
            rel = m.group(1).rstrip("\"',;)")
            if rel and ".." not in Path(rel).parts:
                refs.add(rel)

    src_assets_resolved = src_assets_dir.resolve()
    staged_rels: set[str] = set()
    pending_dirs: list[Path] = []

    def _stage_rel(rel_path: str) -> None:
        if rel_path in staged_rels:
            return
        src = src_assets_dir / rel_path
        if not src.exists() or src.is_symlink():
            raise EvaluationError(f"referenced asset missing or invalid: {rel_path}")
        resolved = src.resolve()
        try:
            resolved.relative_to(src_assets_resolved)
        except ValueError as exc:
            raise EvaluationError(f"referenced asset escapes assets root: {rel_path}") from exc
        dst = staged_assets / rel_path
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, symlinks=False, dirs_exist_ok=True)
            pending_dirs.append(resolved)
        elif src.is_file():
            shutil.copy2(src, dst)
        staged_rels.add(rel_path)

    for rel in sorted(refs):
        _stage_rel(rel)

    # Transitively stage relative recipe dependencies (e.g. `"base": "../../01-primitives/001-box"`
    # in tests/kernel-cases/*/recipe.json) while never exposing unrelated cases or fixtures.
    def _iter_rel_refs(val: Any) -> list[str]:
        out: list[str] = []
        if isinstance(val, str):
            if "../" in val or val.startswith("./"):
                out.append(val)
        elif isinstance(val, dict):
            for k, v in val.items():
                if k == "base" and isinstance(v, str) and ("/" in v or v.startswith(".")):
                    out.append(v)
                else:
                    out.extend(_iter_rel_refs(v))
        elif isinstance(val, list):
            for item in val:
                out.extend(_iter_rel_refs(item))
        return out

    while pending_dirs:
        cur_dir = pending_dirs.pop()
        for jf in sorted(cur_dir.rglob("*.json")):
            if jf.is_symlink() or not jf.is_file():
                continue
            try:
                data = json.loads(jf.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError):
                continue
            for rel_ref in _iter_rel_refs(data):
                cand = (jf.parent / rel_ref).resolve()
                try:
                    cand_rel = cand.relative_to(src_assets_resolved).as_posix()
                except ValueError:
                    continue
                if cand.exists() and not cand.is_symlink():
                    _stage_rel(cand_rel)

    if uid is not None and os.geteuid() == 0:
        # Owned root:<uid>, group read/traverse only, zero world access -> isolated from all other UIDs
        subprocess.run(["chown", "-R", f"0:{uid}", str(stage_root)], check=True)
        subprocess.run(["chmod", "-R", "u+rwX,g+rX,g-w,o-rwx", str(stage_root)], check=True)
    elif os.geteuid() == 0:
        subprocess.run(["chown", "-R", "0:0", str(stage_root)], check=True)
        subprocess.run(["chmod", "-R", "go-rwx", str(stage_root)], check=True)
    return staged_case, staged_assets


class _IsolatedXvfb:
    """Per-invocation private authenticated Xvfb + openbox session (never shared across runs)."""

    def __init__(self, display_num: int, auth_dir: Path, uid: int | None) -> None:
        self.display = f":{display_num}"
        self.auth_dir = auth_dir
        self.uid = uid
        self.auth_file = auth_dir / f"Xauthority.{display_num}"
        self.xvfb: subprocess.Popen[bytes] | None = None
        self.ob: subprocess.Popen[bytes] | None = None

    def __enter__(self) -> tuple[str, str]:
        self.auth_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.geteuid() == 0:
            owner = self.uid if self.uid is not None else 0
            os.chown(self.auth_dir, owner, owner)
            os.chmod(self.auth_dir, 0o700)
        self.auth_file.unlink(missing_ok=True)
        self.auth_file.touch(mode=0o600)
        cookie = secrets.token_hex(16)
        r = subprocess.run(
            ["xauth", "-f", str(self.auth_file), "add", self.display, ".", cookie],
            capture_output=True, text=True, check=False,
        )
        if r.returncode != 0:
            raise EvaluationError(f"xauth failed for {self.display}: {r.stderr.strip()}")
        if os.geteuid() == 0:
            owner = self.uid if self.uid is not None else 0
            os.chown(self.auth_file, owner, owner)
            os.chmod(self.auth_file, 0o600)

        self.xvfb = subprocess.Popen(
            [
                "Xvfb", self.display, "-screen", "0", "1280x800x24",
                "-auth", str(self.auth_file),
                "+extension", "GLX", "+render", "-nolisten", "tcp",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        sock = Path(f"/tmp/.X11-unix/X{self.display[1:]}")
        for _ in range(40):
            if sock.is_socket():
                break
            time.sleep(0.1)
        if self.xvfb.poll() is not None or not sock.is_socket():
            raise EvaluationError(f"Xvfb {self.display} failed to start")
        if os.geteuid() == 0 and self.uid is None:
            os.chmod(sock, 0o600)

        ob_env = {
            "PATH": "/usr/bin:/bin",
            "DISPLAY": self.display,
            "XAUTHORITY": str(self.auth_file),
            "HOME": str(self.auth_dir),
        }
        who: dict[str, Any] = (
            {"user": self.uid, "group": self.uid, "extra_groups": []}
            if (self.uid is not None and os.geteuid() == 0)
            else {}
        )
        self.ob = subprocess.Popen(
            ["openbox"], env=ob_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **who,
        )
        time.sleep(0.4)
        return self.display, str(self.auth_file)

    def __exit__(self, *_: object) -> None:
        for proc in (self.ob, self.xvfb):
            if proc is not None:
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        proc.kill()
                        proc.wait(timeout=5)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
        self.auth_file.unlink(missing_ok=True)
        Path(f"/tmp/.X{self.display[1:]}-lock").unlink(missing_ok=True)
        Path(f"/tmp/.X11-unix/X{self.display[1:]}").unlink(missing_ok=True)


def _run_case_once(
    spec: dict[str, Any],
    case_dir: Path,
    work_dir: Path,
    assets_dir: Path,
    bin_dir: Path,
    *,
    uid: int | None,
    display: str | None,
    xauthority: str | None,
    arch_wrap: list[str],
) -> tuple[int, bool, float, bytes, bytes]:
    """Execute one case under either root (gold) or an isolated worker UID (submission)."""
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    home_dir = work_dir / ".home"
    home_dir.mkdir(exist_ok=True)

    run_case_dir = case_dir
    script_json = case_dir / "script.json"
    if script_json.exists():
        raw = script_json.read_text(encoding="utf-8")
        if "{WORK_DIR}" in raw or "{CASE_DIR}" in raw or "{ASSETS_DIR}" in raw:
            run_case_dir = work_dir / ".case"
            run_case_dir.mkdir(exist_ok=True)
            (run_case_dir / "script.json").write_text(
                _expand(raw, case_dir, work_dir, assets_dir),
                encoding="utf-8",
            )

    if uid is not None:
        subprocess.run(["chown", "-R", f"{uid}:{uid}", str(work_dir)], check=True)
        os.chmod(work_dir, 0o700)

    cli_bin = bin_dir / "solidcraft-cli"
    gui_bin = bin_dir / "solidcraft"
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home_dir),
        "TMPDIR": str(home_dir),
        "XDG_CONFIG_HOME": str(home_dir / ".config"),
        "XDG_DATA_HOME": str(home_dir / ".local/share"),
        "XDG_CACHE_HOME": str(home_dir / ".cache"),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "CLI": str(cli_bin),
        "GUI_BIN": str(gui_bin),
        "WORK_DIR": str(work_dir),
        "CASE_DIR": str(run_case_dir),
        "ASSETS_DIR": str(assets_dir),
        "LP_NUM_THREADS": "1",
    }
    if display:
        env["DISPLAY"] = display
    if xauthority:
        env["XAUTHORITY"] = xauthority
    env.update(spec.get("env", {}))

    prefix: list[str] = []
    if uid is not None and netns_works(uid):
        prefix.extend(NETNS)
    prefix.extend(arch_wrap)

    who: dict[str, Any] = {}
    if uid is not None:
        who = {"user": uid, "group": uid, "extra_groups": []}

    kind = spec["kind"]
    t0 = time.monotonic()
    timed_out = False
    stdout = b""
    stderr = b""
    rc = -1
    try:
        if kind in ("cli", "perf"):
            args = [_expand(a, run_case_dir, work_dir, assets_dir) for a in spec["args"]]
            stdin_text = spec.get("stdin")
            stdin_bytes = stdin_text.encode("utf-8") if isinstance(stdin_text, str) else None
            p = subprocess.run(
                [*prefix, str(cli_bin), *args],
                input=stdin_bytes,
                capture_output=True,
                env=env,
                timeout=CASE_TIMEOUT_S,
                check=False,
                **who,
            )
            rc, stdout, stderr = p.returncode, p.stdout, p.stderr
        elif kind in ("shell", "gui"):
            script = _expand(spec["script"], run_case_dir, work_dir, assets_dir)
            p = subprocess.run(
                [*prefix, "bash", "-c", script],
                capture_output=True,
                env=env,
                timeout=CASE_TIMEOUT_S,
                check=False,
                **who,
            )
            rc, stdout, stderr = p.returncode, p.stdout, p.stderr
        else:
            raise EvaluationError(f"unsupported case kind: {kind}")
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        rc = 124
        stdout = exc.stdout or b""
        stderr = (exc.stderr or b"") + b"\nTIMEOUT\n"
    except OSError as exc:
        if uid is None:
            raise EvaluationError(f"gold launch failed: {exc}") from exc
        rc = 127
        stderr = f"candidate launch error: {exc}\n".encode()

    dt = round(time.monotonic() - t0, 3)
    return rc, timed_out, dt, stdout, stderr


def _run_with_evidence(
    spec: dict[str, Any],
    case_dir: Path,
    work_dir: Path,
    ev_dir: Path,
    assets_dir: Path,
    bin_dir: Path,
    *,
    uid: int | None,
    display: str | None,
    xauthority: str | None,
    arch_wrap: list[str],
) -> dict[str, Any]:
    ev_dir.mkdir(parents=True, exist_ok=True)
    rc, timed_out, dt, stdout, stderr = _run_case_once(
        spec, case_dir, work_dir, assets_dir, bin_dir,
        uid=uid, display=display, xauthority=xauthority, arch_wrap=arch_wrap,
    )
    (ev_dir / "stdout.txt").write_bytes(stdout)
    (ev_dir / "stderr.txt").write_bytes(stderr)
    staged: dict[str, Path] = {}
    stage_errors: dict[str, str] = {}
    for rel in spec.get("outputs", []):
        if rel in ("stdout.txt", "stderr.txt"):
            staged[rel] = ev_dir / rel
            continue
        dest = ev_dir / "files" / rel
        if uid is not None:
            ok, why = stage_regular_file_safe(work_dir, rel, dest)
            if ok:
                staged[rel] = dest
            else:
                stage_errors[rel] = why
        else:
            src = work_dir / rel
            if src.is_file() and not src.is_symlink():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                staged[rel] = dest
            else:
                stage_errors[rel] = "missing or non-regular file"
    return {"rc": rc, "timed_out": timed_out, "wall_s": dt, "staged": staged, "stage_errors": stage_errors}


def _verify_export_byte_reports(staged: dict[str, Path]) -> tuple[bool, str]:
    """Ensure every JSON export report's `bytes` matches the actual staged output file size."""
    by_rel = {rel.replace("\\", "/"): p for rel, p in staged.items() if p.is_file()}
    by_name: dict[str, list[Path]] = {}
    for rel, p in by_rel.items():
        by_name.setdefault(Path(rel).name, []).append(p)

    def _walk(node: Any) -> str | None:
        if isinstance(node, dict):
            raw_path = node.get("path")
            raw_bytes = node.get("bytes")
            if isinstance(raw_path, str) and "bytes" in node:
                norm_p = raw_path.replace("\\", "/")
                matched: Path | None = None
                for rel, sp in by_rel.items():
                    if norm_p == rel or norm_p.endswith("/" + rel):
                        matched = sp
                        break
                if matched is None:
                    cands = by_name.get(Path(norm_p).name, [])
                    if len(cands) == 1:
                        matched = cands[0]
                if matched is not None:
                    actual = matched.stat().st_size
                    if not isinstance(raw_bytes, int) or isinstance(raw_bytes, bool) or raw_bytes != actual:
                        return f"reported bytes={raw_bytes!r} != actual {actual} for {matched.name}"
            for v in node.values():
                err = _walk(v)
                if err is not None:
                    return err
        elif isinstance(node, list):
            for item in node:
                err = _walk(item)
                if err is not None:
                    return err
        return None

    for rel, p in staged.items():
        if Path(rel).suffix.lower() != ".json" or not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError, RecursionError):
            continue
        try:
            err = _walk(data)
        except RecursionError:
            return False, f"{rel}:json_too_deep"
        if err is not None:
            return False, f"{rel}:{err}"
    return True, "ok"


def _verify_urdf_mesh_sidecars(staged: dict[str, Path]) -> tuple[bool, str]:
    """Ensure every mesh referenced by any staged `.urdf` exists as a non-empty staged companion output."""
    staged_norm = {rel.replace("\\", "/"): p for rel, p in staged.items() if p.is_file()}
    for rel, p in staged_norm.items():
        if Path(rel).suffix.lower() != ".urdf":
            continue
        urdf_dir = Path(rel).parent
        refs = extract_urdf_mesh_refs(p.read_text(encoding="utf-8", errors="replace"))
        for fn in refs:
            # Strip optional package:// or file:// prefix only if relative filename check fails; reject escaping paths
            if fn.startswith("/") or ".." in Path(fn).parts:
                return False, f"{rel}:invalid_mesh_ref:{fn}"
            expected_rel = (urdf_dir / fn).as_posix() if str(urdf_dir) != "." else fn
            target = staged_norm.get(expected_rel)
            if target is None or not target.is_file() or target.stat().st_size <= 0:
                return False, f"{rel}:missing_companion_mesh:{expected_rel}"
    return True, "ok"


def _perf_score(gold_s: float, sub_s: float) -> float:
    """Calibrated relative runtime score: 1.0 within budget, linear decay to 0.0 at 2x budget."""
    budget = max(3.0, 4.0 * gold_s)
    hard = max(12.0, 8.0 * gold_s)
    if sub_s <= budget:
        return 1.0
    if sub_s >= hard:
        return 0.0
    return max(0.0, min(1.0, (hard - sub_s) / (hard - budget)))


def grade_all(context: VerificationContext) -> dict[str, Any]:
    """Run live A/B gold check + submission grading across all deterministic families."""
    reset_shared_paths(context.run, (*SUB_WORKER_UIDS, 10002))

    # Fail-closed manifest verification before running any case
    all_cases = validate_manifest(context.data / "cases")

    # Root-owned traversable parent directories; per-case subdirs are strictly root:<uid> 0750 or <uid>:<uid> 0700
    for parent_dir in (Path("/tmp/solidcraft-inputs"), Path("/work"), Path("/work/sub")):
        parent_dir.mkdir(parents=True, exist_ok=True, mode=0o755)
        if os.geteuid() == 0:
            os.chown(parent_dir, 0, 0)
            os.chmod(parent_dir, 0o755)

    arch_wrap = setarch_prefix()
    gold_bin = context.gold / "bin"
    gold_cli = gold_bin / "solidcraft-cli"
    sub_bin = context.app / "bin"
    src_assets = context.data / "assets"

    non_gui: list[tuple[Path, dict[str, Any]]] = []
    gui_cases: list[tuple[Path, dict[str, Any]]] = []
    perf_cases: list[tuple[Path, dict[str, Any]]] = []
    for cf, spec in all_cases:
        if spec["kind"] == "gui":
            gui_cases.append((cf, spec))
        elif spec["kind"] == "perf":
            perf_cases.append((cf, spec))
        else:
            non_gui.append((cf, spec))

    # Exclusive UID lease pool so concurrent workers NEVER collide on UID or pkill each other
    uid_pool: queue.Queue[int] = queue.Queue()
    for u in SUB_WORKER_UIDS:
        uid_pool.put(u)

    def eval_one(cf: Path, spec: dict[str, Any], gui_slot: int | None = None) -> dict[str, Any]:
        fam = spec["family"]
        cid = f"{fam}__{spec['id']}"
        is_gui = spec["kind"] == "gui"
        is_perf = spec["kind"] == "perf"
        expect_rc = spec.get("expect_rc")
        allow_nz = bool(spec.get("allow_nonzero", False))
        required_outs = list(spec.get("outputs", []))

        gold_stage_root = context.run / "inputs_gold" / cid
        gold_a_work = context.run / "gold_a" / cid
        gold_b_work = context.run / "gold_b" / cid
        gold_a_ev = context.run / "ev_gold_a" / cid
        gold_b_ev = context.run / "ev_gold_b" / cid
        sub_ev = context.run / "ev_sub" / cid

        # Phase 1: Gold A and Gold B live stability + declared-expectation gate (1 retry)
        gold_case_dir, gold_assets_dir = _stage_case_inputs(
            spec, cf.parent, src_assets, gold_stage_root, uid=None,
        )
        stable = False
        ga = gb = None
        unstable_reasons: list[str] = []
        gold_times: list[float] = []
        try:
            for attempt in range(2):
                if is_gui:
                    assert gui_slot is not None
                    with _IsolatedXvfb(110 + gui_slot * 3, context.run / "xauth" / f"ga_{cid}", uid=None) as (disp, xa):
                        ga = _run_with_evidence(
                            spec, gold_case_dir, gold_a_work, gold_a_ev, gold_assets_dir, gold_bin,
                            uid=None, display=disp, xauthority=xa, arch_wrap=arch_wrap,
                        )
                    with _IsolatedXvfb(111 + gui_slot * 3, context.run / "xauth" / f"gb_{cid}", uid=None) as (disp, xa):
                        gb = _run_with_evidence(
                            spec, gold_case_dir, gold_b_work, gold_b_ev, gold_assets_dir, gold_bin,
                            uid=None, display=disp, xauthority=xa, arch_wrap=arch_wrap,
                        )
                else:
                    ga = _run_with_evidence(
                        spec, gold_case_dir, gold_a_work, gold_a_ev, gold_assets_dir, gold_bin,
                        uid=None, display=None, xauthority=None, arch_wrap=arch_wrap,
                    )
                    gb = _run_with_evidence(
                        spec, gold_case_dir, gold_b_work, gold_b_ev, gold_assets_dir, gold_bin,
                        uid=None, display=None, xauthority=None, arch_wrap=arch_wrap,
                    )

                unstable_reasons = []
                if ga["timed_out"] or gb["timed_out"]:
                    unstable_reasons.append("gold_timeout")
                elif ga["rc"] != gb["rc"]:
                    unstable_reasons.append(f"rc:{ga['rc']}!={gb['rc']}")
                elif expect_rc is not None and ga["rc"] != int(expect_rc):
                    unstable_reasons.append(f"gold_rc:{ga['rc']}!=expect:{expect_rc}")
                elif not allow_nz and expect_rc is None and ga["rc"] != 0:
                    unstable_reasons.append(f"gold_unexpected_nonzero:{ga['rc']}")
                else:
                    for rel in required_outs:
                        pa = ga["staged"].get(rel)
                        pb = gb["staged"].get(rel)
                        if pa is None or pb is None:
                            unstable_reasons.append(
                                f"gold_missing:{rel}({ga['stage_errors'].get(rel)}/{gb['stage_errors'].get(rel)})"
                            )
                        else:
                            ok, why = compare_output_file(
                                rel,
                                pa,
                                pb,
                                gold_cli,
                                (str(gold_a_work), str(gold_assets_dir), str(gold_case_dir)),
                                (str(gold_b_work), str(gold_assets_dir), str(gold_case_dir)),
                                is_gui=is_gui,
                            )
                            if not ok:
                                unstable_reasons.append(f"{rel}:{why}")
                if not unstable_reasons:
                    stable = True
                    gold_times = [ga["wall_s"], gb["wall_s"]]
                    if is_perf:
                        for rep in range(max(0, PERF_REPEATS - 2)):
                            gr = _run_with_evidence(
                                spec, gold_case_dir, gold_b_work, context.run / f"ev_gold_rep{rep}" / cid,
                                gold_assets_dir, gold_bin,
                                uid=None, display=None, xauthority=None, arch_wrap=arch_wrap,
                            )
                            if gr["timed_out"] or gr["rc"] != ga["rc"]:
                                raise EvaluationError(f"gold perf repeat {rep} failed on {cid}")
                            for rel in required_outs:
                                pa = ga["staged"].get(rel)
                                pb = gr["staged"].get(rel)
                                if pa is None or pb is None:
                                    raise EvaluationError(f"gold perf repeat {rep} missing {rel} on {cid}")
                                ok_r, why_r = compare_output_file(
                                    rel, pa, pb, gold_cli,
                                    (str(gold_a_work), str(gold_assets_dir), str(gold_case_dir)),
                                    (str(gold_b_work), str(gold_assets_dir), str(gold_case_dir)),
                                    is_gui=is_gui,
                                )
                                if not ok_r:
                                    raise EvaluationError(f"gold perf repeat {rep} unstable {rel} ({why_r}) on {cid}")
                            gold_times.append(gr["wall_s"])
                    break
                if attempt == 0:
                    time.sleep(0.2)
            if not stable or ga is None:
                raise EvaluationError(f"gold unstable or failed expectations on {cid}: {unstable_reasons}")
        finally:
            shutil.rmtree(gold_stage_root, ignore_errors=True)
            shutil.rmtree(gold_b_work, ignore_errors=True)

        # Phase 2: Submission run under an exclusively leased worker UID + per-case isolated inputs + NETNS
        sub_uid = uid_pool.get()
        sub_stage_root = Path("/tmp/solidcraft-inputs") / f"u{sub_uid}_{cid}"
        sub_work = Path("/work/sub") / f"u{sub_uid}_{cid}"
        sub_xauth_dir = Path("/tmp/solidcraft-inputs") / f"xauth_u{sub_uid}_{cid}"
        try:
            sub_case_dir, sub_assets_dir = _stage_case_inputs(
                spec, cf.parent, src_assets, sub_stage_root, uid=sub_uid,
            )
            sub_times: list[float] = []
            sub_repeats: list[dict[str, Any]] = []
            if is_gui:
                assert gui_slot is not None
                with _IsolatedXvfb(112 + gui_slot * 3, sub_xauth_dir, uid=sub_uid) as (disp, xa):
                    sub = _run_with_evidence(
                        spec, sub_case_dir, sub_work, sub_ev, sub_assets_dir, sub_bin,
                        uid=sub_uid, display=disp, xauthority=xa, arch_wrap=arch_wrap,
                    )
            else:
                sub = _run_with_evidence(
                    spec, sub_case_dir, sub_work, sub_ev, sub_assets_dir, sub_bin,
                    uid=sub_uid, display=None, xauthority=None, arch_wrap=arch_wrap,
                )
                sub_times.append(sub["wall_s"])
                if is_perf and not sub["timed_out"] and sub["rc"] == ga["rc"]:
                    for rep in range(PERF_REPEATS - 1):
                        sr = _run_with_evidence(
                            spec, sub_case_dir, sub_work, context.run / f"ev_sub_rep{rep}" / cid,
                            sub_assets_dir, sub_bin,
                            uid=sub_uid, display=None, xauthority=None, arch_wrap=arch_wrap,
                        )
                        sub_repeats.append(sr)
                        if sr["timed_out"] or sr["rc"] != ga["rc"]:
                            sub = sr
                            break
                        sub_times.append(sr["wall_s"])
            kill_user(sub_uid)

            # Score: exit-code gate, then per-output component fraction (never credit missing outputs)
            if sub["timed_out"] or sub["rc"] != ga["rc"]:
                score = 0.0
                passed_c = 0
                total_c = max(1, len(required_outs))
                details = [f"rc:{sub['rc']}!=gold:{ga['rc']}"]
            else:
                if not required_outs:
                    score, passed_c, total_c, details = 1.0, 1, 1, ["rc_match"]
                else:
                    passed_c = 0
                    details = []
                    for rel in required_outs:
                        pr = ga["staged"].get(rel)
                        ps = sub["staged"].get(rel)
                        if pr is None or ps is None:
                            err_s = sub["stage_errors"].get(rel, "missing")
                            details.append(f"{rel}:missing({err_s})")
                        else:
                            ok, why = compare_output_file(
                                rel,
                                pr,
                                ps,
                                gold_cli,
                                (str(gold_a_work), str(gold_assets_dir), str(gold_case_dir)),
                                (str(sub_work), str(sub_assets_dir), str(sub_case_dir)),
                                is_gui=is_gui,
                            )
                            if ok:
                                passed_c += 1
                            else:
                                details.append(f"{rel}:{why}")
                    ok_bytes, why_bytes = _verify_export_byte_reports(sub["staged"])
                    if not ok_bytes:
                        details.append(f"export_bytes_mismatch:{why_bytes}")
                        passed_c = max(0, passed_c - 1)
                    ok_urdf, why_urdf = _verify_urdf_mesh_sidecars(sub["staged"])
                    if not ok_urdf:
                        details.append(f"urdf_sidecar_error:{why_urdf}")
                        passed_c = max(0, passed_c - 1)
                    total_c = len(required_outs)
                    score = passed_c / total_c

                if is_perf and score > 0.0:
                    # Every timed repeat must independently produce and match all required outputs.
                    rep_ok = len(sub_times) == PERF_REPEATS
                    if rep_ok:
                        for rep_idx, sr in enumerate(sub_repeats, start=2):
                            for rel in required_outs:
                                pr = ga["staged"].get(rel)
                                ps = sr["staged"].get(rel)
                                if pr is None or ps is None:
                                    rep_ok = False
                                    details.append(f"perf_rep{rep_idx}:{rel}:missing")
                                    break
                                ok_rep, why_rep = compare_output_file(
                                    rel,
                                    pr,
                                    ps,
                                    gold_cli,
                                    (str(gold_a_work), str(gold_assets_dir), str(gold_case_dir)),
                                    (str(sub_work), str(sub_assets_dir), str(sub_case_dir)),
                                    is_gui=is_gui,
                                )
                                if not ok_rep:
                                    rep_ok = False
                                    details.append(f"perf_rep{rep_idx}:{rel}:{why_rep}")
                                    break
                            if not rep_ok:
                                break
                    if not rep_ok:
                        score = 0.0
                        passed_c = 0
                    else:
                        g_med = statistics.median(gold_times)
                        s_med = statistics.median(sub_times)
                        p_factor = _perf_score(g_med, s_med)
                        score *= p_factor
                        details.append(f"perf:gold={g_med:.3f}s,sub={s_med:.3f}s,factor={p_factor:.3f}")
        finally:
            kill_user(sub_uid)
            shutil.rmtree(sub_stage_root, ignore_errors=True)
            shutil.rmtree(sub_xauth_dir, ignore_errors=True)
            shutil.rmtree(sub_work, ignore_errors=True)
            shutil.rmtree(gold_a_work, ignore_errors=True)
            uid_pool.put(sub_uid)

        return {
            "id": cid,
            "family": fam,
            "score": score,
            "passed_components": passed_c,
            "total_components": total_c,
            "gold_rc": ga["rc"],
            "sub_rc": sub["rc"],
            "details": details,
        }

    records: list[dict[str, Any]] = []
    n_workers = min(len(SUB_WORKER_UIDS), max(1, context.workers))
    with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as ex:
        futs = [ex.submit(eval_one, cf, spec, None) for cf, spec in non_gui]
        for fut in concurrent.futures.as_completed(futs):
            records.append(fut.result())

    # Run calibrated performance cases sequentially (zero CPU contention for fair timing)
    for cf, spec in perf_cases:
        records.append(eval_one(cf, spec, None))

    # Run GUI cases sequentially (each invocation gets its own authenticated Xvfb + openbox)
    for idx, (cf, spec) in enumerate(gui_cases):
        records.append(eval_one(cf, spec, idx))

    by_fam: dict[str, list[float]] = {}
    for rec in records:
        by_fam.setdefault(rec["family"], []).append(rec["score"])
    if not by_fam:
        raise EvaluationError("no families graded")
    family_scores = {f"family/{fam}": sum(vals) / len(vals) for fam, vals in sorted(by_fam.items())}
    deterministic = sum(family_scores.values()) / len(family_scores)
    reset_shared_paths(context.run, (*SUB_WORKER_UIDS, 10002))
    return {
        "deterministic": deterministic,
        "family_scores": family_scores,
        "total_cases": len(records),
        "cases": sorted(records, key=lambda r: r["id"]),
    }
