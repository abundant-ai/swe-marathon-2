#!/usr/bin/env python3
"""Generate maximum-coverage, zero-overlap, balanced harvest cases for SolidCraft v0.77.0.

Produces a structured case tree under `<out_dir>/<family>/<case_id>/` with a `case.json`
manifest per case so both `scripts/harvest/run_cases.py` (A/B + llvm-cov) and
`tests/verifier/grade.py` (live-gold A/B differential grading) execute every case cleanly.

Design invariants:
- Zero train/test overlap with the 7 public starter examples in `/app/examples/*`.
- Excludes known upstream-failing cases (1 oracle case, 10 fillet kernel-cases, 2 intentionally
  failing regression scripts, and non-command `examples/studio/*.json` render job specs) so
  every positive case succeeds with `rc == 0` and 100% A/B determinism.
- Every family has >= 3 independent cases so equal-weight family averaging stays balanced.
"""
import argparse
import glob
import json
import os
from pathlib import Path

# Public starter examples shipped in `/app/examples/` — never used as held-out evaluation cases.
PUBLIC_STARTER_EXAMPLES = {
    "examples/bracket.json",
    "examples/chebyshev-motion-trace.json",
    "examples/material-card.json",
    "examples/material-finishes.json",
    "examples/render-studio.json",
    "examples/render-opaque-studio.json",
    "examples/render-path-studio.json",
}

EXCLUDED_ORACLE = {
    "80-fillet-taper-to-fit",
}

EXCLUDED_KERNEL_CASES = {
    "1080-fillet-equal-slope-basin-1-mm-rim-loop-4",
    "1080-fillet-sloped-basin-1-mm-rim-r4-2-edges",
    "1080-fillet-sloped-basin-1-mm-rim-r4-4-edges",
    "4782-fillet-bar-edge-wider-than-both-faces",
    "9-fillet-corner-curvature-with-reduce-fit",
    "9-fillet-corner-curvature-with-taper-fit",
    "cov-fillet-g2-corner-beside-a-cylinder",
    "cov-fillet-g2-five-edge-apex-corner",
    "cov-fillet-g2-four-edge-apex-corner",
    "cov-junction-boss-tilt-20-root-round",
}

EXCLUDED_EXAMPLES = {
    "examples/regressions/cut_up_to_face_leaves_skin.json",
    "examples/regressions/fuzz_seed_158_shell.json",
}

# Group the 19 upstream kernel-case areas into 6 balanced domain families (each >= 3 batches).
KC_AREA_GROUP = {
    "booleans": "kc_booleans_solids_ladder",
    "solids": "kc_booleans_solids_ladder",
    "ladder": "kc_booleans_solids_ladder",
    "fillets": "kc_fillets_continuity",
    "continuity": "kc_fillets_continuity",
    "crashes": "kc_fillets_continuity",
    "sweeps": "kc_sweeps_surfaces_shell",
    "surfaces": "kc_sweeps_surfaces_shell",
    "shell": "kc_sweeps_surfaces_shell",
    "tessellation": "kc_sweeps_surfaces_shell",
    "sheet-metal": "kc_sheet_plastic_frames_threads",
    "plastic": "kc_sheet_plastic_frames_threads",
    "frames": "kc_sheet_plastic_frames_threads",
    "threads": "kc_sheet_plastic_frames_threads",
    "assemblies": "kc_assemblies_construction_history",
    "construction": "kc_assemblies_construction_history",
    "history": "kc_assemblies_construction_history",
    "import": "kc_import_inspect",
    "inspect": "kc_import_inspect",
}

# Held-out multi-feature parametric mounting block (replaces public examples/bracket.json)
HELDOUT_MOUNTING_BLOCK = [
    {"command": "parameters.add", "params": {"name": "base_l", "expression": "96 mm"}},
    {"command": "parameters.add", "params": {"name": "base_w", "expression": "58 mm"}},
    {"command": "parameters.add", "params": {"name": "base_h", "expression": "14 mm"}},
    {"command": "solid.box", "params": {"length": "base_l", "width": "base_w", "height": "base_h", "body_name": "MountBlock"}},
    {"command": "solid.box", "params": {"length": 34, "width": "base_w", "height": 26, "corner": [0, 0, 14], "operation": "join"}},
    {"command": "solid.hole", "params": {"position": [17, 29, 40], "direction": [0, 0, -1], "diameter": 12, "type": "simple"}},
    {"command": "solid.hole", "params": {"position": [72, 16, 14], "direction": [0, 0, -1], "diameter": 8, "type": "simple"}},
    {"command": "solid.hole", "params": {"position": [72, 42, 14], "direction": [0, 0, -1], "diameter": 8, "type": "simple"}},
    {"command": "material.assign", "params": {"bodies": ["MountBlock"], "material": "Steel"}},
    {"command": "inspect.measure", "params": {}},
]

# Held-out studio showcase part (replaces public examples/render-*.json)
HELDOUT_STUDIO_PART = [
    {"command": "solid.box", "params": {"length": 76, "width": 48, "height": 16, "body_name": "Plinth"}},
    {"command": "solid.cylinder", "params": {"radius": 16, "height": 28, "base": [38, 24, 16], "operation": "join"}},
    {"command": "solid.hole", "params": {"position": [38, 24, 44], "direction": [0, 0, -1], "diameter": 14, "type": "simple"}},
    {"command": "solid.fillet", "params": {"edges": [{"body": "Plinth", "index": 0}], "radius": 3}},
    {"command": "material.assign", "params": {"bodies": ["Plinth"], "material": "Steel"}},
]

# Shared X11 window discovery for deterministic desktop tests: prefers the launched PID and its
# descendants on the isolated Xvfb, falling back to title and then the sole managed window.
_FIND_WID_SH = (
    'find_wid() {\n'
    '  local gpid="$1" w="" p="" hex=""\n'
    '  w=$(xdotool search --onlyvisible --pid "$gpid" 2>/dev/null | tail -n 1 || true)\n'
    '  if [ -z "$w" ]; then\n'
    '    for p in $(pgrep -P "$gpid" 2>/dev/null || true); do\n'
    '      w=$(xdotool search --onlyvisible --pid "$p" 2>/dev/null | tail -n 1 || true)\n'
    '      [ -n "$w" ] && break\n'
    '    done\n'
    '  fi\n'
    '  if [ -z "$w" ]; then\n'
    '    w=$(xdotool search --onlyvisible --name "SolidCraft" 2>/dev/null | head -n 1 || true)\n'
    '  fi\n'
    '  if [ -z "$w" ]; then\n'
    '    hex=$(wmctrl -l 2>/dev/null | awk \'NR==1{print $1}\' || true)\n'
    '    [ -n "$hex" ] && w=$((hex))\n'
    '  fi\n'
    '  printf \'%s\' "$w"\n'
    '}\n'
)

# Shared strict JSON-RPC 2.0 stdio session helper used by bridged GUI and plugin runtime cases.
# Enforces RFC 8259 parsing, exclusive result/error, outstanding/completed ID tracking (rejecting
# duplicate or unexpected replies), valid notification checks, and full stdout drain through EOF.
_STRICT_STDIO_MCP_PY = (
    'def _strict_loads(s):\n'
    '    def _bad_const(tok):\n'
    '        raise ValueError(f"non-standard JSON token: {tok}")\n'
    '    return json.loads(s, parse_constant=_bad_const)\n'
    'class StrictMcpStdio:\n'
    '    def __init__(self, proc):\n'
    '        self.proc = proc\n'
    '        self.pending = set()\n'
    '        self.completed = set()\n'
    '        self.notifications = []\n'
    '    def _id_key(self, oid):\n'
    '        assert oid is not None and not isinstance(oid, bool) and isinstance(oid, (int, str)), f"invalid id: {oid!r}"\n'
    '        return (type(oid), oid)\n'
    '    def _handle_line(self, ln):\n'
    '        raw = ln[:-1] if ln.endswith("\\n") else ln\n'
    '        if raw.endswith("\\r"):\n'
    '            raw = raw[:-1]\n'
    '        assert "\\r" not in raw, f"bare CR in JSON-RPC frame: {raw!r}"\n'
    '        if not raw.strip():\n'
    '            raise AssertionError("unexpected blank line in JSON-RPC stream")\n'
    '        obj = _strict_loads(raw)\n'
    '        assert isinstance(obj, dict) and obj.get("jsonrpc") == "2.0", f"invalid JSON-RPC envelope: {obj!r}"\n'
    '        if "id" not in obj:\n'
    '            assert isinstance(obj.get("method"), str) and "result" not in obj and "error" not in obj, f"invalid notification: {obj!r}"\n'
    '            self.notifications.append(obj)\n'
    '            return None\n'
    '        assert ("result" in obj) != ("error" in obj), f"response must have exclusive result/error: {obj!r}"\n'
    '        k = self._id_key(obj["id"])\n'
    '        assert k not in self.completed, f"duplicate JSON-RPC response id: {obj[\'id\']!r}"\n'
    '        assert k in self.pending, f"unexpected JSON-RPC response id: {obj[\'id\']!r}"\n'
    '        self.pending.remove(k)\n'
    '        self.completed.add(k)\n'
    '        return obj\n'
    '    def send_and_wait(self, msg, timeout=30.0):\n'
    '        assert self.proc.stdin and self.proc.stdout\n'
    '        has_id = "id" in msg\n'
    '        want_k = self._id_key(msg["id"]) if has_id else None\n'
    '        if want_k is not None:\n'
    '            assert want_k not in self.pending and want_k not in self.completed, f"reused request id: {msg[\'id\']!r}"\n'
    '            self.pending.add(want_k)\n'
    '        self.proc.stdin.write(json.dumps(msg) + "\\n")\n'
    '        self.proc.stdin.flush()\n'
    '        if not has_id:\n'
    '            return None\n'
    '        deadline = time.monotonic() + timeout\n'
    '        while True:\n'
    '            rem = deadline - time.monotonic()\n'
    '            if rem <= 0:\n'
    '                raise TimeoutError(f"MCP timeout waiting for id {msg[\'id\']}")\n'
    '            rdy, _, _ = select.select([self.proc.stdout], [], [], min(rem, 0.5))\n'
    '            if not rdy:\n'
    '                continue\n'
    '            ln = self.proc.stdout.readline()\n'
    '            if not ln:\n'
    '                err = self.proc.stderr.read() if self.proc.stderr else ""\n'
    '                raise SystemExit(f"MCP EOF waiting for id {msg[\'id\']}: {err}")\n'
    '            obj = self._handle_line(ln)\n'
    '            if obj is not None:\n'
    '                assert self._id_key(obj["id"]) == want_k, f"mismatched response id: {obj[\'id\']!r} != {msg[\'id\']!r}"\n'
    '                return obj\n'
    '    def finish(self, timeout=30.0):\n'
    '        assert self.proc.stdin and self.proc.stdout\n'
    '        self.proc.stdin.close()\n'
    '        deadline = time.monotonic() + timeout\n'
    '        while True:\n'
    '            rem = deadline - time.monotonic()\n'
    '            assert rem > 0, "timed out draining MCP stdout"\n'
    '            rdy, _, _ = select.select([self.proc.stdout], [], [], min(rem, 1.0))\n'
    '            if not rdy:\n'
    '                if self.proc.poll() is not None:\n'
    '                    break\n'
    '                continue\n'
    '            ln = self.proc.stdout.readline()\n'
    '            if not ln:\n'
    '                break\n'
    '            extra = self._handle_line(ln)\n'
    '            assert extra is None, f"unexpected trailing JSON-RPC response: {extra!r}"\n'
    '        rc = self.proc.wait(timeout=max(1.0, deadline - time.monotonic()))\n'
    '        assert rc == 0, f"MCP client exited rc={rc}: {self.proc.stderr.read() if self.proc.stderr else \'\'}"\n'
    '        assert not self.pending, f"unanswered JSON-RPC ids: {self.pending}"\n'
)


def write_case(out_dir: Path, family: str, case_id: str, spec: dict) -> None:
    cdir = out_dir / family / case_id
    cdir.mkdir(parents=True, exist_ok=True)
    spec = {"family": family, "id": case_id, **spec}
    (cdir / "case.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")


def write_script_case(
    out_dir: Path,
    family: str,
    case_id: str,
    steps: list[dict],
    extra_args: list[str] | None = None,
    outputs: list[str] | None = None,
    expect_rc: int = 0,
    env: dict[str, str] | None = None,
) -> None:
    cdir = out_dir / family / case_id
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "script.json").write_text(json.dumps(steps, indent=2), encoding="utf-8")
    args = ["run", "{CASE_DIR}/script.json", "--results", "--json-out", "{WORK_DIR}/results.json"]
    if extra_args:
        args.extend(extra_args)
    write_case(
        out_dir,
        family,
        case_id,
        {
            "kind": "cli",
            "args": args,
            "outputs": ["results.json", *(outputs or [])],
            "expect_rc": expect_rc,
            "env": env or {},
        },
    )


def add_upstream_cases(src_root: Path, out_dir: Path) -> dict[str, int]:
    counts: dict[str, int] = {}

    def bump(fam: str) -> None:
        counts[fam] = counts.get(fam, 0) + 1

    # 1. Upstream tests/oracle/* (90 passing analytic oracle cases in 6 batches of 15)
    oracle_dirs = sorted(
        d
        for d in glob.glob(str(src_root / "tests/oracle/*"))
        if os.path.isdir(d) and os.path.basename(d) not in EXCLUDED_ORACLE
    )
    for i in range(0, len(oracle_dirs), 15):
        chunk = oracle_dirs[i : i + 15]
        cid = f"oracle_batch_{i // 15:02d}"
        write_case(
            out_dir,
            "oracle_analytic",
            cid,
            {
                "kind": "cli",
                "args": ["oracle", *chunk, "--json"],
                "outputs": ["stdout.txt"],
                "expect_rc": 0,
            },
        )
        bump("oracle_analytic")

    # 2. Upstream tests/kernel-cases/* (all 19 CAD areas, 1,204 passing cases grouped into 5 balanced families)
    areas = sorted(d for d in glob.glob(str(src_root / "tests/kernel-cases/*")) if os.path.isdir(d))
    for area_dir in areas:
        area = os.path.basename(area_dir)
        case_dirs = sorted(
            os.path.dirname(p)
            for p in glob.glob(f"{area_dir}/**/expected.json", recursive=True)
            if os.path.basename(os.path.dirname(p)) not in EXCLUDED_KERNEL_CASES
        )
        if not case_dirs:
            continue
        fam = KC_AREA_GROUP.get(area, "kc_import_inspect")
        chunk_size = 20 if fam == "kc_import_inspect" else 25
        for i in range(0, len(case_dirs), chunk_size):
            chunk = case_dirs[i : i + chunk_size]
            cid = f"{area}_{i // chunk_size:02d}"
            write_case(
                out_dir,
                fam,
                cid,
                {
                    "kind": "cli",
                    "args": ["kernel-cases", *chunk, "--json"],
                    "outputs": ["stdout.txt"],
                    "expect_rc": 0,
                },
            )
            bump(fam)

    # 3. Upstream STEP conformance, regressions & example STEP files (77 files)
    step_files = sorted(
        glob.glob(str(src_root / "tests/step-conformance/*.step"))
        + glob.glob(str(src_root / "tests/step-regressions/*.step"))
        + glob.glob(str(src_root / "examples/regressions/*.step"))
    )
    for idx, fp in enumerate(step_files):
        stem = Path(fp).stem.replace(" ", "_")
        cid = f"step_{idx:03d}_{stem}"
        write_case(
            out_dir,
            "step_conformance_regressions",
            cid,
            {
                "kind": "cli",
                "args": ["eval", fp, "--json-out", "{WORK_DIR}/eval.json"],
                "outputs": ["eval.json"],
                "expect_rc": 0,
            },
        )
        bump("step_conformance_regressions")

    # 4. Non-public upstream examples (excludes the 7 public starter files, studio render specs, & 2 known-failing scripts)
    ex_files = sorted(
        glob.glob(str(src_root / "examples/*.json"))
        + glob.glob(str(src_root / "examples/acceptance/*.json"))
        + glob.glob(str(src_root / "examples/regressions/*.json"))
        + glob.glob(str(src_root / "examples/clean-up/*.json"))
        + glob.glob(str(src_root / "examples/perf/*.json"))
        + glob.glob(str(src_root / "tests/loft/*.json"))
    )
    for idx, fp in enumerate(ex_files):
        rel = os.path.relpath(fp, src_root).replace("\\", "/")
        if rel in PUBLIC_STARTER_EXAMPLES or rel in EXCLUDED_EXAMPLES:
            continue
        cid = f"ex_{idx:03d}_{rel.replace('/', '__').replace('.json', '')}"
        write_case(
            out_dir,
            "examples_and_action_matrix",
            cid,
            {
                "kind": "cli",
                "args": ["run", fp, "--quiet", "--json-out", "{WORK_DIR}/eval.json"],
                "outputs": ["eval.json"],
                "expect_rc": 0,
            },
        )
        bump("examples_and_action_matrix")

    # 5. Action matrix .sc designs
    for scf in sorted(glob.glob(str(src_root / "tests/action_matrix/designs/*.sc"))):
        stem = Path(scf).stem
        write_case(
            out_dir,
            "examples_and_action_matrix",
            f"action_matrix_{stem}",
            {
                "kind": "cli",
                "args": ["eval", scf, "--json-out", "{WORK_DIR}/eval.json"],
                "outputs": ["eval.json"],
                "expect_rc": 0,
            },
        )
        bump("examples_and_action_matrix")

    write_case(
        out_dir,
        "performance_calibrated",
        "perf_large_assembly",
        {
            "kind": "perf",
            "args": [
                "run",
                str(src_root / "examples/perf/large-assembly.json"),
                "--quiet",
                "--json-out",
                "{WORK_DIR}/eval.json",
            ],
            "outputs": ["eval.json"],
            "expect_rc": 0,
        },
    )
    bump("performance_calibrated")

    return counts


def add_synthetic_cases(src_root: Path, out_dir: Path) -> dict[str, int]:
    counts: dict[str, int] = {}

    def bump(fam: str) -> None:
        counts[fam] = counts.get(fam, 0) + 1

    # --- Family: cli_discovery_errors (20 cases) ---
    cli_cases = [
        ("version", ["--version"], ["stdout.txt"], 0, None, False),
        ("help", ["--help"], ["stdout.txt"], 0, None, False),
        ("commands_list", ["commands"], ["stdout.txt"], 0, None, False),
        ("commands_schemas", ["commands", "--schemas"], ["stdout.txt"], 0, None, False),
        ("commands_id", ["commands", "--id", "sketch.create"], ["stdout.txt"], 0, None, False),
        ("commands_filter_sheet", ["commands", "sheet"], ["stdout.txt"], 0, None, False),
        ("skill_list", ["skill"], ["stdout.txt"], 0, None, False),
        ("skill_modeling", ["skill", "solidcraft-modeling"], ["stdout.txt"], 0, None, False),
        ("skill_sheetmetal", ["skill", "solidcraft-sheetmetal"], ["stdout.txt"], 0, None, False),
        ("skill_mechanisms", ["skill", "solidcraft-mechanisms"], ["stdout.txt"], 0, None, False),
        ("gpu_auto", ["gpu", "--policy", "auto"], ["stdout.txt"], 0, None, False),
        ("gpu_cpu", ["gpu", "--policy", "cpu"], ["stdout.txt"], 0, None, False),
        ("licences", ["licences"], ["stdout.txt"], 0, None, False),
        ("crashes_list", ["crashes", "list", "--json"], ["stdout.txt"], 0, None, False),
        ("icon_png", ["icon", "--out", "{WORK_DIR}/icon.png", "--size", "64"], ["icon.png"], 0, None, False),
        ("icon_ico", ["icon", "--out", "{WORK_DIR}/icon.ico"], ["icon.ico"], 0, None, False),
        ("err_missing_file", ["run", "/nonexistent_input_file.json"], ["stderr.txt"], None, None, True),
        ("err_bad_flag", ["--definitely-not-a-valid-flag"], ["stderr.txt"], None, None, True),
        ("err_corrupt_json", ["run", "-"], ["stderr.txt"], None, "{corrupt json!!!", True),
        ("err_eval_noncad", ["eval", "/etc/hosts"], ["stderr.txt"], None, None, True),
    ]
    for cid, args, outs, rc, stdin_text, allow_nz in cli_cases:
        spec = {"kind": "cli", "args": args, "outputs": outs, "allow_nonzero": allow_nz}
        if rc is not None:
            spec["expect_rc"] = rc
        if stdin_text is not None:
            spec["stdin"] = stdin_text
        write_case(out_dir, "cli_discovery_errors", cid, spec)
        bump("cli_discovery_errors")

    # Coverage F4: `solidcraft --cli` entrypoint parity (--version, commands, run --save, eval, error rc + diagnostic)
    write_case(
        out_dir,
        "cli_discovery_errors",
        "gui_binary_cli_mode",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                '"$GUI_BIN" --cli --version > "$WORK_DIR/version.txt"\n'
                '"$GUI_BIN" --cli commands --id solid.box > "$WORK_DIR/cmd_box.json"\n'
                'cat > "$WORK_DIR/part.json" <<\'JSON\'\n'
                '[\n'
                '  {"command": "solid.box", "params": {"length": 44, "width": 28, "height": 12}},\n'
                '  {"command": "solid.hole", "params": {"position": [22, 14, 12], "direction": [0, 0, -1], "diameter": 8, "type": "simple"}}\n'
                ']\n'
                'JSON\n'
                '"$GUI_BIN" --cli run "$WORK_DIR/part.json" --save "$WORK_DIR/cli_mode.sc" --json-out "$WORK_DIR/run.json"\n'
                '"$GUI_BIN" --cli eval "$WORK_DIR/cli_mode.sc" --json-out "$WORK_DIR/eval.json"\n'
                'miss_rc=0; "$GUI_BIN" --cli run /nonexistent_cli_mode_input.json >/dev/null 2>"$WORK_DIR/err.txt" || miss_rc=$?\n'
                'python3 - "$WORK_DIR" "$miss_rc" <<\'PY\'\n'
                'import json, pathlib, sys\n'
                'wd, rc = pathlib.Path(sys.argv[1]), int(sys.argv[2])\n'
                'diag = " ".join((wd / "err.txt").read_text(encoding="utf-8", errors="replace").split())\n'
                'assert rc != 0 and diag, f"expected nonzero exit + diagnostic on missing file (rc={rc}, diag={diag!r})"\n'
                '(wd / "err_check.json").write_text(json.dumps({"missing_file_rc": rc, "diagnostic": diag}, sort_keys=True) + "\\n", encoding="utf-8")\n'
                'PY\n'
            ),
            "outputs": ["version.txt", "cmd_box.json", "cli_mode.sc", "run.json", "eval.json", "err_check.json"],
            "expect_rc": 0,
        },
    )
    bump("cli_discovery_errors")

    # Coverage F5: `solidcraft-cli exec`, `--param`, and `--params-file` overrides
    write_case(
        out_dir,
        "cli_discovery_errors",
        "cli_exec_and_param_overrides",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                '"$CLI" exec --save "$WORK_DIR/exec_box.sc" solid.box \'{"length":42,"width":26,"height":14,"body_name":"ExecBox"}\' > "$WORK_DIR/exec_out.json"\n'
                '"$CLI" eval "$WORK_DIR/exec_box.sc" --json-out "$WORK_DIR/exec_eval.json"\n'
                'cat > "$WORK_DIR/template.json" <<\'JSON\'\n'
                '[\n'
                '  {"command": "parameters.add", "params": {"name": "plate_len", "expression": "80 mm"}},\n'
                '  {"command": "parameters.add", "params": {"name": "plate_wid", "expression": "50 mm"}},\n'
                '  {"command": "solid.box", "params": {"length": "plate_len", "width": "plate_wid", "height": 15}}\n'
                ']\n'
                'JSON\n'
                '"$CLI" run "$WORK_DIR/template.json" --param "plate_len=120 mm" --json-out "$WORK_DIR/param_flag.json"\n'
                'printf \'{"plate_len": "110 mm", "plate_wid": "65 mm"}\n\' > "$WORK_DIR/overrides.json"\n'
                '"$CLI" run "$WORK_DIR/template.json" --params-file "$WORK_DIR/overrides.json" --param "plate_len=135 mm" --json-out "$WORK_DIR/params_file.json"\n'
            ),
            "outputs": ["exec_out.json", "exec_eval.json", "exec_box.sc", "param_flag.json", "params_file.json"],
            "expect_rc": 0,
        },
    )
    bump("cli_discovery_errors")

    # Coverage F5: `solidcraft-cli recipe` translation (valid + invalid recipe error)
    write_case(
        out_dir,
        "cli_discovery_errors",
        "cli_recipe_translate_and_error",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                'cat > "$WORK_DIR/valid_recipe.json" <<\'JSON\'\n'
                '{\n'
                '  "id": "synth-plate",\n'
                '  "parameters": [],\n'
                '  "features": [\n'
                '    {\n'
                '      "op": "sketch",\n'
                '      "name": "Sketch1",\n'
                '      "plane": {"ref": "XY", "origin": [0, 0, 0], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0], "normal": [0, 0, 1]},\n'
                '      "entities": [\n'
                '        {"type": "line", "id": "l1", "start": {"at": [0, 0]}, "end": {"at": [55, 0]}},\n'
                '        {"type": "line", "id": "l2", "start": {"ref": "l1.end", "at": [55, 0]}, "end": {"at": [55, 35]}},\n'
                '        {"type": "line", "id": "l3", "start": {"ref": "l2.end", "at": [55, 35]}, "end": {"at": [0, 35]}},\n'
                '        {"type": "line", "id": "l4", "start": {"ref": "l3.end", "at": [0, 35]}, "end": {"ref": "l1.start", "at": [0, 0]}}\n'
                '      ],\n'
                '      "constraints": [],\n'
                '      "dimensions": []\n'
                '    },\n'
                '    {\n'
                '      "op": "extrude",\n'
                '      "name": "Extrude1",\n'
                '      "operation": "new",\n'
                '      "profiles": [{"sketch": "Sketch1", "loops": [{"outer": true, "curves": ["l1", "l2", "l3", "l4"]}]}],\n'
                '      "extent": {"type": "distance", "distance": 18, "direction": "positive"},\n'
                '      "result_bodies": ["RecipePlate"]\n'
                '    }\n'
                '  ]\n'
                '}\n'
                'JSON\n'
                '"$CLI" recipe "$WORK_DIR/valid_recipe.json" > "$WORK_DIR/translated.json"\n'
                '"$CLI" run "$WORK_DIR/translated.json" --json-out "$WORK_DIR/recipe_eval.json"\n'
                'printf \'{"id": "bad"}\n\' > "$WORK_DIR/bad_recipe.json"\n'
                'bad_rc=0; "$CLI" recipe "$WORK_DIR/bad_recipe.json" >/dev/null 2>"$WORK_DIR/bad_err.txt" || bad_rc=$?\n'
                'python3 - "$WORK_DIR" "$bad_rc" <<\'PY\'\n'
                'import json, pathlib, sys\n'
                'wd, rc = pathlib.Path(sys.argv[1]), int(sys.argv[2])\n'
                'diag = " ".join((wd / "bad_err.txt").read_text(encoding="utf-8", errors="replace").split())\n'
                'assert rc != 0 and diag, f"expected nonzero exit + diagnostic on invalid recipe (rc={rc}, diag={diag!r})"\n'
                '(wd / "bad_check.json").write_text(json.dumps({"bad_recipe_rc": rc, "diagnostic": diag}, sort_keys=True) + "\\n", encoding="utf-8")\n'
                'PY\n'
            ),
            "outputs": ["translated.json", "recipe_eval.json", "bad_check.json"],
            "expect_rc": 0,
        },
    )
    bump("cli_discovery_errors")

    # Coverage F10: URDF export succeeds while opening/evaluating .urdf is rejected cleanly (matches stock)
    write_case(
        out_dir,
        "cli_discovery_errors",
        "err_urdf_import_unsupported",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                'cat > "$WORK_DIR/part.json" <<\'JSON\'\n'
                '[{"command": "solid.box", "params": {"length": 30, "width": 20, "height": 10}}]\n'
                'JSON\n'
                '"$CLI" run "$WORK_DIR/part.json" --out "$WORK_DIR/bot.urdf"\n'
                'eval_rc=0; "$CLI" eval "$WORK_DIR/bot.urdf" >/dev/null 2>"$WORK_DIR/urdf_eval_err.txt" || eval_rc=$?\n'
                'open_rc=0; "$CLI" exec doc.open "{\\"path\\": \\"$WORK_DIR/bot.urdf\\"}" >/dev/null 2>"$WORK_DIR/urdf_open_err.txt" || open_rc=$?\n'
                'python3 - "$WORK_DIR" "$eval_rc" "$open_rc" <<\'PY\'\n'
                'import json, pathlib, sys\n'
                'wd, erc, orc = pathlib.Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])\n'
                'ed = " ".join((wd / "urdf_eval_err.txt").read_text(encoding="utf-8", errors="replace").split())\n'
                'od = " ".join((wd / "urdf_open_err.txt").read_text(encoding="utf-8", errors="replace").split())\n'
                'assert erc != 0 and ed, f"expected nonzero exit + diagnostic on eval .urdf (rc={erc}, err={ed!r})"\n'
                'assert orc != 0 and od, f"expected nonzero exit + diagnostic on doc.open .urdf (rc={orc}, err={od!r})"\n'
                'assert any(k in ed.lower() for k in ("urdf", "support", "cannot", "format", "extension")), ed\n'
                'assert any(k in od.lower() for k in ("urdf", "support", "cannot", "format", "extension")), od\n'
                'payload = {\n'
                '    "eval_rc": erc,\n'
                '    "open_rc": orc,\n'
                '    "eval_diagnostic": ed,\n'
                '    "open_diagnostic": od,\n'
                '}\n'
                '(wd / "urdf_reject.json").write_text(json.dumps(payload, sort_keys=True) + "\\n", encoding="utf-8")\n'
                'PY\n'
            ),
            "outputs": ["bot.urdf", "bot-base.stl", "urdf_reject.json"],
            "expect_rc": 0,
        },
    )
    bump("cli_discovery_errors")

    # Coverage F01/F12/F15: CLI failure, warning escalation, missing saved font, failing feature vs step, and validation modes
    write_case(
        out_dir,
        "cli_discovery_errors",
        "cli_failure_and_write_suppression_contract",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                # 1) --param-check off | warn | strict on an unknown box key
                'cat > "$WORK_DIR/unk.json" <<\'JSON\'\n'
                '[{"command": "solid.box", "params": {"length": 20, "width": 20, "height": 20, "bogus_key": 1}}]\n'
                'JSON\n'
                'pc_off_rc=0; "$CLI" run "$WORK_DIR/unk.json" --param-check off --save "$WORK_DIR/u_off.sc" >/dev/null 2>"$WORK_DIR/u_off.err" || pc_off_rc=$?\n'
                'pc_warn_rc=0; "$CLI" run "$WORK_DIR/unk.json" --param-check warn --save "$WORK_DIR/u_warn.sc" >/dev/null 2>"$WORK_DIR/u_warn.err" || pc_warn_rc=$?\n'
                'pc_strict_rc=0; "$CLI" run "$WORK_DIR/unk.json" --param-check strict --results --save "$WORK_DIR/u_strict.sc" --out "$WORK_DIR/u_strict.step" --json-out "$WORK_DIR/u_strict.json" >/dev/null 2>"$WORK_DIR/u_strict.err" || pc_strict_rc=$?\n'
                # 2) STEP import warning escalation (--fail-on-import-warnings with --allow-errors suppresses report)
                'sw_ok_rc=0; "$CLI" eval "{ASSETS_DIR}/tests/step-regressions/curve_warnings_block.step" --json-out "$WORK_DIR/sw_ok.json" >/dev/null 2>"$WORK_DIR/sw_ok.err" || sw_ok_rc=$?\n'
                'sw_fail_rc=0; "$CLI" eval "{ASSETS_DIR}/tests/step-regressions/curve_warnings_block.step" --fail-on-import-warnings --allow-errors --json-out "$WORK_DIR/sw_fail.json" >/dev/null 2>"$WORK_DIR/sw_fail.err" || sw_fail_rc=$?\n'
                # 3) Missing saved font escalation (--fail-on-missing-fonts with --allow-errors: eval writes report then exits 1; run suppresses --save/--out)
                'cat > "$WORK_DIR/ft.json" <<\'JSON\'\n'
                '[\n'
                '  {"command": "sketch.create", "params": {"plane": "xy"}},\n'
                '  {"command": "sketch.text", "params": {"text": "HI", "at": [0, 0], "height": 10, "font": "DejaVu Sans"}},\n'
                '  {"command": "sketch.finish", "params": {}}\n'
                ']\n'
                'JSON\n'
                '"$CLI" run "$WORK_DIR/ft.json" --save "$WORK_DIR/ft.sc" >/dev/null\n'
                'python3 - "$WORK_DIR/ft.sc" "$WORK_DIR/ft_miss.sc" <<\'PY\'\n'
                'import sys, zipfile\n'
                'with zipfile.ZipFile(sys.argv[1], "r") as zin, zipfile.ZipFile(sys.argv[2], "w") as zout:\n'
                '    for info in zin.infolist():\n'
                '        zout.writestr(info, zin.read(info.filename).replace(b"DejaVu Sans", b"MissingFontXYZ999"))\n'
                'PY\n'
                'fm_eval_ok_rc=0; "$CLI" eval "$WORK_DIR/ft_miss.sc" --json-out "$WORK_DIR/fm_ok.json" >/dev/null 2>"$WORK_DIR/fm_ok.err" || fm_eval_ok_rc=$?\n'
                'fm_eval_fail_rc=0; "$CLI" eval "$WORK_DIR/ft_miss.sc" --fail-on-missing-fonts --allow-errors --json-out "$WORK_DIR/fm_efail.json" >/dev/null 2>"$WORK_DIR/fm_efail.err" || fm_eval_fail_rc=$?\n'
                'fm_run_fail_rc=0; "$CLI" run "$WORK_DIR/ft_miss.sc" --fail-on-missing-fonts --allow-errors --save "$WORK_DIR/fm_rfail.sc" --out "$WORK_DIR/fm_rfail.step" >/dev/null 2>"$WORK_DIR/fm_rfail.err" || fm_run_fail_rc=$?\n'
                # 4) Failing timeline feature vs failing script step (+ --allow-errors)
                'cat > "$WORK_DIR/featfail.json" <<\'JSON\'\n'
                '[\n'
                '  {"command": "solid.box", "params": {"length": 20, "width": 20, "height": 20}},\n'
                '  {"command": "parameters.add", "params": {"name": "r", "expression": "2 mm"}},\n'
                '  {"command": "solid.fillet", "params": {"edges": [[10, 0, 20]], "radius": "r"}},\n'
                '  {"command": "parameters.change", "params": {"name": "r", "expression": "999 mm"}}\n'
                ']\n'
                'JSON\n'
                'ff_no_rc=0; "$CLI" run "$WORK_DIR/featfail.json" --save "$WORK_DIR/ff_no.sc" --out "$WORK_DIR/ff_no.step" >/dev/null 2>"$WORK_DIR/ff_no.err" || ff_no_rc=$?\n'
                'ff_yes_rc=0; "$CLI" run "$WORK_DIR/featfail.json" --allow-errors --save "$WORK_DIR/ff_yes.sc" --out "$WORK_DIR/ff_yes.step" >/dev/null 2>"$WORK_DIR/ff_yes.err" || ff_yes_rc=$?\n'
                'cat > "$WORK_DIR/stepfail.json" <<\'JSON\'\n'
                '[\n'
                '  {"command": "solid.box", "params": {"length": 20, "width": 20, "height": 20}},\n'
                '  {"command": "solid.box", "params": {"length": 0, "width": 10, "height": 10}}\n'
                ']\n'
                'JSON\n'
                'sf_rc=0; "$CLI" run "$WORK_DIR/stepfail.json" --allow-errors --results --save "$WORK_DIR/sf_no.sc" --out "$WORK_DIR/sf_no.step" --json-out "$WORK_DIR/sf_err.json" >/dev/null 2>"$WORK_DIR/sf_err.err" || sf_rc=$?\n'
                # 5) --validation off | each_feature | each_step via diagnostics.validation (+ invalid mode rejection)
                'cat > "$WORK_DIR/val.json" <<\'JSON\'\n'
                '[\n'
                '  {"command": "solid.box", "params": {"length": 20, "width": 20, "height": 20}},\n'
                '  {"command": "diagnostics.validation", "params": {}}\n'
                ']\n'
                'JSON\n'
                'v_off_rc=0; "$CLI" run "$WORK_DIR/val.json" --results --validation off --json-out "$WORK_DIR/val_off.json" >/dev/null 2>"$WORK_DIR/val_off.err" || v_off_rc=$?\n'
                'v_feat_rc=0; "$CLI" run "$WORK_DIR/val.json" --results --validation each_feature --json-out "$WORK_DIR/val_feat.json" >/dev/null 2>"$WORK_DIR/val_feat.err" || v_feat_rc=$?\n'
                'v_step_rc=0; "$CLI" run "$WORK_DIR/val.json" --results --validation each_step --json-out "$WORK_DIR/val_step.json" >/dev/null 2>"$WORK_DIR/val_step.err" || v_step_rc=$?\n'
                'v_bad_rc=0; "$CLI" run "$WORK_DIR/val.json" --validation bogus >/dev/null 2>"$WORK_DIR/val_bad.err" || v_bad_rc=$?\n'
                'python3 - "$WORK_DIR" "$pc_off_rc" "$pc_warn_rc" "$pc_strict_rc" "$sw_ok_rc" "$sw_fail_rc" "$fm_eval_ok_rc" "$fm_eval_fail_rc" "$fm_run_fail_rc" "$ff_no_rc" "$ff_yes_rc" "$sf_rc" "$v_off_rc" "$v_feat_rc" "$v_step_rc" "$v_bad_rc" <<\'PY\'\n'
                'import json, pathlib, sys\n'
                'wd = pathlib.Path(sys.argv[1])\n'
                'rcs = [int(x) for x in sys.argv[2:]]\n'
                'pc_off, pc_warn, pc_strict, sw_ok, sw_fail, fm_eok, fm_efail, fm_rfail, ff_no, ff_yes, sf_rc, v_off, v_feat, v_step, v_bad = rcs\n'
                'def norm_err(name):\n'
                '    p = wd / name\n'
                '    return " ".join(p.read_text(encoding="utf-8", errors="replace").split()) if p.is_file() else ""\n'
                'summary = {\n'
                '    "param_check_off": {"rc": pc_off, "stderr": norm_err("u_off.err")},\n'
                '    "param_check_warn": {"rc": pc_warn, "stderr": norm_err("u_warn.err")},\n'
                '    "param_check_strict": {"rc": pc_strict, "stderr": norm_err("u_strict.err"), "save_suppressed": not (wd / "u_strict.sc").exists(), "export_suppressed": not (wd / "u_strict.step").exists()},\n'
                '    "step_warn_normal": {"rc": sw_ok, "stderr": norm_err("sw_ok.err")},\n'
                '    "step_warn_fail_even_allow_errors": {"rc": sw_fail, "stderr": norm_err("sw_fail.err"), "report_suppressed": not (wd / "sw_fail.json").exists()},\n'
                '    "missing_font_eval_normal": {"rc": fm_eok, "stderr": norm_err("fm_ok.err")},\n'
                '    "missing_font_eval_fail": {"rc": fm_efail, "stderr": norm_err("fm_efail.err")},\n'
                '    "missing_font_run_fail": {"rc": fm_rfail, "stderr": norm_err("fm_rfail.err"), "save_suppressed": not (wd / "fm_rfail.sc").exists(), "export_suppressed": not (wd / "fm_rfail.step").exists()},\n'
                '    "feature_fail_default": {"rc": ff_no, "stderr": norm_err("ff_no.err"), "save_suppressed": not (wd / "ff_no.sc").exists(), "export_suppressed": not (wd / "ff_no.step").exists()},\n'
                '    "feature_fail_allow_errors": {"rc": ff_yes, "stderr": norm_err("ff_yes.err")},\n'
                '    "step_fail_even_allow_errors": {"rc": sf_rc, "stderr": norm_err("sf_err.err"), "save_suppressed": not (wd / "sf_no.sc").exists(), "export_suppressed": not (wd / "sf_no.step").exists()},\n'
                '    "validation_modes": {"off_rc": v_off, "each_feature_rc": v_feat, "each_step_rc": v_step, "bogus_rc": v_bad, "bogus_stderr": norm_err("val_bad.err")},\n'
                '}\n'
                '(wd / "contract_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\\n", encoding="utf-8")\n'
                'PY\n'
            ),
            "outputs": [
                "contract_summary.json",
                "u_off.sc",
                "u_warn.sc",
                "u_strict.json",
                "sw_ok.json",
                "fm_ok.json",
                "fm_efail.json",
                "ff_yes.sc",
                "ff_yes.step",
                "sf_err.json",
                "val_off.json",
                "val_feat.json",
                "val_step.json",
            ],
            "allow_errors_outputs": ["ff_yes.sc"],
            "env": {"SOLIDCRAFT_GPU": "cpu"},
            "expect_rc": 0,
        },
    )
    bump("cli_discovery_errors")

    # --- Family: sketches_and_construct (4 cases) ---
    write_script_case(
        out_dir,
        "sketches_and_construct",
        "sketch_primitives_and_exports",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [80, 50]}},
            {"command": "sketch.circle.center", "params": {"center": [20, 25], "radius": 8}},
            {"command": "sketch.circle.two_point", "params": {"p0": [50, 25], "p1": [66, 25]}},
            {"command": "sketch.slot.center_to_center", "params": {"p0": [20, 40], "p1": [60, 40], "width": 6}},
            {"command": "sketch.polygon.inscribed", "params": {"center": [40, 12], "radius": 6, "sides": 6}},
            {"command": "sketch.ellipse", "params": {"center": [68, 12], "major": [74, 12], "minor_radius": 3}},
            {"command": "sketch.arc.three_point", "params": {"start": [5, 5], "through": [10, 10], "end": [15, 5]}},
            {"command": "sketch.spline.fit_point", "params": {"points": [[5, 45], [10, 47], [15, 45]]}},
            {"command": "sketch.spline.control_point", "params": {"points": [[25, 5], [30, 9], [35, 3], [40, 7]]}},
            {"command": "sketch.export_dxf", "params": {"path": "{WORK_DIR}/sketch.dxf"}},
            {"command": "sketch.export_svg", "params": {"path": "{WORK_DIR}/sketch.svg"}},
            {"command": "sketch.finish", "params": {}},
        ],
        outputs=["sketch.dxf", "sketch.svg"],
    )
    bump("sketches_and_construct")

    write_script_case(
        out_dir,
        "sketches_and_construct",
        "sketch_constraints_parametric",
        [
            {"command": "parameters.add", "params": {"name": "L", "expression": "100 mm"}},
            {"command": "parameters.add", "params": {"name": "W", "expression": "60 mm"}},
            {"command": "parameters.add", "params": {"name": "H", "expression": "15 mm"}},
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": ["L", "W"]}},
            {"command": "sketch.circle.center", "params": {"center": ["L/2", "W/2"], "radius": "W/5"}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": "H"}},
            {"command": "parameters.change", "params": {"name": "L", "expression": "120 mm"}},
            {"command": "inspect.measure", "params": {}},
        ],
        extra_args=["--save", "{WORK_DIR}/param_plate.sc", "--out", "{WORK_DIR}/param_plate.step"],
        outputs=["param_plate.sc", "param_plate.step"],
    )
    bump("sketches_and_construct")

    write_script_case(
        out_dir,
        "sketches_and_construct",
        "sketch_fillet_offset_pattern_text",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.line", "params": {"points": [[0, 0], [80, 0], [80, 50], [0, 50], [0, 0]]}},
            {"command": "sketch.fillet", "params": {"a": "l1", "b": "l2", "radius": 6}},
            {"command": "sketch.offset", "params": {"curves": ["l1", "l2"], "distance": 4}},
            {"command": "sketch.circle.center", "params": {"center": [20, 25], "radius": 5}},
            {"command": "sketch.pattern.rectangular", "params": {"entities": ["c1"], "dir": [1, 0], "count": 3, "spacing": 15}},
            {"command": "sketch.text", "params": {"at": [10, 8], "text": "SC77", "height": 5}},
            {"command": "sketch.finish", "params": {}},
        ],
    )
    bump("sketches_and_construct")

    write_script_case(
        out_dir,
        "sketches_and_construct",
        "construct_planes_and_axes",
        [
            {"command": "solid.box", "params": {"length": 60, "width": 40, "height": 20}},
            {"command": "construct.plane.offset", "params": {"base": "XY", "offset": 35, "name": "TopOffset"}},
            {"command": "construct.plane.three_points", "params": {"a": {"point": [0, 0, 0]}, "b": {"point": [60, 0, 0]}, "c": {"point": [0, 40, 20]}, "name": "Sloped"}},
            {"command": "construct.axis.two_points", "params": {"a": {"point": [0, 0, 0]}, "b": {"point": [60, 40, 20]}, "name": "DiagAxis"}},
            {"command": "construct.plane.at_angle", "params": {"axis": "X", "angle": 45, "name": "Ang45"}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("sketches_and_construct")

    # Coverage F6: Explicit 2D constraint solver (underconstrained -> solved 0 DOF) + 3D sketch (6 DOF -> 0 DOF)
    write_script_case(
        out_dir,
        "sketches_and_construct",
        "sketch_solver_constraints_and_3d",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.line", "params": {"points": [[0, 0], [52, 3], [48, 34], [-2, 31], [0, 0]]}},
            {"command": "sketch.solve", "params": {}},
            {"command": "sketch.constraint.fix", "params": {"entity": "l1.start"}},
            {"command": "sketch.constraint.horizontal", "params": {"line": "l1"}},
            {"command": "sketch.constraint.horizontal", "params": {"line": "l3"}},
            {"command": "sketch.constraint.vertical", "params": {"line": "l2"}},
            {"command": "sketch.constraint.vertical", "params": {"line": "l4"}},
            {"command": "sketch.dimension", "params": {"entities": ["l1"], "value": 60}},
            {"command": "sketch.dimension", "params": {"entities": ["l2"], "value": 40}},
            {"command": "sketch.solve", "params": {}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": 15}},
            {"command": "sketch.create3d", "params": {"name": "Wire3D"}},
            {"command": "sketch.line3d", "params": {"points": [[0, 0, 0], [3, 4, 5]]}},
            {"command": "sketch.solve", "params": {}},
            {"command": "sketch.constraint.fix", "params": {"entity": "w1"}},
            {"command": "sketch.solve", "params": {}},
            {"command": "sketch.finish", "params": {}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("sketches_and_construct")

    # --- Family: solids_features_patterns (5 cases) ---
    write_script_case(out_dir, "solids_features_patterns", "heldout_mounting_block", HELDOUT_MOUNTING_BLOCK)
    bump("solids_features_patterns")

    write_script_case(
        out_dir,
        "solids_features_patterns",
        "solid_revolve_primitives_coil",
        [
            {"command": "sketch.create", "params": {"plane": "XZ"}},
            {"command": "sketch.line", "params": {"points": [[10, 0], [30, 0], [30, 40], [18, 40], [10, 20], [10, 0]]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.revolve", "params": {"axis": "Z", "angle": 360}},
            {"command": "solid.sphere", "params": {"center": [80, 20, 15], "diameter": 24}},
            {"command": "solid.torus", "params": {"center": [130, 20, 15], "major": 18, "minor": 4}},
            {"command": "solid.coil", "params": {"diameter": 20, "height": 30, "revolutions": 3, "section_size": 3, "base": [180, 20, 0]}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("solids_features_patterns")

    write_script_case(
        out_dir,
        "solids_features_patterns",
        "solid_loft_and_pipe",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [-20, -15], "p1": [20, 15]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "construct.plane.offset", "params": {"base": "XY", "offset": 40, "name": "TopLoft"}},
            {"command": "sketch.create", "params": {"plane": "TopLoft"}},
            {"command": "sketch.circle.center", "params": {"center": [0, 0], "radius": 12}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.loft", "params": {"sections": [{"sketch": "Sketch1"}, {"sketch": "Sketch2"}]}},
            {"command": "sketch.create", "params": {"plane": "XZ"}},
            {"command": "sketch.line", "params": {"points": [[50, 0], [50, 30], [80, 50]]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.pipe", "params": {"path_sketch": "Sketch3", "path": ["l1", "l2"], "diameter": 8}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("solids_features_patterns")

    write_script_case(
        out_dir,
        "solids_features_patterns",
        "solid_patterns_mirror_scale_combine",
        [
            {"command": "solid.box", "params": {"length": 100, "width": 60, "height": 12, "body_name": "Base"}},
            {"command": "solid.cylinder", "params": {"radius": 6, "height": 20, "base": [20, 20, 12], "operation": "new", "body_name": "Pin"}},
            {"command": "solid.pattern.rectangular", "params": {"bodies": ["Pin"], "dir1": [1, 0, 0], "count1": 3, "spacing1": 25}},
            {"command": "solid.mirror", "params": {"bodies": ["Base"], "plane": "XZ"}},
            {"command": "solid.scale", "params": {"bodies": ["Pin"], "factor": 1.2}},
            {"command": "solid.combine", "params": {"target": "Base", "tools": ["Pin"], "operation": "join"}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("solids_features_patterns")

    write_script_case(
        out_dir,
        "solids_features_patterns",
        "solid_shell_fillet_chamfer_thread",
        [
            {"command": "solid.box", "params": {"length": 70, "width": 50, "height": 30, "body_name": "Enclosure"}},
            {"command": "solid.fillet", "params": {"edges": [{"body": "Enclosure", "index": 0}], "radius": 4}},
            {"command": "solid.chamfer", "params": {"edges": [{"body": "Enclosure", "index": 1}], "distance": 2}},
            {"command": "solid.shell", "params": {"faces": [[35, 25, 30]], "thickness": 3}},
            {"command": "solid.cylinder", "params": {"radius": 6, "height": 20, "base": [100, 25, 0], "operation": "new", "body_name": "Bolt"}},
            {"command": "solid.thread", "params": {"face": [106, 25, 10], "designation": "M12x1.75", "modeled": False}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("solids_features_patterns")

    # --- Family: surfaces_and_forms (6 cases) ---
    write_script_case(
        out_dir,
        "surfaces_and_forms",
        "surface_extrude_and_thicken",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [50, 30]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "surface.extrude", "params": {"distance": 25, "body_name": "WallSurf"}},
            {"command": "surface.thicken", "params": {"bodies": ["WallSurf"], "thickness": 2.5}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("surfaces_and_forms")

    write_script_case(
        out_dir,
        "surfaces_and_forms",
        "surface_revolve_and_reverse_normal",
        [
            {"command": "sketch.create", "params": {"plane": "XZ"}},
            {"command": "sketch.line", "params": {"points": [[15, 0], [25, 15], [18, 30]]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "surface.revolve", "params": {"sketch": "Sketch1", "curves": ["l1", "l2"], "axis": "Z", "angle": 180, "body_name": "RevSurf"}},
            {"command": "surface.reverse_normal", "params": {"body": "RevSurf"}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("surfaces_and_forms")

    write_script_case(
        out_dir,
        "surfaces_and_forms",
        "surface_patch",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [40, 30]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "surface.patch", "params": {"sketch": "Sketch1", "body_name": "Patch1"}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("surfaces_and_forms")

    write_script_case(
        out_dir,
        "surfaces_and_forms",
        "surface_midsurface_analyze",
        [
            {"command": "solid.box", "params": {"length": 80, "width": 50, "height": 4, "body_name": "ThinPlate"}},
            {"command": "surface.midsurface_analyze", "params": {"body": "ThinPlate"}},
            {"command": "surface.midsurface", "params": {"body": "ThinPlate"}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("surfaces_and_forms")

    write_script_case(
        out_dir,
        "surfaces_and_forms",
        "form_extrude_and_blend_export",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [40, 30]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "form.extrude", "params": {"sketch": 1, "distance": 25}},
            {"command": "form.blend.export", "params": {"path": "{WORK_DIR}/form.blend"}},
        ],
        outputs=["form.blend"],
    )
    bump("surfaces_and_forms")

    write_script_case(
        out_dir,
        "surfaces_and_forms",
        "form_revolve_profile",
        [
            {"command": "sketch.create", "params": {"plane": "XZ"}},
            {"command": "sketch.line", "params": {"points": [[20, 0], [30, 10], [25, 30]]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "form.revolve", "params": {"sketch": 1, "axis": "Z"}},
        ],
    )
    bump("surfaces_and_forms")

    write_script_case(
        out_dir,
        "surfaces_and_forms",
        "form_pipe",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.line", "params": {"points": [[0, 0], [50, 0], [70, 20]]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "form.pipe", "params": {"sketch": 1, "diameter": 10}},
        ],
    )
    bump("surfaces_and_forms")

    # --- Family: sheet_metal (3 cases) ---
    write_script_case(
        out_dir,
        "sheet_metal",
        "sheet_flange_flat_dxf_bend_table",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [100, 60]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "sheet.flange", "params": {"sketch": 1}},
            {"command": "sheet.flat_pattern", "params": {"summary": True}},
            {"command": "sheet.export_dxf", "params": {"path": "{WORK_DIR}/flat_mm.dxf", "units": "mm"}},
            {"command": "sheet.export_dxf", "params": {"path": "{WORK_DIR}/flat_in.dxf", "units": "inches"}},
            {"command": "sheet.export_bend_table", "params": {"path": "{WORK_DIR}/bends.csv", "format": "csv"}},
            {"command": "sheet.export_bend_table", "params": {"path": "{WORK_DIR}/bends.json", "format": "json"}},
        ],
        outputs=["flat_mm.dxf", "flat_in.dxf", "bends.csv", "bends.json"],
    )
    bump("sheet_metal")

    write_script_case(
        out_dir,
        "sheet_metal",
        "sheet_unfold_refold_roundtrip",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [100, 60]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "sheet.flange", "params": {"sketch": 1}},
            {"command": "sheet.unfold", "params": {}},
            {"command": "sheet.refold", "params": {}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("sheet_metal")

    write_script_case(
        out_dir,
        "sheet_metal",
        "sheet_bend_notes_and_summary",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [120, 70]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "sheet.flange", "params": {"sketch": 1}},
            {"command": "bend_note.list", "params": {}},
            {"command": "sheet.flat_pattern", "params": {"summary": True}},
        ],
    )
    bump("sheet_metal")

    write_script_case(
        out_dir,
        "sheet_metal",
        "sheet_bent_flange_flat_dxf",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [100, 60]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "sheet.flange", "params": {"sketch": 1}},
            {"command": "sheet.flange", "params": {"edges": [[50, 0, 0]], "height": 25, "angle": 90}},
            {"command": "sheet.flat_pattern", "params": {"summary": True}},
            {"command": "sheet.export_dxf", "params": {"path": "{WORK_DIR}/bent_flat.dxf", "units": "mm"}},
            {"command": "sheet.export_bend_table", "params": {"path": "{WORK_DIR}/bent_bends.csv", "format": "csv"}},
            {"command": "inspect.measure", "params": {}},
        ],
        outputs=["bent_flat.dxf", "bent_bends.csv"],
    )
    bump("sheet_metal")

    # --- Family: frames_welds_plastic_parts (6 cases) ---
    write_script_case(
        out_dir,
        "frames_welds_plastic_parts",
        "frame_profiles_and_plastic_rules",
        [
            {"command": "frame.profile.list", "params": {}},
            {"command": "frame.profile.list", "params": {"family": "SHS"}},
            {"command": "frame.profile.list", "params": {"family": "RHS"}},
            {"command": "frame.profile.list", "params": {"family": "CHS"}},
            {"command": "frame.profile.list", "params": {"family": "RSC"}},
            {"command": "plastic.rules", "params": {}},
            {"command": "solid.box", "params": {"length": 60, "width": 40, "height": 5}},
            {"command": "plastic.boss", "params": {"position": [30, 20, 5], "diameter": 10, "height": 12, "hole_diameter": 4}},
        ],
    )
    bump("frames_welds_plastic_parts")

    write_script_case(
        out_dir,
        "frames_welds_plastic_parts",
        "frame_member_and_weld_exec_class",
        [
            {"command": "frame.profile.properties", "params": {"profile": {"kind": "bar", "width": 40, "height": 20}}},
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.line", "params": {"points": [[0, 0], [200, 0], [200, 150]]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "frame.member", "params": {"sketch": 1, "profile": {"kind": "bar", "width": 25, "height": 25}}},
            {"command": "weld.execution_class", "params": {"class": "EXC2"}},
            {"command": "weld.execution_class", "params": {}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("frames_welds_plastic_parts")

    write_script_case(
        out_dir,
        "frames_welds_plastic_parts",
        "weld_standard_and_status",
        [
            {"command": "solid.box", "params": {"length": 80, "width": 60, "height": 8, "body_name": "BasePlate"}},
            {"command": "solid.box", "params": {"length": 8, "width": 60, "height": 40, "corner": [36, 0, 8], "body_name": "WebPlate"}},
            {"command": "weld.standard", "params": {"standard": "iso2553_2019_a"}},
            {"command": "weld.execution_class", "params": {"class": "EXC2"}},
            {"command": "weld.status", "params": {}},
        ],
    )
    bump("frames_welds_plastic_parts")

    write_script_case(
        out_dir,
        "frames_welds_plastic_parts",
        "weld_create_to_bodies_export",
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.line", "params": {"points": [[0, 0], [80, 0]]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "weld.create", "params": {"weld_type": "fillet", "path": {"sketch": 1, "curves": ["l1"]}, "size": {"z": 5}}},
            {"command": "weld.status", "params": {}},
            {"command": "weld.to_bodies", "params": {}},
            {"command": "weld.export", "params": {"format": "csv", "path": "{WORK_DIR}/welds.csv"}},
            {"command": "inspect.measure", "params": {}},
        ],
        outputs=["welds.csv"],
    )
    bump("frames_welds_plastic_parts")

    write_script_case(
        out_dir,
        "frames_welds_plastic_parts",
        "gears_and_timing_pulleys",
        [
            {"command": "gear.insert", "params": {"module": 2.0, "teeth": 20, "face_width": 10.0}},
            {"command": "pulley.insert", "params": {"profile": "gt2", "teeth": 20, "belt_width": 6.0}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("frames_welds_plastic_parts")

    write_script_case(
        out_dir,
        "frames_welds_plastic_parts",
        "parts_expr_generator_spline",
        [
            {"command": "parts.library", "params": {}},
            {"command": "expr.evaluate", "params": {"expression": "sqrt(3^2 + 4^2) * 10 mm"}},
            {"command": "generator.list", "params": {}},
            {"command": "shaft_spline.insert", "params": {"type": "involute", "teeth": 12, "module": 2.0, "length": 30.0, "side_clearance": 0.05, "tip_clearance": 0.1}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("frames_welds_plastic_parts")

    # Coverage frame-finishing: frame.trim, frame.end_cap, frame.cope + native .sc save/reopen
    write_case(
        out_dir,
        "frames_welds_plastic_parts",
        "frame_trim_cope_end_cap_roundtrip",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                'cat > "$WORK_DIR/frame.json" <<\'JSON\'\n'
                '[\n'
                '  {"command": "sketch.create", "params": {"plane": "XY"}},\n'
                '  {"command": "sketch.line", "params": {"points": [[0, 0], [160, 0]]}},\n'
                '  {"command": "sketch.line", "params": {"points": [[80, 0], [80, 120]]}},\n'
                '  {"command": "sketch.finish", "params": {}},\n'
                '  {"command": "frame.member", "params": {"sketch": 1, "lines": ["l1"], "profile": {"kind": "bar", "width": 25, "height": 25}, "body_name": "BeamA"}},\n'
                '  {"command": "frame.member", "params": {"sketch": 1, "lines": ["l2"], "profile": {"kind": "bar", "width": 25, "height": 25}, "body_name": "BeamB"}},\n'
                '  {"command": "frame.trim", "params": {"members": ["BeamB"], "to": ["BeamA"]}},\n'
                '  {"command": "frame.end_cap", "params": {"faces": [{"face": [0, 0, 0], "body": "BeamA", "index": 5}], "thickness": 3}},\n'
                '  {"command": "sketch.create", "params": {"plane": "XY"}},\n'
                '  {"command": "sketch.line", "params": {"points": [[0, 200], [200, 200]]}},\n'
                '  {"command": "sketch.line", "params": {"points": [[100, 200], [100, 300]]}},\n'
                '  {"command": "sketch.finish", "params": {}},\n'
                '  {"command": "frame.member", "params": {"sketch": "Sketch2", "lines": ["l1"], "profile": {"kind": "round_tube", "diameter": 30, "wall": 3}, "body_name": "MainTube"}},\n'
                '  {"command": "frame.member", "params": {"sketch": "Sketch2", "lines": ["l2"], "profile": {"kind": "round_tube", "diameter": 24, "wall": 2.5}, "body_name": "BranchTube"}},\n'
                '  {"command": "frame.cope", "params": {"member": "BranchTube", "tools": ["MainTube"], "end": "start"}},\n'
                '  {"command": "inspect.measure", "params": {}}\n'
                ']\n'
                'JSON\n'
                '"$CLI" run "$WORK_DIR/frame.json" --results --save "$WORK_DIR/frame.sc" --json-out "$WORK_DIR/build_results.json"\n'
                '"$CLI" eval "$WORK_DIR/frame.sc" --json-out "$WORK_DIR/reopen_eval.json"\n'
            ),
            "outputs": ["frame.sc", "build_results.json", "reopen_eval.json"],
            "expect_rc": 0,
        },
    )
    bump("frames_welds_plastic_parts")

    # --- Family: drawings_2d (4 cases) ---
    write_script_case(
        out_dir,
        "drawings_2d",
        "drawing_views_annotations_exports",
        [
            {"command": "solid.box", "params": {"length": 80, "width": 50, "height": 25}},
            {"command": "solid.hole", "params": {"position": [25, 25, 25], "direction": [0, 0, -1], "diameter": 10, "type": "simple"}},
            {"command": "solid.hole", "params": {"position": [55, 25, 25], "direction": [0, 0, -1], "diameter": 12, "type": "simple"}},
            {"command": "drawing.template.list", "params": {}},
            {"command": "drawing.create", "params": {"name": "MountDrawing"}},
            {"command": "drawing.list", "params": {}},
            {"command": "drawing.inspect", "params": {}},
            {"command": "drawing.properties.set", "params": {"values": {"project": "SolidCraftBench", "part_number": "SC-100"}}},
            {"command": "drawing.properties", "params": {}},
            {"command": "drawing.view.base", "params": {"sheet": "Sheet 1", "view": "top", "scale": "1:1", "position_mm": [100, 150]}},
            {"command": "drawing.view.projected", "params": {"parent": "Top", "side": "below"}},
            {"command": "drawing.view.projected", "params": {"parent": "Top", "side": "right"}},
            {"command": "drawing.view.projected", "params": {"parent": "Top", "side": "above_right", "axonometry": "isometric"}},
            {"command": "drawing.note.add", "params": {"anchor": {"sheet": "Sheet 1"}, "at": [20, 20], "content": "ALL DIMS IN MM"}},
            {"command": "drawing.export", "params": {"sheet": "Sheet 1", "path": "{WORK_DIR}/sheet.dxf", "format": "dxf"}},
            {"command": "drawing.export", "params": {"sheet": "Sheet 1", "path": "{WORK_DIR}/sheet.svg", "format": "svg"}},
            {"command": "drawing.export", "params": {"sheet": "Sheet 1", "path": "{WORK_DIR}/sheet.pdf", "format": "pdf"}},
            {"command": "drawing.export", "params": {"sheet": "Sheet 1", "path": "{WORK_DIR}/sheet.png", "format": "png"}},
        ],
        outputs=["sheet.dxf", "sheet.svg", "sheet.pdf", "sheet.png"],
        env={"SOLIDCRAFT_GPU": "cpu"},
    )
    bump("drawings_2d")

    write_script_case(
        out_dir,
        "drawings_2d",
        "drawing_dims_from_model_and_parts_list",
        [
            {"command": "component.create", "params": {"name": "PlatePart"}},
            {"command": "solid.box", "params": {"length": 80, "width": 50, "height": 15}},
            {"command": "solid.hole", "params": {"position": [25, 25, 15], "direction": [0, 0, -1], "diameter": 10, "type": "simple"}},
            {"command": "component.activate", "params": {"component": "root"}},
            {"command": "drawing.create", "params": {"name": "AssemblyDwg"}},
            {"command": "drawing.view.base", "params": {"sheet": "Sheet 1", "view": "top", "scale": "1:1", "position_mm": [100, 150]}},
            {"command": "drawing.view.projected", "params": {"parent": "Top", "side": "below"}},
            {"command": "drawing.dimension.from_model", "params": {"view": "Top"}},
            {"command": "drawing.table.add", "params": {"sheet": "Sheet 1", "kind": "parts_list"}},
            {"command": "drawing.export", "params": {"sheet": "Sheet 1", "path": "{WORK_DIR}/asm_dwg.dxf", "format": "dxf"}},
        ],
        outputs=["asm_dwg.dxf"],
        env={"SOLIDCRAFT_GPU": "cpu"},
    )
    bump("drawings_2d")

    write_script_case(
        out_dir,
        "drawings_2d",
        "drawing_multisheet_a3",
        [
            {"command": "solid.box", "params": {"length": 90, "width": 50, "height": 25}},
            {"command": "solid.hole", "params": {"position": [25, 25, 25], "direction": [0, 0, -1], "diameter": 10, "type": "simple"}},
            {"command": "solid.hole", "params": {"position": [65, 25, 25], "direction": [0, 0, -1], "diameter": 14, "type": "simple"}},
            {"command": "drawing.create", "params": {"name": "MultiSheetDwg"}},
            {"command": "drawing.view.base", "params": {"sheet": "Sheet 1", "view": "top", "scale": "1:1", "position_mm": [100, 150]}},
            {"command": "drawing.view.projected", "params": {"parent": "Top", "side": "right"}},
            {"command": "drawing.sheet.add", "params": {"name": "Sheet 2", "size": {"standard": "a3"}}},
            {"command": "drawing.view.base", "params": {"sheet": "Sheet 2", "view": "front", "scale": "1:1", "position_mm": [120, 140]}},
            {"command": "drawing.inspect", "params": {}},
        ],
        env={"SOLIDCRAFT_GPU": "cpu"},
    )
    bump("drawings_2d")

    # Coverage F02: Populated `check` CLI on saved multi-sheet drawing (full + --drawing/--sheet filter, nonzero exit 1)
    write_case(
        out_dir,
        "drawings_2d",
        "drawing_multisheet_check_cli",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                'cat > "$WORK_DIR/ms.json" <<\'JSON\'\n'
                '[\n'
                '  {"command": "solid.box", "params": {"length": 90, "width": 50, "height": 25}},\n'
                '  {"command": "solid.hole", "params": {"position": [25, 25, 25], "direction": [0, 0, -1], "diameter": 10, "type": "simple"}},\n'
                '  {"command": "solid.hole", "params": {"position": [65, 25, 25], "direction": [0, 0, -1], "diameter": 14, "type": "simple"}},\n'
                '  {"command": "drawing.create", "params": {"name": "MultiSheetDwg"}},\n'
                '  {"command": "drawing.view.base", "params": {"sheet": "Sheet 1", "view": "top", "scale": "1:1", "position_mm": [100, 150]}},\n'
                '  {"command": "drawing.view.projected", "params": {"parent": "Top", "side": "right"}},\n'
                '  {"command": "drawing.sheet.add", "params": {"name": "Sheet 2", "size": {"standard": "a3"}}},\n'
                '  {"command": "drawing.view.base", "params": {"sheet": "Sheet 2", "view": "front", "scale": "1:1", "position_mm": [120, 140]}}\n'
                ']\n'
                'JSON\n'
                '"$CLI" run "$WORK_DIR/ms.json" --save "$WORK_DIR/ms.sc" >/dev/null\n'
                'all_rc=0; "$CLI" check "$WORK_DIR/ms.sc" --json-out "$WORK_DIR/check_all.json" >/dev/null 2>"$WORK_DIR/check_all.err" || all_rc=$?\n'
                's2_rc=0; "$CLI" check "$WORK_DIR/ms.sc" --drawing MultiSheetDwg --sheet "Sheet 2" --json-out "$WORK_DIR/check_sheet2.json" >/dev/null 2>"$WORK_DIR/check_s2.err" || s2_rc=$?\n'
                'python3 - "$WORK_DIR" "$all_rc" "$s2_rc" <<\'PY\'\n'
                'import json, pathlib, sys\n'
                'wd, all_rc, s2_rc = pathlib.Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])\n'
                '(wd / "check_rcs.json").write_text(json.dumps({"check_all_rc": all_rc, "check_sheet2_rc": s2_rc}, sort_keys=True) + "\\n", encoding="utf-8")\n'
                'PY\n'
            ),
            "outputs": ["check_rcs.json", "check_all.json", "check_sheet2.json"],
            "env": {"SOLIDCRAFT_GPU": "cpu"},
            "expect_rc": 0,
        },
    )
    bump("drawings_2d")

    # Coverage F8: Full section view, 2:1 circular detail view, GD&T frame, parts list, and assembly balloon
    write_script_case(
        out_dir,
        "drawings_2d",
        "drawing_section_detail_gdt_balloon",
        [
            {"command": "component.create", "params": {"name": "PlatePart"}},
            {"command": "solid.box", "params": {"length": 80, "width": 50, "height": 20}},
            {"command": "solid.hole", "params": {"position": [25, 25, 20], "direction": [0, 0, -1], "diameter": 10, "type": "simple"}},
            {"command": "component.activate", "params": {"component": "root"}},
            {"command": "drawing.create", "params": {"name": "EngDwg"}},
            {"command": "drawing.view.base", "params": {"sheet": "Sheet 1", "view": "top", "scale": "1:1", "position_mm": [95, 130]}},
            {"command": "drawing.view.section", "params": {"parent": "Top", "line": {"kind": "full", "points": [[0, 25], [80, 25]], "arrows": "left"}}},
            {"command": "drawing.view.detail", "params": {"parent": "Top", "boundary": {"circle": {"centre": [25, 25], "radius": 12}}, "scale": "2:1"}},
            {"command": "drawing.gdt.frame.add", "params": {"view": "Top", "controls": {"edge": [40, 0, 20]}, "at": [45, 20], "characteristic": "straightness", "tolerance_mm": 0.05}},
            {"command": "drawing.table.add", "params": {"sheet": "Sheet 1", "kind": "parts_list"}},
            {"command": "drawing.balloon.add", "params": {"view": "Top", "edge": {"point": [40, 0, 20], "path": [2]}, "at": [40, -35]}},
            {"command": "drawing.export", "params": {"sheet": "Sheet 1", "path": "{WORK_DIR}/eng.dxf", "format": "dxf"}},
            {"command": "drawing.export", "params": {"sheet": "Sheet 1", "path": "{WORK_DIR}/eng.svg", "format": "svg"}},
        ],
        outputs=["eng.dxf", "eng.svg"],
        env={"SOLIDCRAFT_GPU": "cpu"},
    )
    bump("drawings_2d")

    # --- Family: assemblies_inspect_notes (3 cases) ---
    write_script_case(
        out_dir,
        "assemblies_inspect_notes",
        "inspect_all_analyses_bom_and_explode",
        [
            {"command": "component.create", "params": {"name": "Housing"}},
            {"command": "solid.box", "params": {"length": 60, "width": 40, "height": 20}},
            {"command": "solid.hole", "params": {"position": [20, 20, 20], "direction": [0, 0, -1], "diameter": 8, "type": "simple"}},
            {"command": "component.activate", "params": {"component": "root"}},
            {"command": "component.create", "params": {"name": "Lid"}},
            {"command": "solid.box", "params": {"length": 60, "width": 40, "height": 5, "corner": [0, 0, 20]}},
            {"command": "component.activate", "params": {"component": "root"}},
            {"command": "inspect.measure", "params": {}},
            {"command": "inspect.holes", "params": {}},
            {"command": "inspect.interference", "params": {}},
            {"command": "inspect.center_of_mass", "params": {}},
            {"command": "inspect.draft", "params": {"pull": [0, 0, 1], "angle": 2.0}},
            {"command": "inspect.thickness", "params": {"min": 2.0}},
            {"command": "inspect.minimum_radius", "params": {}},
            {"command": "assembly.bom", "params": {}},
            {"command": "explode.create", "params": {"name": "Exploded1"}},
        ],
    )
    bump("assemblies_inspect_notes")

    write_script_case(
        out_dir,
        "assemblies_inspect_notes",
        "assembly_mass_notes_markup_library_diag",
        [
            {"command": "component.create", "params": {"name": "Frame"}},
            {"command": "solid.box", "params": {"length": 80, "width": 50, "height": 15}},
            {"command": "component.activate", "params": {"component": "root"}},
            {"command": "component.create", "params": {"name": "Cap"}},
            {"command": "solid.box", "params": {"length": 80, "width": 50, "height": 8, "corner": [0, 0, 15]}},
            {"command": "component.activate", "params": {"component": "root"}},
            {"command": "assembly.mass_properties", "params": {}},
            {"command": "assembly.bom", "params": {}},
            {"command": "assembly.bom.renumber", "params": {}},
            {"command": "assembly.intended_contact.list", "params": {}},
            {"command": "assembly.clash_review.list", "params": {}},
            {"command": "joint.list", "params": {}},
            {"command": "named_selection.list", "params": {}},
            {"command": "design_notes.add", "params": {"text": "Check mounting clearance"}},
            {"command": "design_notes.list", "params": {}},
            {"command": "markup.add", "params": {"set": "{WORK_DIR}/review.markups.json", "at": [40, 25, 15], "text": "Ensure 2mm edge break"}},
            {"command": "markup.list", "params": {"set": "{WORK_DIR}/review.markups.json"}},
            {"command": "library.places.list", "params": {}},
            {"command": "diagnostics.validation", "params": {}},
        ],
    )
    bump("assemblies_inspect_notes")

    write_script_case(
        out_dir,
        "assemblies_inspect_notes",
        "inspect_section_zebra_overhang_access",
        [
            {"command": "solid.box", "params": {"length": 60, "width": 40, "height": 25}},
            {"command": "solid.hole", "params": {"position": [30, 20, 25], "direction": [0, 0, -1], "diameter": 12, "type": "simple"}},
            {"command": "inspect.section", "params": {"plane": {"origin": [0, 0, 12], "normal": [0, 0, 1]}}},
            {"command": "inspect.section", "params": {"clear": True}},
            {"command": "inspect.zebra", "params": {"stripes": 12}},
            {"command": "inspect.zebra", "params": {"clear": True}},
            {"command": "inspect.overhang", "params": {"direction": [0, 0, 1], "angle": 45}},
            {"command": "inspect.overhang", "params": {"clear": True}},
            {"command": "inspect.accessibility", "params": {"direction": [0, 0, 1]}},
            {"command": "inspect.accessibility", "params": {"clear": True}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("assemblies_inspect_notes")

    # --- Family: params_config_timeline_pmi (3 cases) ---
    write_script_case(
        out_dir,
        "params_config_timeline_pmi",
        "params_export_timeline_checkpoints",
        [
            {"command": "parameters.add", "params": {"name": "width", "expression": "50 mm"}},
            {"command": "parameters.add", "params": {"name": "depth", "expression": "30 mm"}},
            {"command": "parameters.add", "params": {"name": "height", "expression": "20 mm"}},
            {"command": "solid.box", "params": {"length": "width", "width": "depth", "height": "height"}},
            {"command": "edit.checkpoint", "params": {"name": "base_box"}},
            {"command": "solid.cylinder", "params": {"radius": 8, "height": 30, "base": [25, 15, 0], "operation": "join"}},
            {"command": "parameters.list", "params": {"filter": "all"}},
            {"command": "parameters.export", "params": {"format": "csv", "path": "{WORK_DIR}/params.csv"}},
            {"command": "parameters.export", "params": {"format": "json", "path": "{WORK_DIR}/params.json"}},
            {"command": "timeline.export_script", "params": {}},
            {"command": "config.table", "params": {}},
            {"command": "edit.restore_checkpoint", "params": {"checkpoint": 1}},
            {"command": "inspect.measure", "params": {}},
        ],
        outputs=["params.csv", "params.json"],
    )
    bump("params_config_timeline_pmi")

    write_script_case(
        out_dir,
        "params_config_timeline_pmi",
        "config_table_columns_rows_activate",
        [
            {"command": "parameters.add", "params": {"name": "L", "expression": "50 mm"}},
            {"command": "solid.box", "params": {"length": "L", "width": 30, "height": 15}},
            {"command": "config.column", "params": {"param": "L"}},
            {"command": "config.row", "params": {"name": "Long", "values": {"param:L": "90 mm"}}},
            {"command": "config.activate", "params": {"row": "Long"}},
            {"command": "inspect.measure", "params": {}},
        ],
    )
    bump("params_config_timeline_pmi")

    write_script_case(
        out_dir,
        "params_config_timeline_pmi",
        "annotation_planes_3d",
        [
            {"command": "solid.box", "params": {"length": 50, "width": 30, "height": 20}},
            {"command": "annotation.plane.add", "params": {"on": {"plane": "XY"}}},
            {"command": "annotation.plane.list", "params": {}},
        ],
    )
    bump("params_config_timeline_pmi")

    write_case(
        out_dir,
        "params_config_timeline_pmi",
        "params_sc_reopen_editable_roundtrip",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                'cat > "$WORK_DIR/orig.json" <<\'JSON\'\n'
                '[\n'
                '  {"command": "parameters.add", "params": {"name": "span", "expression": "80 mm"}},\n'
                '  {"command": "solid.box", "params": {"length": "span", "width": 40, "height": 20}}\n'
                ']\n'
                'JSON\n'
                '"$CLI" run "$WORK_DIR/orig.json" --save "$WORK_DIR/editable.sc"\n'
                'cat > "$WORK_DIR/reopen.json" <<JSON\n'
                '[\n'
                '  {"command": "doc.open", "params": {"path": "$WORK_DIR/editable.sc"}},\n'
                '  {"command": "parameters.list", "params": {}},\n'
                '  {"command": "parameters.change", "params": {"name": "span", "expression": "130 mm"}},\n'
                '  {"command": "timeline.export_script", "params": {}},\n'
                '  {"command": "inspect.measure", "params": {}}\n'
                ']\n'
                'JSON\n'
                '"$CLI" run "$WORK_DIR/reopen.json" --results --json-out "$WORK_DIR/reopen_results.json"\n'
            ),
            "outputs": ["editable.sc", "reopen_results.json"],
            "expect_rc": 0,
        },
    )
    bump("params_config_timeline_pmi")

    # Coverage tolerance-pmi: parameter-linked tolerance stack (signed + seeded + parameter change)
    # plus attached model-space 3D PMI datum & GD&T frame with native .sc save/reopen persistence.
    write_case(
        out_dir,
        "params_config_timeline_pmi",
        "tolerance_stack_and_pmi_3d_roundtrip",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                'cat > "$WORK_DIR/pmi.json" <<\'JSON\'\n'
                '[\n'
                '  {"command": "parameters.add", "params": {"name": "gap_a", "expression": "10 mm"}},\n'
                '  {"command": "parameters.add", "params": {"name": "gap_b", "expression": "9.9 mm"}},\n'
                '  {"command": "solid.box", "params": {"length": 50, "width": 30, "height": 20}},\n'
                '  {"command": "inspect.tolerance_stack", "params": {"contributors": [{"name": "Housing", "parameter": "gap_a", "tolerance": 0.1, "sign": 1}, {"name": "Pin", "parameter": "gap_b", "tolerance": 0.05, "sign": -1}], "seed": 42}},\n'
                '  {"command": "parameters.change", "params": {"name": "gap_a", "expression": "10.2 mm"}},\n'
                '  {"command": "inspect.tolerance_stack", "params": {"contributors": [{"name": "Housing", "parameter": "gap_a", "tolerance": 0.1, "sign": 1}, {"name": "Pin", "parameter": "gap_b", "tolerance": 0.05, "sign": -1}], "seed": 42}},\n'
                '  {"command": "annotation.plane.add", "params": {"on": {"plane": "XY"}}},\n'
                '  {"command": "annotation.datum.add", "params": {"plane": 2, "controls": {"edge": {"edge": [25, 0, 0]}}, "at": [25, -10], "letters": "A"}},\n'
                '  {"command": "annotation.frame.add", "params": {"plane": 2, "controls": {"edge": {"edge": [25, 0, 0]}}, "at": [25, -20], "characteristic": "straightness", "tolerance_mm": 0.05}},\n'
                '  {"command": "annotation.plane.list", "params": {}}\n'
                ']\n'
                'JSON\n'
                '"$CLI" run "$WORK_DIR/pmi.json" --results --save "$WORK_DIR/pmi.sc" --json-out "$WORK_DIR/pmi_results.json"\n'
                'cat > "$WORK_DIR/reopen.json" <<JSON\n'
                '[\n'
                '  {"command": "doc.open", "params": {"path": "$WORK_DIR/pmi.sc"}},\n'
                '  {"command": "annotation.plane.list", "params": {}},\n'
                '  {"command": "inspect.measure", "params": {}}\n'
                ']\n'
                'JSON\n'
                '"$CLI" run "$WORK_DIR/reopen.json" --results --json-out "$WORK_DIR/pmi_reopen.json"\n'
            ),
            "outputs": ["pmi.sc", "pmi_results.json", "pmi_reopen.json"],
            "expect_rc": 0,
        },
    )
    bump("params_config_timeline_pmi")

    # Coverage undo-redo: committed parameter edit -> edit.undo -> edit.redo + save
    write_script_case(
        out_dir,
        "params_config_timeline_pmi",
        "edit_undo_redo_parametric",
        [
            {"command": "parameters.add", "params": {"name": "plate_len", "expression": "80 mm"}},
            {"command": "solid.box", "params": {"length": "plate_len", "width": 50, "height": 15}},
            {"command": "inspect.measure", "params": {}},
            {"command": "parameters.change", "params": {"name": "plate_len", "expression": "115 mm"}},
            {"command": "inspect.measure", "params": {}},
            {"command": "edit.undo", "params": {}},
            {"command": "inspect.measure", "params": {}},
            {"command": "edit.redo", "params": {}},
            {"command": "inspect.measure", "params": {}},
        ],
        extra_args=["--save", "{WORK_DIR}/undoredo.sc"],
        outputs=["undoredo.sc"],
    )
    bump("params_config_timeline_pmi")

    # --- Family: io_exchange_formats (ALL using held-out mounting block — ZERO overlap with /app/examples/*) ---
    def _write_heldout_case(fam: str, cid: str, steps: list[dict], spec: dict) -> None:
        cdir = out_dir / fam / cid
        cdir.mkdir(parents=True, exist_ok=True)
        (cdir / "part.json").write_text(json.dumps(steps, indent=2), encoding="utf-8")
        write_case(out_dir, fam, cid, spec)
        bump(fam)

    _write_heldout_case(
        "io_exchange_formats",
        "heldout_all_10_3d_formats",
        HELDOUT_MOUNTING_BLOCK,
        {
            "kind": "cli",
            "args": [
                "run",
                "{CASE_DIR}/part.json",
                "--save", "{WORK_DIR}/out.sc",
                "--out", "{WORK_DIR}/out.step",
                "--out", "{WORK_DIR}/out.iges",
                "--out", "{WORK_DIR}/out.stl",
                "--out", "{WORK_DIR}/out.obj",
                "--out", "{WORK_DIR}/out.3mf",
                "--out", "{WORK_DIR}/out.glb",
                "--out", "{WORK_DIR}/out.usda",
                "--out", "{WORK_DIR}/out.usdz",
                "--out", "{WORK_DIR}/out.urdf",
                "--param-check", "strict",
                "--json-out", "{WORK_DIR}/report.json",
            ],
            "outputs": [
                "out.sc", "out.step", "out.iges", "out.stl", "out.obj",
                "out.3mf", "out.glb", "out.usda", "out.usdz", "out.urdf", "out-base.stl", "report.json",
            ],
            "expect_rc": 0,
        },
    )

    _write_heldout_case(
        "io_exchange_formats",
        "heldout_fine_compact_stl",
        HELDOUT_MOUNTING_BLOCK,
        {
            "kind": "cli",
            "args": [
                "run", "{CASE_DIR}/part.json",
                "--out", "{WORK_DIR}/fine.stl",
                "--quality", "fine",
                "--flat-faces", "compact",
            ],
            "outputs": ["fine.stl"],
            "expect_rc": 0,
        },
    )

    _write_heldout_case(
        "io_exchange_formats",
        "heldout_distribution_usdz",
        HELDOUT_MOUNTING_BLOCK,
        {
            "kind": "cli",
            "args": [
                "run", "{CASE_DIR}/part.json",
                "--out", "{WORK_DIR}/dist.usdz",
                "--purpose", "distribution",
            ],
            "outputs": ["dist.usdz"],
            "expect_rc": 0,
        },
    )

    _write_heldout_case(
        "io_exchange_formats",
        "heldout_cli_roundtrip_chain",
        HELDOUT_MOUNTING_BLOCK,
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                '"$CLI" run "$CASE_DIR/part.json" --save "$WORK_DIR/part.sc"\n'
                '"$CLI" eval "$WORK_DIR/part.sc" --json-out "$WORK_DIR/eval.json"\n'
                '"$CLI" check "$WORK_DIR/part.sc" --json-out "$WORK_DIR/check.json"\n'
                '"$CLI" script "$WORK_DIR/part.sc" --out "$WORK_DIR/roundtrip.json"\n'
                '"$CLI" textconv "$WORK_DIR/part.sc" > "$WORK_DIR/textconv.txt"\n'
                '"$CLI" export-snapshot "$WORK_DIR/part.sc" --out "$WORK_DIR/exchange_snap.json"\n'
                '"$CLI" thumbnail "$WORK_DIR/part.sc" --out "$WORK_DIR/thumb.png"\n'
            ),
            "outputs": ["eval.json", "check.json", "roundtrip.json", "textconv.txt", "exchange_snap.json", "thumb.png"],
            "env": {"SOLIDCRAFT_GPU": "cpu"},
            "expect_rc": 0,
        },
    )

    # Coverage F9 + usd-exact: Submission-side GLB & OpenUSD (.usda/.usdz) importer round-trip,
    # exercising BOTH default mesh/distribution mode AND exact B-rep interchange mode (`geometry: "exact"`)
    # followed by analytic B-rep editing (`solid.hole`) and STEP re-export.
    _write_heldout_case(
        "io_exchange_formats",
        "heldout_glb_usd_import_roundtrip",
        HELDOUT_MOUNTING_BLOCK,
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                '"$CLI" run "$CASE_DIR/part.json" --out "$WORK_DIR/part.glb" --out "$WORK_DIR/part.usda" --out "$WORK_DIR/part.usdz"\n'
                '"$CLI" run "$CASE_DIR/part.json" --out "$WORK_DIR/dist.usdz" --purpose distribution\n'
                '"$CLI" eval "$WORK_DIR/part.glb" --json-out "$WORK_DIR/eval_glb.json"\n'
                '"$CLI" eval "$WORK_DIR/part.usda" --json-out "$WORK_DIR/eval_usda.json"\n'
                '"$CLI" eval "$WORK_DIR/part.usdz" --json-out "$WORK_DIR/eval_usdz.json"\n'
                'cat > "$WORK_DIR/reopen.json" <<JSON\n'
                '[\n'
                '  {"command": "doc.open", "params": {"path": "$WORK_DIR/part.glb"}},\n'
                '  {"command": "inspect.measure", "params": {}},\n'
                '  {"command": "doc.open", "params": {"path": "$WORK_DIR/dist.usdz"}},\n'
                '  {"command": "inspect.measure", "params": {}},\n'
                '  {"command": "doc.open", "params": {"path": "$WORK_DIR/part.usda", "geometry": "exact"}},\n'
                '  {"command": "inspect.measure", "params": {}},\n'
                '  {"command": "solid.hole", "params": {"position": [52, 29, 14], "direction": [0, 0, -1], "diameter": 6, "type": "simple"}},\n'
                '  {"command": "inspect.measure", "params": {}},\n'
                '  {"command": "file.export", "params": {"path": "$WORK_DIR/exact_edited.step"}},\n'
                '  {"command": "doc.open", "params": {"path": "$WORK_DIR/part.usdz", "geometry": "exact"}},\n'
                '  {"command": "inspect.measure", "params": {}}\n'
                ']\n'
                'JSON\n'
                '"$CLI" run "$WORK_DIR/reopen.json" --results --json-out "$WORK_DIR/reopen_results.json"\n'
            ),
            "outputs": [
                "part.glb", "part.usda", "part.usdz", "dist.usdz",
                "eval_glb.json", "eval_usda.json", "eval_usdz.json",
                "exact_edited.step", "reopen_results.json",
            ],
            "expect_rc": 0,
        },
    )

    # Coverage native-cad-import: Native FreeCAD (.FCStd) and Rhino (.3dm) importers using
    # pre-staged fixtures (no candidate Rhino/FreeCAD export required), verifying eval, doc.open,
    # measurements, subsequent solid edit, save to .sc, and reopen parity.
    write_case(
        out_dir,
        "io_exchange_formats",
        "import_freecad_fcstd_and_edit",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                '"$CLI" eval "{ASSETS_DIR}/native_cad/block.FCStd" --json-out "$WORK_DIR/eval_block.json"\n'
                '"$CLI" eval "{ASSETS_DIR}/native_cad/bracket.FCStd" --json-out "$WORK_DIR/eval_bracket.json"\n'
                'cat > "$WORK_DIR/edit_fcstd.json" <<JSON\n'
                '[\n'
                '  {"command": "doc.open", "params": {"path": "{ASSETS_DIR}/native_cad/block.FCStd"}},\n'
                '  {"command": "inspect.measure", "params": {}},\n'
                '  {"command": "solid.box", "params": {"length": 10, "width": 10, "height": 5, "corner": [0, 0, 30], "operation": "join"}},\n'
                '  {"command": "inspect.measure", "params": {}}\n'
                ']\n'
                'JSON\n'
                '"$CLI" run "$WORK_DIR/edit_fcstd.json" --results --save "$WORK_DIR/edited_fcstd.sc" --json-out "$WORK_DIR/edit_results.json"\n'
                '"$CLI" eval "$WORK_DIR/edited_fcstd.sc" --json-out "$WORK_DIR/reopen_eval.json"\n'
            ),
            "outputs": ["eval_block.json", "eval_bracket.json", "edit_results.json", "edited_fcstd.sc", "reopen_eval.json"],
            "expect_rc": 0,
        },
    )
    bump("io_exchange_formats")

    write_case(
        out_dir,
        "io_exchange_formats",
        "import_rhino_3dm_and_edit",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                '"$CLI" eval "{ASSETS_DIR}/native_cad/block.3dm" --json-out "$WORK_DIR/eval_3dm.json"\n'
                'cat > "$WORK_DIR/edit_3dm.json" <<JSON\n'
                '[\n'
                '  {"command": "doc.open", "params": {"path": "{ASSETS_DIR}/native_cad/block.3dm"}},\n'
                '  {"command": "inspect.measure", "params": {}},\n'
                '  {"command": "solid.hole", "params": {"position": [5, 10, 30], "direction": [0, 0, -1], "diameter": 4, "type": "simple"}},\n'
                '  {"command": "inspect.measure", "params": {}}\n'
                ']\n'
                'JSON\n'
                '"$CLI" run "$WORK_DIR/edit_3dm.json" --results --save "$WORK_DIR/edited_3dm.sc" --json-out "$WORK_DIR/edit_results.json"\n'
                '"$CLI" eval "$WORK_DIR/edited_3dm.sc" --json-out "$WORK_DIR/reopen_eval.json"\n'
            ),
            "outputs": ["eval_3dm.json", "edit_results.json", "edited_3dm.sc", "reopen_eval.json"],
            "expect_rc": 0,
        },
    )
    bump("io_exchange_formats")

    # --- Family: render_materials_snapshot (6 cases — ZERO overlap with /app/examples/*) ---
    for cid, steps, args, outs, env in [
        ("snapshot_cpu_iso", HELDOUT_MOUNTING_BLOCK, ["snapshot", "{CASE_DIR}/part.json", "--out", "{WORK_DIR}/shot.png"], ["shot.png"], {"SOLIDCRAFT_GPU": "cpu"}),
        ("snapshot_cpu_section", HELDOUT_MOUNTING_BLOCK, ["snapshot", "{CASE_DIR}/part.json", "--out", "{WORK_DIR}/sec.png", "--section", "z=10"], ["sec.png"], {"SOLIDCRAFT_GPU": "cpu"}),
        ("snapshot_gpu_software", HELDOUT_MOUNTING_BLOCK, ["snapshot", "{CASE_DIR}/part.json", "--out", "{WORK_DIR}/shot_gpu.png"], ["shot_gpu.png"], {"SOLIDCRAFT_GPU": "software", "LP_NUM_THREADS": "1"}),
        ("render_studio_cpu", HELDOUT_STUDIO_PART, ["render", "{CASE_DIR}/part.json", "--out", "{WORK_DIR}/render.png", "--width", "240", "--height", "180"], ["render.png"], {"SOLIDCRAFT_GPU": "cpu"}),
    ]:
        _write_heldout_case(
            "render_materials_snapshot",
            cid,
            steps,
            {"kind": "cli", "args": args, "outputs": outs, "env": env, "expect_rc": 0},
        )

    # Coverage F03: Saved HDR-001 environment + cpu_raytrace setup persisted to .sc, reopened, and rendered with --setup QA
    _write_heldout_case(
        "render_materials_snapshot",
        "render_path_cpu",
        [
            *HELDOUT_STUDIO_PART,
            {
                "command": "render.library.environment.apply",
                "params": {"id": "HDR-001", "name": "QA", "set": {"job": {"method": "cpu_raytrace"}}},
            },
        ],
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                '"$CLI" run "$CASE_DIR/part.json" --save "$WORK_DIR/hdr_part.sc" >/dev/null\n'
                '"$CLI" render "$WORK_DIR/hdr_part.sc" --setup QA --width 160 --height 120 --out "$WORK_DIR/render.png" > "$WORK_DIR/render_raw.json"\n'
                'python3 - "$WORK_DIR/render_raw.json" "$WORK_DIR/render_meta.json" <<\'PY\'\n'
                'import json, pathlib, sys\n'
                'raw = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))\n'
                'pf = raw.get("preflight") or {}\n'
                'env = pf.get("environment") or {}\n'
                'hdr = env.get("header") or {}\n'
                'meta = {\n'
                '    "export_executor": (raw.get("export") or {}).get("frame", {}).get("executor"),\n'
                '    "resolved_executor": (pf.get("resolved") or {}).get("executor"),\n'
                '    "integrator": (pf.get("request") or {}).get("integrator"),\n'
                '    "width": (raw.get("export") or {}).get("frame", {}).get("width"),\n'
                '    "height": (raw.get("export") or {}).get("frame", {}).get("height"),\n'
                '    "env_present": isinstance(pf.get("environment"), dict),\n'
                '    "env_color_policy": env.get("color_policy"),\n'
                '    "env_width": hdr.get("width"),\n'
                '    "env_height": hdr.get("height"),\n'
                '    "env_samples": env.get("samples"),\n'
                '    "profile_features": sorted((pf.get("resolved") or {}).get("profile", {}).get("features", [])),\n'
                '}\n'
                'pathlib.Path(sys.argv[2]).write_text(json.dumps(meta, indent=2, sort_keys=True) + "\\n", encoding="utf-8")\n'
                'PY\n'
            ),
            "outputs": ["render.png", "render_meta.json"],
            "env": {"SOLIDCRAFT_GPU": "cpu"},
            "expect_rc": 0,
        },
    )

    write_script_case(
        out_dir,
        "render_materials_snapshot",
        "materials_appearances_and_lights",
        [
            {"command": "solid.box", "params": {"length": 50, "width": 35, "height": 18, "body_name": "Housing"}},
            {"command": "material.list", "params": {}},
            {"command": "material.assign", "params": {"bodies": ["Housing"], "material": "Steel"}},
            {"command": "material.inspect", "params": {"material": "Steel"}},
            {"command": "appearance.library", "params": {}},
            {"command": "appearance.list", "params": {}},
            {"command": "render.lights.list", "params": {}},
            {"command": "render.texture.list", "params": {}},
            {"command": "render.aging.describe", "params": {}},
            {"command": "render.effects.describe", "params": {}},
        ],
        env={"SOLIDCRAFT_GPU": "cpu"},
    )
    bump("render_materials_snapshot")

    def _make_strict_stdio_mcp_script(msgs: list[dict]) -> str:
        msgs_json = json.dumps(msgs)
        return (
            'set -euo pipefail\n'
            'python3 - "$CLI" <<\'PY\'\n'
            'import json, select, subprocess, sys, time\n'
            + _STRICT_STDIO_MCP_PY
            + f'msgs = json.loads({msgs_json!r})\n'
            'proc = subprocess.Popen(\n'
            '    [sys.argv[1], "mcp", "--headless"],\n'
            '    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,\n'
            ')\n'
            'sess = StrictMcpStdio(proc)\n'
            'try:\n'
            '    for m in msgs:\n'
            '        resp = sess.send_and_wait(m)\n'
            '        if resp is not None:\n'
            '            sys.stdout.write(json.dumps(resp) + "\\n")\n'
            '            sys.stdout.flush()\n'
            'finally:\n'
            '    if proc.stdin:\n'
            '        try:\n'
            '            proc.stdin.close()\n'
            '        except OSError:\n'
            '            pass\n'
            '    try:\n'
            '        proc.wait(timeout=10)\n'
            '    except subprocess.TimeoutExpired:\n'
            '        proc.kill()\n'
            'PY\n'
        )

    # --- Family: mcp_sdk_plugins (9+ cases) ---
    rollback_msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "rollback", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "call_command", "arguments": {"id": "solid.box", "params": {"length": 40, "width": 30, "height": 20}}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "measure", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "run_script", "arguments": {"source": "solid.box({length: 100, width: 100, height: 100, corner: [50, 0, 0], operation: 'new'}); throw new Error('intentional rollback test');"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "measure", "arguments": {}}},
    ]
    write_case(
        out_dir,
        "mcp_sdk_plugins",
        "mcp_run_script_rollback",
        {
            "kind": "shell",
            "script": _make_strict_stdio_mcp_script(rollback_msgs),
            "outputs": ["stdout.txt"],
            "env": {"SOLIDCRAFT_GPU": "cpu"},
            "expect_rc": 0,
        },
    )
    bump("mcp_sdk_plugins")

    ts_source = (
        "interface BoxSpec { readonly length: number; readonly width: number; readonly height: number; }\n"
        "function makePlate(spec: BoxSpec, holeR: number): { readonly area: number; readonly globals: string[] } {\n"
        "  solid.box({ length: spec.length, width: spec.width, height: spec.height });\n"
        "  solid.cylinder({ radius: holeR, height: spec.height, base: [spec.length / 2, spec.width / 2, 0], operation: 'cut' });\n"
        "  const globals: string[] = [typeof process, typeof fetch, typeof require, typeof Deno];\n"
        "  return { area: spec.length * spec.width, globals };\n"
        "}\n"
        "const spec: BoxSpec = { length: 60, width: 40, height: 10 };\n"
        "const radius: number = 5;\n"
        "makePlate(spec, radius);\n"
    )
    ts_sandbox_msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "ts-sandbox", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "run_script", "arguments": {"source": ts_source}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "measure", "arguments": {}}},
    ]
    write_case(
        out_dir,
        "mcp_sdk_plugins",
        "mcp_typescript_sandbox_typed_and_isolated",
        {
            "kind": "shell",
            "script": _make_strict_stdio_mcp_script(ts_sandbox_msgs),
            "outputs": ["stdout.txt"],
            "env": {"SOLIDCRAFT_GPU": "cpu"},
            "expect_rc": 0,
        },
    )
    bump("mcp_sdk_plugins")

    mcp_msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "harvest", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "find_commands", "arguments": {"query": "extrude"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "skill_reference", "arguments": {"skill": "solidcraft-modeling"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "call_command", "arguments": {"id": "solid.box", "params": {"length": 50, "width": 30, "height": 20}}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "batch", "arguments": {"commands": [{"id": "parameters.add", "params": {"name": "r", "expression": "5 mm"}}, {"id": "solid.cylinder", "params": {"radius": "r", "height": 25, "operation": "join"}}]}}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "run_script", "arguments": {"source": "const m = inspect.measure({}); m"}}},
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "call_command", "arguments": {"id": "render.settings.get", "params": {}}}},
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "inspect_design", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "measure", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "body_topology", "arguments": {"body": "Body1"}}},
        {"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "screenshot", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 13, "method": "tools/call", "params": {"name": "conjure_mode", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 14, "method": "tools/call", "params": {"name": "pending", "arguments": {}}},
    ]
    write_case(
        out_dir,
        "mcp_sdk_plugins",
        "mcp_headless_all_11_tools",
        {
            "kind": "shell",
            "script": _make_strict_stdio_mcp_script(mcp_msgs),
            "outputs": ["stdout.txt"],
            "env": {"SOLIDCRAFT_GPU": "cpu"},
            "expect_rc": 0,
        },
    )
    bump("mcp_sdk_plugins")

    write_case(
        out_dir,
        "mcp_sdk_plugins",
        "mcp_streamable_http",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                'PORT=$((18000 + ($$ % 20000)))\n'
                'python3 - "$CLI" "$PORT" "$WORK_DIR/info.json" "$WORK_DIR/http_reply.json" <<\'PY\'\n'
                'import json, pathlib, socket, subprocess, sys, time, urllib.error, urllib.request\n'
                'cli, port, info_p, out_p = sys.argv[1], sys.argv[2], pathlib.Path(sys.argv[3]), pathlib.Path(sys.argv[4])\n'
                't0 = time.monotonic()\n'
                'deadline = t0 + 30.0\n'
                'proc = subprocess.Popen(\n'
                '    [cli, "mcp", "--headless", "--http", f"127.0.0.1:{port}", "--http-info-file", str(info_p)],\n'
                '    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,\n'
                ')\n'
                'try:\n'
                '    while time.monotonic() < deadline:\n'
                '        if info_p.is_file() and info_p.stat().st_size > 0:\n'
                '            break\n'
                '        if proc.poll() is not None:\n'
                '            raise SystemExit(f"mcp http exited early rc={proc.returncode}")\n'
                '        time.sleep(0.05)\n'
                '    assert info_p.is_file() and info_p.stat().st_size > 0, "info file not ready within 30s"\n'
                '    info = json.loads(info_p.read_text(encoding="utf-8"))\n'
                '    init_body = json.dumps({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"h","version":"1"}}}).encode()\n'
                '    completed_ids = set()\n'
                '    def _strict_loads(s):\n'
                '        def _bad_const(tok):\n'
                '            raise ValueError(f"non-standard JSON token: {tok}")\n'
                '        return json.loads(s, parse_constant=_bad_const)\n'
                '    def _validate_msg(obj, expected_id):\n'
                '        assert isinstance(obj, dict) and obj.get("jsonrpc") == "2.0", f"invalid JSON-RPC envelope: {obj!r}"\n'
                '        if expected_id is None:\n'
                '            # Authenticated notification ack: reject ANY result/error/id envelope (including id:null or completed IDs)\n'
                '            assert "id" not in obj and "result" not in obj and "error" not in obj, f"unexpected JSON-RPC response on notification: {obj!r}"\n'
                '            assert isinstance(obj.get("method"), str), f"invalid server notification: {obj!r}"\n'
                '            return None\n'
                '        if "id" not in obj:\n'
                '            assert isinstance(obj.get("method"), str) and "result" not in obj and "error" not in obj, f"invalid notification: {obj!r}"\n'
                '            return None\n'
                '        assert ("result" in obj) != ("error" in obj), f"response must have exclusive result/error: {obj!r}"\n'
                '        oid = obj["id"]\n'
                '        id_k = (type(oid), oid)\n'
                '        assert id_k not in completed_ids, f"duplicate/completed JSON-RPC id: {oid!r}"\n'
                '        assert type(oid) is type(expected_id) and oid == expected_id, f"unexpected JSON-RPC id: {oid!r} != {expected_id!r}"\n'
                '        return obj\n'
                '    def _http_message_complete(resp):\n'
                '        if resp.isclosed():\n'
                '            return True\n'
                '        if not getattr(resp, "chunked", False) and getattr(resp, "length", None) == 0:\n'
                '            return True\n'
                '        return False\n'
                '    def _read_sse_stream(resp, expected_id, req_timeout):\n'
                '        end_t = time.monotonic() + req_timeout\n'
                '        matched = None\n'
                '        data_lines = []\n'
                '        def _flush():\n'
                '            nonlocal matched\n'
                '            if not data_lines:\n'
                '                return\n'
                '            payload = "\\n".join(data_lines)\n'
                '            data_lines.clear()\n'
                '            if not payload.strip():\n'
                '                return\n'
                '            msg = _validate_msg(_strict_loads(payload), expected_id)\n'
                '            if msg is not None:\n'
                '                assert matched is None, f"duplicate JSON-RPC response for id {expected_id}"\n'
                '                matched = msg\n'
                '        def _feed_line(raw_b):\n'
                '            ln = raw_b.decode("utf-8", errors="replace")\n'
                '            if ln.endswith("\\r\\n"):\n'
                '                ln = ln[:-2]\n'
                '            elif ln.endswith("\\n") or ln.endswith("\\r"):\n'
                '                ln = ln[:-1]\n'
                '            if ln == "":\n'
                '                _flush()\n'
                '                return\n'
                '            if ln.startswith(":"):\n'
                '                return\n'
                '            if ":" in ln:\n'
                '                field, val = ln.split(":", 1)\n'
                '                if val.startswith(" "):\n'
                '                    val = val[1:]\n'
                '            else:\n'
                '                field, val = ln, ""\n'
                '            if field == "data":\n'
                '                data_lines.append(val)\n'
                '            elif field in ("event", "id", "retry"):\n'
                '                pass\n'
                '        raw_sock = getattr(getattr(getattr(resp, "fp", None), "raw", None), "_sock", None)\n'
                '        drain_deadline = None\n'
                '        while True:\n'
                '            if _http_message_complete(resp):\n'
                '                break\n'
                '            now = time.monotonic()\n'
                '            if expected_id is None:\n'
                '                if drain_deadline is None:\n'
                '                    drain_deadline = min(end_t, now + 0.25)\n'
                '                rem = drain_deadline - now\n'
                '                if rem <= 0.0:\n'
                '                    break\n'
                '                if raw_sock is not None:\n'
                '                    raw_sock.settimeout(rem)\n'
                '            elif matched is not None:\n'
                '                if drain_deadline is None:\n'
                '                    drain_deadline = min(end_t, now + 0.25)\n'
                '                rem = drain_deadline - now\n'
                '                if rem <= 0.0:\n'
                '                    break\n'
                '                if raw_sock is not None:\n'
                '                    raw_sock.settimeout(rem)\n'
                '            else:\n'
                '                rem = end_t - now\n'
                '                assert rem > 0.0, f"SSE stream timed out waiting for id {expected_id}"\n'
                '                if raw_sock is not None:\n'
                '                    raw_sock.settimeout(rem)\n'
                '            try:\n'
                '                line_b = resp.readline()\n'
                '            except (TimeoutError, socket.timeout):\n'
                '                if matched is not None or expected_id is None:\n'
                '                    break\n'
                '                raise\n'
                '            if not line_b:\n'
                '                break\n'
                '            _feed_line(line_b)\n'
                '        _flush()\n'
                '        if expected_id is not None:\n'
                '            assert matched is not None, f"SSE stream missing response for id {expected_id}"\n'
                '            completed_ids.add((type(expected_id), expected_id))\n'
                '        return matched\n'
                '    def post_raw(headers, body, req_timeout=None):\n'
                '        if req_timeout is None:\n'
                '            rem = deadline - time.monotonic()\n'
                '            assert rem > 0, "exceeded 30s total HTTP startup+readiness deadline"\n'
                '            req_timeout = rem\n'
                '        req = urllib.request.Request(info["url"], data=body, headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream", **headers})\n'
                '        try:\n'
                '            with urllib.request.urlopen(req, timeout=req_timeout) as r:\n'
                '                hdrs = {k.lower(): v for k, v in r.headers.items()}\n'
                '                return r.status, hdrs, r.read().decode("utf-8", errors="replace")\n'
                '        except urllib.error.HTTPError as e:\n'
                '            hdrs = {k.lower(): v for k, v in e.headers.items()} if e.headers else {}\n'
                '            return e.code, hdrs, e.read().decode(errors="replace")\n'
                '    def post_rpc(headers, body, expected_id, req_timeout=None):\n'
                '        if req_timeout is None:\n'
                '            rem = deadline - time.monotonic()\n'
                '            assert rem > 0, "exceeded 30s total HTTP startup+readiness deadline"\n'
                '            req_timeout = rem\n'
                '        req = urllib.request.Request(info["url"], data=body, headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream", **headers})\n'
                '        try:\n'
                '            with urllib.request.urlopen(req, timeout=req_timeout) as r:\n'
                '                hdrs = {k.lower(): v for k, v in r.headers.items()}\n'
                '                ctype = hdrs.get("content-type", "").split(";", 1)[0].strip().lower()\n'
                '                if ctype == "text/event-stream":\n'
                '                    return r.status, hdrs, _read_sse_stream(r, expected_id, req_timeout)\n'
                '                raw = r.read().decode("utf-8", errors="replace")\n'
                '                if ctype == "application/json" or (not ctype and raw.lstrip().startswith("{")):\n'
                '                    msg = _validate_msg(_strict_loads(raw), expected_id)\n'
                '                    assert msg is not None, f"expected JSON-RPC response for id {expected_id}"\n'
                '                    completed_ids.add((type(expected_id), expected_id))\n'
                '                    return r.status, hdrs, msg\n'
                '                raise AssertionError(f"unsupported Content-Type {ctype!r}")\n'
                '        except urllib.error.HTTPError as e:\n'
                '            hdrs = {k.lower(): v for k, v in e.headers.items()} if e.headers else {}\n'
                '            return e.code, hdrs, e.read().decode(errors="replace")\n'
                '    def post_notification(headers, body, req_timeout=15.0):\n'
                '        req = urllib.request.Request(info["url"], data=body, headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream", **headers})\n'
                '        try:\n'
                '            with urllib.request.urlopen(req, timeout=req_timeout) as r:\n'
                '                hdrs = {k.lower(): v for k, v in r.headers.items()}\n'
                '                assert r.status in (200, 202, 204), f"expected 2xx for notification, got {r.status}"\n'
                '                ctype = hdrs.get("content-type", "").split(";", 1)[0].strip().lower()\n'
                '                if r.status == 204:\n'
                '                    return r.status, hdrs\n'
                '                if ctype == "text/event-stream":\n'
                '                    _read_sse_stream(r, None, req_timeout)\n'
                '                    return r.status, hdrs\n'
                '                raw = r.read().decode("utf-8", errors="replace").strip()\n'
                '                if not raw:\n'
                '                    return r.status, hdrs\n'
                '                parsed = _strict_loads(raw)\n'
                '                if isinstance(parsed, list):\n'
                '                    for item in parsed:\n'
                '                        _validate_msg(item, None)\n'
                '                else:\n'
                '                    _validate_msg(parsed, None)\n'
                '                return r.status, hdrs\n'
                '        except urllib.error.HTTPError as e:\n'
                '            raise AssertionError(f"notification rejected with HTTP {e.code}: {e.read().decode(errors=\'replace\')[:200]}")\n'
                '    st_none, _, _ = post_raw({}, init_body)\n'
                '    st_bad, _, _ = post_raw({"Authorization": "Bearer wrong-token-0000"}, init_body)\n'
                '    assert st_none in (401, 403), f"expected 401/403 without token, got {st_none}"\n'
                '    assert st_bad in (401, 403), f"expected 401/403 with wrong token, got {st_bad}"\n'
                '    auth_h = {"Authorization": f"Bearer {info[\'token\']}"}\n'
                '    st_ok, init_hdrs, init_obj = post_rpc(auth_h, init_body, expected_id=1)\n'
                '    assert st_ok == 200, f"expected 200 with valid token, got {st_ok}"\n'
                '    assert time.monotonic() <= deadline, "HTTP response exceeded 30s readiness deadline"\n'
                '    sid = init_hdrs.get("mcp-session-id", "").strip()\n'
                '    assert sid, f"missing Mcp-Session-Id response header: {sorted(init_hdrs)}"\n'
                '    # Verify missing session header is rejected on subsequent session calls\n'
                '    list_body = json.dumps({"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}).encode()\n'
                '    st_nosid, _, _ = post_raw(auth_h, list_body, req_timeout=15.0)\n'
                '    assert st_nosid in (400, 404), f"expected 400/404 without Mcp-Session-Id, got {st_nosid}"\n'
                '    sess_h = {**auth_h, "Mcp-Session-Id": sid}\n'
                '    notif_body = json.dumps({"jsonrpc":"2.0","method":"notifications/initialized"}).encode()\n'
                '    post_notification(sess_h, notif_body, req_timeout=15.0)\n'
                '    st_list, _, tools_obj = post_rpc(sess_h, list_body, expected_id=2, req_timeout=15.0)\n'
                '    assert st_list == 200, f"expected 200 for tools/list, got {st_list}"\n'
                '    box_body = json.dumps({"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"solid.box","params":{"length":20,"width":30,"height":40}}}}).encode()\n'
                '    st_box, _, box_obj = post_rpc(sess_h, box_body, expected_id=3, req_timeout=30.0)\n'
                '    assert st_box == 200, f"expected 200 for solid.box, got {st_box}"\n'
                '    meas_body = json.dumps({"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"measure","arguments":{}}}).encode()\n'
                '    st_meas, _, meas_obj = post_rpc(sess_h, meas_body, expected_id=4, req_timeout=30.0)\n'
                '    assert st_meas == 200, f"expected 200 for measure, got {st_meas}"\n'
                '    assert "result" in init_obj and "result" in tools_obj and "result" in box_obj and "result" in meas_obj\n'
                '    assert isinstance(tools_obj["result"].get("tools"), list) and len(tools_obj["result"]["tools"]) > 0\n'
                '    out = {\n'
                '        "unauth_rejected": True,\n'
                '        "bad_token_rejected": True,\n'
                '        "missing_session_rejected": True,\n'
                '        "init": init_obj,\n'
                '        "tools_list": tools_obj,\n'
                '        "box": box_obj,\n'
                '        "measure": meas_obj,\n'
                '    }\n'
                '    out_p.write_text(json.dumps(out, sort_keys=True), encoding="utf-8")\n'
                'finally:\n'
                '    proc.terminate()\n'
                '    try:\n'
                '        proc.wait(timeout=5)\n'
                '    except subprocess.TimeoutExpired:\n'
                '        proc.kill()\n'
                'PY\n'
            ),
            "outputs": ["http_reply.json"],
            "expect_rc": 0,
        },
    )
    bump("mcp_sdk_plugins")

    write_case(
        out_dir,
        "mcp_sdk_plugins",
        "plugin_wasm_check_test_precompile",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                '"$CLI" plugin check "{ASSETS_DIR}/plugins/hello-box" --json > "$WORK_DIR/check.json"\n'
                '"$CLI" plugin test "{ASSETS_DIR}/plugins/hello-box" --json --require-cases > "$WORK_DIR/test.json"\n'
                'python3 - "$WORK_DIR" "{ASSETS_DIR}/plugins/hello-box" "$CLI" <<\'PY\'\n'
                'import hashlib, json, os, pathlib, shutil, subprocess, sys\n'
                'wd, src_plug, cli = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]\n'
                'def snap(root):\n'
                '    out = {}\n'
                '    if not root.exists():\n'
                '        return out\n'
                '    for p in sorted(root.rglob("*")):\n'
                '        if p.is_file() and not p.is_symlink():\n'
                '            b = p.read_bytes()\n'
                '            out[str(p.relative_to(root))] = (len(b), hashlib.sha256(b).hexdigest())\n'
                '    return out\n'
                'def chmod_tree(root, file_mode, dir_mode):\n'
                '    for dp, _ds, fs in os.walk(root, topdown=False):\n'
                '        for fn in fs:\n'
                '            os.chmod(os.path.join(dp, fn), file_mode)\n'
                '        os.chmod(dp, dir_mode)\n'
                'def iso_env(root):\n'
                '    return {\n'
                '        **os.environ,\n'
                '        "HOME": str(root / "home"),\n'
                '        "XDG_CONFIG_HOME": str(root / "xdg_config"),\n'
                '        "XDG_DATA_HOME": str(root / "xdg_data"),\n'
                '        "XDG_CACHE_HOME": str(root / "xdg_cache"),\n'
                '    }\n'
                'cold_root = wd / "iso_cold"\n'
                'for sub in ("home", "xdg_config", "xdg_data", "xdg_cache"):\n'
                '    (cold_root / sub).mkdir(parents=True, exist_ok=True)\n'
                'pdir_rel = "xdg_data/solidcraft/plugins/hello-box"\n'
                'pdir_cold = cold_root / pdir_rel\n'
                'shutil.copytree(src_plug, pdir_cold)\n'
                'orig_plug_snap = snap(pdir_cold)\n'
                'orig_plug_full_rels = {f"{pdir_rel}/{r}" for r in orig_plug_snap}\n'
                'src_hashes = {h for _sz, h in orig_plug_snap.values()}\n'
                'cold_env = iso_env(cold_root)\n'
                '# Run baseline plugin check first so ordinary startup/config/log files are excluded from cache discovery\n'
                'subprocess.run([cli, "plugin", "check", str(pdir_cold), "--json"], env=cold_env, capture_output=True, text=True, check=True)\n'
                'before = snap(cold_root)\n'
                'p_cold = subprocess.run([cli, "plugin", "precompile", "hello-box"], env=cold_env, capture_output=True, text=True, check=False)\n'
                'if p_cold.returncode != 0:\n'
                '    raise SystemExit(f"cold plugin precompile failed rc={p_cold.returncode}: {p_cold.stderr}")\n'
                '(wd / "precompile.txt").write_text(p_cold.stdout, encoding="utf-8")\n'
                'after = snap(cold_root)\n'
                'new_cache_rels = [\n'
                '    rel for rel, (sz, h) in after.items()\n'
                '    if sz > 0 and before.get(rel) != (sz, h) and h not in src_hashes\n'
                '    and rel not in orig_plug_full_rels and not rel.lower().endswith(".log")\n'
                ']\n'
                'assert new_cache_rels, f"plugin precompile wrote no persistent cache artifact across HOME/XDG roots under {cold_root}"\n'
                '# Clone isolated roots as read-only and verify BOTH warm precompile hit AND fresh-process plugin test\n'
                'ro_root = wd / "iso_ro"\n'
                'shutil.copytree(cold_root, ro_root)\n'
                'chmod_tree(ro_root, 0o444, 0o555)\n'
                'ro_env = iso_env(ro_root)\n'
                'try:\n'
                '    p_warm = subprocess.run([cli, "plugin", "precompile", "hello-box"], env=ro_env, capture_output=True, text=True, check=False)\n'
                '    if p_warm.returncode != 0:\n'
                '        raise SystemExit(f"warm read-only plugin precompile failed rc={p_warm.returncode}: {p_warm.stderr}")\n'
                '    (wd / "precompile_warm.txt").write_text(p_warm.stdout, encoding="utf-8")\n'
                '    assert p_warm.stdout.strip() != p_cold.stdout.strip(), f"warm precompile did not distinguish cache hit: {p_warm.stdout!r}"\n'
                '    p_reuse = subprocess.run([cli, "plugin", "test", str(ro_root / pdir_rel), "--json", "--require-cases"], env=ro_env, capture_output=True, text=True, check=False)\n'
                '    if p_reuse.returncode != 0:\n'
                '        raise SystemExit(f"fresh-process plugin test with read-only cache failed rc={p_reuse.returncode}: {p_reuse.stderr}")\n'
                '    (wd / "test_after_precompile.json").write_text(p_reuse.stdout, encoding="utf-8")\n'
                'finally:\n'
                '    chmod_tree(ro_root, 0o644, 0o755)\n'
                '# Controlled perturbation probe across discovered artifacts regardless of storage root\n'
                'corrupt_test_root = wd / "iso_corrupt_test"\n'
                'corrupt_pre_root = wd / "iso_corrupt_pre"\n'
                'shutil.copytree(cold_root, corrupt_test_root)\n'
                'shutil.copytree(cold_root, corrupt_pre_root)\n'
                'corrupt_payload = b"\\x00INVALID_PRECOMPILED_CACHE_ARTIFACT\\xff" * 64\n'
                'for croot in (corrupt_test_root, corrupt_pre_root):\n'
                '    for rel in new_cache_rels:\n'
                '        (croot / rel).write_bytes(corrupt_payload)\n'
                'before_ct = snap(corrupt_test_root)\n'
                'p_ct = subprocess.run([cli, "plugin", "test", str(corrupt_test_root / pdir_rel), "--json", "--require-cases"], env=iso_env(corrupt_test_root), capture_output=True, text=True, check=False)\n'
                'after_ct = snap(corrupt_test_root)\n'
                'test_observed_corrupt = (p_ct.returncode != 0) or any(after_ct.get(rel) != before_ct.get(rel) for rel in new_cache_rels)\n'
                'before_cp = snap(corrupt_pre_root)\n'
                'p_cp = subprocess.run([cli, "plugin", "precompile", "hello-box"], env=iso_env(corrupt_pre_root), capture_output=True, text=True, check=False)\n'
                'after_cp = snap(corrupt_pre_root)\n'
                'pre_observed_corrupt = (p_cp.returncode != 0) or (p_cp.stdout.strip() != p_warm.stdout.strip()) or any(after_cp.get(rel) != before_cp.get(rel) for rel in new_cache_rels)\n'
                'assert test_observed_corrupt or pre_observed_corrupt, "corrupted cache artifacts were ignored by both plugin test and plugin precompile"\n'
                '(wd / "precompile_verify.json").write_text(json.dumps({"cache_written": True, "warm_hit_readonly": True, "corruption_detected": True}, sort_keys=True) + "\\n", encoding="utf-8")\n'
                'PY\n'
            ),
            "outputs": ["check.json", "test.json", "precompile.txt", "precompile_warm.txt", "precompile_verify.json", "test_after_precompile.json"],
            "expect_rc": 0,
        },
    )
    bump("mcp_sdk_plugins")

    # Coverage plugin-runtime: stateful MCP session driving `plugin.inspect` + `plugin.run` approval
    # enforcement (missing approval, stale approval, denied-capability manifest, then approved execution)
    # and verifying `measure` after each step so refusals provably leave live design geometry unchanged.
    write_case(
        out_dir,
        "mcp_sdk_plugins",
        "plugin_runtime_approval_and_execution",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                'python3 - "$CLI" "{ASSETS_DIR}/plugins/hello-box" "$WORK_DIR" <<\'PY\'\n'
                'import json, pathlib, select, shutil, subprocess, sys, time\n'
                + _STRICT_STDIO_MCP_PY
                + 'cli, src_plug, wd = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])\n'
                'ok_dir = wd / "ok" / "hello-box"\n'
                'denied_dir = wd / "denied" / "hello-box"\n'
                'shutil.copytree(src_plug, ok_dir)\n'
                'shutil.copytree(src_plug, denied_dir)\n'
                'mf = json.loads((denied_dir / "plugin.json").read_text(encoding="utf-8"))\n'
                'mf["runtime"]["commands"] = []\n'
                '(denied_dir / "plugin.json").write_text(json.dumps(mf), encoding="utf-8")\n'
                'proc = subprocess.Popen(\n'
                '    [cli, "mcp", "--headless", "--allow-path", str(wd)],\n'
                '    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,\n'
                ')\n'
                'sess = StrictMcpStdio(proc)\n'
                'req_id = [0]\n'
                'def rpc(method, params, notify=False):\n'
                '    if notify:\n'
                '        return sess.send_and_wait({"jsonrpc": "2.0", "method": method, "params": params})\n'
                '    req_id[0] += 1\n'
                '    return sess.send_and_wait({"jsonrpc": "2.0", "id": req_id[0], "method": method, "params": params})\n'
                'def tool(name, arguments):\n'
                '    resp = rpc("tools/call", {"name": name, "arguments": arguments})\n'
                '    if "error" in resp:\n'
                '        err_obj = resp["error"]\n'
                '        assert isinstance(err_obj, dict) and str(err_obj.get("message", "")).strip(), f"empty JSON-RPC error: {resp!r}"\n'
                '        return True, err_obj, resp\n'
                '    res = resp["result"]\n'
                '    assert isinstance(res, dict) and isinstance(res.get("content"), list) and len(res["content"]) >= 1, f"missing content: {resp!r}"\n'
                '    first = res["content"][0]\n'
                '    assert isinstance(first, dict) and isinstance(first.get("text"), str) and first["text"].strip(), f"empty text content: {resp!r}"\n'
                '    txt = first["text"]\n'
                '    is_err = bool(res.get("isError"))\n'
                '    try:\n'
                '        data = _strict_loads(txt) if txt.lstrip().startswith(("{", "[")) else txt\n'
                '    except (json.JSONDecodeError, ValueError):\n'
                '        data = txt\n'
                '    return is_err, data, resp\n'
                'init_resp = rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "plug", "version": "1"}})\n'
                'assert "result" in init_resp\n'
                'rpc("notifications/initialized", {}, notify=True)\n'
                'err_ins, ins, ins_resp = tool("call_command", {"id": "plugin.inspect", "params": {"path": str(ok_dir)}})\n'
                'assert not err_ins and isinstance(ins, dict) and isinstance(ins.get("approval"), str) and ins["approval"].strip(), f"plugin.inspect failed: {ins!r}"\n'
                'approval = ins["approval"]\n'
                'err_m0, m0, m0_resp = tool("measure", {})\n'
                'assert not err_m0 and isinstance(m0, dict)\n'
                'err_no, no_data, no_resp = tool("call_command", {"id": "plugin.run", "params": {"path": str(ok_dir), "entry": "make", "params": {}}})\n'
                'err_m1, m1, m1_resp = tool("measure", {})\n'
                'assert not err_m1 and isinstance(m1, dict)\n'
                'err_bad, bad_data, bad_resp = tool("call_command", {"id": "plugin.run", "params": {"path": str(ok_dir), "approval": "0" * len(approval), "entry": "make", "params": {}}})\n'
                'err_m2, m2, m2_resp = tool("measure", {})\n'
                'assert not err_m2 and isinstance(m2, dict)\n'
                'err_di, di, di_resp = tool("call_command", {"id": "plugin.inspect", "params": {"path": str(denied_dir)}})\n'
                'assert not err_di and isinstance(di, dict) and isinstance(di.get("approval"), str) and di["approval"].strip(), f"denied inspect failed: {di!r}"\n'
                'assert di["approval"] != approval, "denied manifest must produce distinct approval digest"\n'
                'err_den, den_data, den_resp = tool("call_command", {"id": "plugin.run", "params": {"path": str(denied_dir), "approval": di["approval"], "entry": "make", "params": {}}})\n'
                'err_m3, m3, m3_resp = tool("measure", {})\n'
                'assert not err_m3 and isinstance(m3, dict)\n'
                'err_ok, run_ok, ok_resp = tool("call_command", {"id": "plugin.run", "params": {"path": str(ok_dir), "approval": approval, "entry": "make", "params": {}}})\n'
                'assert not err_ok and run_ok, f"approved plugin.run failed or empty: {run_ok!r}"\n'
                'err_m4, m4, m4_resp = tool("measure", {})\n'
                'assert not err_m4 and isinstance(m4, dict)\n'
                'err_g, grants, grants_resp = tool("call_command", {"id": "plugin.grants", "params": {}})\n'
                'assert not err_g\n'
                'sess.finish(timeout=30.0)\n'
                'assert m0["body_count"] == 0 and m1["body_count"] == 0 and m2["body_count"] == 0 and m3["body_count"] == 0\n'
                'assert err_no and err_bad and err_den\n'
                'assert m4["body_count"] == 1\n'
                'summary = {\n'
                '    "inspect_ok": ins_resp,\n'
                '    "inspect_denied": di_resp,\n'
                '    "run_missing_approval": no_resp,\n'
                '    "run_stale_approval": bad_resp,\n'
                '    "run_denied_capability": den_resp,\n'
                '    "run_approved": ok_resp,\n'
                '    "measures": [m0_resp, m1_resp, m2_resp, m3_resp, m4_resp],\n'
                '    "grants": grants_resp,\n'
                '}\n'
                '(wd / "plugin_runtime.json").write_text(json.dumps(summary, sort_keys=True, indent=2), encoding="utf-8")\n'
                'PY\n'
            ),
            "outputs": ["plugin_runtime.json"],
            "expect_rc": 0,
        },
    )
    bump("mcp_sdk_plugins")

    write_case(
        out_dir,
        "mcp_sdk_plugins",
        "python_sdk_workflow",
        {
            "kind": "shell",
            "script": (
                'set -euo pipefail\n'
                'cd "$WORK_DIR"\n'
                'export SOLIDCRAFT_CLI="$CLI"\n'
                'export PYTHONPATH="/opt/pylib:${PYTHONPATH:-}"\n'
                'python3 - "$WORK_DIR/sdk_out.json" "$WORK_DIR/sdk_part.step" <<\'PY\'\n'
                'import json, sys, solidcraft as sc\n'
                'with sc.session() as s:\n'
                '    s.call("parameters.add", name="L", expression="50 mm")\n'
                '    s.call("solid.box", length="L", width=30, height=20)\n'
                '    m1 = s.measure()\n'
                '    s.call("parameters.change", name="L", expression="75 mm")\n'
                '    m2 = s.measure()\n'
                '    s.call("file.export", path=sys.argv[2])\n'
                '    open(sys.argv[1], "w").write(json.dumps({"m1": m1, "m2": m2}, sort_keys=True))\n'
                'PY\n'
            ),
            "outputs": ["sdk_out.json", "sdk_part.step"],
            "expect_rc": 0,
        },
    )
    bump("mcp_sdk_plugins")

    for pdir in sorted(glob.glob(str(src_root / "docs/plugin-examples/*"))):
        if not os.path.isdir(pdir):
            continue
        pname = os.path.basename(pdir)
        write_case(
            out_dir,
            "mcp_sdk_plugins",
            f"plugin_check_{pname}",
            {
                "kind": "cli",
                "args": ["plugin", "check", pdir, "--json"],
                "outputs": ["stdout.txt"],
                "allow_nonzero": True,
            },
        )
        bump("mcp_sdk_plugins")

    # --- Family: gui_desktop (4 independent GUI + live --control bridge sessions) ---
    # Shared readiness helper: poll the live --control bridge with read-only inspect_design until the
    # editor responds (and, when require_body=1, reports a loaded body), then wait for a non-splash
    # rendered viewport (size >= 25 KiB and > 64 distinct colors) that stabilizes across 2 captures.
    _WAIT_GUI_BRIDGE_SH = (
        'wait_bridge_ready() {\n'
        '  local port="$1" req_body="${2:-0}"\n'
        '  python3 - "$CLI" "$port" "$req_body" <<\'PY_READY\'\n'
        'import json, os, select, subprocess, sys, time\n'
        + _STRICT_STDIO_MCP_PY
        + 'cli, port, req_body = sys.argv[1], sys.argv[2], int(sys.argv[3])\n'
        'deadline = time.monotonic() + 30.0\n'
        'last_err = ""\n'
        'while time.monotonic() < deadline:\n'
        '    proc = subprocess.Popen(\n'
        '        [cli, "mcp", "--connect", f"127.0.0.1:{port}", "--allow-path", os.environ["WORK_DIR"]],\n'
        '        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,\n'
        '    )\n'
        '    try:\n'
        '        sess = StrictMcpStdio(proc)\n'
        '        r1 = sess.send_and_wait({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"ready","version":"1"}}}, timeout=5.0)\n'
        '        sess.send_and_wait({"jsonrpc":"2.0","method":"notifications/initialized"}, timeout=5.0)\n'
        '        r2 = sess.send_and_wait({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"inspect_design","arguments":{}}}, timeout=5.0)\n'
        '        sess.finish(timeout=5.0)\n'
        '        if isinstance(r1, dict) and isinstance(r2, dict) and "result" in r2 and not r2["result"].get("isError"):\n'
        '            txt = json.dumps(r2["result"])\n'
        '            if not req_body:\n'
        '                sys.exit(0)\n'
        '            # Check parsed JSON inside MCP text payload for at least one loaded body\n'
        '            bodies_ok = False\n'
        '            for item in r2["result"].get("content", []):\n'
        '                if isinstance(item, dict) and isinstance(item.get("text"), str):\n'
        '                    try:\n'
        '                        d = json.loads(item["text"])\n'
        '                        if isinstance(d, dict) and (len(d.get("bodies") or []) >= 1 or int(d.get("body_count") or 0) >= 1):\n'
        '                            bodies_ok = True\n'
        '                    except Exception:\n'
        '                        pass\n'
        '            if bodies_ok:\n'
        '                sys.exit(0)\n'
        '            last_err = f"no bodies yet: {txt[:200]}"\n'
        '        else:\n'
        '            last_err = f"unexpected reply: {r2!r}"\n'
        '    except Exception as exc:\n'
        '        last_err = str(exc)\n'
        '        try:\n'
        '            proc.kill()\n'
        '            proc.wait(timeout=2)\n'
        '        except Exception:\n'
        '            pass\n'
        '    time.sleep(0.4)\n'
        'sys.stderr.write(f"bridge readiness timeout on port {port}: {last_err}\\n")\n'
        'sys.exit(1)\n'
        'PY_READY\n'
        '}\n'
        'capture_stable_editor() {\n'
        '  local out_png="$1" min_bytes="${2:-25000}" min_colors="${3:-64}"\n'
        '  local prev_sum="" cur_sum="" sz=0 ncolors=0 ok=0\n'
        '  for i in $(seq 1 25); do\n'
        '    import -window root "$out_png"\n'
        '    sz=$(stat -c %s "$out_png" 2>/dev/null || echo 0)\n'
        '    ncolors=$(identify -format "%k" "$out_png" 2>/dev/null || echo 0)\n'
        '    cur_sum=$(sha256sum "$out_png" | awk "{print \\$1}")\n'
        '    if [ "$sz" -ge "$min_bytes" ] && [ "$ncolors" -ge "$min_colors" ]; then\n'
        '      if [ -n "$prev_sum" ] && [ "$cur_sum" = "$prev_sum" ]; then\n'
        '        ok=1\n'
        '        break\n'
        '      fi\n'
        '      prev_sum="$cur_sum"\n'
        '    else\n'
        '      prev_sum=""\n'
        '    fi\n'
        '    sleep 0.5\n'
        '  done\n'
        '  if [ "$ok" -ne 1 ]; then\n'
        '    echo "editor viewport did not reach stable non-splash state (sz=$sz colors=$ncolors)" >&2\n'
        '    exit 1\n'
        '  fi\n'
        '}\n'
    )

    write_case(
        out_dir,
        "gui_desktop",
        "gui_sample_control_and_search",
        {
            "kind": "gui",
            "script": (
                'set -euo pipefail\n'
                + _FIND_WID_SH
                + _WAIT_GUI_BRIDGE_SH
                + 'PORT=$((24000 + ($$ % 15000)))\n'
                'LP_NUM_THREADS=1 "$GUI_BIN" --sample --control "$PORT" --new-instance >"$WORK_DIR/gui.out" 2>"$WORK_DIR/gui.err" &\n'
                'GPID=$!\n'
                'trap "kill $GPID 2>/dev/null || true; wait $GPID 2>/dev/null || true" EXIT\n'
                'WID=""\n'
                'for i in $(seq 1 60); do\n'
                '  WID=$(find_wid "$GPID")\n'
                '  [ -n "$WID" ] && break\n'
                '  kill -0 "$GPID" 2>/dev/null || break\n'
                '  sleep 0.5\n'
                'done\n'
                'if [ -z "$WID" ]; then\n'
                '  cat "$WORK_DIR/gui.out" "$WORK_DIR/gui.err" >&2 || true\n'
                '  exit 1\n'
                'fi\n'
                'xdotool mousemove 2 2 || true\n'
                'xdotool windowmove "$WID" 0 0 || true\n'
                'xdotool windowsize "$WID" 1280 800 || true\n'
                'wait_bridge_ready "$PORT" 1\n'
                'xdotool mousemove 2 2 || true\n'
                'capture_stable_editor "$WORK_DIR/shot_initial.png" 25000 64\n'
                'python3 - "$CLI" "$PORT" "$WORK_DIR/bridge_replies.json" <<\'PY\'\n'
                'import json, os, select, subprocess, sys, time\n'
                + _STRICT_STDIO_MCP_PY
                + 'cli, port, outp = sys.argv[1], sys.argv[2], sys.argv[3]\n'
                'msgs = [\n'
                '    {"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"gui","version":"1"}}},\n'
                '    {"jsonrpc":"2.0","method":"notifications/initialized"},\n'
                '    {"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"inspect_design","arguments":{}}},\n'
                '    {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"view.apply","params":{"view":"front"}}}},\n'
                '    {"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"view.apply","params":{"view":"iso"}}}},\n'
                '    {"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"view.list","params":{}}}},\n'
                '    {"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"panel.list","params":{}}}},\n'
                '    {"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"tab.view.list","params":{}}}},\n'
                '    {"jsonrpc":"2.0","id":8,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"browser.opacity","params":{"bodies":["Plate"],"percent":75}}}},\n'
                '    {"jsonrpc":"2.0","id":9,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"browser.visibility","params":{"items":["Plate"],"visible":False}}}},\n'
                '    {"jsonrpc":"2.0","id":10,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"browser.show_all","params":{}}}},\n'
                ']\n'
                'proc = subprocess.Popen([cli, "mcp", "--connect", f"127.0.0.1:{port}", "--allow-path", os.environ["WORK_DIR"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)\n'
                'sess = StrictMcpStdio(proc)\n'
                'replies = [r for m in msgs if (r := sess.send_and_wait(m)) is not None]\n'
                'sess.finish(timeout=30.0)\n'
                'open(outp, "w").write(json.dumps(replies, sort_keys=True, indent=2))\n'
                'assert len(replies) == 10, f"expected 10 bridge replies, got {len(replies)}"\n'
                'PY\n'
                'xdotool windowfocus "$WID" || true\n'
                'xdotool key s || true\n'
                'sleep 1\n'
                'import -window root "$WORK_DIR/shot_search.png"\n'
                'xdotool key Escape || true; sleep 0.2\n'
                'xdotool windowfocus "$WID" key ctrl+q || true\n'
                'for i in $(seq 1 20); do kill -0 "$GPID" 2>/dev/null || break; sleep 0.25; done\n'
            ),
            "outputs": ["shot_initial.png", "shot_search.png", "bridge_replies.json"],
            "expect_rc": 0,
        },
    )
    bump("gui_desktop")

    _write_heldout_case(
        "gui_desktop",
        "gui_open_sc_and_parametric_edit",
        HELDOUT_MOUNTING_BLOCK,
        {
            "kind": "gui",
            "script": (
                'set -euo pipefail\n'
                + _FIND_WID_SH
                + _WAIT_GUI_BRIDGE_SH
                + '"$CLI" run "$CASE_DIR/part.json" --save "$WORK_DIR/mount.sc"\n'
                'PORT=$((25000 + ($$ % 14000)))\n'
                'LP_NUM_THREADS=1 "$GUI_BIN" "$WORK_DIR/mount.sc" --control "$PORT" --new-instance >"$WORK_DIR/gui.out" 2>"$WORK_DIR/gui.err" &\n'
                'GPID=$!\n'
                'trap "kill $GPID 2>/dev/null || true; wait $GPID 2>/dev/null || true" EXIT\n'
                'WID=""\n'
                'for i in $(seq 1 60); do\n'
                '  WID=$(find_wid "$GPID")\n'
                '  [ -n "$WID" ] && break\n'
                '  kill -0 "$GPID" 2>/dev/null || break\n'
                '  sleep 0.5\n'
                'done\n'
                'if [ -z "$WID" ]; then\n'
                '  cat "$WORK_DIR/gui.out" "$WORK_DIR/gui.err" >&2 || true\n'
                '  exit 1\n'
                'fi\n'
                'xdotool windowmove "$WID" 0 0 || true\n'
                'xdotool windowsize "$WID" 1280 800 || true\n'
                'wait_bridge_ready "$PORT" 1\n'
                'python3 - "$CLI" "$PORT" "$WORK_DIR/param_bridge.json" <<\'PY\'\n'
                'import json, os, select, subprocess, sys, time\n'
                + _STRICT_STDIO_MCP_PY
                + 'cli, port, outp = sys.argv[1], sys.argv[2], sys.argv[3]\n'
                'msgs = [\n'
                '    {"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"gui","version":"1"}}},\n'
                '    {"jsonrpc":"2.0","method":"notifications/initialized"},\n'
                '    {"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"measure","arguments":{}}},\n'
                '    {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"parameters.change","params":{"name":"base_l","expression":"120 mm"}}}},\n'
                '    {"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"measure","arguments":{}}},\n'
                '    {"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"view.apply","params":{"view":"iso"}}}},\n'
                ']\n'
                'proc = subprocess.Popen([cli, "mcp", "--connect", f"127.0.0.1:{port}", "--allow-path", os.environ["WORK_DIR"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)\n'
                'sess = StrictMcpStdio(proc)\n'
                'replies = [r for m in msgs if (r := sess.send_and_wait(m)) is not None]\n'
                'sess.finish(timeout=30.0)\n'
                'open(outp, "w").write(json.dumps(replies, sort_keys=True, indent=2))\n'
                'assert len(replies) == 5, f"expected 5 bridge replies, got {len(replies)}"\n'
                'PY\n'
                'capture_stable_editor "$WORK_DIR/shot_updated.png" 25000 64\n'
                'xdotool windowfocus "$WID" key ctrl+q || true\n'
                'for i in $(seq 1 20); do kill -0 "$GPID" 2>/dev/null || break; sleep 0.25; done\n'
            ),
            "outputs": ["param_bridge.json", "shot_updated.png"],
            "expect_rc": 0,
        },
    )

    write_case(
        out_dir,
        "gui_desktop",
        "gui_live_build_and_camera_views",
        {
            "kind": "gui",
            "script": (
                'set -euo pipefail\n'
                + _FIND_WID_SH
                + _WAIT_GUI_BRIDGE_SH
                + 'PORT=$((26000 + ($$ % 13000)))\n'
                'LP_NUM_THREADS=1 "$GUI_BIN" --control "$PORT" --new-instance >"$WORK_DIR/gui.out" 2>"$WORK_DIR/gui.err" &\n'
                'GPID=$!\n'
                'trap "kill $GPID 2>/dev/null || true; wait $GPID 2>/dev/null || true" EXIT\n'
                'WID=""\n'
                'for i in $(seq 1 60); do\n'
                '  WID=$(find_wid "$GPID")\n'
                '  [ -n "$WID" ] && break\n'
                '  kill -0 "$GPID" 2>/dev/null || break\n'
                '  sleep 0.5\n'
                'done\n'
                'if [ -z "$WID" ]; then\n'
                '  cat "$WORK_DIR/gui.out" "$WORK_DIR/gui.err" >&2 || true\n'
                '  exit 1\n'
                'fi\n'
                'xdotool windowmove "$WID" 0 0 || true\n'
                'xdotool windowsize "$WID" 1280 800 || true\n'
                'wait_bridge_ready "$PORT" 0\n'
                'python3 - "$CLI" "$PORT" "$WORK_DIR/build_bridge.json" "$WORK_DIR/gui_built.step" <<\'PY\'\n'
                'import json, os, select, subprocess, sys, time\n'
                + _STRICT_STDIO_MCP_PY
                + 'cli, port, outp, stepp = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]\n'
                'msgs = [\n'
                '    {"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"gui","version":"1"}}},\n'
                '    {"jsonrpc":"2.0","method":"notifications/initialized"},\n'
                '    {"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"solid.box","params":{"length":64,"width":42,"height":18}}}},\n'
                '    {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"solid.hole","params":{"position":[32,21,18],"direction":[0,0,-1],"diameter":12,"type":"simple"}}}},\n'
                '    {"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"file.export","params":{"path":stepp}}}},\n'
                '    {"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"view.apply","params":{"view":"top"}}}},\n'
                '    {"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"measure","arguments":{}}},\n'
                ']\n'
                'proc = subprocess.Popen([cli, "mcp", "--connect", f"127.0.0.1:{port}", "--allow-path", os.environ["WORK_DIR"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)\n'
                'sess = StrictMcpStdio(proc)\n'
                'replies = [r for m in msgs if (r := sess.send_and_wait(m)) is not None]\n'
                'sess.finish(timeout=30.0)\n'
                'open(outp, "w").write(json.dumps(replies, sort_keys=True, indent=2))\n'
                'assert len(replies) == 6, f"expected 6 bridge replies, got {len(replies)}"\n'
                'PY\n'
                'capture_stable_editor "$WORK_DIR/shot_top.png" 25000 64\n'
                'xdotool windowfocus "$WID" key ctrl+q || true\n'
                'for i in $(seq 1 20); do kill -0 "$GPID" 2>/dev/null || break; sleep 0.25; done\n'
            ),
            "outputs": ["build_bridge.json", "gui_built.step", "shot_top.png"],
            "expect_rc": 0,
        },
    )
    bump("gui_desktop")

    # Coverage F11: Open a second .sc file inside a live running desktop window (doc.open), verify
    # Browser/timeline/geometry replace the sample, edit parameter, save, and verify updated .sc.
    _write_heldout_case(
        "gui_desktop",
        "gui_live_doc_open_switch_and_save",
        HELDOUT_MOUNTING_BLOCK,
        {
            "kind": "gui",
            "script": (
                'set -euo pipefail\n'
                + _FIND_WID_SH
                + _WAIT_GUI_BRIDGE_SH
                + '"$CLI" run "$CASE_DIR/part.json" --save "$WORK_DIR/mount.sc"\n'
                'PORT=$((27000 + ($$ % 12000)))\n'
                'LP_NUM_THREADS=1 "$GUI_BIN" --sample --control "$PORT" --new-instance >"$WORK_DIR/gui.out" 2>"$WORK_DIR/gui.err" &\n'
                'GPID=$!\n'
                'trap "kill $GPID 2>/dev/null || true; wait $GPID 2>/dev/null || true" EXIT\n'
                'WID=""\n'
                'for i in $(seq 1 60); do\n'
                '  WID=$(find_wid "$GPID")\n'
                '  [ -n "$WID" ] && break\n'
                '  kill -0 "$GPID" 2>/dev/null || break\n'
                '  sleep 0.5\n'
                'done\n'
                'if [ -z "$WID" ]; then\n'
                '  cat "$WORK_DIR/gui.out" "$WORK_DIR/gui.err" >&2 || true\n'
                '  exit 1\n'
                'fi\n'
                'xdotool windowmove "$WID" 0 0 || true\n'
                'xdotool windowsize "$WID" 1280 800 || true\n'
                'wait_bridge_ready "$PORT" 1\n'
                'python3 - "$CLI" "$PORT" "$WORK_DIR/switch_bridge.json" "$WORK_DIR/mount.sc" "$WORK_DIR/mount_saved.sc" <<\'PY\'\n'
                'import json, os, select, subprocess, sys, time\n'
                + _STRICT_STDIO_MCP_PY
                + 'cli, port, outp, src_sc, dst_sc = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]\n'
                'msgs = [\n'
                '    {"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"gui","version":"1"}}},\n'
                '    {"jsonrpc":"2.0","method":"notifications/initialized"},\n'
                '    {"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"inspect_design","arguments":{}}},\n'
                '    {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"doc.open","params":{"path":src_sc}}}},\n'
                '    {"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"inspect_design","arguments":{}}},\n'
                '    {"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"parameters.change","params":{"name":"base_l","expression":"115 mm"}}}},\n'
                '    {"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"view.apply","params":{"view":"iso"}}}},\n'
                '    {"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"call_command","arguments":{"id":"file.save","params":{"path":dst_sc}}}},\n'
                '    {"jsonrpc":"2.0","id":8,"method":"tools/call","params":{"name":"measure","arguments":{}}},\n'
                ']\n'
                'proc = subprocess.Popen([cli, "mcp", "--connect", f"127.0.0.1:{port}", "--allow-path", os.environ["WORK_DIR"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)\n'
                'sess = StrictMcpStdio(proc)\n'
                'replies = [r for m in msgs if (r := sess.send_and_wait(m)) is not None]\n'
                'sess.finish(timeout=30.0)\n'
                'open(outp, "w").write(json.dumps(replies, sort_keys=True, indent=2))\n'
                'assert len(replies) == 8, f"expected 8 bridge replies, got {len(replies)}"\n'
                'assert "MountBlock" in json.dumps(replies[3]), f"reply 4 did not switch to MountBlock: {replies[3]}"\n'
                'PY\n'
                'capture_stable_editor "$WORK_DIR/shot_switched.png" 25000 64\n'
                'xdotool windowfocus "$WID" key ctrl+q || true\n'
                'for i in $(seq 1 20); do kill -0 "$GPID" 2>/dev/null || break; sleep 0.25; done\n'
            ),
            "outputs": ["switch_bridge.json", "mount_saved.sc", "shot_switched.png"],
            "expect_rc": 0,
        },
    )

    # --- Family: performance_calibrated (3 calibrated relative-runtime workloads) ---
    _write_heldout_case(
        "performance_calibrated",
        "perf_parametric_mounting_block",
        HELDOUT_MOUNTING_BLOCK,
        {
            "kind": "perf",
            "args": ["run", "{CASE_DIR}/part.json", "--out", "{WORK_DIR}/mount.step", "--json-out", "{WORK_DIR}/eval.json"],
            "outputs": ["mount.step", "eval.json"],
            "expect_rc": 0,
        },
    )

    perf_asm_steps = [
        {"command": "solid.box", "params": {"length": 140, "width": 90, "height": 14, "body_name": "Deck"}},
        {"command": "solid.cylinder", "params": {"radius": 6, "height": 22, "base": [20, 20, 14], "operation": "new", "body_name": "Post"}},
        {"command": "solid.pattern.rectangular", "params": {"bodies": ["Post"], "dir1": [1, 0, 0], "count1": 4, "spacing1": 30, "dir2": [0, 1, 0], "count2": 2, "spacing2": 50}},
        {"command": "solid.hole", "params": {"position": [70, 45, 14], "direction": [0, 0, -1], "diameter": 20, "type": "simple"}},
        {"command": "solid.fillet", "params": {"edges": [{"body": "Deck", "index": 0}], "radius": 4}},
        {"command": "inspect.measure", "params": {}},
    ]
    _write_heldout_case(
        "performance_calibrated",
        "perf_patterned_deck_and_fillet",
        perf_asm_steps,
        {
            "kind": "perf",
            "args": ["run", "{CASE_DIR}/part.json", "--out", "{WORK_DIR}/deck.stl", "--quality", "fine", "--json-out", "{WORK_DIR}/eval.json"],
            "outputs": ["deck.stl", "eval.json"],
            "expect_rc": 0,
        },
    )

    _write_heldout_case(
        "performance_calibrated",
        "perf_multi_format_export",
        HELDOUT_STUDIO_PART,
        {
            "kind": "perf",
            "args": [
                "run", "{CASE_DIR}/part.json",
                "--save", "{WORK_DIR}/part.sc",
                "--out", "{WORK_DIR}/part.step",
                "--out", "{WORK_DIR}/part.stl",
                "--out", "{WORK_DIR}/part.3mf",
                "--out", "{WORK_DIR}/part.glb",
                "--json-out", "{WORK_DIR}/eval.json",
            ],
            "outputs": ["part.sc", "part.step", "part.stl", "part.3mf", "part.glb", "eval.json"],
            "expect_rc": 0,
        },
    )

    write_case(
        out_dir,
        "performance_calibrated",
        "perf_large_assembly",
        {
            "kind": "perf",
            "args": [
                "run",
                str(src_root / "examples/perf/large-assembly.json"),
                "--quiet",
                "--json-out",
                "{WORK_DIR}/eval.json",
            ],
            "outputs": ["eval.json"],
            "expect_rc": 0,
        },
    )
    bump("performance_calibrated")

    return counts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src_root", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--synth-only", action="store_true")
    args = ap.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    up_counts = {} if args.synth_only else add_upstream_cases(args.src_root, args.out_dir)
    syn_counts = add_synthetic_cases(args.src_root, args.out_dir)
    all_counts = {**up_counts, **syn_counts}
    total = sum(all_counts.values())
    manifest = {"total": total, "families": all_counts}
    (args.out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Generated {total} cases across {len(all_counts)} families:")
    for fam, cnt in sorted(all_counts.items()):
        print(f"  {fam:34s} {cnt:4d}")


if __name__ == "__main__":
    main()
