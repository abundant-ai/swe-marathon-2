#!/usr/bin/env python3
"""Generate high-coverage harvest cases for Blender 4.3.2 across 23 balanced families.

Usage:
  gen_cases.py <blender_src_dir> <test_data_dir> <out_cases_dir>
"""
from __future__ import annotations

import json
import shutil
import sys
import textwrap
from pathlib import Path


def write_case(
    root: Path,
    family: str,
    case_id: str,
    kind: str,
    cmd: str,
    files: dict[str, str] | None = None,
    expect: dict | None = None,
) -> None:
    d = root / family / case_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "kind").write_text(kind + "\n", encoding="utf-8")
    (d / "cmd").write_text(cmd.strip() + "\n", encoding="utf-8")
    if expect is not None:
        (d / "expect.json").write_text(json.dumps(expect, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    if files:
        for name, content in files.items():
            p = d / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(textwrap.dedent(content).lstrip("\n"), encoding="utf-8")


def py_case(
    root: Path,
    family: str,
    case_id: str,
    script: str,
    kind: str = "cpu",
    extra_args: str = "",
    extra_files: dict[str, str] | None = None,
    expect: dict | None = None,
) -> None:
    files = {"run.py": script}
    if extra_files:
        files.update(extra_files)
    bg = "-b " if kind != "gui" else ""
    cmd = f'"$BLENDER" {bg}--factory-startup -noaudio --threads 1 {extra_args} --python-exit-code 1 --python "$CASE_IN/run.py"'
    eff_expect = {"rc": 0, "require_files": True}
    if expect is not None:
        eff_expect.update(expect)
    write_case(root, family, case_id, kind, cmd, files, expect=eff_expect)


def gen_cli(root: Path) -> None:
    cases: list[tuple[str, str, dict | None]] = [
        ("help", '"$BLENDER" --help > help.txt', {"rc": 0, "required_files": ["help.txt"]}),
        ("version", '"$BLENDER" --version > version.txt', {"rc": 0, "required_files": ["version.txt"]}),
        ("help_engines", '"$BLENDER" -b --factory-startup -E help > engines.txt', {"rc": 0, "required_files": ["engines.txt"]}),
        ("py_expr_ok", '"$BLENDER" -b --factory-startup --threads 1 --python-expr "import bpy; print(len(bpy.data.objects))" > out.txt', {"rc": 0, "required_files": ["out.txt"]}),
        ("py_expr_args", '"$BLENDER" -b --factory-startup --threads 1 --python-expr "import sys; print(sys.argv[sys.argv.index(\'--\')+1:])" -- alpha 123 > out.txt', {"rc": 0, "required_files": ["out.txt"]}),
        ("render_frame_cli", '"$BLENDER" -b --factory-startup -noaudio --threads 1 --python-expr "import bpy; s=bpy.context.scene; s.render.engine=\'CYCLES\'; s.cycles.device=\'CPU\'; s.cycles.samples=4; s.cycles.use_denoising=False; s.cycles.seed=1; s.render.resolution_x=64; s.render.resolution_y=48" -o "//frame_####" -F PNG -f 1', {"rc": 0, "required_files": ["frame_0001.png"]}),
        ("render_anim_range", '"$BLENDER" -b --factory-startup -noaudio --threads 1 --python-expr "import bpy; s=bpy.context.scene; c=bpy.data.objects[\'Cube\']; c.location=(0,0,0); c.keyframe_insert(\'location\',frame=1); c.location=(3.0,0,1.0); c.keyframe_insert(\'location\',frame=3); s.render.engine=\'CYCLES\'; s.cycles.device=\'CPU\'; s.cycles.samples=2; s.cycles.use_denoising=False; s.cycles.seed=1; s.render.resolution_x=48; s.render.resolution_y=36" -o "//anim_####" -F PNG -s 1 -e 3 -j 2 -a', {"rc": 0, "required_files": ["anim_0001.png", "anim_0003.png"]}),
        ("disable_autoexec", '"$BLENDER" -b --factory-startup -Y --threads 1 --python-expr "import bpy; print(bpy.app.autoexec_fail)" > out.txt', {"rc": 0, "required_files": ["out.txt"]}),
        ("debug_flags", '"$BLENDER" -b --factory-startup --debug-value 1 --threads 1 --python-expr "import bpy; print(bpy.app.debug_value)" > out.txt', {"rc": 0, "required_files": ["out.txt"]}),
        ("log_level", '"$BLENDER" -b --factory-startup --log-level 0 --threads 1 --python-expr "import bpy; print(bpy.app.version)" > out.txt', {"rc": 0, "required_files": ["out.txt"]}),
        ("bad_flag", '"$BLENDER" -b --factory-startup --definitely-not-a-flag', None),
        ("missing_blend", '"$BLENDER" -b --factory-startup nonexistent_scene_12345.blend', None),
        ("missing_py", '"$BLENDER" -b --factory-startup --python-exit-code 42 --python missing_script.py', {"rc": 42}),
    ]
    for cid, cmd, exp in cases:
        write_case(root, "cli", cid, "cpu", cmd, expect=exp)
    write_case(
        root,
        "cli",
        "command_extension_offline",
        "cpu",
        'python3 "$CASE_IN/run_ext.py"',
        files={
            "run_ext.py": r"""
            import json, os, shutil, subprocess, tempfile, zipfile
            from pathlib import Path

            blender = os.environ["BLENDER"]
            work = Path.cwd()
            home_dir = Path(tempfile.mkdtemp(prefix="ext_home_"))
            src_ok = Path(tempfile.mkdtemp(prefix="ext_src_"))
            src_bad = Path(tempfile.mkdtemp(prefix="ext_bad_"))
            zip_out = home_dir / "local_probe_ext-1.0.0.zip"
            env = dict(os.environ)
            env["HOME"] = str(home_dir)
            env["XDG_CONFIG_HOME"] = str(home_dir / ".config")
            env["XDG_CACHE_HOME"] = str(home_dir / ".cache")
            env["BLENDER_USER_CONFIG"] = str(home_dir / "cfg")
            env["BLENDER_USER_EXTENSIONS"] = str(home_dir / "exts")

            manifest_lines = [
                'schema_version = "1.0.0"',
                'id = "local_probe_ext"',
                'version = "1.0.0"',
                'name = "Local Probe Extension"',
                'tagline = "Offline extension lifecycle test"',
                'maintainer = "Test Author"',
                'type = "add-on"',
                'blender_version_min = "4.2.0"',
                'license = ["SPDX:GPL-3.0-or-later"]',
            ]
            init_lines = [
                'PROBE_MARKER = "local_probe_ok_v1"',
                "",
                "def register():",
                "    pass",
                "",
                "def unregister():",
                "    pass",
            ]
            manifest_text = "\n".join(manifest_lines) + "\n"
            init_text = "\n".join(init_lines) + "\n"
            (src_ok / "blender_manifest.toml").write_text(manifest_text, encoding="utf-8")
            (src_ok / "__init__.py").write_text(init_text, encoding="utf-8")
            (src_bad / "blender_manifest.toml").write_text(
                "\n".join(
                    'version = "not_a_semver"' if ln == 'version = "1.0.0"' else ln
                    for ln in manifest_lines
                ) + "\n",
                encoding="utf-8",
            )
            (src_bad / "__init__.py").write_text(init_text, encoding="utf-8")

            def run_cmd(*args: str, factory: bool = True) -> subprocess.CompletedProcess[str]:
                cmd = [blender, "-b"]
                if factory:
                    cmd.append("--factory-startup")
                cmd.extend(["-noaudio", "--threads", "1", *args])
                per_cmd_tmo = max(60.0, float(os.environ.get("BLENDER_CMD_TIMEOUT", "60")))
                res = subprocess.run(
                    cmd,
                    env=env,
                    capture_output=True,
                    timeout=per_cmd_tmo,
                    check=False,
                )
                cap = 262144
                out_s = (res.stdout or b"")[:cap].decode("utf-8", errors="replace")
                err_s = (res.stderr or b"")[:cap].decode("utf-8", errors="replace")
                return subprocess.CompletedProcess(res.args, res.returncode, out_s, err_s)

            def norm_stream(text: str) -> str:
                import re
                out_lines: list[str] = []
                for raw in text.splitlines():
                    ln = raw.strip()
                    if not ln:
                        continue
                    if ln.startswith(("build ", "Build ", "ALSA lib", "MESA:", "libEGL")):
                        continue
                    if ln == "could not get a list of mounted file-systems":
                        continue
                    ln = re.sub(r"[ \t]*\((?:hash|built)\b[^)]*\)", "", ln, flags=re.IGNORECASE)
                    for p_str, tag in (
                        (str(home_dir), "<HOME>"),
                        (str(src_ok), "<SRC_OK>"),
                        (str(src_bad), "<SRC_BAD>"),
                        (str(zip_out), "<ZIP>"),
                        (str(work), "<WORK>"),
                        (str(blender), "<BLENDER>"),
                    ):
                        if p_str:
                            ln = ln.replace(p_str, tag)
                    ln = re.sub(r"/(?:tmp|work|data)/[^\s'\"<>]+", "<TMP>", ln)
                    ln = re.sub(r"/opt/gold[^\s'\"<>]*", "<BIN>", ln)
                    ln = re.sub(r"/app/rebuild[^\s'\"<>]*", "<BIN>", ln)
                    ln = re.sub(r"^\d{2}:\d{2}:\d{2}\s*\|\s*", "<TS> | ", ln)
                    ln = re.sub(r"\b(Time|Remaining|Saving|Elapsed):\s*(?:\d+:\d+(?::\d+)?(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:ms|ns|us|s|sec|secs|seconds|min|mins|m|h|hr|hrs)\b)", r"\1: <TIME>", ln, flags=re.IGNORECASE)
                    ln = re.sub(r"\bMem\s*:\s*[0-9.]+\s*[KMGT]?B?\b", "<MEM>", ln, flags=re.IGNORECASE)
                    ln = re.sub(r"\bPeak\s*[: ]+\s*[0-9.]+\s*[KMGT]?B?\b", "<PEAK>", ln, flags=re.IGNORECASE)
                    ln = re.sub(r"\b[0-9.]+\s*(?:ms|ns|us|sec|secs|seconds)\b", "<TIME>", ln, flags=re.IGNORECASE)
                    ln = ln.strip()
                    if ln:
                        out_lines.append(ln)
                return "\n".join(out_lines)

            def parse_listed_entries(stdout: str) -> list[str]:
                import re
                found: list[str] = []
                for ln in stdout.splitlines():
                    m = re.match(r"^\s*([A-Za-z0-9_.-]+\s+\[installed\]\s*:.*)$", ln)
                    if m:
                        found.append(" ".join(m.group(1).split()))
                return sorted(found)

            def parse_listed_ids(stdout: str) -> list[str]:
                import re
                found: list[str] = []
                for ln in stdout.splitlines():
                    m = re.match(r"^\s*([A-Za-z0-9_.-]+)\s+\[installed\]\s*:", ln)
                    if m:
                        found.append(m.group(1))
                return sorted(found)

            check_py = "\n".join([
                "import addon_utils, importlib, json",
                'loaded, enabled = addon_utils.check("bl_ext.user_default.local_probe_ext")',
                "marker = None",
                "if loaded:",
                '    mod = importlib.import_module("bl_ext.user_default.local_probe_ext")',
                '    marker = getattr(mod, "PROBE_MARKER", None)',
                'print("PROBE_JSON:" + json.dumps({"loaded": bool(loaded), "enabled": bool(enabled), "marker": marker}, sort_keys=True))',
            ])

            def parse_probe(stdout: str) -> dict:
                hits = []
                for ln in stdout.splitlines():
                    if ln.startswith("PROBE_JSON:"):
                        try:
                            rec = json.loads(ln[len("PROBE_JSON:") :])
                        except ValueError:
                            return {"ok": False, "loaded": None, "enabled": None, "marker": None}
                        if (
                            isinstance(rec, dict)
                            and type(rec.get("loaded")) is bool
                            and type(rec.get("enabled")) is bool
                            and (rec.get("marker") is None or isinstance(rec.get("marker"), str))
                        ):
                            hits.append(rec)
                        else:
                            return {"ok": False, "loaded": None, "enabled": None, "marker": None}
                if len(hits) != 1:
                    return {"ok": False, "loaded": None, "enabled": None, "marker": None}
                return {"ok": True, **hits[0]}

            try:
                r_help = run_cmd("-c", "help")
                r_val_ok = run_cmd("--offline-mode", "-c", "extension", "validate", str(src_ok))
                r_val_bad = run_cmd("--offline-mode", "-c", "extension", "validate", str(src_bad))
                r_build = run_cmd(
                    "--offline-mode", "-c", "extension", "build",
                    "--source-dir", str(src_ok),
                    "--output-filepath", str(zip_out),
                )
                zip_members = {}
                if zip_out.is_file():
                    with zipfile.ZipFile(zip_out, "r") as zf:
                        for name in sorted(zf.namelist()):
                            if not name.endswith("/"):
                                zip_members[name] = zf.read(name).decode("utf-8", errors="replace").strip()

                r_inst = run_cmd(
                    "--offline-mode", "-c", "extension", "install-file",
                    "-r", "user_default", "-e", str(zip_out),
                )
                r_list_after_inst = run_cmd("--offline-mode", "-c", "extension", "list")
                ext_dir = home_dir / "exts" / "user_default" / "local_probe_ext"
                installed_files = {}
                if ext_dir.is_dir():
                    for fn in ("blender_manifest.toml", "__init__.py"):
                        fp = ext_dir / fn
                        if fp.is_file():
                            installed_files[fn] = fp.read_text(encoding="utf-8", errors="replace").strip()
                r_probe_inst = run_cmd("--python-expr", check_py, factory=False)
                probe_inst = parse_probe(r_probe_inst.stdout)

                r_rm = run_cmd("--offline-mode", "-c", "extension", "remove", "local_probe_ext")
                r_list_after_rm = run_cmd("--offline-mode", "-c", "extension", "list")
                ext_dir_exists_after_rm = ext_dir.exists()
                r_probe_rm = run_cmd("--python-expr", check_py, factory=False)
                probe_rm = parse_probe(r_probe_rm.stdout)

                streams = {}
                for k_name, proc_r in (
                    ("help", r_help),
                    ("validate_ok", r_val_ok),
                    ("validate_bad", r_val_bad),
                    ("build", r_build),
                    ("install", r_inst),
                    ("list_after_inst", r_list_after_inst),
                    ("probe_inst", r_probe_inst),
                    ("remove", r_rm),
                    ("list_after_rm", r_list_after_rm),
                    ("probe_rm", r_probe_rm),
                ):
                    streams[k_name] = {
                        "stdout": norm_stream(proc_r.stdout),
                        "stderr": norm_stream(proc_r.stderr),
                    }

                res = {
                    "help_rc": r_help.returncode,
                    "help_has_extension": "extension" in r_help.stdout.lower(),
                    "validate_ok_rc": r_val_ok.returncode,
                    "validate_bad_rc": r_val_bad.returncode,
                    "validate_bad_mentions_version": "version" in (r_val_bad.stdout + r_val_bad.stderr).lower(),
                    "build_rc": r_build.returncode,
                    "zip_created": zip_out.is_file(),
                    "zip_members": sorted(zip_members.keys()),
                    "manifest_exact": zip_members.get("blender_manifest.toml", "") == manifest_text.strip(),
                    "init_exact": zip_members.get("__init__.py", "") == init_text.strip(),
                    "install_rc": r_inst.returncode,
                    "list_after_inst_rc": r_list_after_inst.returncode,
                    "listed_after_inst": parse_listed_ids(r_list_after_inst.stdout),
                    "listed_entries_after_inst": parse_listed_entries(r_list_after_inst.stdout),
                    "installed_manifest_exact": installed_files.get("blender_manifest.toml", "") == manifest_text.strip(),
                    "installed_init_exact": installed_files.get("__init__.py", "") == init_text.strip(),
                    "probe_inst_rc": r_probe_inst.returncode,
                    "probe_inst_ok": bool(probe_inst.get("ok")),
                    "probe_inst_loaded": probe_inst.get("loaded"),
                    "probe_inst_enabled": probe_inst.get("enabled"),
                    "probe_inst_marker": probe_inst.get("marker"),
                    "remove_rc": r_rm.returncode,
                    "list_after_rm_rc": r_list_after_rm.returncode,
                    "listed_after_rm": parse_listed_ids(r_list_after_rm.stdout),
                    "listed_entries_after_rm": parse_listed_entries(r_list_after_rm.stdout),
                    "ext_dir_exists_after_rm": ext_dir_exists_after_rm,
                    "probe_rm_rc": r_probe_rm.returncode,
                    "probe_rm_ok": bool(probe_rm.get("ok")),
                    "probe_rm_loaded": probe_rm.get("loaded"),
                    "probe_rm_enabled": probe_rm.get("enabled"),
                    "probe_rm_marker": probe_rm.get("marker"),
                    "streams": streams,
                }
                (work / "result.json").write_text(json.dumps(res, sort_keys=True, indent=2) + "\n", encoding="utf-8")
            finally:
                for d in (home_dir, src_ok, src_bad):
                    shutil.rmtree(d, ignore_errors=True)
            """
        },
        expect={
            "rc": 0,
            "sub_invocations": 10,
            "required_files": ["result.json"],
            "assert_json": [
                {
                    "file": "result.json",
                    "equals": {
                        "help_rc": 0,
                        "help_has_extension": True,
                        "probe_inst_ok": True,
                        "probe_rm_ok": True,
                        "validate_ok_rc": 0,
                        "validate_bad_rc": 1,
                        "validate_bad_mentions_version": True,
                        "build_rc": 0,
                        "zip_created": True,
                        "manifest_exact": True,
                        "init_exact": True,
                        "install_rc": 0,
                        "list_after_inst_rc": 0,
                        "listed_after_inst": ["local_probe_ext"],
                        "installed_manifest_exact": True,
                        "installed_init_exact": True,
                        "probe_inst_rc": 0,
                        "probe_inst_loaded": True,
                        "probe_inst_enabled": True,
                        "probe_inst_marker": "local_probe_ok_v1",
                        "remove_rc": 0,
                        "list_after_rm_rc": 0,
                        "listed_after_rm": [],
                        "ext_dir_exists_after_rm": False,
                        "probe_rm_rc": 0,
                        "probe_rm_loaded": False,
                        "probe_rm_enabled": False,
                        "probe_rm_marker": None,
                    },
                }
            ],
        },
    )


def gen_blend_io(root: Path) -> None:
    py_case(
        root,
        "blend_io",
        "save_load_compress_pack",
        """
        import bpy, hashlib, json
        import numpy as np
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, location=(1, 2, 3))
        obj = bpy.context.active_object
        obj.name = "PackedSphere"
        obj["custom_int"] = 42
        obj["custom_str"] = "hello_blender"
        obj["custom_vec"] = [1.5, 2.5, 3.5]
        img = bpy.data.images.new("GenTex", width=16, height=16)
        pix = []
        for y in range(16):
            for x in range(16):
                pix.extend([x / 15.0, y / 15.0, 0.5, 1.0])
        img.pixels = pix
        img.pack()
        img.use_fake_user = True
        bpy.ops.wm.save_as_mainfile(filepath="plain.blend", compress=False)
        bpy.ops.wm.save_as_mainfile(filepath="zstd.blend", compress=True)
        plain_magic = open("plain.blend", "rb").read(7).hex()
        zstd_magic = open("zstd.blend", "rb").read(4).hex()
        bpy.ops.wm.open_mainfile(filepath="zstd.blend")
        o = bpy.data.objects["PackedSphere"]
        im2 = bpy.data.images["GenTex"]
        arr = np.empty(len(im2.pixels), dtype=np.float32)
        im2.pixels.foreach_get(arr)
        q = np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
        res = {
            "loc": [round(v, 5) for v in o.location],
            "verts": len(o.data.vertices),
            "custom_int": o["custom_int"],
            "custom_str": o["custom_str"],
            "custom_vec": list(o["custom_vec"]),
            "plain_magic": plain_magic,
            "zstd_magic": zstd_magic,
            "img_packed": im2.packed_file is not None,
            "img_size": list(im2.size),
            "img_pixel_sha256": hashlib.sha256(q.tobytes()).hexdigest(),
            "img_pixel_mean": [round(float(v), 4) for v in arr.reshape(-1, 4).mean(axis=0)],
        }
        open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "blend_io",
        "read_reference_compressed",
        """
        import bpy, hashlib, json, os
        import numpy as np
        bpy.ops.wm.open_mainfile(filepath=os.path.join(os.environ.get("CASE_IN", "."), "ref_compressed.blend"))
        o = bpy.data.objects["RefCompressedTorus"]
        im = bpy.data.images["RefPackedTex"]
        arr = np.empty(len(im.pixels), dtype=np.float32)
        im.pixels.foreach_get(arr)
        q = np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
        xs = [v.co.x for v in o.data.vertices]
        ys = [v.co.y for v in o.data.vertices]
        zs = [v.co.z for v in o.data.vertices]
        res = {
            "loc": [round(v, 5) for v in o.location],
            "verts": len(o.data.vertices),
            "polys": len(o.data.polygons),
            "bbox": [round(min(xs), 4), round(max(xs), 4), round(min(ys), 4), round(max(ys), 4), round(min(zs), 4), round(max(zs), 4)],
            "tag": o["ref_tag"],
            "code": o["ref_code"],
            "img_packed": im.packed_file is not None,
            "img_size": list(im.size),
            "img_pixel_sha256": hashlib.sha256(q.tobytes()).hexdigest(),
        }
        open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "blend_io",
        "library_link_and_override",
        """
        import bpy, json, os
        bpy.ops.mesh.primitive_monkey_add(location=(0, 0, 1))
        suz = bpy.context.active_object
        suz.name = "LibMonkey"
        col = bpy.data.collections.new("LibCol")
        bpy.context.scene.collection.children.link(col)
        col.objects.link(suz)
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath("lib.blend"))

        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath("main_override.blend"))
        with bpy.data.libraries.load("//lib.blend", link=True, relative=True) as (src, dst):
            dst.objects = ["LibMonkey"]
        linked = bpy.data.objects["LibMonkey"]
        bpy.context.scene.collection.objects.link(linked)
        override = linked.override_create(remap_local_usages=True)
        override.location = (5.0, 0.0, 2.0)
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath("main_override.blend"), relative_remap=True)

        bpy.ops.wm.open_mainfile(filepath=os.path.abspath("main_override.blend"))
        local_ov = next((o for o in bpy.data.objects if o.name == "LibMonkey" and o.library is None), None)
        linked_ref = next((o for o in bpy.data.objects if o.name == "LibMonkey" and o.library is not None), None)
        res = {
            "has_local_override": local_ov is not None and local_ov.override_library is not None,
            "has_linked_ref": linked_ref is not None and not getattr(linked_ref, "is_missing", False),
            "has_ref_lib": (local_ov.override_library.reference.library is not None) if (local_ov and local_ov.override_library) else False,
            "scene_has_override": local_ov in list(bpy.context.scene.objects) if local_ov else False,
            "loc": [round(v, 4) for v in local_ov.location] if local_ov else [],
            "linked_loc": [round(v, 4) for v in linked_ref.location] if linked_ref else [],
            "verts": len(local_ov.data.vertices) if local_ov else 0,
        }
        open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
        expect={
            "required_files": ["lib.blend", "main_override.blend", "result.json"],
            "assert_json": [{"file": "result.json", "equals": {"has_local_override": True, "has_linked_ref": True, "has_ref_lib": True, "scene_has_override": True}}],
        },
    )
    py_case(
        root,
        "blend_io",
        "multi_scene_viewlayers_orphan_purge",
        """
        import bpy, json, os
        s2 = bpy.data.scenes.new("SecondScene")
        s2.view_layers.new("ExtraLayer")
        c = bpy.data.objects["Cube"]
        col = bpy.data.collections.new("EditedGroup")
        bpy.context.scene.collection.children.link(col)
        col.objects.link(c)
        mat = bpy.data.materials.new("EditedMat")
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes["Principled BSDF"]
        bsdf.inputs["Base Color"].default_value = (0.15, 0.65, 0.85, 1.0)
        bsdf.inputs["Metallic"].default_value = 0.75
        tex = nt.nodes.new("ShaderNodeTexChecker")
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        c.data.materials.append(mat)
        c.location = (1.0, 0.0, 0.0); c.keyframe_insert("location", frame=1)
        c.location = (4.0, 2.0, 0.0); c.keyframe_insert("location", frame=12)
        bpy.data.meshes.new("OrphanMesh")
        bpy.data.materials.new("OrphanMat")
        m2 = bpy.data.meshes.new("FakeUserMesh")
        m2.use_fake_user = True
        before = len(bpy.data.meshes)
        bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
        after = len(bpy.data.meshes)
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath("multi.blend"))
        # Reopen from disk to prove FakeUserMesh, material graph, animation, and collection membership persist
        bpy.ops.wm.open_mainfile(filepath=os.path.abspath("multi.blend"))
        sc_main = bpy.context.scene
        orig_frame = sc_main.frame_current
        c_re = bpy.data.objects["Cube"]
        anim_samples = {}
        for fr in (1, 6, 12):
            sc_main.frame_set(fr)
            dg = bpy.context.evaluated_depsgraph_get()
            loc = c_re.evaluated_get(dg).matrix_world.translation
            anim_samples[str(fr)] = [round(loc.x, 4), round(loc.y, 4), round(loc.z, 4)]
        sc_main.frame_set(orig_frame)
        s2_re = bpy.data.scenes["SecondScene"]
        res = {
            "scenes": sorted(s.name for s in bpy.data.scenes),
            "s2_layers": sorted(l.name for l in s2_re.view_layers),
            "meshes_before": before,
            "meshes_after": after,
            "fake_kept": "FakeUserMesh" in bpy.data.meshes and bpy.data.meshes["FakeUserMesh"].use_fake_user,
            "orphan_gone": "OrphanMesh" not in bpy.data.meshes,
            "edited_col_objs": sorted(o.name for o in bpy.data.collections["EditedGroup"].objects),
            "mat_links": len(bpy.data.materials["EditedMat"].node_tree.links),
            "actions": len(bpy.data.actions),
            "anim_samples": anim_samples,
        }
        open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
    )


def gen_pyapi(root: Path) -> None:
    py_case(
        root,
        "pyapi",
        "mathutils_vectors_matrices_rotations",
        """
        import json, math
        from mathutils import Vector, Matrix, Euler, Quaternion, Color
        v1 = Vector((1.0, 2.0, 3.0))
        v2 = Vector((4.0, -1.0, 2.0))
        m = Matrix.Translation((1, 2, 3)) @ Matrix.Rotation(math.pi / 4, 4, 'Z') @ Matrix.Scale(2.0, 4)
        loc, rot, sca = m.decompose()
        e = Euler((0.3, 0.5, 0.7), 'XYZ')
        q = e.to_quaternion()
        c = Color((0.2, 0.4, 0.8))
        res = {
            "dot": round(v1.dot(v2), 6),
            "cross": [round(x, 6) for x in v1.cross(v2)],
            "det": round(m.determinant(), 6),
            "inv_ok": (m @ m.inverted() - Matrix.Identity(4)).median_scale < 1e-5,
            "loc": [round(x, 5) for x in loc],
            "q": [round(x, 5) for x in q],
            "hsv": [round(x, 5) for x in c.hsv],
        }
        open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "pyapi",
        "mathutils_noise_geometry_kdtree_bvh",
        """
        import json
        from mathutils import Vector, noise, geometry, kdtree, bvhtree
        kd = kdtree.KDTree(5)
        for i in range(5):
            kd.insert(Vector((float(i), float(i * 2), 0.0)), i)
        kd.balance()
        co, idx, dist = kd.find(Vector((2.1, 4.1, 0.0)))
        verts = [Vector((0,0,0)), Vector((1,0,0)), Vector((1,1,0)), Vector((0,1,0))]
        polys = [(0,1,2,3)]
        bvh = bvhtree.BVHTree.FromPolygons(verts, polys)
        hit_loc, hit_norm, hit_idx, hit_dist = bvh.ray_cast(Vector((0.5, 0.5, 2.0)), Vector((0, 0, -1)))
        res = {
            "noise": round(noise.noise(Vector((1.2, 3.4, 5.6))), 6),
            "turbulence": round(noise.turbulence(Vector((1.2, 3.4, 5.6)), 3, False), 6),
            "voronoi_len": len(noise.voronoi(Vector((1.0, 2.0, 3.0)))),
            "area": round(geometry.area_tri(verts[0], verts[1], verts[2]), 6),
            "kd_idx": idx,
            "bvh_hit": [round(x, 5) for x in hit_loc],
            "bvh_dist": round(hit_dist, 5),
        }
        open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "pyapi",
        "props_collection_enum",
        """
        import bpy, json

        class MyItem(bpy.types.PropertyGroup):
            label: bpy.props.StringProperty(default="item")
            val: bpy.props.FloatProperty(default=1.5, min=0.0, max=10.0)
            vec: bpy.props.FloatVectorProperty(size=3, default=(1.0, 2.0, 3.0))
            flag: bpy.props.BoolProperty(default=True)
            mode: bpy.props.EnumProperty(items=[("A", "A", ""), ("B", "B", "")], default="A")

        bpy.utils.register_class(MyItem)
        bpy.types.Scene.my_items = bpy.props.CollectionProperty(type=MyItem)
        it = bpy.context.scene.my_items.add()
        it.label = "first"; it.val = 3.25; it.mode = "B"
        res = {"item": [it.label, it.val, list(it.vec), it.flag, it.mode]}
        del bpy.types.Scene.my_items
        bpy.utils.unregister_class(MyItem)
        open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "pyapi",
        "custom_operator_register",
        """
        import bpy, json

        class MyOp(bpy.types.Operator):
            bl_idname = "test_harvest.custom_op"
            bl_label = "Custom Harvest Op"
            scale: bpy.props.FloatProperty(default=2.0)
            def execute(self, context):
                context.active_object.scale = (self.scale, self.scale, self.scale)
                return {'FINISHED'}

        bpy.utils.register_class(MyOp)
        bpy.ops.test_harvest.custom_op(scale=3.0)
        res = {"scale": [round(x, 5) for x in bpy.context.active_object.scale]}
        bpy.utils.unregister_class(MyOp)
        open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "pyapi",
        "imbuf_load_resize_crop_write",
        """
        import bpy, imbuf, json, os
        img = bpy.data.images.new("Seed", width=64, height=48, alpha=True)
        img.pixels = [0.25, 0.5, 0.75, 1.0] * (64 * 48)
        sc = bpy.context.scene
        sc.render.image_settings.file_format = 'PNG'
        src_path = os.path.abspath("ib_src.png")
        img.save_render(filepath=src_path, scene=sc)
        ib = imbuf.load(src_path)
        ib.resize((32, 24))
        ib.crop((0, 0), (15, 15))
        ib_path = os.path.abspath("ib_out.png")
        imbuf.write(ib, filepath=ib_path)
        ib2 = imbuf.load(ib_path)
        open("result.json", "w").write(json.dumps({"ib_size": list(ib2.size)}, sort_keys=True))
        """,
    )
    py_case(
        root,
        "pyapi",
        "msgbus_callbacks",
        """
        import bpy, json

        owner = object()
        hits = []
        state = {"stage": 0, "before_clear": 0}
        cube = bpy.data.objects["Cube"]

        def on_loc(tag):
            hits.append([tag, round(float(cube.location.x), 3)])

        def tick():
            st = state["stage"]
            if st == 0:
                bpy.msgbus.subscribe_rna(
                    key=(bpy.types.Object, "location"),
                    owner=owner,
                    args=("loc_changed",),
                    notify=on_loc,
                )
                cube.location.x = 3.5
                bpy.msgbus.publish_rna(key=(bpy.types.Object, "location"))
                state["stage"] = 1
                return 0.25
            if st == 1:
                state["before_clear"] = len(hits)
                bpy.msgbus.clear_by_owner(owner)
                cube.location.x = 7.0
                bpy.msgbus.publish_rna(key=(bpy.types.Object, "location"))
                state["stage"] = 2
                return 0.25
            res = {
                "hits_before_clear": state["before_clear"],
                "hits_after_clear": len(hits),
                "unchanged_after_clear": len(hits) == state["before_clear"],
                "hits": hits,
            }
            open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
            bpy.ops.wm.quit_blender()
            return None

        bpy.app.timers.register(tick, first_interval=0.35)
        """,
        kind="gui",
        extra_args="--window-geometry 0 0 640 480",
        expect={
            "required_files": ["result.json"],
            "assert_json": [{"file": "result.json", "equals": {"unchanged_after_clear": True}, "gt": {"hits_before_clear": 0}}],
        },
    )
    py_case(
        root,
        "pyapi",
        "gpu_offscreen_readback",
        """
        import bpy, gpu, json

        def tick():
            off = gpu.types.GPUOffScreen(16, 16)
            with off.bind():
                fb = gpu.state.active_framebuffer_get()
                fb.clear(color=(0.25, 0.5, 0.75, 1.0))
            buf = off.texture_color.read()
            scale = 255.0 if isinstance(buf[0][0][0], int) else 1.0
            center = [round(float(v) / scale, 2) for v in buf[8][8]]
            corner = [round(float(v) / scale, 2) for v in buf[0][0]]
            off.free()
            res = {"center": center, "corner": corner, "width": 16, "height": 16}
            open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
            bpy.ops.wm.quit_blender()
            return None

        bpy.app.timers.register(tick, first_interval=0.35)
        """,
        kind="gui",
        extra_args="--window-geometry 0 0 640 480",
        expect={
            "required_files": ["result.json"],
            "assert_json": [{"file": "result.json", "equals": {"width": 16, "height": 16}}],
        },
    )
    py_case(
        root,
        "pyapi",
        "blf_text_metrics",
        """
        import blf, bpy, json, traceback

        def tick():
            try:
                blf.size(0, 24.0)
                w_long, h_long = blf.dimensions(0, "Blender432")
                w_short, h_short = blf.dimensions(0, "A")
                res = {
                    "long_dim": [round(float(w_long), 2), round(float(h_long), 2)],
                    "short_dim": [round(float(w_short), 2), round(float(h_short), 2)],
                    "wider": bool(w_long > w_short > 0.0 and h_long > 0.0),
                }
                open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
            except Exception:
                traceback.print_exc()
            finally:
                bpy.ops.wm.quit_blender()
            return None

        bpy.app.timers.register(tick, first_interval=0.35)
        """,
        kind="gui",
        extra_args="--window-geometry 0 0 640 480",
        expect={
            "required_files": ["result.json"],
            "assert_json": [{"file": "result.json", "equals": {"wider": True}}],
        },
    )


def gen_bmesh_edit(root: Path) -> None:
    py_case(
        root,
        "bmesh_edit",
        "primitives_all",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        prims = [
            ("plane", lambda: bpy.ops.mesh.primitive_plane_add(location=(0,0,0))),
            ("cube", lambda: bpy.ops.mesh.primitive_cube_add(location=(3,0,0))),
            ("circle", lambda: bpy.ops.mesh.primitive_circle_add(vertices=16, fill_type='NGON', location=(6,0,0))),
            ("uv_sphere", lambda: bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, location=(0,3,0))),
            ("ico_sphere", lambda: bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, location=(3,3,0))),
            ("cylinder", lambda: bpy.ops.mesh.primitive_cylinder_add(vertices=16, location=(6,3,0))),
            ("cone", lambda: bpy.ops.mesh.primitive_cone_add(vertices=16, location=(0,6,0))),
            ("torus", lambda: bpy.ops.mesh.primitive_torus_add(major_segments=24, minor_segments=12, location=(3,6,0))),
            ("grid", lambda: bpy.ops.mesh.primitive_grid_add(x_subdivisions=5, y_subdivisions=5, location=(6,6,0))),
            ("monkey", lambda: bpy.ops.mesh.primitive_monkey_add(location=(9,0,0))),
        ]
        stats = {}
        for name, fn in prims:
            fn()
            o = bpy.context.active_object
            stats[name] = [len(o.data.vertices), len(o.data.edges), len(o.data.polygons)]
        bpy.ops.wm.obj_export(filepath="prims.obj")
        open("stats.json", "w").write(json.dumps(stats, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "bmesh_edit",
        "bmesh_ops_comprehensive",
        """
        import bpy, bmesh, json, math

        def _mesh_geo(me):
            verts = [[round(float(v.co.x), 4), round(float(v.co.y), 4), round(float(v.co.z), 4)] for v in me.vertices]
            s_verts = sorted(verts)
            edges = sorted(([verts[e.vertices[0]], verts[e.vertices[1]]] if verts[e.vertices[0]] <= verts[e.vertices[1]] else [verts[e.vertices[1]], verts[e.vertices[0]]]) for e in me.edges)
            polys = []
            for p in me.polygons:
                coords = [verts[vi] for vi in p.vertices]
                if coords:
                    mi = min(range(len(coords)), key=lambda i: coords[i])
                    polys.append(coords[mi:] + coords[:mi])
            polys.sort()
            return {
                "v": len(verts), "e": len(edges), "p": len(polys),
                "verts": s_verts if len(s_verts) <= 256 else s_verts[:: max(1, len(s_verts) // 128)],
                "edges": edges if len(edges) <= 256 else edges[:: max(1, len(edges) // 128)],
                "polys": polys if len(polys) <= 256 else polys[:: max(1, len(polys) // 128)],
            }

        def run_op(name, fn):
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=2.0)
            fn(bm)
            bm.normal_update()
            me = bpy.data.meshes.new(name)
            bm.to_mesh(me)
            bm.free()
            valid = me.validate(verbose=False)
            out = _mesh_geo(me)
            out["valid"] = bool(valid)
            bpy.data.meshes.remove(me)
            return out

        res = {}
        res["subdivide"] = run_op("sub", lambda bm: bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=2, use_grid_fill=True))
        res["bevel"] = run_op("bev", lambda bm: bmesh.ops.bevel(bm, geom=bm.edges[:], offset=0.2, segments=3, affect='EDGES'))
        res["inset"] = run_op("ins", lambda bm: bmesh.ops.inset_individual(bm, faces=bm.faces[:], thickness=0.2, depth=0.1))
        res["inset_region"] = run_op("insr", lambda bm: bmesh.ops.inset_region(bm, faces=bm.faces[:], thickness=0.15, depth=0.05))
        res["extrude"] = run_op("ext", lambda bm: bmesh.ops.extrude_face_region(bm, geom=bm.faces[:]))
        res["triangulate"] = run_op("tri", lambda bm: bmesh.ops.triangulate(bm, faces=bm.faces[:]))
        res["poke"] = run_op("poke", lambda bm: bmesh.ops.poke(bm, faces=bm.faces[:]))
        res["bisect"] = run_op("bis", lambda bm: bmesh.ops.bisect_plane(bm, geom=bm.verts[:]+bm.edges[:]+bm.faces[:], plane_co=(0,0,0), plane_no=(1,1,1), clear_inner=True))
        res["convex_hull"] = run_op("hull", lambda bm: (bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.5), bmesh.ops.convex_hull(bm, input=bm.verts[:])))
        res["smooth"] = run_op("sm", lambda bm: (bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=2, use_grid_fill=True), bmesh.ops.smooth_vert(bm, verts=bm.verts[:], factor=0.5)))
        res["smooth_laplacian"] = run_op("sml", lambda bm: (bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=2, use_grid_fill=True), bmesh.ops.smooth_laplacian_vert(bm, verts=bm.verts[:], lambda_factor=0.5)))
        res["spin"] = run_op("spin", lambda bm: bmesh.ops.spin(bm, geom=bm.faces[:1], cent=(2,0,0), axis=(0,0,1), angle=math.pi, steps=6))
        res["dissolve_degenerate"] = run_op("dis", lambda bm: bmesh.ops.dissolve_degenerate(bm, edges=bm.edges[:], dist=0.001))
        res["symmetrize"] = run_op("sym", lambda bm: (bmesh.ops.translate(bm, verts=bm.verts[:], vec=(0.5, 0, 0)), bmesh.ops.symmetrize(bm, input=bm.verts[:]+bm.edges[:]+bm.faces[:], direction='X')))
        res["split_edges"] = run_op("spl", lambda bm: bmesh.ops.split_edges(bm, edges=bm.edges[:]))
        res["remove_doubles"] = run_op("rd", lambda bm: (bmesh.ops.split_edges(bm, edges=bm.edges[:]), bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.01)))
        res["recalc_normals"] = run_op("rn", lambda bm: bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:]))
        res["unsubdivide"] = run_op("unsub", lambda bm: (bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=2, use_grid_fill=True), bmesh.ops.unsubdivide(bm, verts=bm.verts[:], iterations=2)))
        res["solidify"] = run_op("sol", lambda bm: bmesh.ops.solidify(bm, geom=bm.faces[:], thickness=0.1))
        res["wireframe"] = run_op("wf", lambda bm: bmesh.ops.wireframe(bm, faces=bm.faces[:], thickness=0.05))
        res["beautify"] = run_op("bt", lambda bm: (bmesh.ops.triangulate(bm, faces=bm.faces[:]), bmesh.ops.beautify_fill(bm, faces=bm.faces[:], edges=bm.edges[:])))
        open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "bmesh_edit",
        "uv_unwrap_and_pack",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_monkey_add()
        obj = bpy.context.active_object
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.uv.smart_project(angle_limit=1.15)
        bpy.ops.uv.cube_project()
        bpy.ops.uv.cylinder_project()
        bpy.ops.uv.sphere_project()
        bpy.ops.uv.lightmap_pack()
        bpy.ops.uv.seams_from_islands()
        bpy.ops.uv.unwrap(method='ANGLE_BASED')
        bpy.ops.uv.unwrap(method='CONFORMAL')
        bpy.ops.uv.unwrap(method='MINIMUM_STRETCH', iterations=5)
        bpy.ops.uv.average_islands_scale()
        bpy.ops.uv.pack_islands()
        bpy.ops.uv.minimize_stretch(iterations=5)
        bpy.ops.object.mode_set(mode='OBJECT')
        uv_layer = obj.data.uv_layers.active
        uvs = [(round(d.uv.x, 4), round(d.uv.y, 4)) for d in uv_layer.data[:16]]
        bpy.ops.wm.obj_export(filepath="uv_monkey.obj", export_uv=True, export_normals=True)
        res = {"v": len(obj.data.vertices), "p": len(obj.data.polygons), "uv_count": len(uv_layer.data), "sample": uvs}
        open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "bmesh_edit",
        "loopcut_and_knife_project",
        """
        import bpy, json, traceback
        from mathutils import Euler

        def tick():
            try:
                area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
                reg = next(r for r in area.regions if r.type == 'WINDOW')
                cube = bpy.data.objects["Cube"]
                bpy.ops.object.mode_set(mode='EDIT')
                with bpy.context.temp_override(area=area, region=reg):
                    bpy.ops.mesh.loopcut_slide(
                        MESH_OT_loopcut={"number_cuts": 2, "object_index": 0, "edge_index": 0, "mesh_select_mode_init": (True, False, False)},
                        TRANSFORM_OT_edge_slide={"value": 0.0},
                    )
                def _geo(me):
                    verts = [[round(float(v.co.x), 4), round(float(v.co.y), 4), round(float(v.co.z), 4)] for v in me.vertices]
                    edges = sorted(([verts[e.vertices[0]], verts[e.vertices[1]]] if verts[e.vertices[0]] <= verts[e.vertices[1]] else [verts[e.vertices[1]], verts[e.vertices[0]]]) for e in me.edges)
                    polys = []
                    for p in me.polygons:
                        cs = [verts[vi] for vi in p.vertices]
                        mi = min(range(len(cs)), key=lambda i: cs[i])
                        polys.append(cs[mi:] + cs[:mi])
                    polys.sort()
                    return {"v": len(verts), "e": len(edges), "p": len(polys), "verts": sorted(verts), "edges": edges, "polys": polys}

                bpy.ops.object.mode_set(mode='OBJECT')
                lc = _geo(cube.data)

                bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
                bpy.ops.mesh.primitive_plane_add(size=4.0, location=(0, 0, 0))
                target = bpy.context.active_object
                bpy.ops.mesh.primitive_circle_add(vertices=6, radius=0.8, location=(0, 0, 2.0))
                cutter = bpy.context.active_object
                bpy.ops.object.select_all(action='DESELECT')
                target.select_set(True); bpy.context.view_layer.objects.active = target
                bpy.ops.object.mode_set(mode='EDIT')
                cutter.select_set(True)
                with bpy.context.temp_override(area=area, region=reg):
                    rv3d = area.spaces.active.region_3d
                    rv3d.view_perspective = 'ORTHO'
                    rv3d.view_rotation = Euler((0.0, 0.0, 0.0)).to_quaternion()
                    rv3d.view_location = (0.0, 0.0, 0.0)
                    rv3d.view_distance = 10.0
                    rv3d.update()
                    bpy.ops.mesh.knife_project(cut_through=True)
                bpy.ops.object.mode_set(mode='OBJECT')
                kp = _geo(target.data)
                res = {"loopcut": lc, "knife_project": kp, "lc_verts": lc["v"], "kp_verts": kp["v"]}
                open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
            except Exception:
                traceback.print_exc()
            finally:
                bpy.ops.wm.quit_blender()
            return None

        bpy.app.timers.register(tick, first_interval=0.4)
        """,
        kind="gui",
        extra_args="--window-geometry 0 0 800 600",
        expect={
            "required_files": ["result.json"],
            "assert_json": [{"file": "result.json", "gt": {"lc_verts": 12, "kp_verts": 8}}],
        },
    )
    py_case(
        root,
        "bmesh_edit",
        "editmode_mesh_operators",
        """
        import bpy, json, math
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_monkey_add()
        obj = bpy.context.active_object
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.mesh.subdivide(number_cuts=1)
        bpy.ops.mesh.bevel(offset=0.015, segments=1)
        bpy.ops.mesh.poke()
        bpy.ops.mesh.quads_convert_to_tris()
        bpy.ops.mesh.tris_convert_to_quads()
        bpy.ops.mesh.beautify_fill()
        bpy.ops.mesh.normals_make_consistent(inside=False)
        bpy.ops.mesh.flip_normals()
        bpy.ops.mesh.normals_make_consistent(inside=False)
        bpy.ops.mesh.mark_seam(clear=False)
        bpy.ops.mesh.mark_sharp(clear=False)
        bpy.ops.mesh.select_mode(type='EDGE')
        bpy.ops.mesh.edges_select_sharp(sharpness=0.5)
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.mesh.select_nth(skip=1, nth=2)
        bpy.ops.mesh.select_more()
        bpy.ops.mesh.select_less()
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.mesh.remove_doubles(threshold=0.001)
        bpy.ops.mesh.symmetrize(direction='NEGATIVE_X')
        bpy.ops.mesh.bisect(plane_co=(0, 0, 0), plane_no=(0, 0, 1), clear_inner=False, clear_outer=False)
        bpy.ops.object.mode_set(mode='OBJECT')
        bpy.ops.wm.obj_export(filepath="edited_monkey.obj", export_uv=True, export_normals=True)
        res = {"v": len(obj.data.vertices), "e": len(obj.data.edges), "p": len(obj.data.polygons)}
        open("result.json", "w").write(json.dumps(res, sort_keys=True))
        """,
    )


def gen_modifiers(root: Path) -> None:
    # Split into clean per-modifier / per-group cases so every modifier is independently graded & isolated
    gen_specs = {
        "array": "m = o.modifiers.new('M', 'ARRAY'); m.count = 4; m.relative_offset_displace = (1.2, 0, 0)",
        "bevel_edge": "m = o.modifiers.new('M', 'BEVEL'); m.width = 0.15; m.segments = 3; m.profile = 0.7",
        "bevel_vert": "m = o.modifiers.new('M', 'BEVEL'); m.affect = 'VERTICES'; m.width = 0.2; m.segments = 2",
        "boolean_exact_diff": "bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8, radius=1.1, location=(0.6,0.4,0.3)); c=bpy.context.active_object; m=o.modifiers.new('M','BOOLEAN'); m.solver='EXACT'; m.operation='DIFFERENCE'; m.object=c",
        "boolean_exact_union": "bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8, radius=1.1, location=(0.6,0.4,0.3)); c=bpy.context.active_object; m=o.modifiers.new('M','BOOLEAN'); m.solver='EXACT'; m.operation='UNION'; m.object=c",
        "boolean_fast_intersect": "bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8, radius=1.1, location=(0.6,0.4,0.3)); c=bpy.context.active_object; m=o.modifiers.new('M','BOOLEAN'); m.solver='FAST'; m.operation='INTERSECT'; m.object=c",
        "build": "bpy.context.scene.frame_set(50); m=o.modifiers.new('M','BUILD'); m.frame_start=1; m.frame_duration=100",
        "decimate_collapse": "m=o.modifiers.new('M','DECIMATE'); m.decimate_type='COLLAPSE'; m.ratio=0.5",
        "decimate_unsubdiv": "m=o.modifiers.new('M','DECIMATE'); m.decimate_type='UNSUBDIV'; m.iterations=2",
        "decimate_planar": "m=o.modifiers.new('M','DECIMATE'); m.decimate_type='DISSOLVE'; m.angle_limit=0.2",
        "edge_split": "m=o.modifiers.new('M','EDGE_SPLIT'); m.split_angle=0.5",
        "mask": "vg=o.vertex_groups.new(name='G'); vg.add([0,1,2,3], 1.0, 'REPLACE'); m=o.modifiers.new('M','MASK'); m.vertex_group='G'",
        "mirror": "o.location=(1.5,0,0); m=o.modifiers.new('M','MIRROR'); m.use_axis=(True,True,False); m.use_bisect_axis=(True,False,False)",
        "remesh_blocks": "m=o.modifiers.new('M','REMESH'); m.mode='BLOCKS'; m.octree_depth=3",
        "remesh_smooth": "m=o.modifiers.new('M','REMESH'); m.mode='SMOOTH'; m.octree_depth=3",
        "remesh_sharp": "m=o.modifiers.new('M','REMESH'); m.mode='SHARP'; m.octree_depth=3",
        "multires": "m=o.modifiers.new('M','MULTIRES'); bpy.ops.object.multires_subdivide(modifier='M', mode='CATMULL_CLARK'); bpy.ops.object.multires_subdivide(modifier='M', mode='CATMULL_CLARK')",
        "screw": "m=o.modifiers.new('M','SCREW'); m.steps=8; m.screw_offset=1.0",
        "skin": "o.modifiers.new('M','SKIN')",
        "solidify_simple": "m=o.modifiers.new('M','SOLIDIFY'); m.solidify_mode='EXTRUDE'; m.thickness=0.1",
        "solidify_complex": "m=o.modifiers.new('M','SOLIDIFY'); m.solidify_mode='NON_MANIFOLD'; m.thickness=0.1",
        "subsurf_catmull": "m=o.modifiers.new('M','SUBSURF'); m.subdivision_type='CATMULL_CLARK'; m.levels=2; m.render_levels=2",
        "subsurf_simple": "m=o.modifiers.new('M','SUBSURF'); m.subdivision_type='SIMPLE'; m.levels=2; m.render_levels=2",
        "triangulate": "m=o.modifiers.new('M','TRIANGULATE'); m.quad_method='BEAUTY'",
        "weld": "import bmesh; bm=bmesh.new(); bm.from_mesh(o.data); bmesh.ops.duplicate(bm, geom=bm.verts[:]+bm.edges[:]+bm.faces[:]); [setattr(v.co,'x',v.co.x+0.01) for v in bm.verts[8:]]; bm.to_mesh(o.data); bm.free(); m=o.modifiers.new('M','WELD'); m.merge_threshold=0.05",
        "wireframe": "m=o.modifiers.new('M','WIREFRAME'); m.thickness=0.08",
    }
    for name, setup in gen_specs.items():
        base_prim = "bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12)" if name.startswith("decimate") else "bpy.ops.mesh.primitive_cube_add(size=2.0)"
        py_case(
            root,
            "modifiers_gen",
            name,
            f"""
            import bpy, json
            bpy.ops.wm.read_factory_settings(use_empty=True)
            {base_prim}
            o = bpy.context.active_object
            {setup}
            dg = bpy.context.evaluated_depsgraph_get()
            ev = o.evaluated_get(dg)
            me = ev.to_mesh()
            me.calc_loop_triangles()
            xs = [v.co.x for v in me.vertices] or [0.0]
            ys = [v.co.y for v in me.vertices] or [0.0]
            zs = [v.co.z for v in me.vertices] or [0.0]
            signed_vol = 0.0
            surface_area = 0.0
            norm_abs = [0.0, 0.0, 0.0]
            for lt in me.loop_triangles:
                v0 = me.vertices[lt.vertices[0]].co
                v1 = me.vertices[lt.vertices[1]].co
                v2 = me.vertices[lt.vertices[2]].co
                signed_vol += v0.dot(v1.cross(v2)) / 6.0
                cr = (v1 - v0).cross(v2 - v0)
                area = cr.length * 0.5
                surface_area += area
                if area > 1e-12:
                    nrm = cr.normalized()
                    norm_abs[0] += abs(nrm.x) * area
                    norm_abs[1] += abs(nrm.y) * area
                    norm_abs[2] += abs(nrm.z) * area
            verts_r = [[round(float(v.co.x), 4), round(float(v.co.y), 4), round(float(v.co.z), 4)] for v in me.vertices]
            s_verts = sorted(verts_r)
            edges_r = sorted(([verts_r[e.vertices[0]], verts_r[e.vertices[1]]] if verts_r[e.vertices[0]] <= verts_r[e.vertices[1]] else [verts_r[e.vertices[1]], verts_r[e.vertices[0]]]) for e in me.edges)
            polys_r = []
            for p in me.polygons:
                cs = [verts_r[vi] for vi in p.vertices]
                if cs:
                    mi = min(range(len(cs)), key=lambda i: cs[i])
                    polys_r.append(cs[mi:] + cs[:mi])
            polys_r.sort()
            out = {{
                "v": len(me.vertices), "e": len(me.edges), "p": len(me.polygons),
                "tris": len(me.loop_triangles),
                "bbox": [round(min(xs),4), round(max(xs),4), round(min(ys),4), round(max(ys),4), round(min(zs),4), round(max(zs),4)],
                "vert_sum": [round(sum(xs), 4), round(sum(ys), 4), round(sum(zs), 4)],
                "vert_l2": [
                    round(sum(x*x for x in xs), 4), round(sum(y*y for y in ys), 4), round(sum(z*z for z in zs), 4),
                    round(sum(x*y for x,y in zip(xs,ys)), 4), round(sum(y*z for y,z in zip(ys,zs)), 4), round(sum(z*x for z,x in zip(zs,xs)), 4),
                ],
                "signed_vol": round(signed_vol, 4),
                "surface_area": round(surface_area, 4),
                "norm_area": [round(norm_abs[0], 4), round(norm_abs[1], 4), round(norm_abs[2], 4)],
                "verts": s_verts if len(s_verts) <= 512 else s_verts[:: max(1, len(s_verts) // 256)],
                "edges": edges_r if len(edges_r) <= 512 else edges_r[:: max(1, len(edges_r) // 256)],
                "polys": polys_r if len(polys_r) <= 512 else polys_r[:: max(1, len(polys_r) // 256)],
            }}
            ev.to_mesh_clear()
            open("result.json", "w").write(json.dumps(out, sort_keys=True, indent=2))
            """,
        )

    def_specs = {
        "cast_sphere": "m=o.modifiers.new('M','CAST'); m.cast_type='SPHERE'; m.factor=0.7",
        "cast_cylinder": "m=o.modifiers.new('M','CAST'); m.cast_type='CYLINDER'; m.factor=0.7",
        "simple_deform_twist": "o.scale=(1.5, 0.5, 2.0); bpy.ops.object.transform_apply(scale=True); m=o.modifiers.new('M','SIMPLE_DEFORM'); m.deform_method='TWIST'; m.angle=1.2",
        "simple_deform_bend": "m=o.modifiers.new('M','SIMPLE_DEFORM'); m.deform_method='BEND'; m.angle=0.8",
        "simple_deform_taper": "m=o.modifiers.new('M','SIMPLE_DEFORM'); m.deform_method='TAPER'; m.factor=0.5",
        "simple_deform_stretch": "m=o.modifiers.new('M','SIMPLE_DEFORM'); m.deform_method='STRETCH'; m.factor=0.5",
        "displace_clouds": "t=bpy.data.textures.new('C','CLOUDS'); m=o.modifiers.new('M','DISPLACE'); m.texture=t; m.strength=0.3",
        "displace_voronoi": "t=bpy.data.textures.new('V','VORONOI'); m=o.modifiers.new('M','DISPLACE'); m.texture=t; m.strength=0.25",
        "smooth": "m=o.modifiers.new('M','SMOOTH'); m.factor=0.5; m.iterations=4",
        "laplacian_smooth": "m=o.modifiers.new('M','LAPLACIANSMOOTH'); m.lambda_factor=0.5; m.iterations=2",
        "corrective_smooth": "o.data.vertices[0].co *= 2.4; m0=o.modifiers.new('D','SIMPLE_DEFORM'); m0.deform_method='BEND'; m0.angle=1.1; m=o.modifiers.new('M','CORRECTIVE_SMOOTH'); m.factor=0.8; m.iterations=6",
        "wave": "bpy.context.scene.frame_set(10); m=o.modifiers.new('M','WAVE'); m.height=0.4",
        "shrinkwrap_nearest": "bpy.ops.mesh.primitive_uv_sphere_add(radius=1.5, location=(0.35, -0.25, 0.2), rotation=(0.3, 0.2, 0.1)); tgt=bpy.context.active_object; m=o.modifiers.new('M','SHRINKWRAP'); m.wrap_method='NEAREST_SURFACEPOINT'; m.target=tgt",
        "shrinkwrap_project": "bpy.ops.mesh.primitive_uv_sphere_add(radius=1.5, location=(0.35, -0.25, 0.2), rotation=(0.3, 0.2, 0.1)); tgt=bpy.context.active_object; m=o.modifiers.new('M','SHRINKWRAP'); m.wrap_method='PROJECT'; m.target=tgt",
        "lattice": "bpy.ops.object.add(type='LATTICE'); lat=bpy.context.active_object; lat.scale=(3,3,3); lat.data.points[0].co_deform.x+=0.6; m=o.modifiers.new('M','LATTICE'); m.object=lat",
        "curve_deform": "bpy.ops.curve.primitive_bezier_curve_add(); crv=bpy.context.active_object; m=o.modifiers.new('M','CURVE'); m.object=crv",
        "warp": "bpy.ops.object.empty_add(location=(0,0,-1)); e1=bpy.context.active_object; bpy.ops.object.empty_add(location=(0.5,0.2,1)); e2=bpy.context.active_object; m=o.modifiers.new('M','WARP'); m.object_from=e1; m.object_to=e2",
        "weighted_normal": "o.data.vertices[0].co.x *= 1.8; m=o.modifiers.new('M','WEIGHTED_NORMAL'); m.weight=70",
        "normal_edit": "bpy.ops.object.empty_add(location=(1.5,0.8,2.0)); tgt=bpy.context.active_object; m=o.modifiers.new('M','NORMAL_EDIT'); m.mode='DIRECTIONAL'; m.target=tgt",
        "vertex_weight_edit_mix": "vg1=o.vertex_groups.new(name='A'); vg2=o.vertex_groups.new(name='B'); [vg1.add([i], (i % 7)/6.0, 'REPLACE') for i in range(len(o.data.vertices))]; [vg2.add([i], 0.25, 'REPLACE') for i in range(len(o.data.vertices))]; m1=o.modifiers.new('M1','VERTEX_WEIGHT_EDIT'); m1.vertex_group='A'; m1.falloff_type='SMOOTH'; m2=o.modifiers.new('M2','VERTEX_WEIGHT_MIX'); m2.vertex_group_a='A'; m2.vertex_group_b='B'; m2.mix_mode='ADD'",
        "uv_project": "bpy.ops.object.empty_add(location=(0.5,0.3,2.5), rotation=(0.2,0.1,0.4)); e=bpy.context.active_object; m=o.modifiers.new('M','UV_PROJECT'); m.projectors[0].object=e",
    }
    for name, setup in def_specs.items():
        py_case(
            root,
            "modifiers_def",
            name,
            f"""
            import bpy, json
            bpy.ops.wm.read_factory_settings(use_empty=True)
            bpy.ops.mesh.primitive_cube_add(size=2.0)
            o = bpy.context.active_object
            s = o.modifiers.new("Sub", 'SUBSURF'); s.levels = 2; s.render_levels = 2
            bpy.ops.object.modifier_apply(modifier="Sub")
            {setup}
            dg = bpy.context.evaluated_depsgraph_get()
            ev = o.evaluated_get(dg)
            me = ev.to_mesh()
            xs = [v.co.x for v in me.vertices] or [0.0]
            ys = [v.co.y for v in me.vertices] or [0.0]
            zs = [v.co.z for v in me.vertices] or [0.0]
            verts_r = [[round(float(v.co.x), 4), round(float(v.co.y), 4), round(float(v.co.z), 4)] for v in me.vertices]
            s_verts = sorted(verts_r)
            edges_r = sorted(([verts_r[e.vertices[0]], verts_r[e.vertices[1]]] if verts_r[e.vertices[0]] <= verts_r[e.vertices[1]] else [verts_r[e.vertices[1]], verts_r[e.vertices[0]]]) for e in me.edges)
            polys_r = []
            for p in me.polygons:
                cs = [verts_r[vi] for vi in p.vertices]
                if cs:
                    mi = min(range(len(cs)), key=lambda i: cs[i])
                    polys_r.append(cs[mi:] + cs[:mi])
            polys_r.sort()
            out = {{
                "v": len(me.vertices), "e": len(me.edges), "p": len(me.polygons),
                "bbox": [round(min(xs),4), round(max(xs),4), round(min(ys),4), round(max(ys),4), round(min(zs),4), round(max(zs),4)],
                "vert_l2": [
                    round(sum(x*x for x in xs), 4), round(sum(y*y for y in ys), 4), round(sum(z*z for z in zs), 4),
                    round(sum(x*y for x,y in zip(xs,ys)), 4), round(sum(y*z for y,z in zip(ys,zs)), 4), round(sum(z*x for z,x in zip(zs,xs)), 4),
                ],
                "verts": s_verts,
                "edges": edges_r,
                "polys": polys_r,
            }}
            if {name!r} in ("weighted_normal", "normal_edit"):
                cn = me.corner_normals
                cn_canon = []
                for p in me.polygons:
                    cs = [[*verts_r[vi], round(float(cn[li].vector.x), 4), round(float(cn[li].vector.y), 4), round(float(cn[li].vector.z), 4)] for vi, li in zip(p.vertices, p.loop_indices)]
                    mi = min(range(len(cs)), key=lambda i: cs[i])
                    cn_canon.append(cs[mi:] + cs[:mi])
                cn_canon.sort()
                out["corner_normals_canon"] = cn_canon
            if {name!r} == "uv_project" and me.uv_layers.active:
                uvs = me.uv_layers.active.data
                uv_canon = []
                for p in me.polygons:
                    cs = [[*verts_r[vi], round(float(uvs[li].uv.x), 4), round(float(uvs[li].uv.y), 4)] for vi, li in zip(p.vertices, p.loop_indices)]
                    mi = min(range(len(cs)), key=lambda i: cs[i])
                    uv_canon.append(cs[mi:] + cs[:mi])
                uv_canon.sort()
                out["uv_canon"] = uv_canon
            if {name!r} == "vertex_weight_edit_mix":
                vw_canon = sorted([*verts_r[i], round(float(next((g.weight for g in v.groups if g.group == 0), 0.0)), 4)] for i, v in enumerate(me.vertices))
                out["vg0_canon"] = vw_canon
            ev.to_mesh_clear()
            open("result.json", "w").write(json.dumps(out, sort_keys=True, indent=2))
            """,
        )


def gen_curves_gp(root: Path) -> None:
    py_case(
        root,
        "curves_gp",
        "curves_surfaces_metaballs_text",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.curve.primitive_bezier_circle_add(location=(0,0,0))
        c = bpy.context.active_object
        c.data.extrude = 0.2; c.data.bevel_depth = 0.05; c.data.resolution_u = 8

        bpy.ops.curve.primitive_nurbs_path_add(location=(0,-3,0))
        np_obj = bpy.context.active_object; np_obj.data.bevel_depth = 0.1

        bpy.ops.surface.primitive_nurbs_surface_torus_add(location=(3,0,0))
        surf = bpy.context.active_object

        bpy.ops.object.metaball_add(type='BALL', location=(6,0,0))
        mb = bpy.context.active_object
        e2 = mb.data.elements.new(type='CAPSULE'); e2.co = (0.8, 0, 0); e2.radius = 0.9
        e3 = mb.data.elements.new(type='BALL'); e3.co = (0, 0.8, 0); e3.use_negative = True
        e4 = mb.data.elements.new(type='CUBE'); e4.co = (0, -0.8, 0)

        bpy.ops.object.text_add(location=(0,3,0))
        txt = bpy.context.active_object
        txt.data.body = "BLENDER 4.3"
        txt.data.extrude = 0.1; txt.data.bevel_depth = 0.02

        dg = bpy.context.evaluated_depsgraph_get()
        stats = {}
        for o in (c, np_obj, surf, mb, txt):
            ev = o.evaluated_get(dg)
            me = ev.to_mesh()
            stats[o.name] = [len(me.vertices), len(me.polygons)]
            ev.to_mesh_clear()
        bpy.ops.wm.obj_export(filepath="curves_text_mb.obj")
        open("stats.json", "w").write(json.dumps(stats, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "curves_gp",
        "grease_pencil_v3_modifiers",
        """
        import bpy, json
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.object.grease_pencil_add(type='MONKEY', location=(0, 0, 0))
        gp = bpy.context.active_object
        for mtype in (
            'GREASE_PENCIL_SMOOTH',
            'GREASE_PENCIL_SUBDIV',
            'GREASE_PENCIL_THICKNESS',
            'GREASE_PENCIL_OFFSET',
            'GREASE_PENCIL_MIRROR',
            'GREASE_PENCIL_ARRAY',
            'GREASE_PENCIL_OPACITY',
            'GREASE_PENCIL_TINT',
        ):
            gp.modifiers.new(mtype, mtype)
        dg = bpy.context.evaluated_depsgraph_get()
        ev = gp.evaluated_get(dg)
        n_layers = len(ev.data.layers)
        n_frames = sum(len(ly.frames) for ly in ev.data.layers)
        n_strokes = 0
        n_points = 0
        layer_shapes = []
        for ly in ev.data.layers:
            dr = ly.current_frame().drawing if (ly.current_frame() and ly.current_frame().drawing) else None
            st_out = []
            if dr is not None:
                n_strokes += len(dr.strokes)
                for st in dr.strokes:
                    n_points += len(st.points)
                    pts = [[round(float(p.position.x), 3), round(float(p.position.y), 3), round(float(p.position.z), 3), round(float(getattr(p, "radius", 0.0)), 4), round(float(getattr(p, "opacity", 1.0)), 3)] for p in st.points]
                    st_out.append({"cyclic": bool(getattr(st, "cyclic", False)), "mat": int(getattr(st, "material_index", 0)), "pts": pts if len(pts) <= 32 else pts[:: max(1, len(pts) // 16)]})
            layer_shapes.append({"name": ly.name, "strokes": st_out if len(st_out) <= 48 else st_out[:: max(1, len(st_out) // 24)]})
        res = {
            "layers": n_layers,
            "frames": n_frames,
            "modifiers": len(gp.modifiers),
            "strokes": n_strokes,
            "points": n_points,
            "shapes": layer_shapes,
        }
        open("res.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
        expect={
            "required_files": ["res.json"],
            "assert_json": [{"file": "res.json", "equals": {"modifiers": 8}, "gt": {"strokes": 10, "points": 50}}],
        },
    )
    py_case(
        root,
        "curves_gp",
        "grease_pencil_v3_svg_export",
        r"""
        import bpy, json, math, os, xml.etree.ElementTree as ET
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.object.camera_add(location=(0.0, -5.0, 0.0), rotation=(math.pi / 2.0, 0.0, 0.0))
        cam = bpy.context.active_object
        cam.data.type = 'ORTHO'
        cam.data.ortho_scale = 4.0
        sc = bpy.context.scene
        sc.camera = cam
        sc.render.resolution_x = 320
        sc.render.resolution_y = 240
        sc.render.resolution_percentage = 100
        bpy.ops.object.grease_pencil_add(type='STROKE', location=(0, 0, 0))
        gp = bpy.context.active_object
        bpy.context.view_layer.update()
        bpy.ops.wm.grease_pencil_export_svg(filepath=os.path.abspath("gp.svg"), use_fill=True)
        svg_root = ET.parse("gp.svg").getroot()
        paths = [el for el in svg_root.iter() if el.tag.endswith(("path", "polygon", "polyline"))]
        dg = bpy.context.evaluated_depsgraph_get()
        ev = gp.evaluated_get(dg)
        n_strokes = sum(
            len(ly.current_frame().drawing.strokes)
            for ly in ev.data.layers
            if ly.current_frame() and ly.current_frame().drawing
        )
        n_points = sum(
            sum(len(st.points) for st in ly.current_frame().drawing.strokes)
            for ly in ev.data.layers
            if ly.current_frame() and ly.current_frame().drawing
        )
        def _canon_svg_len(raw: str):
            import re
            s = raw.strip()
            m = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z%]*)", s)
            if not m:
                return s
            val = round(float(m.group(1)), 4)
            unit = m.group(2).lower()
            if unit in ("", "px"):
                return val
            return [val, unit]

        res = {
            "layers": len(ev.data.layers),
            "strokes": n_strokes,
            "points": n_points,
            "svg_paths": len(paths),
            "svg_width": _canon_svg_len(svg_root.attrib.get("width", "")),
            "svg_height": _canon_svg_len(svg_root.attrib.get("height", "")),
        }
        open("res.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
        expect={
            "required_files": ["gp.svg", "res.json"],
            "assert_json": [{"file": "res.json", "gt": {"svg_paths": 0, "strokes": 0, "points": 2}}],
        },
    )
    svg_fixture = """
    <svg xmlns="http://www.w3.org/2000/svg" width="200" height="200" viewBox="0 0 200 200">
      <rect x="20" y="20" width="80" height="60" fill="#cc3322" stroke="#112233" stroke-width="3"/>
      <path d="M 120 30 C 160 30 180 90 140 140 L 110 120 Z" fill="#2288cc"/>
      <circle cx="60" cy="140" r="25" fill="#44aa44"/>
    </svg>
    """
    py_case(
        root,
        "curves_gp",
        "svg_import_curves",
        """
        import bpy, json, os
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.import_curve.svg(filepath=os.path.abspath(os.path.join(os.environ.get("CASE_IN", "."), "shapes.svg")))
        curves = sorted((o for o in bpy.data.objects if o.type == 'CURVE'), key=lambda x: x.name)
        dg = bpy.context.evaluated_depsgraph_get()
        summary = []
        for c in curves:
            ev = c.evaluated_get(dg)
            me = ev.to_mesh()
            xs = [v.co.x for v in me.vertices] or [0.0]
            ys = [v.co.y for v in me.vertices] or [0.0]
            spline_pts = []
            for sp in c.data.splines:
                if sp.type == 'BEZIER':
                    pts = [[round(float(bp.co.x), 4), round(float(bp.co.y), 4), round(float(bp.co.z), 4)] for bp in sp.bezier_points]
                else:
                    pts = [[round(float(pt.co.x), 4), round(float(pt.co.y), 4), round(float(pt.co.z), 4)] for pt in sp.points]
                spline_pts.append({"type": sp.type, "cyclic": bool(sp.use_cyclic_u), "pts": pts})
            ordered_verts = [[round(float(v.co.x), 4), round(float(v.co.y), 4), round(float(v.co.z), 4)] for v in me.vertices]
            ordered_edges = [[ordered_verts[e.vertices[0]], ordered_verts[e.vertices[1]]] for e in me.edges]
            summary.append({
                "splines": len(c.data.splines),
                "spline_types": sorted(s.type for s in c.data.splines),
                "cyclic": [bool(s.use_cyclic_u) for s in c.data.splines],
                "verts": len(me.vertices),
                "bbox_xy": [round(min(xs), 4), round(max(xs), 4), round(min(ys), 4), round(max(ys), 4)],
                "spline_pts": spline_pts,
                "eval_edges": ordered_edges if len(ordered_edges) <= 128 else ordered_edges[:: max(1, len(ordered_edges) // 64)],
            })
            ev.to_mesh_clear()
        summary.sort(key=lambda d: (d["bbox_xy"], d["verts"]))
        open("res.json", "w").write(json.dumps({"count": len(summary), "curves": summary}, sort_keys=True, indent=2))
        """,
        extra_files={"shapes.svg": svg_fixture},
    )
    py_case(
        root,
        "curves_gp",
        "svg_import_grease_pencil",
        """
        import bpy, json, os
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.wm.grease_pencil_import_svg(filepath=os.path.abspath(os.path.join(os.environ.get("CASE_IN", "."), "shapes.svg")))
        gps = sorted((o for o in bpy.data.objects if o.type == 'GREASEPENCIL'), key=lambda x: x.name)
        items = []
        for g in gps:
            layers = []
            for lay in g.data.layers:
                strokes = 0
                pts = 0
                st_shapes = []
                if lay.current_frame() and lay.current_frame().drawing:
                    drw = lay.current_frame().drawing
                    strokes = len(drw.strokes)
                    for s in drw.strokes:
                        pts += len(s.points)
                        spts = [[round(float(p.position.x), 4), round(float(p.position.y), 4), round(float(p.position.z), 4), round(float(getattr(p, "radius", 0.0)), 4), round(float(getattr(p, "opacity", 1.0)), 3)] for p in s.points]
                        st_shapes.append({"cyclic": bool(getattr(s, "cyclic", False)), "mat": int(getattr(s, "material_index", 0)), "pts": spts if len(spts) <= 64 else spts[:: max(1, len(spts) // 32)]})
                layers.append({"name": lay.name, "strokes": strokes, "points": pts, "shapes": st_shapes})
            items.append({"layers": len(layers), "materials": len(g.data.materials), "layer_stats": layers})
        open("res.json", "w").write(json.dumps({"count": len(items), "gp": items}, sort_keys=True, indent=2))
        """,
        extra_files={"shapes.svg": svg_fixture},
    )
    py_case(
        root,
        "curves_gp",
        "editcurve_and_surface_ops",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.curve.primitive_bezier_curve_add(location=(0, 0, 0))
        c = bpy.context.active_object
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.curve.select_all(action='SELECT')
        bpy.ops.curve.subdivide(number_cuts=3)
        bpy.ops.curve.handle_type_set(type='AUTOMATIC')
        bpy.ops.curve.handle_type_set(type='VECTOR')
        bpy.ops.curve.handle_type_set(type='ALIGNED')
        bpy.ops.curve.smooth()
        bpy.ops.curve.smooth_tilt()
        bpy.ops.curve.smooth_radius()
        bpy.ops.curve.switch_direction()
        bpy.ops.curve.cyclic_toggle()
        bpy.ops.curve.extrude_move(TRANSFORM_OT_translate={"value": (0.5, 0.5, 0.5)})
        bpy.ops.curve.select_all(action='SELECT')
        bpy.ops.curve.normals_make_consistent()
        bpy.ops.object.mode_set(mode='OBJECT')
        c.data.bevel_depth = 0.08
        bpy.ops.object.convert(target='MESH')
        res = {"v": len(c.data.vertices), "e": len(c.data.edges), "p": len(c.data.polygons)}
        bpy.ops.wm.obj_export(filepath="editcurve.obj")
        open("res.json", "w").write(json.dumps(res, sort_keys=True))
        """,
    )
    py_case(
        root,
        "curves_gp",
        "grease_pencil_edit_and_lineart_shaderfx",
        """
        import bpy, json, os
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_monkey_add(location=(0, 0, 0.8))
        bpy.ops.mesh.primitive_cube_add(size=1.2, location=(1.8, 0.5, 0.6))
        bpy.ops.object.camera_add(location=(0, -5.0, 2.0), rotation=(1.2, 0, 0))
        bpy.context.scene.camera = bpy.context.active_object

        bpy.ops.object.grease_pencil_add(type='STROKE', location=(0, 0, 0))
        gp = bpy.context.active_object
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.grease_pencil.select_all(action='SELECT')
        bpy.ops.grease_pencil.stroke_subdivide(number_cuts=2)
        bpy.ops.grease_pencil.stroke_smooth(iterations=2)
        bpy.ops.grease_pencil.stroke_simplify()
        bpy.ops.object.mode_set(mode='OBJECT')

        la = gp.modifiers.new("LineArt", 'LINEART')
        la.source_type = 'SCENE'
        la.target_layer = gp.data.layers[0].name
        la.target_material = gp.data.materials[0]
        la.use_crease = True
        la.use_contour = True
        la.use_intersection = True

        for fx in ('FX_BLUR', 'FX_COLORIZE', 'FX_GLOW', 'FX_RIM', 'FX_SHADOW', 'FX_WAVE'):
            try:
                gp.shader_effects.new(fx, fx)
            except Exception:
                pass

        sc = bpy.context.scene
        sc.render.engine = 'BLENDER_WORKBENCH'
        sc.render.resolution_x = 160; sc.render.resolution_y = 120; sc.render.resolution_percentage = 100
        sc.render.image_settings.file_format = 'PNG'
        sc.render.filepath = os.path.abspath("lineart.png")
        bpy.ops.render.render(write_still=True)
        dg = bpy.context.evaluated_depsgraph_get()
        ev = gp.evaluated_get(dg)
        open("res.json", "w").write(json.dumps({"layers": len(ev.data.layers), "fx": len(gp.shader_effects)}, sort_keys=True))
        """,
        kind="gl",
    )


def gen_geo_nodes(root: Path) -> None:
    py_case(
        root,
        "geo_nodes",
        "procedural_mesh_curve_instances_fields",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_plane_add()
        obj = bpy.context.active_object
        mod = obj.modifiers.new("GN", 'NODES')
        ng = bpy.data.node_groups.new("HarvestGN", 'GeometryNodeTree')
        ng.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
        mod.node_group = ng
        N, L = ng.nodes, ng.links
        out = N.new('NodeGroupOutput')

        grid = N.new('GeometryNodeMeshGrid')
        grid.inputs['Size X'].default_value = 4.0; grid.inputs['Size Y'].default_value = 4.0
        grid.inputs['Vertices X'].default_value = 10; grid.inputs['Vertices Y'].default_value = 10
        pos = N.new('GeometryNodeInputPosition')
        noise = N.new('ShaderNodeTexNoise'); noise.inputs['Scale'].default_value = 2.0
        comb = N.new('ShaderNodeCombineXYZ')
        setpos = N.new('GeometryNodeSetPosition')
        L.new(pos.outputs['Position'], noise.inputs['Vector'])
        L.new(noise.outputs['Fac'], comb.inputs['Z'])
        L.new(grid.outputs['Mesh'], setpos.inputs['Geometry'])
        L.new(comb.outputs['Vector'], setpos.inputs['Offset'])

        subdiv = N.new('GeometryNodeSubdivisionSurface'); subdiv.inputs['Level'].default_value = 1
        L.new(setpos.outputs['Geometry'], subdiv.inputs['Mesh'])
        dual = N.new('GeometryNodeDualMesh'); L.new(subdiv.outputs['Mesh'], dual.inputs['Mesh'])
        extrude = N.new('GeometryNodeExtrudeMesh'); extrude.inputs['Offset Scale'].default_value = 0.15
        L.new(dual.outputs['Dual Mesh'], extrude.inputs['Mesh'])

        circle = N.new('GeometryNodeCurvePrimitiveCircle'); circle.inputs['Resolution'].default_value = 12
        resample = N.new('GeometryNodeResampleCurve'); resample.inputs['Count'].default_value = 16
        L.new(circle.outputs['Curve'], resample.inputs['Curve'])
        prof = N.new('GeometryNodeCurvePrimitiveCircle'); prof.inputs['Radius'].default_value = 0.08; prof.inputs['Resolution'].default_value = 6
        c2m = N.new('GeometryNodeCurveToMesh'); c2m.inputs['Fill Caps'].default_value = True
        L.new(resample.outputs['Curve'], c2m.inputs['Curve']); L.new(prof.outputs['Curve'], c2m.inputs['Profile Curve'])

        dist = N.new('GeometryNodeDistributePointsOnFaces'); dist.inputs['Density'].default_value = 2.0; dist.inputs['Seed'].default_value = 7
        L.new(setpos.outputs['Geometry'], dist.inputs['Mesh'])
        ico = N.new('GeometryNodeMeshIcoSphere'); ico.inputs['Radius'].default_value = 0.1
        inst = N.new('GeometryNodeInstanceOnPoints')
        L.new(dist.outputs['Points'], inst.inputs['Points']); L.new(ico.outputs['Mesh'], inst.inputs['Instance'])
        realize = N.new('GeometryNodeRealizeInstances'); L.new(inst.outputs['Instances'], realize.inputs['Geometry'])

        join = N.new('GeometryNodeJoinGeometry')
        L.new(extrude.outputs['Mesh'], join.inputs['Geometry'])
        L.new(c2m.outputs['Mesh'], join.inputs['Geometry'])
        L.new(realize.outputs['Geometry'], join.inputs['Geometry'])
        merge = N.new('GeometryNodeMergeByDistance'); merge.inputs['Distance'].default_value = 0.001
        L.new(join.outputs['Geometry'], merge.inputs['Geometry'])

        store = N.new('GeometryNodeStoreNamedAttribute'); store.data_type = 'FLOAT'; store.inputs['Name'].default_value = "height"
        sep = N.new('ShaderNodeSeparateXYZ'); L.new(pos.outputs['Position'], sep.inputs['Vector'])
        L.new(merge.outputs['Geometry'], store.inputs['Geometry']); L.new(sep.outputs['Z'], store.inputs['Value'])
        L.new(store.outputs['Geometry'], out.inputs['Geometry'])

        dg = bpy.context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(dg)
        me = ev.to_mesh()
        h_attr = me.attributes.get("height")
        h_vals = sorted([round(float(me.vertices[i].co.x), 4), round(float(me.vertices[i].co.y), 4), round(float(me.vertices[i].co.z), 4), round(float(h_attr.data[i].value), 4)] for i in range(len(me.vertices))) if h_attr is not None else []
        stats = {
            "v": len(me.vertices), "e": len(me.edges), "p": len(me.polygons),
            "attrs": {a.name: [a.domain, a.data_type] for a in sorted(me.attributes, key=lambda x: x.name)},
            "height_samples": h_vals if len(h_vals) <= 128 else h_vals[:: max(1, len(h_vals) // 64)],
        }
        ev.to_mesh_clear()
        bpy.ops.wm.obj_export(filepath="gn_mesh.obj")
        open("stats.json", "w").write(json.dumps(stats, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "geo_nodes",
        "simulation_and_repeat_zones",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_cube_add(size=0.5)
        obj = bpy.context.active_object
        mod = obj.modifiers.new("SimGN", 'NODES')
        ng = bpy.data.node_groups.new("SimZoneGN", 'GeometryNodeTree')
        ng.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
        ng.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
        mod.node_group = ng
        N, L = ng.nodes, ng.links
        gin = N.new('NodeGroupInput'); gout = N.new('NodeGroupOutput')
        sim_in = N.new('GeometryNodeSimulationInput'); sim_out = N.new('GeometryNodeSimulationOutput')
        sim_in.pair_with_output(sim_out)
        setpos = N.new('GeometryNodeSetPosition'); setpos.inputs['Offset'].default_value = (0.1, 0.0, 0.05)
        L.new(gin.outputs['Geometry'], sim_in.inputs['Geometry'])
        L.new(sim_in.outputs['Geometry'], setpos.inputs['Geometry'])
        L.new(setpos.outputs['Geometry'], sim_out.inputs['Geometry'])

        rep_in = N.new('GeometryNodeRepeatInput'); rep_out = N.new('GeometryNodeRepeatOutput')
        rep_in.pair_with_output(rep_out); rep_in.inputs['Iterations'].default_value = 3
        sub = N.new('GeometryNodeSubdivideMesh')
        L.new(sim_out.outputs['Geometry'], rep_in.inputs['Geometry'])
        L.new(rep_in.outputs['Geometry'], sub.inputs['Mesh'])
        L.new(sub.outputs['Mesh'], rep_out.inputs['Geometry'])
        L.new(rep_out.outputs['Geometry'], gout.inputs['Geometry'])

        traj = []
        for f in range(1, 6):
            bpy.context.scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            ev = obj.evaluated_get(dg)
            me = ev.to_mesh()
            sv = sorted([round(float(v.co.x), 4), round(float(v.co.y), 4), round(float(v.co.z), 4)] for v in me.vertices)
            cx = sum(p[0] for p in sv) / max(1, len(sv))
            cy = sum(p[1] for p in sv) / max(1, len(sv))
            cz = sum(p[2] for p in sv) / max(1, len(sv))
            traj.append({
                "frame": f, "v": len(sv), "e": len(me.edges), "p": len(me.polygons),
                "centroid": [round(cx, 4), round(cy, 4), round(cz, 4)],
                "verts": sv[:: max(1, len(sv) // 32)],
            })
            ev.to_mesh_clear()
        open("traj.json", "w").write(json.dumps(traj, indent=2))
        """,
    )
    py_case(
        root,
        "geo_nodes",
        "curves_boolean_raycast_proximity_volume",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.active_object
        mod = obj.modifiers.new("GN2", 'NODES')
        ng = bpy.data.node_groups.new("GN2", 'GeometryNodeTree')
        ng.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
        mod.node_group = ng
        N, L = ng.nodes, ng.links
        out = N.new('NodeGroupOutput')

        c1 = N.new('GeometryNodeMeshCone')
        c2 = N.new('GeometryNodeMeshCylinder')
        tf = N.new('GeometryNodeTransform'); tf.inputs['Translation'].default_value = (0.4, 0.2, 0.3)
        L.new(c2.outputs['Mesh'], tf.inputs['Geometry'])
        mb = N.new('GeometryNodeMeshBoolean'); mb.operation = 'UNION'
        L.new(c1.outputs['Mesh'], mb.inputs['Mesh 2'])
        L.new(tf.outputs['Geometry'], mb.inputs['Mesh 2'])

        spiral = N.new('GeometryNodeCurveSpiral')
        trim = N.new('GeometryNodeTrimCurve'); trim.inputs['End'].default_value = 0.75
        fillet = N.new('GeometryNodeFilletCurve')
        L.new(spiral.outputs['Curve'], trim.inputs['Curve'])
        L.new(trim.outputs['Curve'], fillet.inputs['Curve'])
        star = N.new('GeometryNodeCurveStar'); star.inputs['Outer Radius'].default_value = 0.08
        c2m = N.new('GeometryNodeCurveToMesh'); c2m.inputs['Fill Caps'].default_value = True
        L.new(fillet.outputs['Curve'], c2m.inputs['Curve']); L.new(star.outputs['Curve'], c2m.inputs['Profile Curve'])

        subdiv = N.new('GeometryNodeSubdivisionSurface'); subdiv.inputs['Level'].default_value = 1
        L.new(mb.outputs['Mesh'], subdiv.inputs['Mesh'])

        prox = N.new('GeometryNodeProximity'); L.new(c1.outputs['Mesh'], prox.inputs['Geometry'])
        ray = N.new('GeometryNodeRaycast'); L.new(c1.outputs['Mesh'], ray.inputs['Target Geometry'])
        blur = N.new('GeometryNodeBlurAttribute'); L.new(prox.outputs['Distance'], blur.inputs['Value'])
        store = N.new('GeometryNodeStoreNamedAttribute'); store.inputs['Name'].default_value = "prox"
        store_hit = N.new('GeometryNodeStoreNamedAttribute'); store_hit.data_type = 'BOOLEAN'; store_hit.inputs['Name'].default_value = "ray_hit"
        store_dist = N.new('GeometryNodeStoreNamedAttribute'); store_dist.data_type = 'FLOAT'; store_dist.inputs['Name'].default_value = "ray_dist"
        join = N.new('GeometryNodeJoinGeometry')
        L.new(subdiv.outputs['Mesh'], join.inputs['Geometry'])
        L.new(c2m.outputs['Mesh'], join.inputs['Geometry'])
        L.new(join.outputs['Geometry'], store.inputs['Geometry'])
        L.new(blur.outputs['Value'], store.inputs['Value'])
        L.new(store.outputs['Geometry'], store_hit.inputs['Geometry'])
        L.new(ray.outputs['Is Hit'], store_hit.inputs['Value'])
        L.new(store_hit.outputs['Geometry'], store_dist.inputs['Geometry'])
        L.new(ray.outputs['Hit Distance'], store_dist.inputs['Value'])
        L.new(store_dist.outputs['Geometry'], out.inputs['Geometry'])

        dg = bpy.context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(dg)
        me = ev.to_mesh()
        p_attr = me.attributes.get("prox")
        rh_attr = me.attributes.get("ray_hit")
        rd_attr = me.attributes.get("ray_dist")
        samples = sorted(
            [
                round(float(me.vertices[i].co.x), 4),
                round(float(me.vertices[i].co.y), 4),
                round(float(me.vertices[i].co.z), 4),
                round(float(p_attr.data[i].value), 4) if p_attr is not None else None,
                bool(rh_attr.data[i].value) if rh_attr is not None else None,
                round(float(rd_attr.data[i].value), 4) if rd_attr is not None else None,
            ]
            for i in range(len(me.vertices))
        )
        out_stats = {
            "v": len(me.vertices), "e": len(me.edges), "p": len(me.polygons),
            "attrs": {a.name: [a.domain, a.data_type] for a in sorted(me.attributes, key=lambda x: x.name)},
            "samples": samples if len(samples) <= 128 else samples[:: max(1, len(samples) // 64)],
        }
        open("stats.json", "w").write(json.dumps(out_stats, sort_keys=True, indent=2))
        ev.to_mesh_clear()
        """,
    )


def gen_shader_nodes(root: Path) -> None:
    shader_cases = {
        "checker_bump_principled": """
            bpy.ops.mesh.primitive_plane_add(size=8, location=(0, 0, 0))
            o = bpy.context.active_object
            m = bpy.data.materials.new("Checker"); m.use_nodes = True
            N, L = m.node_tree.nodes, m.node_tree.links
            bsdf = N["Principled BSDF"]
            tc = N.new('ShaderNodeTexCoord'); mp = N.new('ShaderNodeMapping')
            chk = N.new('ShaderNodeTexChecker'); chk.inputs['Scale'].default_value = 8.0
            bmp = N.new('ShaderNodeBump')
            L.new(tc.outputs['Object'], mp.inputs['Vector']); L.new(mp.outputs['Vector'], chk.inputs['Vector'])
            L.new(chk.outputs['Color'], bsdf.inputs['Base Color']); L.new(chk.outputs['Fac'], bmp.inputs['Height'])
            L.new(bmp.outputs['Normal'], bsdf.inputs['Normal'])
            o.data.materials.append(m)
        """,
        "voronoi_metallic_coat": """
            bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 0.8), radius=0.9)
            o = bpy.context.active_object
            m = bpy.data.materials.new("VoronoiMetal"); m.use_nodes = True
            N, L = m.node_tree.nodes, m.node_tree.links
            b1 = N["Principled BSDF"]; b1.inputs['Metallic'].default_value = 0.9; b1.inputs['Coat Weight'].default_value = 0.5; b1.inputs['Sheen Weight'].default_value = 0.3
            vor = N.new('ShaderNodeTexVoronoi'); cr = N.new('ShaderNodeValToRGB')
            cr.color_ramp.elements[0].color = (0.1, 0.2, 0.8, 1.0); cr.color_ramp.elements[1].color = (0.9, 0.6, 0.1, 1.0)
            L.new(vor.outputs['Distance'], cr.inputs['Fac']); L.new(cr.outputs['Color'], b1.inputs['Base Color'])
            o.data.materials.append(m)
        """,
        "glass_emission_fresnel": """
            bpy.ops.mesh.primitive_plane_add(size=8, location=(0, 0, 0))
            bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 0.8), radius=0.9)
            o = bpy.context.active_object
            m = bpy.data.materials.new("GlassMix"); m.use_nodes = True
            N, L = m.node_tree.nodes, m.node_tree.links; N.clear()
            out = N.new('ShaderNodeOutputMaterial')
            gl = N.new('ShaderNodeBsdfGlass'); gl.inputs['Roughness'].default_value = 0.05; gl.inputs['IOR'].default_value = 1.5
            em = N.new('ShaderNodeEmission'); em.inputs['Color'].default_value = (0.2, 0.8, 1.0, 1.0); em.inputs['Strength'].default_value = 0.4
            fr = N.new('ShaderNodeFresnel'); mx = N.new('ShaderNodeMixShader')
            L.new(fr.outputs['Fac'], mx.inputs['Fac']); L.new(gl.outputs['BSDF'], mx.inputs[1]); L.new(em.outputs['Emission'], mx.inputs[2]); L.new(mx.outputs['Shader'], out.inputs['Surface'])
            o.data.materials.append(m)
        """,
        "sss_wave_brick_mix": """
            bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 0.8), radius=0.9)
            o = bpy.context.active_object
            m = bpy.data.materials.new("SSSNoise"); m.use_nodes = True
            N, L = m.node_tree.nodes, m.node_tree.links
            b = N["Principled BSDF"]; b.inputs['Subsurface Weight'].default_value = 0.4
            wv = N.new('ShaderNodeTexWave'); br = N.new('ShaderNodeTexBrick')
            mc = N.new('ShaderNodeMix'); mc.data_type = 'RGBA'
            L.new(wv.outputs['Color'], mc.inputs['A']); L.new(br.outputs['Color'], mc.inputs['B']); L.new(mc.outputs['Result'], b.inputs['Base Color'])
            o.data.materials.append(m)
        """,
        "volume_principled": """
            bpy.ops.mesh.primitive_plane_add(size=8, location=(0, 0, 0))
            bpy.ops.mesh.primitive_cube_add(size=1.4, location=(0, 0, 0.8))
            vc = bpy.context.active_object
            mv = bpy.data.materials.new("Vol"); mv.use_nodes = True
            NV, LV = mv.node_tree.nodes, mv.node_tree.links; NV.clear()
            vo = NV.new('ShaderNodeOutputMaterial')
            pv = NV.new('ShaderNodeVolumePrincipled'); pv.inputs['Density'].default_value = 0.8; pv.inputs['Color'].default_value = (0.8, 0.5, 0.2, 1.0)
            LV.new(pv.outputs['Volume'], vo.inputs['Volume'])
            vc.data.materials.append(mv)
        """,
        "world_nishita_sky": """
            bpy.ops.mesh.primitive_monkey_add(location=(0, 0, 0.8))
            w = bpy.context.scene.world; w.use_nodes = True
            WN, WL = w.node_tree.nodes, w.node_tree.links
            bg = WN["Background"]
            sky = WN.new('ShaderNodeTexSky'); sky.sky_type = 'NISHITA'; sky.sun_elevation = 0.5
            WL.new(sky.outputs['Color'], bg.inputs['Color']); bg.inputs['Strength'].default_value = 0.5
        """,
    }
    for name, body in shader_cases.items():
        indented = textwrap.indent(textwrap.dedent(body).strip(), " " * 12).lstrip()
        py_case(
            root,
            "shader_nodes",
            name,
            f"""
            import bpy, os
            bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
            {indented}
            bpy.ops.object.light_add(type='AREA', location=(2.5, -2.5, 3.0), rotation=(0.9, 0, 0.7))
            bpy.context.active_object.data.energy = 120
            bpy.ops.object.camera_add(location=(0, -4.0, 2.0), rotation=(1.2, 0, 0))
            bpy.context.scene.camera = bpy.context.active_object
            sc = bpy.context.scene
            sc.render.engine = 'CYCLES'; sc.cycles.device = 'CPU'
            sc.cycles.samples = 12; sc.cycles.use_denoising = False; sc.cycles.seed = 9
            sc.render.resolution_x = 160; sc.render.resolution_y = 120
            sc.render.filepath = os.path.abspath("out.png")
            bpy.ops.render.render(write_still=True)
            """,
        )


def gen_anim_rig(root: Path) -> None:
    py_case(
        root,
        "anim_rig",
        "fcurves_interp_modifiers",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
        c = bpy.context.active_object
        for f, x, interp in [(1, 0.0, 'BEZIER'), (10, 3.0, 'LINEAR'), (20, 1.0, 'BOUNCE'), (30, 5.0, 'SINE')]:
            c.location.x = x; c.keyframe_insert("location", index=0, frame=f)
            c.animation_data.action.fcurves[0].keyframe_points[-1].interpolation = interp
        fc = c.animation_data.action.fcurves[0]
        fc.modifiers.new('LIMITS').max_y = 4.5
        fc.modifiers.new('STEPPED').frame_step = 2.0
        out = {}
        for f in (1, 5, 10, 15, 20, 25, 30):
            bpy.context.scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            out[str(f)] = round(c.evaluated_get(dg).matrix_world.translation.x, 4)
        open("result.json", "w").write(json.dumps(out, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "anim_rig",
        "skinning_weight_deformation",
        """
        import bpy, json, math
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        # Create a 2-bone armature along Z (0->1 and 1->2)
        bpy.ops.object.armature_add(location=(0, 0, 0))
        arm = bpy.context.active_object
        bpy.ops.object.mode_set(mode='EDIT')
        b0 = arm.data.edit_bones[0]; b0.name = "Root"; b0.head = (0, 0, 0); b0.tail = (0, 0, 1)
        b1 = arm.data.edit_bones.new("Tip"); b1.head = (0, 0, 1); b1.tail = (0, 0, 2); b1.parent = b0
        bpy.ops.object.mode_set(mode='OBJECT')

        # Create subdivided cylinder spanning Z=0..2 bound via ARMATURE modifier with nonuniform weights
        bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=0.3, depth=2.0, location=(0, 0, 1.0))
        mesh_obj = bpy.context.active_object
        s = mesh_obj.modifiers.new("Sub", 'SUBSURF'); s.levels = 1; s.render_levels = 1
        bpy.ops.object.modifier_apply(modifier="Sub")
        vg_r = mesh_obj.vertex_groups.new(name="Root")
        vg_t = mesh_obj.vertex_groups.new(name="Tip")
        for v in mesh_obj.data.vertices:
            wz = (v.co.z + 1.0) / 2.0  # 0 at bottom, 1 at top
            w_tip = max(0.0, min(1.0, wz))
            vg_r.add([v.index], 1.0 - w_tip, 'REPLACE')
            vg_t.add([v.index], w_tip, 'REPLACE')
        mod = mesh_obj.modifiers.new("Rig", 'ARMATURE'); mod.object = arm

        def sample_mesh():
            dg = bpy.context.evaluated_depsgraph_get()
            ev = mesh_obj.evaluated_get(dg)
            me = ev.to_mesh()
            xs = [v.co.x for v in me.vertices]; ys = [v.co.y for v in me.vertices]; zs = [v.co.z for v in me.vertices]
            top_v = sorted(me.vertices, key=lambda v: v.co.z)[-1]
            res = {"bbox": [round(min(xs),4), round(max(xs),4), round(min(ys),4), round(max(ys),4), round(min(zs),4), round(max(zs),4)],
                   "top": [round(top_v.co.x, 4), round(top_v.co.y, 4), round(top_v.co.z, 4)]}
            ev.to_mesh_clear()
            return res

        rest = sample_mesh()
        arm.pose.bones["Tip"].rotation_mode = 'XYZ'
        arm.pose.bones["Tip"].rotation_euler = (0.0, math.radians(60.0), 0.0)
        posed_a = sample_mesh()
        # Shift weight distribution heavily toward Tip and verify deformed mesh changes measurably
        for v in mesh_obj.data.vertices:
            vg_r.add([v.index], 0.1, 'REPLACE')
            vg_t.add([v.index], 0.9, 'REPLACE')
        posed_b = sample_mesh()
        open("result.json", "w").write(json.dumps({"rest": rest, "posed_a": posed_a, "posed_b": posed_b}, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "anim_rig",
        "nla_tracks_strips",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
        c = bpy.context.active_object
        c.location.x = 0.0; c.keyframe_insert("location", index=0, frame=1)
        c.location.x = 4.0; c.keyframe_insert("location", index=0, frame=10)
        track = c.animation_data.nla_tracks.new()
        strip = track.strips.new("MoveStrip", 1, c.animation_data.action)
        strip.repeat = 2.0
        c.animation_data.action = None
        out = {}
        for f in (1, 5, 10, 15, 19):
            bpy.context.scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            out[str(f)] = round(c.evaluated_get(dg).matrix_world.translation.x, 4)
        open("result.json", "w").write(json.dumps(out, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "anim_rig",
        "skinning_weight_deformation",
        """
        import bpy, json, math
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        # Create a 2-bone armature along Z (0->1 and 1->2)
        bpy.ops.object.armature_add(location=(0, 0, 0))
        arm = bpy.context.active_object
        bpy.ops.object.mode_set(mode='EDIT')
        b0 = arm.data.edit_bones[0]; b0.name = "Root"; b0.head = (0, 0, 0); b0.tail = (0, 0, 1)
        b1 = arm.data.edit_bones.new("Tip"); b1.head = (0, 0, 1); b1.tail = (0, 0, 2); b1.parent = b0
        bpy.ops.object.mode_set(mode='OBJECT')

        # Create subdivided cylinder spanning Z=0..2 bound via ARMATURE modifier with nonuniform weights
        bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=0.3, depth=2.0, location=(0, 0, 1.0))
        mesh_obj = bpy.context.active_object
        s = mesh_obj.modifiers.new("Sub", 'SUBSURF'); s.levels = 1; s.render_levels = 1
        bpy.ops.object.modifier_apply(modifier="Sub")
        vg_r = mesh_obj.vertex_groups.new(name="Root")
        vg_t = mesh_obj.vertex_groups.new(name="Tip")
        for v in mesh_obj.data.vertices:
            wz = (v.co.z + 1.0) / 2.0  # 0 at bottom, 1 at top
            w_tip = max(0.0, min(1.0, wz))
            vg_r.add([v.index], 1.0 - w_tip, 'REPLACE')
            vg_t.add([v.index], w_tip, 'REPLACE')
        mod = mesh_obj.modifiers.new("Rig", 'ARMATURE'); mod.object = arm

        def sample_mesh():
            dg = bpy.context.evaluated_depsgraph_get()
            ev = mesh_obj.evaluated_get(dg)
            me = ev.to_mesh()
            xs = [v.co.x for v in me.vertices]; ys = [v.co.y for v in me.vertices]; zs = [v.co.z for v in me.vertices]
            top_v = sorted(me.vertices, key=lambda v: v.co.z)[-1]
            res = {"bbox": [round(min(xs),4), round(max(xs),4), round(min(ys),4), round(max(ys),4), round(min(zs),4), round(max(zs),4)],
                   "top": [round(top_v.co.x, 4), round(top_v.co.y, 4), round(top_v.co.z, 4)]}
            ev.to_mesh_clear()
            return res

        rest = sample_mesh()
        arm.pose.bones["Tip"].rotation_mode = 'XYZ'
        arm.pose.bones["Tip"].rotation_euler = (0.0, math.radians(60.0), 0.0)
        posed_a = sample_mesh()
        # Shift weight distribution heavily toward Tip and verify deformed mesh changes measurably
        for v in mesh_obj.data.vertices:
            vg_r.add([v.index], 0.1, 'REPLACE')
            vg_t.add([v.index], 0.9, 'REPLACE')
        posed_b = sample_mesh()
        open("result.json", "w").write(json.dumps({"rest": rest, "posed_a": posed_a, "posed_b": posed_b}, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "anim_rig",
        "scripted_drivers",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0)); c = bpy.context.active_object
        c.location.x = 0.0; c.keyframe_insert("location", index=0, frame=1)
        c.location.x = 3.0; c.keyframe_insert("location", index=0, frame=20)
        bpy.ops.mesh.primitive_cube_add(location=(0, 2, 0)); d_obj = bpy.context.active_object
        drv = d_obj.driver_add("location", 2).driver; drv.type = 'SCRIPTED'
        v = drv.variables.new(); v.name = "cx"; v.type = 'SINGLE_PROP'
        v.targets[0].id = c; v.targets[0].data_path = "location[0]"
        drv.expression = "sin(cx) * 2.0 + 0.5"
        out = {}
        for f in (1, 10, 20):
            bpy.context.scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            out[str(f)] = round(d_obj.evaluated_get(dg).matrix_world.translation.z, 4)
        open("result.json", "w").write(json.dumps(out, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "anim_rig",
        "skinning_weight_deformation",
        """
        import bpy, json, math
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        # Create a 2-bone armature along Z (0->1 and 1->2)
        bpy.ops.object.armature_add(location=(0, 0, 0))
        arm = bpy.context.active_object
        bpy.ops.object.mode_set(mode='EDIT')
        b0 = arm.data.edit_bones[0]; b0.name = "Root"; b0.head = (0, 0, 0); b0.tail = (0, 0, 1)
        b1 = arm.data.edit_bones.new("Tip"); b1.head = (0, 0, 1); b1.tail = (0, 0, 2); b1.parent = b0
        bpy.ops.object.mode_set(mode='OBJECT')

        # Create subdivided cylinder spanning Z=0..2 bound via ARMATURE modifier with nonuniform weights
        bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=0.3, depth=2.0, location=(0, 0, 1.0))
        mesh_obj = bpy.context.active_object
        s = mesh_obj.modifiers.new("Sub", 'SUBSURF'); s.levels = 1; s.render_levels = 1
        bpy.ops.object.modifier_apply(modifier="Sub")
        vg_r = mesh_obj.vertex_groups.new(name="Root")
        vg_t = mesh_obj.vertex_groups.new(name="Tip")
        for v in mesh_obj.data.vertices:
            wz = (v.co.z + 1.0) / 2.0  # 0 at bottom, 1 at top
            w_tip = max(0.0, min(1.0, wz))
            vg_r.add([v.index], 1.0 - w_tip, 'REPLACE')
            vg_t.add([v.index], w_tip, 'REPLACE')
        mod = mesh_obj.modifiers.new("Rig", 'ARMATURE'); mod.object = arm

        def sample_mesh():
            dg = bpy.context.evaluated_depsgraph_get()
            ev = mesh_obj.evaluated_get(dg)
            me = ev.to_mesh()
            xs = [v.co.x for v in me.vertices]; ys = [v.co.y for v in me.vertices]; zs = [v.co.z for v in me.vertices]
            top_v = sorted(me.vertices, key=lambda v: v.co.z)[-1]
            res = {"bbox": [round(min(xs),4), round(max(xs),4), round(min(ys),4), round(max(ys),4), round(min(zs),4), round(max(zs),4)],
                   "top": [round(top_v.co.x, 4), round(top_v.co.y, 4), round(top_v.co.z, 4)]}
            ev.to_mesh_clear()
            return res

        rest = sample_mesh()
        arm.pose.bones["Tip"].rotation_mode = 'XYZ'
        arm.pose.bones["Tip"].rotation_euler = (0.0, math.radians(60.0), 0.0)
        posed_a = sample_mesh()
        # Shift weight distribution heavily toward Tip and verify deformed mesh changes measurably
        for v in mesh_obj.data.vertices:
            vg_r.add([v.index], 0.1, 'REPLACE')
            vg_t.add([v.index], 0.9, 'REPLACE')
        posed_b = sample_mesh()
        open("result.json", "w").write(json.dumps({"rest": rest, "posed_a": posed_a, "posed_b": posed_b}, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "anim_rig",
        "constraints_suite",
        """
        import bpy, json
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.object.empty_add(location=(2.0, 3.0, 1.0))
        tgt = bpy.context.active_object
        tgt.name = "Target"
        tgt.rotation_euler = (0.45, -0.6, 0.8)
        tgt.scale = (1.5, 0.7, 1.3)

        bpy.ops.curve.primitive_bezier_circle_add(radius=1.2, location=(0.0, 0.0, 0.0))
        path = bpy.context.active_object
        path.name = "ClampPath"

        probes = {}

        def _make(name, loc=(0.0, 0.0, 0.0), rot=(0.0, 0.0, 0.0), scl=(1.0, 1.0, 1.0)):
            bpy.ops.mesh.primitive_cube_add(size=0.4, location=loc)
            o = bpy.context.active_object
            o.name = name
            o.rotation_euler = rot
            o.scale = scl
            probes[name] = o
            return o

        # Copy constraints
        o = _make("copy_loc"); c = o.constraints.new('COPY_LOCATION'); c.target = tgt; c.influence = 0.5
        o = _make("copy_rot"); c = o.constraints.new('COPY_ROTATION'); c.target = tgt; c.influence = 0.6
        o = _make("copy_scl"); c = o.constraints.new('COPY_SCALE'); c.target = tgt; c.influence = 0.6

        # Limit constraints (active min/max clamping)
        o = _make("limit_loc", loc=(4.0, -3.0, 2.5))
        c = o.constraints.new('LIMIT_LOCATION')
        c.use_min_x = c.use_max_x = c.use_min_y = c.use_max_y = c.use_min_z = c.use_max_z = True
        c.min_x, c.max_x, c.min_y, c.max_y, c.min_z, c.max_z = -1.0, 1.5, -1.2, 1.2, -0.5, 1.0

        o = _make("limit_rot", rot=(1.2, -1.1, 1.5))
        c = o.constraints.new('LIMIT_ROTATION')
        c.use_limit_x = c.use_limit_y = c.use_limit_z = True
        c.min_x, c.max_x, c.min_y, c.max_y, c.min_z, c.max_z = -0.4, 0.4, -0.5, 0.5, -0.6, 0.6

        o = _make("limit_scl", scl=(2.5, 0.2, 3.0))
        c = o.constraints.new('LIMIT_SCALE')
        c.use_min_x = c.use_max_x = c.use_min_y = c.use_max_y = c.use_min_z = c.use_max_z = True
        c.min_x, c.max_x, c.min_y, c.max_y, c.min_z, c.max_z = 0.5, 1.5, 0.5, 1.5, 0.5, 1.5

        o = _make("limit_dist", loc=(5.0, 3.0, 1.0))
        c = o.constraints.new('LIMIT_DISTANCE'); c.target = tgt; c.distance = 1.0; c.limit_mode = 'LIMITDIST_INSIDE'

        # Tracking constraints
        o = _make("track_to", loc=(0.0, 0.0, 0.0))
        c = o.constraints.new('TRACK_TO'); c.target = tgt; c.track_axis = 'TRACK_NEGATIVE_Z'; c.up_axis = 'UP_Y'

        o = _make("damped_track", loc=(0.0, 0.0, 0.0))
        c = o.constraints.new('DAMPED_TRACK'); c.target = tgt; c.track_axis = 'TRACK_Y'

        o = _make("locked_track", loc=(0.0, 0.0, 0.0))
        c = o.constraints.new('LOCKED_TRACK'); c.target = tgt; c.track_axis = 'TRACK_Y'; c.lock_axis = 'LOCK_Z'

        # Volume, Floor, Clamp To
        o = _make("maintain_vol", scl=(2.0, 1.0, 1.0))
        c = o.constraints.new('MAINTAIN_VOLUME'); c.free_axis = 'SAMEVOL_X'; c.volume = 1.0

        o = _make("floor", loc=(0.0, 0.0, -1.5))
        c = o.constraints.new('FLOOR'); c.target = tgt; c.floor_location = 'FLOOR_Z'; c.offset = 0.2

        o = _make("clamp_to", loc=(3.0, 0.5, 0.0))
        c = o.constraints.new('CLAMP_TO'); c.target = path

        def _snap():
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            rec = {}
            for k in sorted(probes):
                ev = probes[k].evaluated_get(dg)
                mw = ev.matrix_world
                loc, rot, scl = mw.decompose()
                rm = rot.to_matrix()
                rec[k] = {
                    "loc": [round(loc.x, 4), round(loc.y, 4), round(loc.z, 4)],
                    "rot3": [round(rm[r][c], 4) for r in range(3) for c in range(3)],
                    "scl": [round(scl.x, 4), round(scl.y, 4), round(scl.z, 4)],
                }
            return rec

        pose_a = _snap()
        # Move/rotate/scale target and re-evaluate to verify dynamic target tracking
        tgt.location = (-1.5, 2.0, 2.5)
        tgt.rotation_euler = (-0.3, 0.7, -0.5)
        tgt.scale = (0.8, 1.6, 0.6)
        pose_b = _snap()
        open("result.json", "w").write(json.dumps({"pose_a": pose_a, "pose_b": pose_b, "count": len(probes)}, sort_keys=True, indent=2))
        """,
        expect={"required_files": ["result.json"]},
    )
    py_case(
        root,
        "anim_rig",
        "armature_fk_ik_symmetrize",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.object.empty_add(location=(1.5, 1.0, 1.5)); tgt = bpy.context.active_object
        bpy.ops.object.armature_add(location=(0, 0, 0))
        arm = bpy.context.active_object
        bpy.ops.object.mode_set(mode='EDIT')
        b1 = arm.data.edit_bones[0]; b1.name = "Upper.L"; b1.head = (0,0,0); b1.tail = (0,0,1)
        b2 = arm.data.edit_bones.new("Lower.L"); b2.head = (0,0,1); b2.tail = (0,0,2); b2.parent = b1
        bpy.ops.armature.autoside_names(type='XAXIS')
        bpy.ops.armature.symmetrize()
        bpy.ops.object.mode_set(mode='POSE')
        ik = arm.pose.bones["Lower.L"].constraints.new('IK'); ik.target = tgt; ik.chain_count = 2
        bpy.ops.object.mode_set(mode='OBJECT')
        dg = bpy.context.evaluated_depsgraph_get()
        ea = arm.evaluated_get(dg)
        tip = ea.matrix_world @ ea.pose.bones["Lower.L"].tail
        open("result.json", "w").write(json.dumps({"bones": len(arm.data.bones), "tip": [round(x, 4) for x in tip]}, sort_keys=True))
        """,
    )
    py_case(
        root,
        "anim_rig",
        "itasc_and_spline_ik",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.object.empty_add(location=(1.5, 0.8, 2.2))
        tgt = bpy.context.active_object
        tgt.keyframe_insert("location", frame=1)
        tgt.location = (0.5, -1.2, 2.5)
        tgt.keyframe_insert("location", frame=10)
        bpy.ops.curve.primitive_bezier_curve_add(location=(3, 0, 0))
        crv = bpy.context.active_object
        bpy.ops.object.armature_add(location=(0, 0, 0))
        arm = bpy.context.active_object
        arm.pose.ik_solver = 'ITASC'
        bpy.ops.object.mode_set(mode='EDIT')
        b0 = arm.data.edit_bones[0]; b0.name = "B0"; b0.head = (0,0,0); b0.tail = (0,0,1)
        b1 = arm.data.edit_bones.new("B1"); b1.head = (0,0,1); b1.tail = (0,0,2); b1.parent = b0
        b2 = arm.data.edit_bones.new("B2"); b2.head = (0,0,2); b2.tail = (0,0,3); b2.parent = b1
        s0 = arm.data.edit_bones.new("S0"); s0.head = (3,0,0); s0.tail = (3,0,0.8)
        s1 = arm.data.edit_bones.new("S1"); s1.head = (3,0,0.8); s1.tail = (3,0,1.6); s1.parent = s0
        s2 = arm.data.edit_bones.new("S2"); s2.head = (3,0,1.6); s2.tail = (3,0,2.4); s2.parent = s1
        bpy.ops.object.mode_set(mode='POSE')
        ik = arm.pose.bones["B2"].constraints.new('IK'); ik.target = tgt; ik.chain_count = 3
        sik = arm.pose.bones["S2"].constraints.new('SPLINE_IK'); sik.target = crv; sik.chain_count = 3
        bpy.ops.object.mode_set(mode='OBJECT')
        out = {}
        for mode in ('ANIMATION', 'SIMULATION'):
            arm.pose.ik_param.mode = mode
            pts = []
            for f in (1, 5, 10):
                bpy.context.scene.frame_set(f)
                dg = bpy.context.evaluated_depsgraph_get()
                ea = arm.evaluated_get(dg)
                pts.append([round(x, 4) for x in ea.pose.bones["B2"].tail] + [round(x, 4) for x in ea.pose.bones["S2"].tail])
            out[mode] = pts
        open("result.json", "w").write(json.dumps(out, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "anim_rig",
        "skinning_weight_deformation",
        """
        import bpy, json, math
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        # Create a 2-bone armature along Z (0->1 and 1->2)
        bpy.ops.object.armature_add(location=(0, 0, 0))
        arm = bpy.context.active_object
        bpy.ops.object.mode_set(mode='EDIT')
        b0 = arm.data.edit_bones[0]; b0.name = "Root"; b0.head = (0, 0, 0); b0.tail = (0, 0, 1)
        b1 = arm.data.edit_bones.new("Tip"); b1.head = (0, 0, 1); b1.tail = (0, 0, 2); b1.parent = b0
        bpy.ops.object.mode_set(mode='OBJECT')

        # Create subdivided cylinder spanning Z=0..2 bound via ARMATURE modifier with nonuniform weights
        bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=0.3, depth=2.0, location=(0, 0, 1.0))
        mesh_obj = bpy.context.active_object
        s = mesh_obj.modifiers.new("Sub", 'SUBSURF'); s.levels = 1; s.render_levels = 1
        bpy.ops.object.modifier_apply(modifier="Sub")
        vg_r = mesh_obj.vertex_groups.new(name="Root")
        vg_t = mesh_obj.vertex_groups.new(name="Tip")
        for v in mesh_obj.data.vertices:
            wz = (v.co.z + 1.0) / 2.0  # 0 at bottom, 1 at top
            w_tip = max(0.0, min(1.0, wz))
            vg_r.add([v.index], 1.0 - w_tip, 'REPLACE')
            vg_t.add([v.index], w_tip, 'REPLACE')
        mod = mesh_obj.modifiers.new("Rig", 'ARMATURE'); mod.object = arm

        def sample_mesh():
            dg = bpy.context.evaluated_depsgraph_get()
            ev = mesh_obj.evaluated_get(dg)
            me = ev.to_mesh()
            xs = [v.co.x for v in me.vertices]; ys = [v.co.y for v in me.vertices]; zs = [v.co.z for v in me.vertices]
            top_v = sorted(me.vertices, key=lambda v: v.co.z)[-1]
            res = {"bbox": [round(min(xs),4), round(max(xs),4), round(min(ys),4), round(max(ys),4), round(min(zs),4), round(max(zs),4)],
                   "top": [round(top_v.co.x, 4), round(top_v.co.y, 4), round(top_v.co.z, 4)]}
            ev.to_mesh_clear()
            return res

        rest = sample_mesh()
        arm.pose.bones["Tip"].rotation_mode = 'XYZ'
        arm.pose.bones["Tip"].rotation_euler = (0.0, math.radians(60.0), 0.0)
        posed_a = sample_mesh()
        # Shift weight distribution heavily toward Tip and verify deformed mesh changes measurably
        for v in mesh_obj.data.vertices:
            vg_r.add([v.index], 0.1, 'REPLACE')
            vg_t.add([v.index], 0.9, 'REPLACE')
        posed_b = sample_mesh()
        open("result.json", "w").write(json.dumps({"rest": rest, "posed_a": posed_a, "posed_b": posed_b}, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "anim_rig",
        "shape_keys",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_cube_add(size=2.0)
        c = bpy.context.active_object
        c.shape_key_add(name="Basis")
        sk1 = c.shape_key_add(name="Stretch")
        for vert in sk1.data:
            vert.co.z *= 2.5
        sk1.value = 0.0; sk1.keyframe_insert("value", frame=1)
        sk1.value = 1.0; sk1.keyframe_insert("value", frame=10)
        out = {}
        for f in (1, 5, 10):
            bpy.context.scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            me = c.evaluated_get(dg).to_mesh()
            out[str(f)] = round(max(v.co.z for v in me.vertices), 4)
            c.evaluated_get(dg).to_mesh_clear()
        open("result.json", "w").write(json.dumps(out, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "anim_rig",
        "skinning_weight_deformation",
        """
        import bpy, json, math
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        # Create a 2-bone armature along Z (0->1 and 1->2)
        bpy.ops.object.armature_add(location=(0, 0, 0))
        arm = bpy.context.active_object
        bpy.ops.object.mode_set(mode='EDIT')
        b0 = arm.data.edit_bones[0]; b0.name = "Root"; b0.head = (0, 0, 0); b0.tail = (0, 0, 1)
        b1 = arm.data.edit_bones.new("Tip"); b1.head = (0, 0, 1); b1.tail = (0, 0, 2); b1.parent = b0
        bpy.ops.object.mode_set(mode='OBJECT')

        # Create subdivided cylinder spanning Z=0..2 bound via ARMATURE modifier with nonuniform weights
        bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=0.3, depth=2.0, location=(0, 0, 1.0))
        mesh_obj = bpy.context.active_object
        s = mesh_obj.modifiers.new("Sub", 'SUBSURF'); s.levels = 1; s.render_levels = 1
        bpy.ops.object.modifier_apply(modifier="Sub")
        vg_r = mesh_obj.vertex_groups.new(name="Root")
        vg_t = mesh_obj.vertex_groups.new(name="Tip")
        for v in mesh_obj.data.vertices:
            wz = (v.co.z + 1.0) / 2.0  # 0 at bottom, 1 at top
            w_tip = max(0.0, min(1.0, wz))
            vg_r.add([v.index], 1.0 - w_tip, 'REPLACE')
            vg_t.add([v.index], w_tip, 'REPLACE')
        mod = mesh_obj.modifiers.new("Rig", 'ARMATURE'); mod.object = arm

        def sample_mesh():
            dg = bpy.context.evaluated_depsgraph_get()
            ev = mesh_obj.evaluated_get(dg)
            me = ev.to_mesh()
            xs = [v.co.x for v in me.vertices]; ys = [v.co.y for v in me.vertices]; zs = [v.co.z for v in me.vertices]
            top_v = sorted(me.vertices, key=lambda v: v.co.z)[-1]
            res = {"bbox": [round(min(xs),4), round(max(xs),4), round(min(ys),4), round(max(ys),4), round(min(zs),4), round(max(zs),4)],
                   "top": [round(top_v.co.x, 4), round(top_v.co.y, 4), round(top_v.co.z, 4)]}
            ev.to_mesh_clear()
            return res

        rest = sample_mesh()
        arm.pose.bones["Tip"].rotation_mode = 'XYZ'
        arm.pose.bones["Tip"].rotation_euler = (0.0, math.radians(60.0), 0.0)
        posed_a = sample_mesh()
        # Shift weight distribution heavily toward Tip and verify deformed mesh changes measurably
        for v in mesh_obj.data.vertices:
            vg_r.add([v.index], 0.1, 'REPLACE')
            vg_t.add([v.index], 0.9, 'REPLACE')
        posed_b = sample_mesh()
        open("result.json", "w").write(json.dumps({"rest": rest, "posed_a": posed_a, "posed_b": posed_b}, sort_keys=True, indent=2))
        """,
    )


def gen_physics(root: Path) -> None:
    py_case(
        root,
        "physics",
        "rigidbody_drop",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_plane_add(size=6, location=(0, 0, 0))
        bpy.ops.rigidbody.object_add(type='PASSIVE')
        bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 3))
        hit_c = bpy.context.active_object; hit_c.name = "HitCube"
        bpy.ops.rigidbody.object_add(type='ACTIVE')
        bpy.ops.mesh.primitive_cube_add(size=1, location=(8, 0, 3))
        free_c = bpy.context.active_object; free_c.name = "FreeCube"
        bpy.ops.rigidbody.object_add(type='ACTIVE')

        def _canon_quat(mw):
            if hasattr(mw, "to_quaternion"):
                q = mw.to_quaternion()
                vals = [float(q.w), float(q.x), float(q.y), float(q.z)]
            else:
                vals = [1.0, 0.0, 0.0, 0.0]
            for v in vals:
                if abs(v) > 1e-6:
                    if v < 0:
                        vals = [-u for u in vals]
                    break
            return [round(u, 4) for u in vals]

        traj = {}
        for f in range(1, 46):
            bpy.context.scene.frame_set(f)
            if f in (1, 10, 20, 30, 45):
                dg = bpy.context.evaluated_depsgraph_get()
                hmw = hit_c.evaluated_get(dg).matrix_world
                fmw = free_c.evaluated_get(dg).matrix_world
                ht = hmw.translation
                ft = fmw.translation
                traj[f"f{f}_hit_z"] = round(float(ht.z), 4)
                traj[f"f{f}_free_z"] = round(float(ft.z), 4)
                traj[f"f{f}_hit_pos"] = [round(float(ht.x), 4), round(float(ht.y), 4), round(float(ht.z), 4)]
                traj[f"f{f}_free_pos"] = [round(float(ft.x), 4), round(float(ft.y), 4), round(float(ft.z), 4)]
                traj[f"f{f}_hit_quat"] = _canon_quat(hmw)
                traj[f"f{f}_free_quat"] = _canon_quat(fmw)
        traj["contact_delta_f45"] = round(traj["f45_hit_z"] - traj["f45_free_z"], 4)
        open("result.json", "w").write(json.dumps(traj, sort_keys=True, indent=2))
        """,
        expect={
            "required_files": ["result.json"],
            "assert_json": [{"file": "result.json", "gt": {"f45_hit_z": 0.3, "contact_delta_f45": 8.0}}],
        },
    )
    py_case(
        root,
        "physics",
        "cloth_pinned",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=6, y_subdivisions=6, size=2, location=(0, 0, 3))
        cl = bpy.context.active_object
        pin_idx = {0, 1, 2, 3, 4, 5}
        vg = cl.vertex_groups.new(name="Pin"); vg.add(sorted(pin_idx), 1.0, 'REPLACE')
        cl.modifiers.new("Cloth", 'CLOTH').settings.vertex_group_mass = "Pin"
        frames = {}
        final_verts = []
        for f in range(1, 11):
            bpy.context.scene.frame_set(f)
            if f in (1, 5, 10):
                dg = bpy.context.evaluated_depsgraph_get()
                ev = cl.evaluated_get(dg)
                me = ev.to_mesh()
                mw = getattr(ev, "matrix_world", None)
                pts = []
                pinned = []
                free = []
                for idx, v in enumerate(me.vertices):
                    co = (mw @ v.co) if (mw is not None and hasattr(mw, "__matmul__")) else v.co
                    pt = [round(float(co.x), 4), round(float(co.y), 4), round(float(co.z), 4)]
                    pts.append(pt)
                    if idx in pin_idx:
                        pinned.append(pt)
                    else:
                        free.append(pt)
                frames[f"f{f}"] = {
                    "pinned": sorted(pinned),
                    "free": sorted(free),
                }
                if f == 10:
                    final_verts = pts
                if hasattr(ev, "to_mesh_clear"):
                    ev.to_mesh_clear()
        out = {
            "v": len(final_verts),
            "min_z": round(min(p[2] for p in final_verts), 4) if final_verts else 0.0,
            "frames": frames,
        }
        open("result.json", "w").write(json.dumps(out, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "physics",
        "softbody_drop",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 3))
        sb = bpy.context.active_object
        sb.modifiers.new("SB", 'SOFT_BODY').settings.use_goal = False
        frames = {}
        final_verts = []
        for f in range(1, 11):
            bpy.context.scene.frame_set(f)
            if f in (1, 5, 10):
                dg = bpy.context.evaluated_depsgraph_get()
                ev = sb.evaluated_get(dg)
                me = ev.to_mesh()
                mw = getattr(ev, "matrix_world", None)
                pts = []
                for v in me.vertices:
                    co = (mw @ v.co) if (mw is not None and hasattr(mw, "__matmul__")) else v.co
                    pts.append([round(float(co.x), 4), round(float(co.y), 4), round(float(co.z), 4)])
                pts.sort()
                frames[f"f{f}"] = pts
                if f == 10:
                    final_verts = pts
                if hasattr(ev, "to_mesh_clear"):
                    ev.to_mesh_clear()
        out = {
            "v": len(final_verts),
            "min_z": round(min(p[2] for p in final_verts), 4) if final_verts else 0.0,
            "frames": frames,
        }
        open("result.json", "w").write(json.dumps(out, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "physics",
        "ocean_modifier",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_plane_add(location=(0, 0, 0))
        oc = bpy.context.active_object
        ocm = oc.modifiers.new("Ocean", 'OCEAN'); ocm.resolution = 4; ocm.time = 2.0
        dg = bpy.context.evaluated_depsgraph_get()
        ev = oc.evaluated_get(dg)
        me = ev.to_mesh()
        pts = sorted(
            [round(float(v.co.x), 4), round(float(v.co.y), 4), round(float(v.co.z), 4)]
            for v in me.vertices
        )
        if hasattr(ev, "to_mesh_clear"):
            ev.to_mesh_clear()
        zs = [p[2] for p in pts] or [0.0]
        if len(pts) <= 400:
            grid = pts
        else:
            step = (len(pts) - 1) / 127.0
            grid = [pts[round(i * step)] for i in range(128)]
        out = {
            "v": len(pts),
            "z_range": [round(min(zs), 4), round(max(zs), 4)],
            "grid_xyz": grid,
        }
        open("result.json", "w").write(json.dumps(out, sort_keys=True, indent=2))
        """,
    )
    py_case(
        root,
        "physics",
        "particles_wind",
        """
        import bpy, json
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_plane_add(location=(0, 0, 2))
        pe = bpy.context.active_object
        ps = pe.modifiers.new("Part", 'PARTICLE_SYSTEM').particle_system
        ps.settings.count = 30; ps.settings.frame_start = 1; ps.settings.frame_end = 10
        bpy.ops.object.effector_add(type='WIND', location=(0, 0, 0))
        frames = {}
        final_pts = []
        for f in range(1, 11):
            bpy.context.scene.frame_set(f)
            if f in (3, 6, 10):
                dg = bpy.context.evaluated_depsgraph_get()
                pts = pe.evaluated_get(dg).particle_systems[0].particles
                coords = sorted(
                    [round(float(p.location.x), 4), round(float(p.location.y), 4), round(float(p.location.z), 4)]
                    for p in pts
                )
                frames[f"f{f}"] = coords
                if f == 10:
                    final_pts = coords
        n = len(final_pts) or 1
        mean_xyz = [
            round(sum(p[0] for p in final_pts) / n, 4),
            round(sum(p[1] for p in final_pts) / n, 4),
            round(sum(p[2] for p in final_pts) / n, 4),
        ]
        out = {
            "count": len(final_pts),
            "mean_z": mean_xyz[2],
            "mean_xyz": mean_xyz,
            "frames": frames,
        }
        open("result.json", "w").write(json.dumps(out, sort_keys=True, indent=2))
        """,
    )


def gen_render_cycles(root: Path) -> None:
    py_case(
        root,
        "render_cycles",
        "multi_light_agx_freestyle",
        """
        import bpy, os
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_monkey_add(location=(0, 0, 0.8))
        bpy.context.active_object.modifiers.new("Sub", 'SUBSURF').render_levels = 1
        bpy.ops.mesh.primitive_plane_add(size=8, location=(0, 0, 0))
        bpy.ops.object.light_add(type='POINT', location=(-2, -2, 3)); bpy.context.active_object.data.energy = 120
        bpy.ops.object.light_add(type='SUN', rotation=(0.6, 0.2, 0.4)); bpy.context.active_object.data.energy = 1.5
        bpy.ops.object.light_add(type='SPOT', location=(2, -2, 3), rotation=(0.8, 0, 0.7)); bpy.context.active_object.data.energy = 150
        bpy.ops.object.light_add(type='AREA', location=(0, -3, 2.5), rotation=(1.0, 0, 0)); bpy.context.active_object.data.energy = 80
        bpy.ops.object.camera_add(location=(0, -4.0, 1.8), rotation=(1.25, 0, 0))
        bpy.context.scene.camera = bpy.context.active_object
        sc = bpy.context.scene
        sc.render.engine = 'CYCLES'; sc.cycles.device = 'CPU'
        sc.cycles.samples = 12; sc.cycles.use_denoising = False; sc.cycles.seed = 123
        sc.render.resolution_x = 160; sc.render.resolution_y = 120
        sc.render.use_freestyle = True
        sc.view_settings.view_transform = 'AgX'
        sc.render.image_settings.file_format = 'PNG'
        sc.render.filepath = os.path.abspath("cycles_agx_freestyle.png")
        bpy.ops.render.render(write_still=True)
        """,
    )
    py_case(
        root,
        "render_cycles",
        "ortho_filmic_exr_passes",
        """
        import bpy, os
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_monkey_add(location=(0, 0, 0.8))
        bpy.ops.mesh.primitive_plane_add(size=8, location=(0, 0, 0))
        bpy.ops.object.light_add(type='SUN', rotation=(0.6, 0.2, 0.4)); bpy.context.active_object.data.energy = 2.0
        bpy.ops.object.camera_add(location=(0, -4.0, 1.8), rotation=(1.25, 0, 0))
        cam = bpy.context.active_object; cam.data.type = 'ORTHO'; cam.data.ortho_scale = 4.5
        bpy.context.scene.camera = cam
        sc = bpy.context.scene
        sc.render.engine = 'CYCLES'; sc.cycles.device = 'CPU'
        sc.cycles.samples = 8; sc.cycles.use_denoising = False; sc.cycles.seed = 42
        sc.render.resolution_x = 128; sc.render.resolution_y = 96
        vl = sc.view_layers[0]
        vl.use_pass_z = True; vl.use_pass_normal = True; vl.use_pass_diffuse_direct = True; vl.use_pass_ambient_occlusion = True
        sc.view_settings.view_transform = 'Filmic'
        sc.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
        sc.render.filepath = os.path.abspath("cycles_passes.exr")
        bpy.ops.render.render(write_still=True)
        """,
    )
    py_case(
        root,
        "render_cycles",
        "view_transforms_display",
        """
        import bpy, os
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 0.8), radius=0.7)
        sp = bpy.context.active_object
        mat = bpy.data.materials.new("BrightRed"); mat.use_nodes = True
        bsdf = mat.node_tree.nodes["Principled BSDF"]
        bsdf.inputs["Base Color"].default_value = (0.95, 0.15, 0.05, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.2
        sp.data.materials.append(mat)
        bpy.ops.mesh.primitive_plane_add(size=6, location=(0, 0, 0))
        bpy.ops.object.light_add(type='AREA', location=(1.5, -2.0, 2.5), rotation=(0.9, 0.0, 0.6))
        bpy.context.active_object.data.energy = 800.0
        bpy.ops.object.camera_add(location=(0, -3.2, 1.4), rotation=(1.28, 0, 0))
        bpy.context.scene.camera = bpy.context.active_object
        sc = bpy.context.scene
        sc.render.engine = 'CYCLES'; sc.cycles.device = 'CPU'
        sc.cycles.samples = 8; sc.cycles.use_denoising = False; sc.cycles.seed = 7
        sc.render.resolution_x = 96; sc.render.resolution_y = 72
        sc.render.image_settings.file_format = 'PNG'
        for vt, fname in (("AgX", "agx.png"), ("Filmic", "filmic.png"), ("Standard", "standard.png")):
            sc.view_settings.view_transform = vt
            sc.render.filepath = os.path.abspath(fname)
            bpy.ops.render.render(write_still=True)
        """,
    )
    py_case(
        root,
        "render_cycles",
        "cycles_dof_camera",
        """
        import bpy, os
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_uv_sphere_add(location=(-1.0, 0.0, 0.7), radius=0.6)
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(1.2, 2.5, 0.5))
        bpy.ops.mesh.primitive_plane_add(size=10, location=(0, 0, 0))
        bpy.ops.object.light_add(type='AREA', location=(0, -3, 3), rotation=(0.8, 0, 0)); bpy.context.active_object.data.energy = 150
        bpy.ops.object.camera_add(location=(0, -4.0, 1.5), rotation=(1.3, 0, 0))
        cam = bpy.context.active_object
        cam.data.dof.use_dof = True; cam.data.dof.focus_distance = 4.0; cam.data.dof.aperture_fstop = 1.8
        bpy.context.scene.camera = cam
        sc = bpy.context.scene
        sc.render.engine = 'CYCLES'; sc.cycles.device = 'CPU'
        sc.cycles.samples = 12; sc.cycles.use_denoising = False; sc.cycles.seed = 5
        sc.render.resolution_x = 160; sc.render.resolution_y = 120
        sc.render.filepath = os.path.abspath("dof.png")
        bpy.ops.render.render(write_still=True)
        """,
    )
    py_case(
        root,
        "render_cycles",
        "cycles_bake_combined",
        """
        import bpy, json, math, os
        import numpy as np
        bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12, radius=1.0, location=(0, 0, 0))
        obj = bpy.context.active_object
        bpy.ops.object.light_add(type='POINT', location=(2.5, -2.0, 3.0))
        lt = bpy.context.active_object
        lt.data.energy = 800.0
        bpy.ops.object.select_all(action='DESELECT')
        obj.select_set(True); bpy.context.view_layer.objects.active = obj
        mat = bpy.data.materials.new("BakeMat"); mat.use_nodes = True
        bsdf = mat.node_tree.nodes["Principled BSDF"]
        bsdf.inputs["Base Color"].default_value = (0.85, 0.35, 0.15, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.6
        img = bpy.data.images.new("Baked", width=64, height=64)
        tex = mat.node_tree.nodes.new('ShaderNodeTexImage'); tex.image = img
        mat.node_tree.nodes.active = tex
        obj.data.materials.append(mat)
        sc = bpy.context.scene
        sc.render.engine = 'CYCLES'; sc.cycles.device = 'CPU'
        sc.cycles.samples = 8; sc.cycles.use_denoising = False; sc.cycles.seed = 7
        bpy.ops.object.bake(type='COMBINED')
        img.save_render(filepath=os.path.abspath("baked.png"), scene=sc)
        arr = np.asarray(img.pixels[:], dtype=np.float32).reshape(-1, 4)[:, :3]
        stats = {"mean": round(float(arr.mean()), 4), "std": round(float(arr.std()), 4)}
        open("bake_stats.json", "w").write(json.dumps(stats, sort_keys=True, indent=2))
        """,
        expect={
            "required_files": ["baked.png", "bake_stats.json"],
            "assert_json": [{"file": "bake_stats.json", "gt": {"mean": 0.05, "std": 0.02}}],
        },
    )
    py_case(
        root,
        "render_cycles",
        "cycles_motion_blur",
        """
        import bpy, os
        cube = bpy.data.objects["Cube"]
        cube.location.x = 0.0; cube.keyframe_insert("location", frame=1)
        cube.location.x = 1.5; cube.keyframe_insert("location", frame=5)
        sc = bpy.context.scene
        sc.frame_set(3)
        sc.render.engine = 'CYCLES'; sc.cycles.device = 'CPU'
        sc.cycles.samples = 8; sc.cycles.use_denoising = False; sc.cycles.seed = 7
        sc.render.use_motion_blur = True
        sc.render.resolution_x = 128; sc.render.resolution_y = 96
        sc.render.filepath = os.path.abspath("mblur.png")
        bpy.ops.render.render(write_still=True)
        """,
    )


def gen_render_gl(root: Path) -> None:
    for cid, light, cavity, xray in [
        ("workbench_studio_cavity", "STUDIO", True, False),
        ("workbench_matcap", "MATCAP", False, False),
        ("workbench_flat_xray", "FLAT", False, True),
    ]:
        py_case(
            root,
            "render_gl",
            cid,
            f"""
            import bpy, os
            bpy.ops.mesh.primitive_monkey_add(location=(0, 0, 0.5))
            bpy.context.active_object.modifiers.new("Sub", 'SUBSURF').render_levels = 1
            sc = bpy.context.scene
            sc.render.engine = 'BLENDER_WORKBENCH'
            sc.render.resolution_x = 160; sc.render.resolution_y = 120
            sc.display.shading.light = {light!r}
            sc.display.shading.show_cavity = {cavity!r}
            sc.display.shading.show_xray = {xray!r}
            sc.render.filepath = os.path.abspath("out.png")
            bpy.ops.render.render(write_still=True)
            """,
            kind="gl",
        )
    py_case(
        root,
        "render_gl",
        "eevee_next_pbr_shadows_world",
        """
        import bpy, os
        bpy.ops.mesh.primitive_torus_add(location=(0, 0, 0.6))
        t = bpy.context.active_object
        mat = bpy.data.materials.new("EeveePBR"); mat.use_nodes = True
        b = mat.node_tree.nodes["Principled BSDF"]
        b.inputs["Base Color"].default_value = (0.2, 0.7, 0.9, 1.0)
        b.inputs["Metallic"].default_value = 0.85
        b.inputs["Roughness"].default_value = 0.2
        t.data.materials.append(mat)
        bpy.ops.mesh.primitive_plane_add(size=8, location=(0, 0, 0))
        sc = bpy.context.scene
        sc.render.engine = 'BLENDER_EEVEE_NEXT'
        sc.eevee.taa_render_samples = 8
        sc.render.resolution_x = 160; sc.render.resolution_y = 120
        sc.render.filepath = os.path.abspath("eevee.png")
        bpy.ops.render.render(write_still=True)
        """,
        kind="gl",
    )


def gen_comp_vse(root: Path) -> None:
    comp_cases = {
        "comp_blur_glare": """
            blur = N.new('CompositorNodeBlur'); blur.size_x = 4; blur.size_y = 4
            glare = N.new('CompositorNodeGlare'); glare.glare_type = 'FOG_GLOW'; glare.threshold = 0.5
            L.new(rl.outputs['Image'], blur.inputs['Image'])
            L.new(blur.outputs['Image'], glare.inputs['Image'])
            L.new(glare.outputs['Image'], comp.inputs['Image'])
        """,
        "comp_color_balance_hue": """
            cb = N.new('CompositorNodeColorBalance'); cb.lift = (1.05, 0.98, 0.95)
            bc = N.new('CompositorNodeBrightContrast'); bc.inputs['Bright'].default_value = 0.05; bc.inputs['Contrast'].default_value = 0.1
            hue = N.new('CompositorNodeHueSat'); hue.inputs['Saturation'].default_value = 1.2
            L.new(rl.outputs['Image'], cb.inputs['Image'])
            L.new(cb.outputs['Image'], bc.inputs['Image'])
            L.new(bc.outputs['Image'], hue.inputs['Image'])
            L.new(hue.outputs['Image'], comp.inputs['Image'])
        """,
        "comp_filter_lensdist": """
            flt = N.new('CompositorNodeFilter'); flt.filter_type = 'SHARPEN'
            lens = N.new('CompositorNodeLensdist'); lens.inputs[1].default_value = 0.05
            L.new(rl.outputs['Image'], flt.inputs['Image'])
            L.new(flt.outputs['Image'], lens.inputs['Image'])
            L.new(lens.outputs['Image'], comp.inputs['Image'])
        """,
    }
    for name, body in comp_cases.items():
        indented = textwrap.indent(textwrap.dedent(body).strip(), " " * 12).lstrip()
        py_case(
            root,
            "comp_vse",
            name,
            f"""
            import bpy, os
            sc = bpy.context.scene
            sc.render.engine = 'CYCLES'; sc.cycles.device = 'CPU'
            sc.cycles.samples = 4; sc.cycles.use_denoising = False; sc.cycles.seed = 1
            sc.render.resolution_x = 160; sc.render.resolution_y = 120
            sc.use_nodes = True
            N, L = sc.node_tree.nodes, sc.node_tree.links
            rl = N["Render Layers"]; comp = N["Composite"]
            {indented}
            sc.render.filepath = os.path.abspath("comp.png")
            bpy.ops.render.render(write_still=True)
            """,
        )
    py_case(
        root,
        "comp_vse",
        "vse_strips_transitions_png",
        """
        import bpy, os
        bpy.ops.wm.read_factory_settings(use_empty=True)
        sc = bpy.context.scene
        sc.sequence_editor_create()
        seq = sc.sequence_editor.sequences

        # Interval 1 (frames 1..10): Red (with Color Balance) crossfading into Blue (with Bright/Contrast)
        s1 = seq.new_effect(name="Red", type='COLOR', channel=1, frame_start=1, frame_end=7)
        s1.color = (0.75, 0.15, 0.15)
        cb = s1.modifiers.new("CB", 'COLOR_BALANCE')
        cb.color_balance.lift = (1.25, 0.80, 0.75)
        cb.color_balance.gamma = (1.10, 0.95, 0.90)
        cb.color_balance.gain = (0.85, 1.25, 1.15)

        s2 = seq.new_effect(name="Blue", type='COLOR', channel=2, frame_start=4, frame_end=10)
        s2.color = (0.15, 0.25, 0.75)
        bc = s2.modifiers.new("BC", 'BRIGHT_CONTRAST')
        bc.bright = 35.0
        bc.contrast = 30.0

        seq.new_effect(name="Cross", type='CROSS', channel=3, frame_start=4, frame_end=7, seq1=s1, seq2=s2)

        # Interval 2 (frames 11..20): Green wiping into Amber + Text overlay (isolated from Cross)
        s3 = seq.new_effect(name="Green", type='COLOR', channel=1, frame_start=11, frame_end=17)
        s3.color = (0.10, 0.75, 0.20)
        s4 = seq.new_effect(name="Amber", type='COLOR', channel=2, frame_start=14, frame_end=20)
        s4.color = (0.90, 0.55, 0.10)
        w = seq.new_effect(name="Wipe", type='WIPE', channel=3, frame_start=14, frame_end=17, seq1=s3, seq2=s4)
        w.transition_type = 'SINGLE'
        w.blur_width = 0.1
        txt = seq.new_effect(name="Title", type='TEXT', channel=4, frame_start=14, frame_end=17)
        txt.text = "VSE TEST"
        txt.font_size = 36

        sc.render.resolution_x = 160
        sc.render.resolution_y = 120
        sc.render.use_sequencer = True
        sc.render.image_settings.file_format = 'PNG'
        for frame, fname in (
            (2, "vse_f2_cb.png"),
            (5, "vse_f5_cross.png"),
            (9, "vse_f9_bc.png"),
            (15, "vse_f15_wipe.png"),
        ):
            sc.frame_set(frame)
            sc.render.filepath = os.path.abspath(fname)
            bpy.ops.render.render(write_still=True)
        """,
        expect={"required_files": ["vse_f2_cb.png", "vse_f5_cross.png", "vse_f9_bc.png", "vse_f15_wipe.png"]},
    )
    py_case(
        root,
        "comp_vse",
        "vse_ffmpeg_mp4",
        """
        import bpy, os
        sc = bpy.context.scene
        sc.sequence_editor_create()
        seq = sc.sequence_editor.sequences
        s1 = seq.new_effect(name="Red", type='COLOR', channel=1, frame_start=1, frame_end=3)
        s1.color = (0.85, 0.1, 0.1)
        s2 = seq.new_effect(name="Green", type='COLOR', channel=1, frame_start=3, frame_end=5)
        s2.color = (0.1, 0.8, 0.2)
        s3 = seq.new_effect(name="Blue", type='COLOR', channel=1, frame_start=5, frame_end=7)
        s3.color = (0.1, 0.2, 0.9)
        txt = seq.new_effect(name="Title", type='TEXT', channel=2, frame_start=1, frame_end=7)
        txt.text = "MP4"; txt.font_size = 36
        txt.location = (0.2, 0.5); txt.keyframe_insert("location", frame=1)
        txt.location = (0.8, 0.5); txt.keyframe_insert("location", frame=6)
        sc.frame_start = 1; sc.frame_end = 6
        sc.render.resolution_x = 128; sc.render.resolution_y = 96
        sc.render.use_sequencer = True
        sc.render.image_settings.file_format = 'FFMPEG'
        sc.render.ffmpeg.format = 'MPEG4'
        sc.render.ffmpeg.codec = 'H264'
        sc.render.filepath = os.path.abspath("vse.mp4")
        bpy.ops.render.render(animation=True)
        """,
        expect={"required_files": ["vse.mp4"]},
    )


def gen_io_3d(root: Path) -> None:
    _SCENE_INSPECT_HELPER = """
            def _inspect_scene():
                import math
                dg = bpy.context.evaluated_depsgraph_get()
                objs = []
                for o in sorted(bpy.data.objects, key=lambda x: (x.name, x.type)):
                    mw = o.matrix_world
                    try:
                        wm_rows = [[round(float(c), 3) for c in row] for row in mw]
                    except TypeError:
                        wm_rows = None
                    base = {
                        "name": o.name,
                        "type": o.type,
                        "parent": o.parent.name if getattr(o, "parent", None) is not None else None,
                        "loc": [round(float(v), 3) for v in o.location],
                        "rot": [round(float(v), 3) for v in o.rotation_euler],
                        "scale": [round(float(v), 3) for v in o.scale],
                        "world_matrix": wm_rows,
                    }
                    if o.type != 'MESH':
                        base.update({"v": 0, "e": 0, "p": 0, "tris": 0})
                        objs.append(base)
                        continue
                    ev = o.evaluated_get(dg)
                    me = ev.to_mesh()
                    lpts = [(float(v.co.x), float(v.co.y), float(v.co.z)) for v in me.vertices]
                    wpts = [mw @ v.co for v in me.vertices]
                    xs = [pt.x for pt in wpts] or [0.0]
                    ys = [pt.y for pt in wpts] or [0.0]
                    zs = [pt.z for pt in wpts] or [0.0]
                    n = len(wpts) or 1
                    me.calc_loop_triangles()
                    uv_active = me.uv_layers.active if len(me.uv_layers) > 0 else None
                    uv_data = uv_active.data if uv_active is not None else None
                    cn_attr = getattr(me, "corner_normals", None)
                    loops_attr = getattr(me, "loops", None)
                    nm = None
                    if hasattr(mw, "to_3x3"):
                        m3 = mw.to_3x3()
                        nm = m3.inverted_safe().transposed() if hasattr(m3, "inverted_safe") else m3

                    def _corner_world_normal(loop_idx, fallback_n):
                        raw = None
                        if cn_attr is not None and loop_idx < len(cn_attr):
                            ent = cn_attr[loop_idx]
                            raw = getattr(ent, "vector", ent)
                        elif loops_attr is not None and loop_idx < len(loops_attr):
                            raw = getattr(loops_attr[loop_idx], "normal", None)
                        if raw is None:
                            raw = fallback_n
                        if nm is not None and hasattr(nm, "__matmul__"):
                            try:
                                wn = nm @ raw
                            except TypeError:
                                wn = raw
                        else:
                            wn = raw
                        vx, vy, vz = float(wn.x), float(wn.y), float(wn.z)
                        mag = math.sqrt(vx * vx + vy * vy + vz * vz)
                        if mag > 1e-8:
                            vx /= mag; vy /= mag; vz /= mag
                        return (vx, vy, vz)

                    signed_vol = 0.0
                    nx_sum = ny_sum = nz_sum = 0.0
                    cnx_sum = cny_sum = cnz_sum = 0.0
                    cn_dot_geo = 0.0
                    uv_su = uv_sv = uv_su2 = uv_sv2 = 0.0
                    mat_counts = {}
                    tris = []
                    for lt in me.loop_triangles:
                        i0, i1, i2 = lt.vertices
                        p0, p1, p2 = wpts[i0], wpts[i1], wpts[i2]
                        e1 = p1 - p0; e2 = p2 - p0; cr = e1.cross(e2)
                        nx_sum += cr.x; ny_sum += cr.y; nz_sum += cr.z
                        cr_mag = math.sqrt(cr.x * cr.x + cr.y * cr.y + cr.z * cr.z)
                        gnx, gny, gnz = (cr.x / cr_mag, cr.y / cr_mag, cr.z / cr_mag) if cr_mag > 1e-8 else (0.0, 0.0, 0.0)
                        signed_vol += p0.dot(p1.cross(p2)) / 6.0
                        corners = []
                        for k_i, v_i in enumerate((i0, i1, i2)):
                            pt = wpts[v_i]
                            l_idx = lt.loops[k_i]
                            wnx, wny, wnz = _corner_world_normal(l_idx, cr)
                            cnx_sum += wnx; cny_sum += wny; cnz_sum += wnz
                            cn_dot_geo += wnx * gnx + wny * gny + wnz * gnz
                            if uv_data is not None:
                                uv = uv_data[l_idx].uv
                                uv_su += uv.x; uv_sv += uv.y; uv_su2 += uv.x * uv.x; uv_sv2 += uv.y * uv.y
                                corners.append((round(pt.x, 3), round(pt.y, 3), round(pt.z, 3), round(wnx, 3), round(wny, 3), round(wnz, 3), round(uv.x, 3), round(uv.y, 3)))
                            else:
                                corners.append((round(pt.x, 3), round(pt.y, 3), round(pt.z, 3), round(wnx, 3), round(wny, 3), round(wnz, 3)))
                        c0, c1, c2 = corners
                        canon = min((c0, c1, c2), (c1, c2, c0), (c2, c0, c1))
                        tris.append((int(lt.material_index), canon[0], canon[1], canon[2]))
                        mk = str(int(lt.material_index))
                        mat_counts[mk] = mat_counts.get(mk, 0) + 1
                    tris.sort()
                    if len(tris) <= 24:
                        tri_sample = tris
                    else:
                        step = (len(tris) - 1) / 15.0
                        tri_sample = [tris[round(i * step)] for i in range(16)]
                    mats = []
                    for mt in me.materials:
                        if mt is None:
                            mats.append(None)
                        else:
                            col = None
                            if mt.use_nodes and mt.node_tree:
                                for nd in mt.node_tree.nodes:
                                    if nd.type == 'BSDF_PRINCIPLED':
                                        col = [round(float(c), 3) for c in nd.inputs['Base Color'].default_value]
                                        break
                            mats.append({"name": mt.name, "base_color": col})
                    base.update({
                        "v": len(me.vertices),
                        "e": len(me.edges),
                        "p": len(me.polygons),
                        "tris": len(tris),
                        "bbox": [round(min(xs), 3), round(max(xs), 3), round(min(ys), 3), round(max(ys), 3), round(min(zs), 3), round(max(zs), 3)],
                        "local_centroid": [round(sum(p[0] for p in lpts) / n, 3), round(sum(p[1] for p in lpts) / n, 3), round(sum(p[2] for p in lpts) / n, 3)],
                        "centroid": [round(sum(xs) / n, 3), round(sum(ys) / n, 3), round(sum(zs) / n, 3)],
                        "signed_vol": round(float(signed_vol), 4),
                        "normal_sum": [round(float(nx_sum), 3), round(float(ny_sum), 3), round(float(nz_sum), 3)],
                        "corner_normal_sum": [round(float(cnx_sum), 3), round(float(cny_sum), 3), round(float(cnz_sum), 3)],
                        "corner_normal_dot_geo": round(float(cn_dot_geo), 3),
                        "has_uv": len(me.uv_layers) > 0,
                        "uv_moment": [round(uv_su, 3), round(uv_sv, 3), round(uv_su2, 3), round(uv_sv2, 3)] if uv_data is not None else None,
                        "mat_tri_counts": mat_counts,
                        "tri_sample": [[t[0], list(t[1]), list(t[2]), list(t[3])] for t in tri_sample],
                        "materials": mats,
                    })
                    objs.append(base)
                    ev.to_mesh_clear()
                return objs
            """
    io_specs = [
        ("obj_mtl", "bpy.ops.wm.obj_export(filepath=p('a.obj'))", "bpy.ops.wm.obj_import(filepath=p('a.obj'))"),
        ("stl_binary", "bpy.ops.wm.stl_export(filepath=p('a.stl'), ascii_format=False)", "bpy.ops.wm.stl_import(filepath=p('a.stl'))"),
        ("stl_ascii", "bpy.ops.wm.stl_export(filepath=p('a.stl'), ascii_format=True)", "bpy.ops.wm.stl_import(filepath=p('a.stl'))"),
        ("ply_binary", "bpy.ops.wm.ply_export(filepath=p('a.ply'), ascii_format=False)", "bpy.ops.wm.ply_import(filepath=p('a.ply'))"),
        ("ply_ascii", "bpy.ops.wm.ply_export(filepath=p('a.ply'), ascii_format=True)", "bpy.ops.wm.ply_import(filepath=p('a.ply'))"),
        ("gltf_glb", "bpy.ops.export_scene.gltf(filepath=p('a.glb'), export_format='GLB')", "bpy.ops.import_scene.gltf(filepath=p('a.glb'))"),
        ("gltf_separate", "bpy.ops.export_scene.gltf(filepath=p('a.gltf'), export_format='GLTF_SEPARATE')", "bpy.ops.import_scene.gltf(filepath=p('a.gltf'))"),
        ("fbx", "bpy.ops.export_scene.fbx(filepath=p('a.fbx'))", "bpy.ops.import_scene.fbx(filepath=p('a.fbx'))"),
    ]
    for cid, exp_cmd, imp_cmd in io_specs:
        py_case(
            root,
            "io_3d",
            cid,
            f"""
            import bpy, json, os
            bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
            bpy.ops.mesh.primitive_monkey_add(location=(0, 0, 0))
            m = bpy.context.active_object
            mat = bpy.data.materials.new("PBR"); mat.use_nodes = True
            mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.2, 0.6, 0.3, 1.0)
            m.data.materials.append(mat)
            v_orig = len(m.data.vertices)
            p = os.path.abspath
            {exp_cmd}
            bpy.ops.wm.read_factory_settings(use_empty=True)
            {imp_cmd}
            {_SCENE_INSPECT_HELPER}
            reimp = _inspect_scene()
            rt = {{"orig_v": v_orig, "reimp_v": sum(o["v"] for o in reimp), "reimp_tris": sum(o["tris"] for o in reimp), "objects": reimp}}
            open("roundtrip.json", "w").write(json.dumps(rt, sort_keys=True, indent=2))
            """,
            expect={"required_files": ["roundtrip.json"], "assert_json": [{"file": "roundtrip.json", "gt": {"reimp_v": 0, "reimp_tris": 0}}]},
        )
    ref_specs = [
        ("read_reference_fbx", "ref_model.fbx", "bpy.ops.import_scene.fbx(filepath=src)"),
        ("read_reference_stl_binary", "ref_model.stl", "bpy.ops.wm.stl_import(filepath=src)"),
        ("read_reference_stl_ascii", "ref_model.stl", "bpy.ops.wm.stl_import(filepath=src)"),
        ("read_reference_ply_binary", "ref_model.ply", "bpy.ops.wm.ply_import(filepath=src)"),
        ("read_reference_ply_ascii", "ref_model.ply", "bpy.ops.wm.ply_import(filepath=src)"),
        ("read_reference_gltf_glb", "ref_model.glb", "bpy.ops.import_scene.gltf(filepath=src)"),
        ("read_reference_gltf_separate", "ref_model.gltf", "bpy.ops.import_scene.gltf(filepath=src)"),
    ]
    for cid, fname, imp_cmd in ref_specs:
        py_case(
            root,
            "io_3d",
            cid,
            f"""
            import bpy, json, os
            bpy.ops.wm.read_factory_settings(use_empty=True)
            src = os.path.join(os.environ.get("CASE_IN", "."), {fname!r})
            {imp_cmd}
            {_SCENE_INSPECT_HELPER}
            objs = _inspect_scene()
            res = {{"count": len(objs), "total_v": sum(o["v"] for o in objs), "total_tris": sum(o["tris"] for o in objs), "objects": objs}}
            open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
            """,
            expect={"required_files": ["result.json"], "assert_json": [{"file": "result.json", "gt": {"count": 0, "total_v": 0, "total_tris": 0}}]},
        )


def gen_io_media(root: Path) -> None:
    fmts = [
        ("png", "PNG", "out.png"),
        ("jpeg", "JPEG", "out.jpg"),
        ("jpeg2000", "JPEG2000", "out.jp2"),
        ("bmp", "BMP", "out.bmp"),
        ("targa", "TARGA", "out.tga"),
        ("targa_raw", "TARGA_RAW", "out_raw.tga"),
        ("tiff", "TIFF", "out.tif"),
        ("webp", "WEBP", "out.webp"),
        ("hdr", "HDR", "out.hdr"),
        ("open_exr", "OPEN_EXR", "out.exr"),
        ("dpx", "DPX", "out.dpx"),
        ("cineon", "CINEON", "out.cin"),
    ]
    for cid, fmt, fn in fmts:
        py_case(
            root,
            "io_media",
            f"image_{cid}",
            f"""
            import bpy, json, os
            import numpy as np
            w, h = 64, 64
            img = bpy.data.images.new("Grad", width=w, height=h, alpha=True, float_buffer=True)
            px = []
            for y in range(h):
                for x in range(w):
                    b_val = 0.85 if (((x // 8) + 2 * (y // 8)) % 3 == 0) else (0.2 if x > 2 * y else 0.55)
                    a_val = 0.25 + 0.70 * (x / (w - 1)) * (1.0 - 0.5 * (y / (h - 1)))
                    px.extend([x / (w - 1), y / (h - 1), b_val, a_val])
            img.pixels = px
            sc = bpy.context.scene
            sc.render.image_settings.file_format = {fmt!r}
            try:
                cm_prop = sc.render.image_settings.bl_rna.properties.get('color_mode')
                cm_ids = {{it.identifier for it in cm_prop.enum_items}} if cm_prop else set()
                if 'RGBA' in cm_ids:
                    sc.render.image_settings.color_mode = 'RGBA'
            except Exception:
                pass
            out_p = os.path.abspath({fn!r})
            img.save_render(filepath=out_p, scene=sc)
            loaded = bpy.data.images.load(out_p)
            lw, lh = loaded.size[0], loaded.size[1]
            arr = np.empty(len(loaded.pixels), dtype=np.float32)
            loaded.pixels.foreach_get(arr)
            grid4 = arr.reshape(lh, lw, 4)
            ys = [round(i * (lh - 1) / 7.0) for i in range(8)]
            xs = [round(i * (lw - 1) / 7.0) for i in range(8)]
            sample_grid = [
                [[round(float(c), 3) for c in grid4[yy, xx]] for xx in xs]
                for yy in ys
            ]
            offdiag = [
                [round(float(c), 3) for c in grid4[min(5, lh - 1), min(50, lw - 1)]],
                [round(float(c), 3) for c in grid4[min(50, lh - 1), min(5, lw - 1)]],
                [round(float(c), 3) for c in grid4[min(12, lh - 1), min(44, lw - 1)]],
                [round(float(c), 3) for c in grid4[min(44, lh - 1), min(12, lw - 1)]],
            ]
            res = {{
                "fmt": {fmt!r},
                "size": [lw, lh],
                "channels": loaded.channels,
                "mean_rgba": [round(float(v), 3) for v in grid4.mean(axis=(0, 1))],
                "std_rgba": [round(float(v), 3) for v in grid4.std(axis=(0, 1))],
                "offdiag_rgba": offdiag,
                "grid_rgba": sample_grid,
            }}
            open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
            """,
        )
    py_case(
        root,
        "io_media",
        "read_reference_images",
        """
        import bpy, json, os
        import numpy as np
        src_dir = os.environ.get("CASE_IN", ".")
        files = ["ref_img.png", "ref_img.jpg", "ref_img.tif", "ref_img.webp", "ref_img.exr", "ref_img.hdr"]
        out = {}
        min_std = 1.0
        for fn in files:
            im = bpy.data.images.load(os.path.join(src_dir, fn))
            w, h = im.size[0], im.size[1]
            arr = np.empty(len(im.pixels), dtype=np.float32)
            im.pixels.foreach_get(arr)
            px4 = arr.reshape(h, w, 4)
            px = px4[:, :, :3]
            st = float(px.std())
            min_std = min(min_std, st)
            ys = [round(i * (h - 1) / 7.0) for i in range(8)]
            xs = [round(i * (w - 1) / 7.0) for i in range(8)]
            sample_grid = [
                [[round(float(c), 3) for c in px4[yy, xx]] for xx in xs]
                for yy in ys
            ]
            offdiag = [
                [round(float(c), 3) for c in px4[min(3, h - 1), min(w - 4, w - 1)]],
                [round(float(c), 3) for c in px4[min(h - 4, h - 1), min(3, w - 1)]],
            ]
            out[fn] = {
                "size": [w, h],
                "mean_rgba": [round(float(v), 3) for v in px4.mean(axis=(0, 1))],
                "std_rgba": [round(float(v), 3) for v in px4.std(axis=(0, 1))],
                "std": round(st, 3),
                "offdiag_rgba": offdiag,
                "grid_rgba": sample_grid,
            }
        res = {"formats_loaded": len(out), "min_std": round(min_std, 4), "images": out}
        open("result.json", "w").write(json.dumps(res, sort_keys=True, indent=2))
        """,
        expect={
            "required_files": ["result.json"],
            "assert_json": [{"file": "result.json", "equals": {"formats_loaded": 6}, "gt": {"min_std": 0.05}}],
        },
    )
    py_case(
        root,
        "io_media",
        "ffmpeg_video_encode_and_vse_decode",
        """
        import bpy, json, os
        sc = bpy.context.scene
        sc.sequence_editor_create()
        seq = sc.sequence_editor
        c1 = seq.sequences.new_effect("Red", 'COLOR', 1, frame_start=1, frame_end=3)
        c1.color = (0.85, 0.1, 0.1)
        c2 = seq.sequences.new_effect("Green", 'COLOR', 1, frame_start=3, frame_end=5)
        c2.color = (0.1, 0.85, 0.15)
        c3 = seq.sequences.new_effect("Blue", 'COLOR', 1, frame_start=5, frame_end=7)
        c3.color = (0.1, 0.2, 0.9)
        t = seq.sequences.new_effect("Txt", 'TEXT', 2, frame_start=1, frame_end=7)
        t.text = "FFMPEG"
        t.font_size = 32
        t.location = (0.2, 0.5); t.keyframe_insert("location", frame=1)
        t.location = (0.8, 0.5); t.keyframe_insert("location", frame=6)
        sc.render.use_sequencer = True
        sc.render.resolution_x = 128; sc.render.resolution_y = 96; sc.render.resolution_percentage = 100
        sc.frame_start = 1; sc.frame_end = 6
        sc.render.image_settings.file_format = 'FFMPEG'
        sc.render.ffmpeg.format = 'MPEG4'
        sc.render.ffmpeg.codec = 'H264'
        mp4_path = os.path.abspath("clip.mp4")
        sc.render.filepath = mp4_path
        bpy.ops.render.render(animation=True)

        # Decode clip.mp4 back through FFmpeg into a fresh VSE scene; render f1, f4, f6 AND backward seek to f2!
        bpy.ops.wm.read_factory_settings(use_empty=True)
        sc2 = bpy.context.scene
        sc2.sequence_editor_create()
        mv = sc2.sequence_editor.sequences.new_movie("Clip", mp4_path, 1, 1)
        sc2.render.use_sequencer = True
        sc2.render.resolution_x = 128; sc2.render.resolution_y = 96; sc2.render.resolution_percentage = 100
        sc2.render.image_settings.file_format = 'PNG'
        for frame_no, fname in ((1, "decoded_f1.png"), (4, "decoded_f4.png"), (6, "decoded_f6.png"), (2, "decoded_f2_seek.png")):
            sc2.frame_set(frame_no)
            sc2.render.filepath = os.path.abspath(fname)
            bpy.ops.render.render(write_still=True)
        open("res.json", "w").write(json.dumps({"mp4_ok": os.path.getsize(mp4_path) > 0, "dur": mv.frame_duration}, sort_keys=True))
        """,
        expect={"required_files": ["clip.mp4", "decoded_f1.png", "decoded_f4.png", "decoded_f6.png", "decoded_f2_seek.png", "res.json"]},
    )


def gen_mutate(root: Path) -> None:
    write_case(
        root,
        "mutate",
        "corrupt_blend",
        "cpu",
        '"$BLENDER" -b --factory-startup --threads 1 "$CASE_IN/corrupt.blend"',
        {"corrupt.blend": "BLENDER-v403NOT_A_VALID_BLEND_PAYLOAD_AT_ALL"},
    )
    write_case(
        root,
        "mutate",
        "python_syntax_error",
        "cpu",
        '"$BLENDER" -b --factory-startup --threads 1 --python-exit-code 7 --python "$CASE_IN/bad.py"',
        {"bad.py": "def broken(:\n    pass\n"},
        expect={"rc": 7},
    )
    write_case(
        root,
        "mutate",
        "python_runtime_error",
        "cpu",
        '"$BLENDER" -b --factory-startup --threads 1 --python-exit-code 9 --python "$CASE_IN/boom.py"',
        {"boom.py": "raise ValueError('expected boom')\n"},
        expect={"rc": 9},
    )
    py_case(
        root,
        "mutate",
        "corrupt_obj_import",
        """
        import bpy, json, os
        src = os.path.join(os.environ.get("CASE_IN", "."), "bad.obj")
        err = None
        try:
            bpy.ops.wm.obj_import(filepath=src)
        except Exception as exc:
            err = type(exc).__name__
        meshes = sorted(o.name for o in bpy.data.objects if o.type == 'MESH')
        open("result.json", "w").write(json.dumps({"err": err, "meshes": meshes, "objs": len(bpy.data.objects)}, sort_keys=True))
        """,
        extra_files={"bad.obj": "v 1.0 2.0\nf 999 888 777\n"},
        expect={"required_files": ["result.json"]},
    )
    autoexec_script = """
        import bpy, json, os
        bpy.ops.wm.open_mainfile(filepath=os.path.join(os.environ.get("CASE_IN", "."), "autoexec_test.blend"))
        bpy.context.scene.frame_set(2)
        c = bpy.data.objects["Cube"]
        drv = c.animation_data.drivers[0].driver if (c.animation_data and c.animation_data.drivers) else None
        open("res.json", "w").write(json.dumps({
            "autoexec_fail": bool(bpy.app.autoexec_fail),
            "x": round(float(c.location.x), 4),
            "valid": bool(drv.is_valid) if drv else False,
        }, sort_keys=True))
        """
    py_case(
        root,
        "mutate",
        "autoexec_default_blocked",
        autoexec_script,
        extra_args="",
        expect={"required_files": ["res.json"], "assert_json": [{"file": "res.json", "equals": {"autoexec_fail": True}}]},
    )
    py_case(
        root,
        "mutate",
        "autoexec_explicit_disable",
        autoexec_script,
        extra_args="-Y",
        expect={"required_files": ["res.json"], "assert_json": [{"file": "res.json", "equals": {"autoexec_fail": True}}]},
    )
    py_case(
        root,
        "mutate",
        "autoexec_explicit_enable",
        autoexec_script,
        extra_args="-y",
        expect={"required_files": ["res.json"], "assert_json": [{"file": "res.json", "equals": {"autoexec_fail": False, "valid": True}, "gt": {"x": 3.0}}]},
    )
    py_case(
        root,
        "mutate",
        "restricted_driver_blocked",
        """
        import bpy, json
        c = bpy.data.objects["Cube"]
        drv = c.driver_add("location", 0).driver
        drv.type = 'SCRIPTED'
        drv.expression = "__import__('os').getpid()"
        bpy.context.scene.frame_set(2)
        open("res.json", "w").write(json.dumps({"x": round(c.location.x, 4), "valid": drv.is_valid}))
        """,
        extra_args="-Y",
        expect={"required_files": ["res.json"], "assert_json": [{"file": "res.json", "equals": {"valid": False}}]},
    )


def gen_gui_scripted(root: Path) -> None:
    # Comprehensive timer-driven GUI sweep across all workspaces, editors, property tabs, and viewport modes
    py_case(
        root,
        "gui_scripted",
        "workspaces_editors_modes_and_tabs",
        """
        import bpy, json, subprocess

        ws_names = [ws.name for ws in bpy.data.workspaces]
        prop_tabs = ['RENDER', 'OUTPUT', 'VIEW_LAYER', 'SCENE', 'WORLD', 'OBJECT', 'MODIFIER', 'PARTICLES', 'PHYSICS', 'CONSTRAINT', 'DATA', 'MATERIAL', 'TEXTURE']
        state = {"stage": 0, "idx": 0, "pending_ws": None, "visited_ws": [], "ws_layouts": {}, "visited_tabs": []}

        def tick():
            st = state["stage"]
            if st == 0:
                if state["pending_ws"] is not None:
                    state["ws_layouts"][state["pending_ws"]] = sorted(a.type for a in bpy.context.screen.areas)
                    state["pending_ws"] = None
                if state["idx"] < len(ws_names):
                    ws = bpy.data.workspaces[ws_names[state["idx"]]]
                    bpy.context.window.workspace = ws
                    state["visited_ws"].append(ws.name)
                    state["pending_ws"] = ws.name
                    state["idx"] += 1
                    return 0.15
                bpy.context.window.workspace = bpy.data.workspaces["Layout"]
                state["stage"] = 1; state["idx"] = 0
                return 0.15
            if st == 1:
                # Cycle every Properties editor tab so bl_ui + editors/space_buttons draw code runs
                if state["idx"] < len(prop_tabs):
                    tab = prop_tabs[state["idx"]]
                    for area in bpy.context.screen.areas:
                        if area.type == 'PROPERTIES':
                            try:
                                area.spaces.active.context = tab
                                state["visited_tabs"].append(tab)
                            except Exception:
                                pass
                    state["idx"] += 1
                    return 0.08
                state["stage"] = 2
                return 0.15
            if st == 2:
                # Cycle 3D Viewport shading & interaction modes
                for area in bpy.context.screen.areas:
                    if area.type == 'VIEW_3D':
                        sp = area.spaces.active
                        for sm in ('WIREFRAME', 'SOLID', 'MATERIAL', 'RENDERED', 'SOLID'):
                            sp.shading.type = sm
                bpy.ops.object.mode_set(mode='EDIT')
                bpy.ops.mesh.subdivide()
                bpy.ops.object.mode_set(mode='SCULPT')
                bpy.ops.object.mode_set(mode='VERTEX_PAINT')
                bpy.ops.object.mode_set(mode='WEIGHT_PAINT')
                bpy.ops.object.mode_set(mode='OBJECT')
                state["stage"] = 3
                return 0.25
            subprocess.run(["import", "-window", "root", "gui_final.png"], check=True)
            open("visited.json", "w").write(json.dumps({"ws": state["visited_ws"], "ws_layouts": state["ws_layouts"], "tabs": state["visited_tabs"]}, sort_keys=True, indent=2))
            bpy.ops.wm.quit_blender()
            return None

        bpy.app.timers.register(tick, first_interval=0.5)
        """,
        kind="gui",
        extra_args="--window-geometry 0 0 1280 800",
        expect={"required_files": ["gui_final.png", "visited.json"]},
    )
    py_case(
        root,
        "gui_scripted",
        "all_editor_types_redraw",
        """
        import bpy, json
        editor_types = [
            'VIEW_3D', 'IMAGE_EDITOR', 'NODE_EDITOR', 'SEQUENCE_EDITOR',
            'CLIP_EDITOR', 'DOPESHEET_EDITOR', 'GRAPH_EDITOR', 'NLA_EDITOR',
            'TEXT_EDITOR', 'CONSOLE', 'INFO', 'OUTLINER', 'PROPERTIES',
            'FILE_BROWSER', 'PREFERENCES',
        ]
        state = {"i": 0, "pending": False, "observed": []}

        def tick():
            if state["pending"]:
                state["observed"].append(bpy.context.screen.areas[0].type)
                state["pending"] = False
            i = state["i"]
            if i < len(editor_types):
                bpy.context.screen.areas[0].type = editor_types[i]
                state["pending"] = True
                state["i"] += 1
                return 0.12
            bpy.context.screen.areas[0].type = 'VIEW_3D'
            open("editors.json", "w").write(json.dumps({"observed": state["observed"], "count": len(state["observed"])}, indent=2))
            bpy.ops.wm.quit_blender()
            return None

        bpy.app.timers.register(tick, first_interval=0.4)
        """,
        kind="gui",
        extra_args="--window-geometry 0 0 1280 800",
        expect={"required_files": ["editors.json"], "assert_json": [{"file": "editors.json", "equals": {"count": 15}}]},
    )
    py_case(
        root,
        "gui_scripted",
        "sculpt_paint_and_text_editor",
        """
        import bpy, json, math, traceback

        state = {"stage": 0, "done": [], "metrics": {}}

        def tick():
            try:
                st = state["stage"]
                if st == 0:
                    bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
                    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, location=(0, 0, 0))
                    obj = bpy.context.active_object
                    before_sculpt = [v.co.copy() for v in obj.data.vertices]
                    bpy.ops.object.mode_set(mode='SCULPT')
                    b = bpy.data.brushes.new("LocalDraw", mode='SCULPT')
                    if hasattr(b, 'sculpt_brush_type'):
                        b.sculpt_brush_type = 'DRAW'
                    b.size = 80
                    b.strength = 0.8
                    bpy.context.scene.tool_settings.sculpt.brush = b
                    state["done"].append("sculpt_enter")
                    for area in bpy.context.screen.areas:
                        if area.type == 'VIEW_3D':
                            win_reg = next((r for r in area.regions if r.type == 'WINDOW'), None)
                            if win_reg is not None:
                                cx, cy = win_reg.width // 2, win_reg.height // 2
                                with bpy.context.temp_override(area=area, region=win_reg):
                                    bpy.ops.sculpt.brush_stroke(stroke=[
                                        {"name": "s0", "location": (0.0, 0.0, 1.0), "mouse": (cx - 20, cy), "mouse_event": (cx - 20, cy), "pressure": 1.0, "size": 80.0, "pen_flip": False, "x_tilt": 0.0, "y_tilt": 0.0, "time": 0.0, "is_start": True},
                                        {"name": "s1", "location": (0.0, 0.0, 1.0), "mouse": (cx, cy), "mouse_event": (cx, cy), "pressure": 1.0, "size": 80.0, "pen_flip": False, "x_tilt": 0.0, "y_tilt": 0.0, "time": 0.05, "is_start": False},
                                        {"name": "s2", "location": (0.0, 0.0, 1.0), "mouse": (cx + 20, cy), "mouse_event": (cx + 20, cy), "pressure": 1.0, "size": 80.0, "pen_flip": False, "x_tilt": 0.0, "y_tilt": 0.0, "time": 0.1, "is_start": False},
                                    ])
                                    bpy.ops.sculpt.symmetrize()
                    after_sculpt = [v.co.copy() for v in obj.data.vertices]
                    max_disp = max((a - b).length for a, b in zip(after_sculpt, before_sculpt))
                    xs = [v.x for v in after_sculpt]; ys = [v.y for v in after_sculpt]; zs = [v.z for v in after_sculpt]
                    state["metrics"]["sculpt_max_disp"] = round(float(max_disp), 4)
                    state["metrics"]["sculpt_bbox"] = [round(min(xs), 3), round(max(xs), 3), round(min(ys), 3), round(max(ys), 3), round(min(zs), 3), round(max(zs), 3)]
                    bpy.ops.object.mode_set(mode='VERTEX_PAINT')
                    bpy.ops.paint.vertex_color_dirt()
                    bpy.ops.paint.vertex_color_smooth()
                    bpy.ops.object.mode_set(mode='OBJECT')
                    state["done"].append("sculpt_vpaint_ok")
                    state["stage"] = 2
                    return 0.15
                if st == 2:
                    # Rigged mesh Weight Paint stroke/gradient + evaluated pose deformation
                    bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
                    bpy.ops.mesh.primitive_grid_add(x_subdivisions=8, y_subdivisions=8, size=2.0, location=(0, 0, 0))
                    mesh_obj = bpy.context.active_object
                    vg_root = mesh_obj.vertex_groups.new(name="Root")
                    vg_tip = mesh_obj.vertex_groups.new(name="Tip")
                    all_idx = list(range(len(mesh_obj.data.vertices)))
                    vg_root.add(all_idx, 1.0, 'REPLACE')
                    vg_tip.add(all_idx, 0.0, 'REPLACE')
                    bpy.ops.object.armature_add(location=(-1.0, 0, 0))
                    arm = bpy.context.active_object
                    bpy.ops.object.mode_set(mode='EDIT')
                    b0 = arm.data.edit_bones[0]; b0.name = "Root"; b0.head = (0, 0, 0); b0.tail = (1.0, 0, 0)
                    b1 = arm.data.edit_bones.new("Tip"); b1.head = (1.0, 0, 0); b1.tail = (2.0, 0, 0); b1.parent = b0
                    bpy.ops.object.mode_set(mode='POSE')
                    arm.pose.bones["Tip"].rotation_mode = 'XYZ'
                    arm.pose.bones["Tip"].rotation_euler = (0.0, -math.radians(60.0), 0.0)
                    bpy.ops.object.mode_set(mode='OBJECT')
                    mod = mesh_obj.modifiers.new("Arm", 'ARMATURE'); mod.object = arm
                    bpy.context.view_layer.objects.active = mesh_obj; mesh_obj.select_set(True)
                    dg = bpy.context.evaluated_depsgraph_get()
                    ev = mesh_obj.evaluated_get(dg); me = ev.to_mesh()
                    before_max_z = max(v.co.z for v in me.vertices)
                    ev.to_mesh_clear()
                    mesh_obj.vertex_groups.active = vg_tip
                    bpy.ops.object.mode_set(mode='WEIGHT_PAINT')
                    wb = bpy.data.brushes.new("LocalWP", mode='WEIGHT_PAINT')
                    wb.weight = 1.0; wb.strength = 1.0; wb.size = 100
                    bpy.context.scene.tool_settings.weight_paint.brush = wb
                    for area in bpy.context.screen.areas:
                        if area.type == 'VIEW_3D':
                            win_reg = next((r for r in area.regions if r.type == 'WINDOW'), None)
                            if win_reg is not None:
                                cx, cy = win_reg.width // 2, win_reg.height // 2
                                with bpy.context.temp_override(area=area, region=win_reg):
                                    bpy.ops.paint.weight_gradient(type='LINEAR', xstart=cx - 120, xend=cx + 120, ystart=cy, yend=cy)
                    w_after = [round(vg_tip.weight(i), 4) for i in all_idx]
                    bpy.ops.object.mode_set(mode='OBJECT')
                    dg = bpy.context.evaluated_depsgraph_get()
                    ev = mesh_obj.evaluated_get(dg); me = ev.to_mesh()
                    after_max_z = max(v.co.z for v in me.vertices)
                    ev.to_mesh_clear()
                    state["metrics"]["wp_nonzero"] = sum(1 for w in w_after if w > 0.05)
                    state["metrics"]["wp_max_weight"] = max(w_after)
                    state["metrics"]["wp_before_max_z"] = round(float(before_max_z), 4)
                    state["metrics"]["wp_after_max_z"] = round(float(after_max_z), 4)
                    state["done"].append("weight_paint_deform_ok")
                    state["stage"] = 3
                    return 0.15
                if st == 3:
                    area = bpy.context.screen.areas[0]
                    area.type = 'TEXT_EDITOR'
                    txt = bpy.data.texts.new("Script.py")
                    area.spaces.active.text = txt
                    with bpy.context.temp_override(area=area):
                        bpy.ops.text.insert(text="import bpy\\nbpy.context.scene['text_exec_val'] = 1 + 2 * 21\\n")
                        bpy.ops.text.select_all()
                        bpy.ops.text.comment_toggle()
                        bpy.ops.text.comment_toggle()
                        bpy.ops.text.run_script()
                    area.type = 'VIEW_3D'
                    state["metrics"]["text_exec_val"] = int(bpy.context.scene.get("text_exec_val", 0))
                    state["done"].append("text_editor_ok")
                    state["stage"] = 4
                    return 0.15
                open("res.json", "w").write(json.dumps({"steps": state["done"], **state["metrics"]}, sort_keys=True, indent=2))
                bpy.ops.wm.quit_blender()
                return None
            except Exception:
                traceback.print_exc()
                bpy.ops.wm.quit_blender()
                return None

        bpy.app.timers.register(tick, first_interval=0.5)
        """,
        kind="gui",
        extra_args="--window-geometry 0 0 1280 800",
        expect={
            "required_files": ["res.json"],
            "assert_json": [{"file": "res.json", "equals": {"text_exec_val": 43}, "gt": {"sculpt_max_disp": 0.1, "wp_nonzero": 10, "wp_after_max_z": 0.1}}],
        },
    )


def gen_upstream(root: Path, src_dir: Path, data_dir: Path) -> None:
    """Wire upstream Blender 4.3.2 tests/python suites + blender-test-data regression scenes."""
    self_contained = [
        "bl_pyapi_bpy_path.py",
        "bl_pyapi_bpy_utils_units.py",
        "bl_pyapi_idprop.py",
        "bl_pyapi_mathutils.py",
        "bl_pyapi_prop_array.py",
        "bl_pyapi_text.py",
        "bl_keymap_completeness.py",
        "bl_load_addons.py",
        "bl_id_management.py",
        "bl_animation_armature.py",
        "bl_animation_nla_strip.py",
    ]
    for name in self_contained:
        if (src_dir / "tests/python" / name).is_file():
            cid = name.removesuffix(".py")
            cmd = (
                f'PYTHONPATH="$SRC/tests/python/modules" '
                f'"$BLENDER" -b --factory-startup -noaudio --threads 1 --python-exit-code 1 '
                f'--python "$SRC/tests/python/{name}"'
            )
            write_case(root, "upstream", cid, "cpu", cmd)

    data_backed = [
        ("bl_animation_fcurves", "bl_animation_fcurves.py", "animation", "cpu", "-- --testdir $TESTDATA/animation"),
        ("bl_animation_keyframing", "bl_animation_keyframing.py", "animation", "cpu", "-- --testdir $TESTDATA/animation"),
        ("bl_animation_drivers", "bl_animation_drivers.py", "animation", "cpu", "-- --testdir $TESTDATA/animation"),
        ("bl_rigging_symmetrize", "bl_rigging_symmetrize.py", "animation", "cpu", "-- --testdir $TESTDATA/animation"),
        ("bl_constraints", "bl_constraints.py", "constraints", "cpu", "-- --testdir $TESTDATA/constraints"),
        ("bl_node_field_type_inference", "bl_node_field_type_inference.py", "node_group", "cpu", "-- --testdir $TESTDATA/node_group"),
        ("bl_node_group_compat", "bl_node_group_compat.py", "node_group", "cpu", "-- --testdir $TESTDATA/node_group"),
        ("bl_node_group_interface", "bl_node_group_interface.py", "node_group", "cpu", "-- --testdir $TESTDATA/node_group"),
        ("bl_blendfile_io", "bl_blendfile_io.py", "libraries_and_linking", "cpu", "-- --output-dir ."),
        ("bevel_operator", "bevel_operator.py", "modeling", "cpu", "$TESTDATA/modeling/bevel_regression.blend"),
        ("boolean_operator", "boolean_operator.py", "modeling", "cpu", "$TESTDATA/modeling/bool_regression.blend"),
        ("curve_to_mesh", "curve_to_mesh.py", "modeling", "cpu", "$TESTDATA/modeling/curve_to_mesh.blend"),
        ("curves_extrude", "curves_extrude.py", "modeling", "cpu", "$TESTDATA/modeling/curves_extrude.blend"),
        ("deform_modifiers", "deform_modifiers.py", "modeling", "cpu", "$TESTDATA/modeling/deform_modifiers.blend"),
        ("modifiers", "modifiers.py", "modeling", "cpu", "$TESTDATA/modeling/modifiers.blend"),
        ("operators", "operators.py", "modeling", "cpu", "$TESTDATA/modeling/operators.blend"),
        ("physics_cloth", "physics_cloth.py", "physics", "cpu", "$TESTDATA/physics/cloth_test.blend"),
        ("physics_softbody", "physics_softbody.py", "physics", "cpu", "$TESTDATA/physics/softbody_test.blend"),
        ("physics_ocean", "physics_ocean.py", "physics", "cpu", "$TESTDATA/physics/ocean_test.blend"),
        ("physics_dynamic_paint", "physics_dynamic_paint.py", "physics", "cpu", "$TESTDATA/physics/dynamic_paint_test.blend"),
        ("physics_particle_system", "physics_particle_system.py", "physics", "cpu", "$TESTDATA/physics/particle_system_test.blend"),
        ("physics_particle_instance", "physics_particle_instance.py", "physics", "cpu", "$TESTDATA/physics/particle_instance_test.blend"),
    ]
    for cid, script, req_dir, kind, extra in data_backed:
        if not (src_dir / "tests/python" / script).is_file() or not (data_dir / req_dir).exists():
            continue
        if extra.startswith("$TESTDATA/"):
            rel = extra.removeprefix("$TESTDATA/")
            if not (data_dir / rel).is_file():
                continue
            cmd = (
                f'PYTHONPATH="$SRC/tests/python/modules" '
                f'"$BLENDER" -b --factory-startup -noaudio --threads 1 "{extra}" '
                f'--python-exit-code 1 --python "$SRC/tests/python/{script}" -- --run-all-tests'
            )
        else:
            cmd = (
                f'PYTHONPATH="$SRC/tests/python/modules" '
                f'"$BLENDER" -b --factory-startup -noaudio --threads 1 '
                f'--python-exit-code 1 --python "$SRC/tests/python/{script}" {extra}'
            )
        write_case(root, "upstream", cid, kind, cmd)

    # Geometry Nodes + Simulation Zones regression .blend files
    gn_dir = data_dir / "modeling/geometry_nodes"
    if gn_dir.is_dir():
        for blend in sorted(gn_dir.rglob("*.blend")):
            rel = blend.relative_to(data_dir).as_posix()
            # Skip known upstream-failing case and OpenVDB-only volume GN tests (WITH_OPENVDB=OFF)
            if "split_edges/partial_selection.blend" in rel or "/volume/" in rel or "volume_to_mesh" in rel or "mesh_to_volume" in rel or "points_to_volume" in rel:
                continue
            cid = "gn__" + blend.relative_to(gn_dir).with_suffix("").as_posix().replace("/", "_")
            is_sim = "simulation/" in rel
            runner_py = "geo_node_sim_test.py" if is_sim else "geo_node_test.py"
            if not (src_dir / "tests/python" / runner_py).is_file():
                continue
            cmd = (
                f'PYTHONPATH="$SRC/tests/python/modules" '
                f'"$BLENDER" -b --factory-startup -noaudio --threads 1 "$TESTDATA/{rel}" '
                f'--python-exit-code 1 --python "$SRC/tests/python/{runner_py}" -- --run-all-tests'
            )
            write_case(root, "upstream_gn", cid, "cpu", cmd)

    # Upstream Cycles render regression .blend scenes (round-robin across non-bake, non-fluid/volume subdirs)
    render_root = data_dir / "render"
    if render_root.is_dir():
        skip_subs = {"bake", "volume"}
        buckets: list[list[Path]] = []
        for sub in sorted(p for p in render_root.iterdir() if p.is_dir() and p.name not in skip_subs):
            blends = [
                b for b in sorted(sub.rglob("*.blend"))
                if not any(k in b.name.lower() for k in ("fluid", "smoke", "fire", "vdb", "openvdb"))
            ]
            if blends:
                buckets.append(blends)
        render_blends: list[Path] = []
        idx = 0
        while len(render_blends) < 150 and any(idx < len(b) for b in buckets):
            for b in buckets:
                if idx < len(b) and len(render_blends) < 150:
                    render_blends.append(b[idx])
            idx += 1
        for blend in render_blends:
            rel = blend.relative_to(data_dir).as_posix()
            cid = "ren__" + blend.relative_to(render_root).with_suffix("").as_posix().replace("/", "_")
            script = (
                "import os, bpy\n"
                "sc = bpy.context.scene\n"
                "sc.render.engine = 'CYCLES'\n"
                "sc.cycles.device = 'CPU'\n"
                "sc.cycles.samples = 8\n"
                "sc.cycles.use_adaptive_sampling = False\n"
                "sc.cycles.use_denoising = False\n"
                "sc.cycles.seed = 1\n"
                "sc.render.resolution_x = 128\n"
                "sc.render.resolution_y = 96\n"
                "sc.render.resolution_percentage = 100\n"
                "sc.render.image_settings.file_format = 'PNG'\n"
                "sc.render.filepath = os.path.abspath('out.png')\n"
                "bpy.ops.render.render(write_still=True)\n"
            )
            cmd = (
                f'"$BLENDER" -b --factory-startup -noaudio -Y --threads 1 "$TESTDATA/{rel}" '
                f'--python-exit-code 1 --python "$CASE_IN/run.py"'
            )
            write_case(root, "upstream_render", cid, "cpu", cmd, {"run.py": script})

    # Upstream legacy Grease Pencil .blend conversion scenes (covers grease_pencil_convert_legacy.cc)
    gp_dir = data_dir / "grease_pencil"
    if gp_dir.is_dir():
        for blend in sorted(gp_dir.rglob("*.blend"))[:20]:
            rel = blend.relative_to(data_dir).as_posix()
            cid = "gp__" + blend.relative_to(gp_dir).with_suffix("").as_posix().replace("/", "_")
            script = (
                "import json, bpy\n"
                "dg = bpy.context.evaluated_depsgraph_get()\n"
                "gps = [o for o in bpy.data.objects if o.type in ('GREASEPENCIL', 'GPENCIL')]\n"
                "out = {}\n"
                "for o in sorted(gps, key=lambda x: x.name):\n"
                "    ev_data = o.evaluated_get(dg).data\n"
                "    mats = [m.name if m else None for m in getattr(ev_data, 'materials', [])]\n"
                "    layers_out = []\n"
                "    for lyr in getattr(ev_data, 'layers', []):\n"
                "        lname = getattr(lyr, 'name', None) or getattr(lyr, 'info', '')\n"
                "        frames_out = []\n"
                "        for fr in getattr(lyr, 'frames', []):\n"
                "            dr = getattr(fr, 'drawing', None)\n"
                "            strokes = list(getattr(dr, 'strokes', [])) if dr is not None else list(getattr(fr, 'strokes', []))\n"
                "            st_recs = []\n"
                "            if len(strokes) <= 64:\n"
                "                sel_st = strokes\n"
                "            else:\n"
                "                step_s = (len(strokes) - 1) / 63.0\n"
                "                sel_st = [strokes[round(i * step_s)] for i in range(64)]\n"
                "            for st in sel_st:\n"
                "                pts = list(getattr(st, 'points', []))\n"
                "                if len(pts) <= 32:\n"
                "                    sel_p = pts\n"
                "                else:\n"
                "                    step_p = (len(pts) - 1) / 31.0\n"
                "                    sel_p = [pts[round(i * step_p)] for i in range(32)]\n"
                "                pt_list = []\n"
                "                for pt in sel_p:\n"
                "                    pos = getattr(pt, 'position', getattr(pt, 'co', (0.0, 0.0, 0.0)))\n"
                "                    rad = float(getattr(pt, 'radius', getattr(pt, 'pressure', 0.0)))\n"
                "                    op = float(getattr(pt, 'opacity', getattr(pt, 'strength', 1.0)))\n"
                "                    pt_list.append([round(float(pos[0]), 4), round(float(pos[1]), 4), round(float(pos[2]), 4), round(rad, 4), round(op, 4)])\n"
                "                cyc = bool(getattr(st, 'cyclic', getattr(st, 'use_cyclic', False)))\n"
                "                mat_i = int(getattr(st, 'material_index', 0))\n"
                "                st_recs.append({'n': len(pts), 'cyclic': cyc, 'mat': mat_i, 'pts': pt_list})\n"
                "            frames_out.append({'frame': int(getattr(fr, 'frame_number', 0)), 'stroke_count': len(strokes), 'strokes': st_recs})\n"
                "        layers_out.append({\n"
                "            'name': lname,\n"
                "            'hide': bool(getattr(lyr, 'hide', False)),\n"
                "            'opacity': round(float(getattr(lyr, 'opacity', 1.0)), 4),\n"
                "            'frames': frames_out,\n"
                "        })\n"
                "    out[o.name] = {'layer_count': len(layers_out), 'materials': mats, 'layers': layers_out}\n"
                "open('gp_stats.json', 'w').write(json.dumps(out, sort_keys=True, indent=2))\n"
            )
            cmd = (
                f'"$BLENDER" -b --factory-startup -noaudio -Y --threads 1 "$TESTDATA/{rel}" '
                f'--python-exit-code 1 --python "$CASE_IN/run.py"'
            )
            write_case(root, "curves_gp", cid, "cpu", cmd, {"run.py": script})

    # Upstream Compositor & Sequencer regression .blend scenes
    for sub, fam in (("compositor", "upstream_comp"), ("sequence_editing", "upstream_vse")):
        sub_dir = data_dir / sub
        if not sub_dir.is_dir():
            continue
        for blend in sorted(sub_dir.rglob("*.blend"))[:60]:
            rel = blend.relative_to(data_dir).as_posix()
            cid = f"{sub[:4]}__" + blend.relative_to(sub_dir).with_suffix("").as_posix().replace("/", "_")
            script = (
                "import os, bpy\n"
                "sc = bpy.context.scene\n"
                "if sc.render.engine in ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT', 'BLENDER_WORKBENCH'):\n"
                "    sc.render.engine = 'CYCLES'\n"
                "    sc.cycles.device = 'CPU'\n"
                "    sc.cycles.samples = 4\n"
                "    sc.cycles.use_denoising = False\n"
                "    sc.cycles.seed = 1\n"
                "if hasattr(sc.render, 'compositor_device'):\n"
                "    sc.render.compositor_device = 'CPU'\n"
                "sc.render.resolution_x = 128\n"
                "sc.render.resolution_y = 96\n"
                "sc.render.resolution_percentage = 100\n"
                "sc.render.image_settings.file_format = 'PNG'\n"
                "sc.render.filepath = os.path.abspath('out.png')\n"
                "bpy.ops.render.render(write_still=True)\n"
            )
            cmd = (
                f'"$BLENDER" -b --factory-startup -noaudio -Y --threads 1 "$TESTDATA/{rel}" '
                f'--python-exit-code 1 --python "$CASE_IN/run.py"'
            )
            write_case(root, fam, cid, "cpu", cmd, {"run.py": script})


def main() -> None:
    if len(sys.argv) != 4:
        raise SystemExit(f"usage: {sys.argv[0]} <blender_src_dir> <test_data_dir> <out_cases_dir>")
    src_dir = Path(sys.argv[1])
    data_dir = Path(sys.argv[2])
    out_dir = Path(sys.argv[3])
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    gen_cli(out_dir)
    gen_blend_io(out_dir)
    gen_pyapi(out_dir)
    gen_bmesh_edit(out_dir)
    gen_modifiers(out_dir)
    gen_curves_gp(out_dir)
    gen_geo_nodes(out_dir)
    gen_shader_nodes(out_dir)
    gen_anim_rig(out_dir)
    gen_physics(out_dir)
    gen_render_cycles(out_dir)
    gen_render_gl(out_dir)
    gen_comp_vse(out_dir)
    gen_io_3d(out_dir)
    gen_io_media(out_dir)
    gen_mutate(out_dir)
    gen_gui_scripted(out_dir)
    gen_upstream(out_dir, src_dir, data_dir)

    total = 0
    for fam in sorted(p for p in out_dir.iterdir() if p.is_dir()):
        n = sum(1 for c in fam.iterdir() if c.is_dir())
        total += n
        print(f"  {fam.name:20s}: {n:4d} cases")
    print(f"TOTAL: {total} cases in {out_dir}")


if __name__ == "__main__":
    main()
