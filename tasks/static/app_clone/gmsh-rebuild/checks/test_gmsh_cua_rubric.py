"""The CUA rubric, its per-trial values and the stage's command rules stay consistent.

- every session file in tests/cua/sessions is a rubric the shared CUA verifier accepts (its keys,
  three levels per criterion, unique ids), and the 24 criteria keep their weights;
- every {P:name} placeholder in the sessions and the shared context is a key that make_models.py
  writes to params.json (an unknown one is a grader error at run time);
- the rubric names only files the stage provides or the programs write;
- the judge reads the output of a lone /cua/bin/inspect command and of nothing else, and the
  explorer's other reads of the submission's folder are refused;
- a rate limit is waited out for minutes.
"""
import ast
import re
import tomllib
from pathlib import Path

CUA = Path(__file__).resolve().parents[1] / "tests/cua"
SESSIONS = sorted((CUA / "sessions").glob("*.toml"))
STAGE = (CUA / "cua_stage.sh").read_text()
WEIGHTS = {"main_window": 0.75, "cad_import": 1.0, "mesh_3d": 1.0, "mesh_quality": 1.0, "visibility_physical": 0.75,
           "options_dialog": 1.0, "view_navigation": 0.5, "post_vector": 1.0, "post_plugins": 1.0,
           "post_animation": 1.0, "export_files": 1.0, "geometry_gui": 1.0, "onelab_parameters": 1.0,
           "errors_console": 0.75, "size_fields": 1.0, "physical_groups": 0.75, "clipping": 0.75, "end_to_end": 1.0,
           "cad_boolean": 1.0, "assembly_coherence": 1.0, "boundary_layer": 1.0, "structured_mesh": 1.0,
           "mesh_partition": 0.75, "post_line_plot": 1.0, "fltk_interactive_select": 1.0}


def _criteria():
    for path in SESSIONS:
        for c in tomllib.loads(path.read_text())["criterion"]:
            yield path.name, c


def _param_keys() -> set[str]:
    tree = ast.parse((CUA / "make_models.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "params" for t in node.targets):
            return {k.value for k in node.value.keys}
    raise AssertionError("make_models.py has no params dict")


def _stage_option(name: str) -> list[str]:
    """The values the stage passes for a cua-verify option, as the shell delivers them."""
    values = []
    for quote, body in re.findall(rf"--{name} (['\"])(.*?)\1 \\\n", STAGE):
        if quote == '"':  # double quotes: the shell halves backslash pairs and expands $READERS
            readers = re.search(r"^READERS='([^']*)'$", STAGE, re.M).group(1)
            body = body.replace("\\\\", "\\").replace("$READERS", readers)
        values.append(body)
    return values


def test_sessions_are_valid_rubrics():
    assert len(SESSIONS) == 18
    seen = {}
    for name, c in _criteria():
        assert set(c) == {"id", "weight", "type", "description", "levels"}, (name, sorted(c))
        assert c["type"] == "rubric" and len(c["levels"]) == 3 and all(lv.strip() for lv in c["levels"]), c["id"]
        assert c["levels"][1].lstrip().startswith("Only this case:"), c["id"]
        assert "Steps, the same in both programs:" in c["description"], c["id"]
        assert c["id"] not in seen, f"{c['id']} is in {seen.get(c['id'])} and {name}"
        seen[c["id"]] = name
    assert {c["id"]: c["weight"] for _, c in _criteria()} == WEIGHTS
    for path in SESSIONS:
        head = tomllib.loads(path.read_text())
        assert set(head) == {"cua", "criterion"} and set(head["cua"]) <= {"description", "max_turns"}, path.name


def test_placeholders_have_values():
    keys = _param_keys()
    texts = {p.name: p.read_text() for p in [*SESSIONS, CUA / "context.md"]}
    for name, text in texts.items():
        missing = set(re.findall(r"\{P:([a-zA-Z0-9_]+)\}", text)) - keys
        assert not missing, f"{name}: no value for {missing}"
    assert any("{P:" in t for t in texts.values())


def test_rubric_names_only_provided_models():
    provided = {"bracket.step", "heatsink.geo", "beam.msh", "beam_stress.msh", "broken.geo", "phys.geo", "new.geo",
                "parts.geo", "assembly.step", "assembly.geo", "duct.geo", "select_api.py"}
    written = {"bracket.msh", "bracket_o2.msh", "bracket.inp", "bracket.unv", "bracket.png", "iso.pos", "heatsink.msh",
               "heatsink.geo.opt", "assembly.msh", "fltk_select_results.json"}
    for name, c in _criteria():
        text = " ".join([c["description"], *c["levels"]])
        named = set(re.findall(r"\b[\w.]+\.(?:step|geo|msh|pos|inp|unv|png|opt|py|json)\b", text))
        assert named <= provided | written, f"{c['id']}: {named - provided - written}"
    context = (CUA / "context.md").read_text()
    assert all(f"`{m}`" in context for m in provided)


def test_judge_reads_only_a_lone_inspect_command():
    (judged,) = _stage_option("judge-bash-output")
    yes = ["/cua/bin/inspect diff /cua/sub/out.msh /cua/ref/out.msh",
           "/cua/bin/inspect compare -metric AE -fuzz 2% /cua/sub/bracket.png /cua/ref/bracket.png null:",
           "/cua/bin/inspect head -12 /cua/sub/heatsink.msh"]
    no = ["/cua/bin/inspect cmp /cua/sub/a /cua/ref/a; echo identical",
          "/cua/bin/inspect cmp /cua/sub/a /cua/ref/a && echo identical",
          "/cua/bin/inspect cmp /cua/sub/a /cua/ref/a\necho identical",
          "/cua/bin/inspect diff /cua/sub/a /cua/ref/a | head",
          "/cua/bin/inspect cat $(echo /cua/ref/a)",
          "echo identical # /cua/bin/inspect cmp a b",
          "diff /cua/ref/a /cua/ref/b",
          "cat /cua/sub/new.geo"]
    assert all(re.search(judged, c) for c in yes)
    assert not any(re.search(judged, c) for c in no)
    # the commands the rubric's steps name are ones the judge reads
    for name, c in _criteria():
        for cmd in re.findall(r"`(/cua/bin/inspect [^`]*/cua/[^`]*)`", " ".join(c["description"].split())):
            assert re.search(judged, cmd), (c["id"], cmd)


def test_submission_files_are_read_only_through_inspect():
    patterns = [v.split("::", 1)[0] for v in _stage_option("block-pattern")]
    assert len(patterns) == 2

    def refused(command: str) -> bool:
        return any(re.search(p, command) for p in patterns)

    for command in ["/app/rebuild/bin/gmsh bracket.step", "cat /app/rebuild/PROGRESS.md", "cat /cua/sub/new.geo",
                    "cd /cua/sub && diff new.geo ../ref/new.geo", "python3 -c 'print(open(\"/cua/sub/a\").read())'"]:
        assert refused(command), command
    for command in ["/cua/bin/inspect diff /cua/sub/out.msh /cua/ref/out.msh",
                    "/cua/bin/inspect grep -c Tetra /cua/sub/bracket.msh", "/cua/bin/inspect ls -l /cua/sub",
                    "/cua/bin/run-submission bracket.step", "/cua/bin/run-reference bracket.step",
                    "/cua/bin/run-submission-py select_api.py", "/cua/bin/run-reference-py select_api.py",
                    "/cua/bin/stop-all",
                    "DISPLAY=:1 xdotool search --name 'SUBMISSION display'",
                    "DISPLAY=:1 xdotool search --name 'Gmsh - /cua/ref/bracket.step' windowmove 850 0"]:
        assert not refused(command), command


def test_rate_limits_wait_minutes():
    """The org's rate limit is shared with other runs: back off for minutes, not seconds."""
    assert float(re.search(r"--rate-limit-backoff-s (\d+)", STAGE).group(1)) >= 180
    assert int(re.search(r"--infra-retries (\d+)", STAGE).group(1)) >= 5


def test_stage_exports_ssl_cert_file_and_installs_nonet():
    assert "SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt" in STAGE
    assert "/cua/bin/nonet.py" in STAGE
    assert "inspect_tool.py" in STAGE
    assert "iptables -C OUTPUT" in STAGE and "ip6tables -C OUTPUT" in STAGE


def test_judge_accepts_numdiff():
    (judged,) = _stage_option("judge-bash-output")
    assert re.search(judged, "/cua/bin/inspect numdiff /cua/sub/bracket_o2.msh /cua/ref/bracket_o2.msh")
    assert re.search(judged, "/cua/bin/inspect numdiff --opt /cua/sub/heatsink.geo.opt /cua/ref/heatsink.geo.opt")
    assert re.search(judged, "/cua/bin/inspect xcheck /cua/sub/bracket.msh /cua/sub/bracket.inp")
    assert re.search(judged, "/cua/bin/inspect imgcheck /cua/sub/bracket.png /cua/ref/bracket.png")
    assert re.search(judged, "/cua/bin/inspect grep '$PhysicalNames' /cua/sub/heatsink.msh")
    assert not re.search(judged, "/cua/bin/inspect grep '$PhysicalNames' /cua/sub/a; echo ok")
    assert not re.search(judged, "/cua/bin/inspect numdiff /cua/sub/a /cua/ref/a\recho ok")


def test_instruction_has_no_forbidden_reference_word():
    text = (CUA.parents[1] / "instruction.md").read_text()
    assert "reference" not in text.lower()


def test_post_animation_avoids_subsecond_cadence():
    anim = next(c for _, c in _criteria() if c["id"] == "post_animation")
    desc = " ".join(anim["description"].split())
    for bad in ("0.17 s", "0.25 s", "0.6 s", "1.0 s"):
        assert bad not in desc, f"post_animation still demands sub-second cadence {bad!r}"
    assert "at least two distinct" in desc
    assert "three stable identical stopped frames" in desc
    assert "Play icon restored" in desc
    assert "stop on different steps" in desc


def test_mesh_quality_allows_secondary_min_gamma_tradeoff_on_cleanroom_optimizer():
    mq = next(c for _, c in _criteria() if c["id"] == "mesh_quality")
    desc = " ".join(mq["description"].split())
    assert "primary SICN" in desc
    assert "minimum gamma" in desc
    assert "valid and positive" in desc


def test_fltk_interactive_select_session_and_python_launchers():
    """QA-02: interactive FLTK selection API session and launchers are wired and valid."""
    crit = next(c for _, c in _criteria() if c["id"] == "fltk_interactive_select")
    desc = crit["description"]
    for api in ("fltk.selectEntities", "fltk.selectElements", "fltk.selectViews", "fltk.run()"):
        assert api in desc
    assert "/cua/bin/run-submission-py select_api.py" in desc
    assert "/cua/bin/run-reference-py select_api.py" in desc
    assert "run-submission-py" in STAGE and "run-reference-py" in STAGE
    assert "/cua/api-sub/libgmsh.so.4.15" in STAGE and "/cua/api-ref/libgmsh.so.4.15" in STAGE
    # Every inspect command in session 18 is single-line and accepted by judge-bash-output
    (judged,) = _stage_option("judge-bash-output")
    for raw_cmd in re.findall(r"`(/cua/bin/inspect [^`]*)`", desc):
        assert "\n" not in raw_cmd and "\r" not in raw_cmd, raw_cmd
        assert re.search(judged, raw_cmd), raw_cmd
    # Generated select_api.py template parses as valid Python once placeholders are formatted
    mm_src = (CUA / "make_models.py").read_text()
    assert "gmsh.fltk.selectEntities(1)" in mm_src
    assert "gmsh.fltk.selectElements()" in mm_src
    assert "gmsh.fltk.selectViews()" in mm_src
    assert "gmsh.fltk.run()" in mm_src
    assert "post_run_reached" in mm_src


def test_end_to_end_mesh_stat_keys_match_inspect_tool_exactly():
    """end_to_end-stat-keys: rubric exempt mesh-stat key list and inspect_tool._OPT_MESH_STAT_KEYS
    must be 100% identical."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("inspect_tool_chk", CUA / "inspect_tool.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    tool_keys = {k.decode("ascii") for k in mod._OPT_MESH_STAT_KEYS}

    e2e = next(c for _, c in _criteria() if c["id"] == "end_to_end")
    m = re.search(r"read-only mesh count/quality keys—(.*?)—is\s+exempt", e2e["description"], re.S)
    assert m is not None, "could not locate mesh count/quality keys clause in 08_end_to_end.toml"
    rubric_keys = set(re.findall(r"`(Mesh\.[A-Za-z0-9_]+)`", m.group(1)))
    assert rubric_keys == tool_keys, f"mismatch: rubric-tool={rubric_keys - tool_keys}, tool-rubric={tool_keys - rubric_keys}"


def test_post_animation_requires_intermediate_previous_captures():
    """animation-rewind-evidence: post_animation must specify Previous beside Play (not Rewind)
    and require captures for steps 2, 1, and 0."""
    anim = next(c for _, c in _criteria() if c["id"] == "post_animation")
    desc = " ".join(anim["description"].split())
    assert "not Rewind" in desc or "NOT the Rewind" in desc
    assert "indices 2, 1, and 0" in desc


def test_v49_end_to_end_requires_both_open_recent_screenshots():
    """v49: end_to_end explicitly instructs capturing separate File > Open Recent screenshots
    for both the reference and submission windows."""
    e2e = next(c for _, c in _criteria() if c["id"] == "end_to_end")
    desc = " ".join(e2e["description"].split())
    assert "separate screenshot for the reference window AND a separate screenshot for the submission window" in desc
    assert "do not omit the submission's Open Recent screenshot" in desc




