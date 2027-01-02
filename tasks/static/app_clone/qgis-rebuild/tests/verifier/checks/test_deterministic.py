"""Deterministic GIS verification stage: executes all CLI/headless cases across isolated
worker UIDs with physical RSS + timeout caps and validates geospatial outputs semantically."""

from __future__ import annotations

import json
import math
import os
import queue
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from .. import compare as C
from ..contracts import CaseSpec, CheckResult, EvaluationError, VerificationContext
from ..limits import (
    chown_tree,
    clean_user_temp,
    kill_user,
    run_isolated_command,
)


def _expand_tokens(items: tuple[str, ...], mapping: dict[str, str]) -> list[str]:
    out: list[str] = []
    for item in items:
        val = item
        for k, v in mapping.items():
            val = val.replace(k, v)
        out.append(val)
    return out


def _looks_like_json_container(text: str) -> bool:
    s = text.strip()
    if not s or s[0] not in "{[":
        return False
    try:
        parsed = json.loads(s)
    except Exception:
        return False
    return isinstance(parsed, (dict, list))


def _is_normal_nonzero_exit(exit_code: int | None) -> bool:
    """True only for normal non-zero exit statuses (1..125), rejecting signal termination."""
    return exit_code is not None and 1 <= exit_code <= 125


def _evaluate_check(
    check: dict[str, Any],
    *,
    run_dir: Path,
    expected_dir: Path,
    stdout: bytes,
    stderr: bytes,
    exit_code: int | None,
) -> tuple[bool, str]:
    ctype = check["type"]
    if ctype == "exit_code":
        exp = int(check["expected"])
        ok = exit_code == exp
        return ok, f"exit={exit_code} (expected {exp})"

    if ctype == "exit_nonzero":
        ok = _is_normal_nonzero_exit(exit_code)
        return ok, f"exit={exit_code} (expected normal non-zero exit 1..125)"

    if ctype == "file_absent":
        sub_p = run_dir / check["path"]
        exists = sub_p.exists() or sub_p.is_symlink()
        return (not exists), ("absent" if not exists else f"unexpected output file created: {check['path']}")

    if ctype == "stdout_contains":
        text = stdout.decode("utf-8", "replace")
        if check.get("not_json") and _looks_like_json_container(text):
            return False, "stdout must be plain text, not a JSON payload"
        min_lines = check.get("min_lines")
        if min_lines is not None and len([ln for ln in text.splitlines() if ln.strip()]) < int(min_lines):
            return (
                False,
                f"stdout has too few non-empty lines ({len([ln for ln in text.splitlines() if ln.strip()])} < {int(min_lines)})",
            )
        forb_pat = check.get("forbidden_regex")
        if forb_pat and re.search(str(forb_pat), text, re.MULTILINE | re.IGNORECASE):
            return False, f"stdout matched forbidden pattern /{forb_pat}/"
        missing = [tok for tok in check.get("tokens", ()) if tok not in text]
        if missing:
            return False, f"stdout missing tokens: {missing}"
        for req_rx in check.get("required_regexes", ()):
            if not re.search(str(req_rx), text, re.MULTILINE | re.IGNORECASE):
                return False, f"stdout did not match required pattern /{req_rx}/"
        cmd_descs = check.get("required_command_descriptions")
        if isinstance(cmd_descs, dict):
            raw_lines = text.splitlines()
            found_descs: dict[str, str] = {}
            all_keys = list(cmd_descs.keys())
            key_prefix_rxs = [
                re.compile(rf"^\s*{re.escape(k)}(?:$|[\s,:]|\s+or\s+-\w)", re.IGNORECASE)
                for k in all_keys
            ]
            for cmd_tok, kw_list in cmd_descs.items():
                pat_cmd = re.compile(
                    rf"^\s*{re.escape(cmd_tok)}(?:\s+or\s+-\w+)?(?:\s*[:,]|\s+(.*)|\s*)$",
                    re.IGNORECASE,
                )
                matched_desc = ""
                for idx, ln in enumerate(raw_lines):
                    stripped = ln.strip()
                    if not stripped:
                        continue
                    m_c = pat_cmd.match(ln)
                    if not m_c:
                        continue
                    # Extract rest of the line (after stripping generic syntax placeholders like `<options>`).
                    rest = (m_c.group(1) or "").strip() if m_c.lastindex else ""
                    # Also collect indented continuation lines if description wraps onto next line.
                    cont_parts = [rest] if rest else []
                    base_indent = len(ln) - len(ln.lstrip(" \t"))
                    for nxt in raw_lines[idx + 1 : idx + 4]:
                        if not nxt.strip():
                            break
                        nxt_indent = len(nxt) - len(nxt.lstrip(" \t"))
                        if nxt_indent <= base_indent or any(rx.match(nxt) for rx in key_prefix_rxs):
                            break
                        cont_parts.append(nxt.strip())
                    combined = " ".join(cont_parts).strip()
                    # Strip generic synopsis placeholders like `<options>`, `[args]`, `...`, `enable`/`disable`.
                    cleaned = re.sub(
                        r"(?:<[^>]+>|\[[^\]]+\]|\.\.\.|^\b(?:options?|args?|arguments?|command|params?|parameters?)\b)",
                        " ",
                        combined,
                        flags=re.IGNORECASE,
                    )
                    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -:\t")
                    words = re.findall(r"[A-Za-z]{2,}", cleaned)
                    if len(words) >= 3 and len("".join(words)) >= 10:
                        if any(str(kw).lower() in cleaned.lower() for kw in kw_list):
                            matched_desc = cleaned
                            break
                if not matched_desc:
                    return (
                        False,
                        f"help output missing meaningful command-specific description for {cmd_tok!r}",
                    )
                found_descs[cmd_tok] = matched_desc.lower()
            min_dist_descs = int(check.get("min_distinct_command_descriptions", max(1, len(cmd_descs) - 1)))
            if len(set(found_descs.values())) < min_dist_descs:
                return (
                    False,
                    f"help command descriptions are repetitive/placeholder ({len(set(found_descs.values()))} distinct < {min_dist_descs})",
                )
        min_rx = check.get("min_regex_matches")
        if isinstance(min_rx, dict):
            pat = str(min_rx["pattern"])
            need = int(min_rx["min_count"])
            found_n = len(re.findall(pat, text, re.MULTILINE | re.IGNORECASE))
            if found_n < need:
                return False, f"stdout matched /{pat}/ only {found_n} times (expected >= {need})"
        min_dist = check.get("min_distinct_regex_matches")
        if isinstance(min_dist, dict):
            pat = str(min_dist["pattern"])
            need = int(min_dist["min_count"])
            allowed_ids = (
                {str(a).strip().lower() for a in min_dist["allowed_ids"]}
                if min_dist.get("allowed_ids")
                else None
            )
            matches = re.findall(pat, text, re.MULTILINE | re.IGNORECASE)
            id_to_label: dict[str, str] = {}
            distinct_labels: set[str] = set()
            for m in matches:
                if isinstance(m, tuple):
                    mid = m[0].strip().lower() if m else ""
                    if not mid or (allowed_ids is not None and mid not in allowed_ids):
                        continue
                    lbl = m[1].strip() if len(m) >= 2 else ""
                    id_to_label[mid] = lbl
                    if lbl:
                        distinct_labels.add(lbl.lower())
                else:
                    mid = str(m).strip().lower()
                    if allowed_ids is not None and mid not in allowed_ids:
                        continue
                    id_to_label.setdefault(mid, "")
            if len(id_to_label) < need:
                return (
                    False,
                    f"stdout listed only {len(id_to_label)} genuine distinct entries matching /{pat}/ (expected >= {need})",
                )
            need_labels = int(min_dist.get("min_distinct_labels", 0))
            if need_labels > 0 and len(distinct_labels) < need_labels:
                return (
                    False,
                    f"stdout listed only {len(distinct_labels)} distinct descriptions (expected >= {need_labels})",
                )
            exp_kws = min_dist.get("expected_alg_label_keywords")
            exp_grps = min_dist.get("expected_alg_label_groups")
            ref_lbls = min_dist.get("reference_alg_labels")
            ok_cat, msg_cat = C.check_catalog_label_semantics(
                id_to_label,
                expected_alg_label_keywords=(
                    {str(k): tuple(str(x) for x in v) for k, v in exp_kws.items()}
                    if isinstance(exp_kws, dict)
                    else None
                ),
                expected_alg_label_groups=exp_grps if isinstance(exp_grps, dict) else None,
                reference_alg_labels=ref_lbls if isinstance(ref_lbls, dict) else None,
                min_aligned_count=need,
                min_distinct_aligned_labels=need_labels,
            )
            if not ok_cat:
                return False, f"stdout {msg_cat}"
        return True, "ok"

    if ctype == "cli_run_text_results":
        text = stdout.decode("utf-8", "replace")
        if not text.strip():
            return False, "processing run produced empty stdout (missing Results output)"
        if _looks_like_json_container(text):
            return False, "plain-text run unexpectedly emitted JSON on stdout"
        m_res = None
        for m in re.finditer(r"(?im)^\s*results\s*:?\s*$", text):
            m_res = m
        if m_res is None:
            return False, "processing run stdout missing 'Results' section"
        tail = text[m_res.end() :]
        parsed: dict[str, str] = {}
        for ln in tail.splitlines():
            m_kv = re.match(r"^\s*([A-Za-z][A-Za-z0-9_]*)\s*:\s*(.*)$", ln)
            if m_kv:
                v_s = m_kv.group(2).strip()
                if v_s:
                    parsed[m_kv.group(1)] = v_s
        for req_k in check.get("required_keys", ()):
            if req_k not in parsed or not parsed[req_k]:
                return (
                    False,
                    f"Results section missing output key {req_k!r} (got keys {sorted(parsed)})",
                )
        file_relpaths = check.get("expected_file_relpaths") or {}
        file_layers = check.get("expected_file_layers") or {}
        for fk, exp_base in (check.get("expected_file_results") or {}).items():
            if fk not in parsed:
                return False, f"Results section missing file output key {fk!r} (got {sorted(parsed)})"
            ok_u, msg_u = C.validate_output_uri_selector(
                parsed[fk],
                exp_base,
                run_dir=run_dir,
                expected_rel_path=file_relpaths.get(fk),
                expected_layer_name=file_layers.get(fk),
            )
            if not ok_u:
                return False, f"Results.{fk} {msg_u}"
        # AUD-09: validate harvested stable scalar results (exact ints, numeric costs/measurements, CRS, extents).
        for ik, exp_i in (check.get("exact_int_values") or {}).items():
            if ik not in parsed:
                return False, f"Results section missing integer key {ik!r} (got {sorted(parsed)})"
            try:
                fv = float(parsed[ik])
                if not math.isfinite(fv) or not fv.is_integer() or int(round(fv)) != int(exp_i):
                    return False, f"Results.{ik} mismatch: sub={parsed[ik]!r} vs exact={int(exp_i)}"
            except ValueError:
                return False, f"Results.{ik} is not an integer: {parsed[ik]!r} (expected {int(exp_i)})"
        rel_tol = float(check.get("rel_tol", 1e-2))
        abs_tol = float(check.get("abs_tol", 1e-2))
        for nk, exp_v in (check.get("expected_values") or {}).items():
            if nk not in parsed:
                return False, f"Results section missing numeric key {nk!r} (got {sorted(parsed)})"
            try:
                fv = float(parsed[nk])
                ev = float(exp_v)
                if not math.isfinite(fv) or abs(fv - ev) > max(abs_tol, rel_tol * abs(ev)):
                    return False, f"Results.{nk} numeric mismatch: sub={parsed[nk]!r} vs ref={exp_v!r}"
            except ValueError:
                return False, f"Results.{nk} is not numeric: {parsed[nk]!r} (expected {exp_v!r})"
        for ck, exp_crs in (check.get("expected_crs_results") or {}).items():
            if ck not in parsed:
                return False, f"Results section missing CRS key {ck!r} (got {sorted(parsed)})"
            ok_c, msg_c = C.crs_equivalent(parsed[ck], str(exp_crs))
            if not ok_c:
                return False, f"Results.{ck} CRS mismatch: {msg_c}"
        for ek, exp_ext in (check.get("expected_extent_results") or {}).items():
            if ek not in parsed:
                return False, f"Results section missing extent key {ek!r} (got {sorted(parsed)})"
            got_ext = C.parse_extent_value(parsed[ek])
            if got_ext is None:
                return False, f"Results.{ek} invalid extent: {parsed[ek]!r}"
            ref_e = tuple(float(x) for x in exp_ext)
            span = max(1.0, abs(ref_e[1] - ref_e[0]), abs(ref_e[3] - ref_e[2]))
            etol = max(1e-2, 1e-3 * span)
            if any(abs(got_ext[i] - ref_e[i]) > etol for i in range(4)):
                return False, f"Results.{ek} extent mismatch: sub={got_ext} vs ref={ref_e}"
        return True, "ok"

    if ctype == "stdout_regex":
        text = stdout.decode("utf-8", "replace")
        if check.get("not_json") and _looks_like_json_container(text):
            return False, "stdout must be plain text, not a JSON payload"
        forb_pat = check.get("forbidden_regex")
        if forb_pat and re.search(str(forb_pat), text, re.MULTILINE | re.IGNORECASE):
            return False, f"stdout matched forbidden pattern /{forb_pat}/"
        max_lines = check.get("max_lines")
        if max_lines is not None and len(text.splitlines()) > int(max_lines):
            return False, f"stdout has too many lines ({len(text.splitlines())} > {int(max_lines)})"
        pat = check["pattern"]
        ok = bool(re.search(pat, text, re.MULTILINE | re.IGNORECASE))
        return ok, ("ok" if ok else f"stdout did not match /{pat}/")

    if ctype == "output_regex":
        stream = str(check.get("stream", "combined")).lower()
        out_s = stdout.decode("utf-8", "replace")
        err_s = stderr.decode("utf-8", "replace")
        if stream == "stderr":
            target_s = err_s
        elif stream == "stdout":
            target_s = out_s
        else:
            target_s = out_s + "\n" + err_s
        if not target_s.strip():
            return False, f"no diagnostic message printed on {stream}"
        forb_pat = check.get("forbidden_pattern")
        if forb_pat and re.search(str(forb_pat), target_s, re.MULTILINE | re.IGNORECASE):
            return False, f"{stream} diagnostic matched unrelated/catch-all pattern /{forb_pat}/"
        for req_tok in check.get("required_patterns", ()):
            if not re.search(str(req_tok), target_s, re.MULTILINE | re.IGNORECASE):
                return False, f"{stream} diagnostic missing expected reference /{req_tok}/"
        pat = check["pattern"]
        ok = bool(re.search(pat, target_s, re.MULTILINE | re.IGNORECASE))
        return ok, ("ok" if ok else f"{stream} diagnostic did not match /{pat}/")

    if ctype == "json_stdout":
        rde_raw = check.get("required_dict_entries")
        rde = (
            {str(k): tuple(str(x) for x in v) for k, v in rde_raw.items()}
            if isinstance(rde_raw, dict)
            else None
        )
        rte_raw = check.get("required_typed_entries")
        rte = (
            {str(k): tuple(str(x) for x in v) for k, v in rte_raw.items()}
            if isinstance(rte_raw, dict)
            else None
        )
        ealk_raw = check.get("expected_alg_label_keywords")
        ealk = (
            {str(k): tuple(str(x) for x in v) for k, v in ealk_raw.items()}
            if isinstance(ealk_raw, dict)
            else None
        )
        epk_raw = check.get("expected_product_keys", ())
        epk = tuple(tuple(str(x) for x in row) for row in epk_raw if len(row) == 3)
        return C.compare_json_subset(
            stdout,
            required_keys=tuple(check.get("required_keys", ())),
            forbidden_keys=tuple(check.get("forbidden_keys", ())),
            required_dict_keys=tuple(check.get("required_dict_keys", ())),
            required_nonempty_dicts=tuple(check.get("required_nonempty_dicts", ())),
            required_dict_entries=rde,
            required_typed_entries=rte,
            required_entry_type_patterns=check.get("required_entry_type_patterns"),
            min_distinct_entry_labels=check.get("min_distinct_entry_labels"),
            expected_entry_label_keywords=check.get("expected_entry_label_keywords"),
            expected_enum_options=check.get("expected_enum_options"),
            expected_param_defaults=check.get("expected_param_defaults"),
            expected_exact_dicts=check.get("expected_exact_dicts"),
            required_provider_names=tuple(check.get("required_provider_names", ())),
            required_string_patterns=check.get("required_string_patterns"),
            expected_values=check.get("expected_values"),
            exact_int_values=check.get("exact_int_values"),
            expected_crs_results=check.get("expected_crs_results"),
            expected_extent_results=(
                {str(k): tuple(float(x) for x in v) for k, v in check["expected_extent_results"].items()}
                if isinstance(check.get("expected_extent_results"), dict)
                else None
            ),
            expected_product_keys=epk,
            expected_file_results=check.get("expected_file_results"),
            expected_file_relpaths=check.get("expected_file_relpaths"),
            expected_file_layers=check.get("expected_file_layers"),
            run_dir=run_dir,
            require_results_dict=bool(check.get("require_results_dict", False)),
            min_algorithms=int(check.get("min_algorithms", 0)),
            min_distinct_alg_names=int(check.get("min_distinct_alg_names", 0)),
            required_algorithms=tuple(check.get("required_algorithms", ())),
            allowed_algorithms=tuple(check.get("allowed_algorithms", ())),
            expected_alg_label_keywords=ealk,
            expected_alg_label_groups=check.get("expected_alg_label_groups"),
            reference_alg_labels=check.get("reference_alg_labels"),
            rel_tol=float(check.get("rel_tol", 1e-3)),
            abs_tol=float(check.get("abs_tol", 1e-4)),
        )

    if ctype == "json_file":
        sub_p = run_dir / check["path"]
        err = C._check_regular_size(sub_p)
        if err:
            return False, err
        rde_raw = check.get("required_dict_entries")
        rde = (
            {str(k): tuple(str(x) for x in v) for k, v in rde_raw.items()}
            if isinstance(rde_raw, dict)
            else None
        )
        return C.compare_json_subset(
            sub_p.read_bytes(),
            required_keys=tuple(check.get("required_keys", ())),
            required_nonempty_dicts=tuple(check.get("required_nonempty_dicts", ())),
            required_dict_entries=rde,
            required_string_patterns=check.get("required_string_patterns"),
            expected_values=check.get("expected_values"),
            require_results_dict=bool(check.get("require_results_dict", False)),
            rel_tol=float(check.get("rel_tol", 1e-3)),
            abs_tol=float(check.get("abs_tol", 1e-4)),
        )

    if ctype == "vector":
        sub_p = run_dir / check["path"]
        ref_p = expected_dir / check.get("ref_path", check["path"])
        return C.compare_vector(
            sub_p,
            ref_p,
            layer_name=check.get("layer_name"),
            check_attrs=(
                tuple(check["check_attrs"]) if check.get("check_attrs") is not None else None
            ),
            only_check_attrs=bool(check.get("only_check_attrs", False)),
            ignore_attrs=tuple(check.get("ignore_attrs", ())),
            partition_attr=check.get("partition_attr"),
            coord_tol=check.get("coord_tol"),
            area_rel_tol=float(check.get("area_rel_tol", 0.01)),
            attr_rel_tol=float(check.get("attr_rel_tol", 1e-3)),
            attr_abs_tol=float(check.get("attr_abs_tol", 1e-4)),
            check_crs=bool(check.get("check_crs", True)),
            allow_extra_fields=bool(check.get("allow_extra_fields", True)),
            min_features=int(check.get("min_features", 0)),
            ordered=bool(check.get("ordered", False)),
        )

    if ctype == "raster":
        sub_p = run_dir / check["path"]
        ref_p = expected_dir / check.get("ref_path", check["path"])
        src_rel = check.get("source_path")
        src_p = (run_dir / src_rel) if src_rel else None
        exp_fill = check.get("expected_fill_value")
        max_abs = check.get("max_abs_tol")
        circ = check.get("circular_period")
        return C.compare_raster(
            sub_p,
            ref_p,
            gt_tol=float(check.get("gt_tol", 1e-4)),
            mae_tol=float(check.get("mae_tol", 1.0)),
            rmse_tol=float(check.get("rmse_tol", 2.0)),
            rel_mae_tol=float(check.get("rel_mae_tol", 1e-4)),
            nodata_mismatch_tol=float(check.get("nodata_mismatch_tol", 0.02)),
            check_crs=bool(check.get("check_crs", True)),
            source_path=src_p,
            expected_fill_value=(float(exp_fill) if exp_fill is not None else None),
            max_abs_tol=(float(max_abs) if max_abs is not None else None),
            max_rel_tol=float(check.get("max_rel_tol", 0.0)),
            circular_period=(float(circ) if circ is not None else None),
        )

    if ctype == "project":
        sub_p = run_dir / check["path"]
        ref_rel = check.get("ref_path")
        ref_p = (expected_dir / ref_rel) if ref_rel else None
        return C.compare_project(
            sub_p,
            ref_p,
            expected_crs=check.get("expected_crs"),
            expected_layers=tuple(check.get("expected_layers", ())),
            expected_layouts=tuple(check.get("expected_layouts", ())),
            expected_renderers=check.get("expected_renderers"),
        )

    if ctype == "png":
        sub_p = run_dir / check["path"]
        ref_p = expected_dir / check.get("ref_path", check["path"])
        return C.compare_png(
            sub_p,
            ref_p,
            l1_tol=float(check.get("l1_tol", 0.08)),
            edge_corr_min=float(check.get("edge_corr_min", 0.55)),
            check_header_band=bool(check.get("check_header_band", False)),
            palette_invariant=bool(check.get("palette_invariant", False)),
        )

    if ctype == "pdf":
        sub_p = run_dir / check["path"]
        ref_p = expected_dir / check.get("ref_path", check["path"])
        return C.compare_pdf(
            sub_p,
            ref_p,
            l1_tol=float(check.get("l1_tol", 0.09)),
            edge_corr_min=float(check.get("edge_corr_min", 0.50)),
            required_text=tuple(check.get("required_text", ())),
            check_header_band=bool(check.get("check_header_band", False)),
            distinct_pages=bool(check.get("distinct_pages", False)),
        )

    if ctype == "mbtiles":
        sub_p = run_dir / check["path"]
        ref_p = expected_dir / check.get("ref_path", check["path"])
        return C.compare_mbtiles(sub_p, ref_p)

    raise EvaluationError(f"unknown check type {ctype!r}")


def _run_one_case(
    case: CaseSpec,
    context: VerificationContext,
    uid: int,
    gid: int,
    all_worker_uids: tuple[int, ...],
) -> dict[str, Any]:
    remaining = context.deadline - time.monotonic()
    if remaining <= 1.0:
        return {
            "case_id": case.case_id,
            "family": case.family,
            "passed": False,
            "failure": "verifier_deadline_exceeded",
            "checks": [],
        }

    is_root = os.geteuid() == 0
    slot_dir = Path(tempfile.mkdtemp(prefix=f"case-{case.case_id}-", dir=context.work))
    run_dir = slot_dir / "work"
    home_dir = slot_dir / "home"
    tmp_dir = slot_dir / "tmp"
    out_dir = run_dir / "out"

    xvfb_proc: subprocess.Popen[bytes] | None = None
    try:
        os.chmod(slot_dir, 0o711)
        src_in = context.dataset / case.input_dir
        if src_in.is_dir():
            shutil.copytree(src_in, run_dir, symlinks=False)
        else:
            run_dir.mkdir(parents=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        home_dir.mkdir(mode=0o700)
        tmp_dir.mkdir(mode=0o700)

        if is_root:
            chown_tree(run_dir, uid, gid)
            os.chown(home_dir, uid, gid)
            os.chown(tmp_dir, uid, gid)

        bin_path = (
            context.app / "bin" / ("qgis" if case.kind == "qgis_cli" else "qgis_process")
        )
        token_map = {
            "{BIN}": str(bin_path),
            "{QGIS_PROCESS}": str(context.app / "bin" / "qgis_process"),
            "{QGIS}": str(context.app / "bin" / "qgis"),
            "{WORK}": str(run_dir),
            "{OUT}": str(out_dir),
        }
        argv = _expand_tokens(case.argv, token_map)
        stdin_bytes: bytes | None = None
        if case.stdin_text is not None:
            stxt = case.stdin_text
            for k, v in token_map.items():
                stxt = stxt.replace(k, v)
            stdin_bytes = stxt.encode("utf-8")
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(home_dir),
            "TMPDIR": str(tmp_dir),
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
            "QT_QPA_PLATFORM": "offscreen",
            "XDG_CONFIG_HOME": str(home_dir / ".config"),
            "XDG_CACHE_HOME": str(home_dir / ".cache"),
            "XDG_DATA_HOME": str(home_dir / ".local" / "share"),
            "XDG_RUNTIME_DIR": str(tmp_dir),
            "OMP_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "GDAL_NUM_THREADS": "1",
            **{k: v for k, v in case.env.items()},
        }
        if case.needs_display:
            disp_num = (110 + (uid - 10100)) if uid >= 10100 else (110 + (os.getpid() % 40))
            disp_str = f":{disp_num}"
            cookie = secrets.token_hex(16)
            root_auth = slot_dir / "xvfb.auth"
            worker_auth = slot_dir / "worker.auth"
            for ap in (root_auth, worker_auth):
                ap.touch(mode=0o600)
                subprocess.run(
                    ["xauth", "-f", str(ap), "add", disp_str, ".", cookie],
                    check=False,
                    capture_output=True,
                    timeout=10,
                )
            if is_root:
                os.chown(worker_auth, uid, gid)
            os.chmod(worker_auth, 0o600)
            xvfb_proc = subprocess.Popen(
                [
                    "Xvfb",
                    disp_str,
                    "-screen",
                    "0",
                    "1280x800x24",
                    "-nolisten",
                    "tcp",
                    "-auth",
                    str(root_auth),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            sock = Path(f"/tmp/.X11-unix/X{disp_num}")
            wait_end = time.monotonic() + 5.0
            while time.monotonic() < wait_end and not sock.exists():
                time.sleep(0.05)
            env["DISPLAY"] = disp_str
            env["XAUTHORITY"] = str(worker_auth)
            env["QT_QPA_PLATFORM"] = "xcb"
            env["LIBGL_ALWAYS_SOFTWARE"] = "1"
            env["NO_AT_BRIDGE"] = "1"
            env["QT_ACCESSIBILITY"] = "0"
            env["DBUS_SESSION_BUS_ADDRESS"] = "disabled:"

        eff_timeout = min(case.timeout_sec, max(5.0, remaining))
        res = run_isolated_command(
            argv,
            cwd=run_dir,
            env=env,
            uid=uid,
            gid=gid,
            timeout_sec=eff_timeout,
            per_run_rss_bytes=context.per_run_rss_bytes,
            aggregate_rss_bytes=context.aggregate_rss_bytes,
            all_worker_uids=all_worker_uids,
            apply_nonet=is_root,
            stdin_bytes=stdin_bytes,
        )

        # After worker UID is completely terminated and cleaned, inspect outputs safely.
        expected_dir = context.dataset / case.expected_dir
        check_results: list[dict[str, Any]] = []
        if res.failure_reason is not None:
            return {
                "case_id": case.case_id,
                "family": case.family,
                "passed": False,
                "failure": res.failure_reason,
                "elapsed_sec": round(res.elapsed_sec, 3),
                "peak_rss_mib": round(res.peak_rss_bytes / (1 << 20), 1),
                "checks": [],
            }

        all_ok = True
        if case.allowed_exits:
            ex_ok = res.exit_code in case.allowed_exits
            check_results.append(
                {
                    "name": "exit",
                    "passed": ex_ok,
                    "detail": f"exit={res.exit_code} (allowed {list(case.allowed_exits)})",
                }
            )
            all_ok &= ex_ok
        elif case.expected_exit >= 0:
            ex_ok = res.exit_code == case.expected_exit
            check_results.append(
                {
                    "name": "exit",
                    "passed": ex_ok,
                    "detail": f"exit={res.exit_code} (expected {case.expected_exit})",
                }
            )
            all_ok &= ex_ok
        else:
            ex_ok = _is_normal_nonzero_exit(res.exit_code)
            check_results.append(
                {
                    "name": "exit_nonzero",
                    "passed": ex_ok,
                    "detail": f"exit={res.exit_code} (expected normal non-zero exit 1..125)",
                }
            )
            all_ok &= ex_ok

        for idx, chk in enumerate(case.checks):
            try:
                ok, detail = _evaluate_check(
                    chk,
                    run_dir=run_dir,
                    expected_dir=expected_dir,
                    stdout=res.stdout,
                    stderr=res.stderr,
                    exit_code=res.exit_code,
                )
            except EvaluationError:
                raise
            except Exception as exc:
                ok, detail = False, f"comparator error on candidate output: {exc}"
            check_results.append(
                {
                    "name": chk.get("name", f"{chk['type']}_{idx}"),
                    "passed": ok,
                    "detail": detail,
                }
            )
            all_ok &= ok

        return {
            "case_id": case.case_id,
            "family": case.family,
            "passed": all_ok,
            "failure": None if all_ok else "; ".join(
                f"{c['name']}: {c['detail']}" for c in check_results if not c["passed"]
            ),
            "elapsed_sec": round(res.elapsed_sec, 3),
            "peak_rss_mib": round(res.peak_rss_bytes / (1 << 20), 1),
            "checks": check_results,
        }
    finally:
        if xvfb_proc is not None:
            try:
                xvfb_proc.terminate()
                xvfb_proc.wait(timeout=3)
            except Exception:
                try:
                    xvfb_proc.kill()
                    xvfb_proc.wait(timeout=2)
                except Exception:
                    pass
        if is_root:
            kill_user(uid)
            clean_user_temp(uid)
        shutil.rmtree(slot_dir, ignore_errors=True)


def test_deterministic(context: VerificationContext) -> CheckResult:
    """Run all deterministic GIS test families in parallel across isolated worker UIDs."""
    if not context.cases:
        raise EvaluationError("deterministic manifest contains no test cases")

    slots: queue.Queue[tuple[int, int]] = queue.Queue()
    worker_pairs = context.worker_uids or ((context.uid, context.gid),)
    max_workers = max(1, min(context.workers, len(worker_pairs), len(context.cases)))
    for pair in worker_pairs[:max_workers]:
        slots.put(pair)
    all_worker_uids = tuple(u for u, _ in worker_pairs[:max_workers])

    def _task(case: CaseSpec) -> dict[str, Any]:
        uid, gid = slots.get()
        try:
            return _run_one_case(case, context, uid, gid, all_worker_uids)
        finally:
            slots.put((uid, gid))

    outcomes: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(_task, case): case for case in context.cases}
        for fut in as_completed(futs):
            res = fut.result()
            outcomes[res["case_id"]] = res

    # Enforce positive-control pairing (e.g. negative error cases require matching positive controls).
    for case in context.cases:
        if not case.requires_cases:
            continue
        outcome = outcomes.get(case.case_id)
        if not outcome or not outcome.get("passed"):
            continue
        failed_deps = [
            dep for dep in case.requires_cases if not outcomes.get(dep, {}).get("passed")
        ]
        if failed_deps:
            outcome["passed"] = False
            msg = f"prerequisite positive control failed: {', '.join(failed_deps)}"
            outcome.setdefault("checks", []).append(
                {"name": "positive_control", "passed": False, "detail": msg}
            )
            outcome["failure"] = msg

    context.case_outcomes = outcomes

    # Compute per-family scores (equal family weight).
    by_family: dict[str, list[bool]] = {}
    for case in context.cases:
        by_family.setdefault(case.family, []).append(
            bool(outcomes.get(case.case_id, {}).get("passed", False))
        )

    fam_summary: dict[str, dict[str, Any]] = {}
    for fam in sorted(by_family):
        vals = by_family[fam]
        passed_n = sum(1 for v in vals if v)
        total_n = len(vals)
        fam_summary[fam] = {
            "passed": passed_n,
            "total": total_n,
            "share": passed_n / total_n if total_n else 0.0,
        }
    context.family_scores = fam_summary

    total_cases = len(context.cases)
    passed_cases = sum(1 for o in outcomes.values() if o.get("passed"))
    det_score = (
        sum(v["share"] for v in fam_summary.values()) / len(fam_summary)
        if fam_summary
        else 0.0
    )
    metrics = {
        "deterministic": det_score,
        "cases_passed": float(passed_cases),
        "cases_total": float(total_cases),
        **{f"family/{fam}": info["share"] for fam, info in fam_summary.items()},
    }
    all_passed = passed_cases == total_cases and total_cases > 0
    return CheckResult(
        requirement="deterministic",
        status="passed" if all_passed else "failed",
        explanation=f"{passed_cases}/{total_cases} deterministic cases passed across {len(fam_summary)} families (score={det_score:.4f})",
        metrics=metrics,
    )
