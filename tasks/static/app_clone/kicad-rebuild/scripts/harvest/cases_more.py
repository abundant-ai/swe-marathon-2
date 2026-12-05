"""Cases for the commands added to the scope after the first harvest: the 3D exports
(`pcb export step`, `stpz`, `brep`, `xao`, `stl`, `ply`, `glb`, `vrml`, `u3d`, `3dpdf`),
`pcb render`, `pcb import`, `sch export python-bom`, and KiCad's legacy formats (`.sch`, `.lib`,
`.brd`, `.mod`) in the commands that read them. Called by cases.py (`--part more`); ids start
with "n" so the records merge with the first harvest's.

Visible inputs: the demo projects, and the import and legacy samples in the agent's image
(SAMPLES, copied into /app/samples). Hidden: the template projects, edited boards and
schematics, KiCad's QA boards, and the rest of KiCad's importer and legacy test data.
"""

from __future__ import annotations

import os
import random
from pathlib import Path

rng = random.Random(20261201)
MAX_3D = 3_000_000  # bytes of board: larger boards give 3D files of tens of MB
MAX_MESH = 1_200_000  # meshes (STL, PLY, GLB, VRML, U3D) are about ten times the board

# family -> commands on a board (the board file is appended)
STEP = [
    ["pcb", "export", "step", "-o", "out/board.step"],
    ["pcb", "export", "step", "--board-only", "-o", "out/board.step"],
    [
        "pcb",
        "export",
        "step",
        "--include-tracks",
        "--include-pads",
        "--include-zones",
        "-o",
        "out/board.step",
    ],
    [
        "pcb",
        "export",
        "step",
        "--include-silkscreen",
        "--include-soldermask",
        "-o",
        "out/board.step",
    ],
    [
        "pcb",
        "export",
        "step",
        "--include-tracks",
        "--include-inner-copper",
        "--fill-all-vias",
        "-o",
        "out/board.step",
    ],
    [
        "pcb",
        "export",
        "step",
        "--no-board-body",
        "--include-pads",
        "--no-extra-pad-thickness",
        "-o",
        "out/board.step",
    ],
    [
        "pcb",
        "export",
        "step",
        "--cut-vias-in-body",
        "--grid-origin",
        "-o",
        "out/board.step",
    ],
    [
        "pcb",
        "export",
        "step",
        "--drill-origin",
        "--no-optimize-step",
        "-o",
        "out/board.step",
    ],
    [
        "pcb",
        "export",
        "step",
        "--user-origin",
        "25.4x12.7mm",
        "--min-distance",
        "0.1mm",
        "-o",
        "out/board.step",
    ],
    [
        "pcb",
        "export",
        "step",
        "--include-tracks",
        "--net-filter",
        "GND*",
        "-o",
        "out/board.step",
    ],
    [
        "pcb",
        "export",
        "step",
        "--component-filter",
        "R*,C1",
        "--no-dnp",
        "--no-unspecified",
        "--subst-models",
        "-o",
        "out/board.step",
    ],
    [
        "pcb",
        "export",
        "step",
        "--include-tracks",
        "--include-pads",
        "--fuse-shapes",
        "-o",
        "out/board.step",
    ],
    ["pcb", "export", "stpz", "-o", "out/board.stpz"],
    [
        "pcb",
        "export",
        "stpz",
        "--include-tracks",
        "--include-zones",
        "-o",
        "out/board.stpz",
    ],
    ["pcb", "export", "brep", "-o", "out/board.brep"],
    [
        "pcb",
        "export",
        "brep",
        "--include-pads",
        "--include-silkscreen",
        "-o",
        "out/board.brep",
    ],
    ["pcb", "export", "xao", "-o", "out/board.xao"],
    ["pcb", "export", "xao", "--include-tracks", "--board-only", "-o", "out/board.xao"],
    ["pcb", "export", "step", "-o", "out/"],
    ["pcb", "export", "step", "--force", "-o", "out/board.step"],
]
MESH = [
    ["pcb", "export", "stl", "-o", "out/board.stl"],
    [
        "pcb",
        "export",
        "stl",
        "--include-tracks",
        "--include-pads",
        "-o",
        "out/board.stl",
    ],
    ["pcb", "export", "ply", "-o", "out/board.ply"],
    [
        "pcb",
        "export",
        "ply",
        "--include-silkscreen",
        "--include-soldermask",
        "-o",
        "out/board.ply",
    ],
    ["pcb", "export", "glb", "-o", "out/board.glb"],
    [
        "pcb",
        "export",
        "glb",
        "--include-tracks",
        "--include-zones",
        "--grid-origin",
        "-o",
        "out/board.glb",
    ],
    ["pcb", "export", "vrml", "-o", "out/board.wrl"],
    ["pcb", "export", "vrml", "--units", "in", "-o", "out/board.wrl"],
    [
        "pcb",
        "export",
        "vrml",
        "--units",
        "tenths",
        "--user-origin",
        "10x10mm",
        "-o",
        "out/board.wrl",
    ],
    [
        "pcb",
        "export",
        "vrml",
        "--models-dir",
        "shapes",
        "--models-relative",
        "-o",
        "out/board.wrl",
    ],
    ["pcb", "export", "u3d", "-o", "out/board.u3d"],
    ["pcb", "export", "u3d", "--include-tracks", "-o", "out/board.u3d"],
]
PDF3D = [
    ["pcb", "export", "3dpdf", "-o", "out/board.pdf"],
    [
        "pcb",
        "export",
        "3dpdf",
        "--include-tracks",
        "--include-silkscreen",
        "-o",
        "out/board.pdf",
    ],
]
SMALL = ["-w", "480", "-h", "270"]
RENDER = [
    ["pcb", "render", *SMALL, "-o", "out/top.png"],
    ["pcb", "render", *SMALL, "--side", "bottom", "-o", "out/bottom.png"],
    [
        "pcb",
        "render",
        *SMALL,
        "--side",
        "left",
        "--background",
        "opaque",
        "-o",
        "out/left.png",
    ],
    [
        "pcb",
        "render",
        *SMALL,
        "--side",
        "front",
        "--perspective",
        "-o",
        "out/front.png",
    ],
    ["pcb", "render", *SMALL, "--zoom", "2", "--pan", "3,0,0", "-o", "out/zoom.png"],
    [
        "pcb",
        "render",
        *SMALL,
        "--rotate",
        "-45,0,45",
        "--pivot",
        "1,1,0",
        "-o",
        "out/rot.png",
    ],
    [
        "pcb",
        "render",
        *SMALL,
        "--preset",
        "follow_pcb_editor",
        "--use-board-stackup-colors",
        "-o",
        "out/ed.png",
    ],
    [
        "pcb",
        "render",
        *SMALL,
        "--light-top",
        "0.5,0.2,0.2",
        "--light-camera",
        "0.9,0.9,0.9",
        "--light-side-elevation",
        "30",
        "-o",
        "out/light.png",
    ],
    ["pcb", "render", *SMALL, "--background", "opaque", "-o", "out/top.jpg"],
    ["pcb", "render", "-o", "out/full.png"],
    ["pcb", "render", *SMALL, "--quality", "high", "-o", "out/high.png"],
    ["pcb", "render", *SMALL, "--floor", "-o", "out/floor.png"],
    ["pcb", "render", *SMALL, "--quality", "user", "-o", "out/user.png"],
]
PYBOM = [
    ["sch", "export", "python-bom", "-o", "out/bom.xml"],
    ["sch", "export", "python-bom"],
]
IMPORT_OPTS = [
    ["--report-format", "json", "--report-file", "out/report.json"],
    ["--report-format", "text"],
    [],
]
# Importer test data by format: (format option, folder under plugins/, file suffixes).
IMPORTERS = [
    ("altium", "altium", (".PcbDoc", ".CMPcbDoc", ".CSPcbDoc")),
    ("solidworks", "altium", (".SWPcbDoc",)),
    ("eagle", "eagle", (".brd",)),
    ("cadstar", "cadstar", (".cpa",)),
    ("fabmaster", "fabmaster", (".txt",)),
    ("pcad", "pcad", (".pcb", ".PCB")),
    ("pads", "pads", (".asc", ".ASC")),
    ("auto", "allegro", (".brd",)),
    ("auto", "easyeda", (".json", ".zip")),
    ("auto", "easyedapro", (".epro", ".zip", ".json")),
]
# Inputs the agent gets as samples (/app/samples): one board of each importer folder (the
# smallest of at least 10 kB; schematics and libraries are left out), and two of the legacy demos.
SAMPLE_LEGACY = ("ecc83", "pic_programmer")
SKIP_NAMES = ("license", "readme", "sources")

USAGE = [
    ["pcb", "export", "step"],
    [
        "pcb",
        "export",
        "step",
        "--user-origin",
        "nonsense",
        "-o",
        "out/x.step",
        "nope.kicad_pcb",
    ],
    ["pcb", "export", "vrml", "--units", "furlong", "-o", "out/x.wrl"],
    ["pcb", "export", "glb", "-o", "out/x.glb", "nope.kicad_pcb"],
    ["pcb", "render", "nope.kicad_pcb"],
    ["pcb", "render", "-o", "out/x.bmp"],
    ["pcb", "render", "--side", "diagonal", "-o", "out/x.png"],
    ["pcb", "render", "--quality", "ultra", "-o", "out/x.png"],
    ["pcb", "import"],
    ["pcb", "import", "--format", "bogus", "x.asc"],
    ["pcb", "import", "missing.asc"],
    ["pcb", "import", "--report-format", "xml", "x.asc"],
    ["sch", "export", "python-bom"],
    ["sch", "export", "python-bom", "nope.kicad_sch"],
]
FAMILY = {
    "step": "3d-step",
    "stpz": "3d-step",
    "brep": "3d-step",
    "xao": "3d-step",
    "stl": "3d-mesh",
    "ply": "3d-mesh",
    "glb": "3d-mesh",
    "vrml": "3d-mesh",
    "u3d": "3d-mesh",
    "3dpdf": "3d-pdf",
    "render": "render",
    "import": "import",
    "python-bom": "python-bom",
}
# Edits whose 3D shape or picture differs (from cases.PCB_MUTATIONS).
EDITS_3D = (
    "del_segment",
    "del_via",
    "del_footprint",
    "del_zone",
    "del_edge",
    "move_footprint",
    "rotate_footprint",
    "track_width",
    "fp_dnp",
)


def family_of(argv):
    if argv[:2] == ["pcb", "export"] and len(argv) > 2:
        return FAMILY.get(argv[2])
    if argv[:2] == ["pcb", "render"]:
        return "render"
    if argv[:2] == ["pcb", "import"]:
        return "import"
    if argv[:3] == ["sch", "export", "python-bom"]:
        return "python-bom"
    return None


def import_files(plugins):
    """(format option, path, visible) for each importer test file."""
    out = []
    for fmt, sub, suffixes in IMPORTERS:
        d = os.path.join(plugins, sub)
        files = (
            sorted(
                str(p)
                for p in Path(d).rglob("*")
                if p.is_file()
                and p.name.endswith(suffixes)
                and not p.name.lower().startswith(SKIP_NAMES)
            )
            if os.path.isdir(d)
            else []
        )
        sized = sorted(
            (
                p
                for p in files  # boards: not EasyEDA schematics or CADSTAR libraries
                if not os.path.basename(p).startswith("SCH_") and "/lib/" not in p
            ),
            key=lambda p: (os.path.getsize(p) < 10_000, os.path.getsize(p), p),
        )
        sample = sized[0] if sized else None  # the smallest board of at least 10 kB
        for p in files:
            out.append((fmt, p, p == sample))
    for name in sorted(os.listdir(plugins)) if os.path.isdir(plugins) else []:
        if name.startswith("fakeboard."):
            out.append(("auto", os.path.join(plugins, name), False))
    return out


def sample_files(plugins, legacy):
    """{path in /app/samples: source} of the visible import and legacy samples."""
    out = {}
    for fmt, p, visible in import_files(plugins):
        if visible:
            d = os.path.dirname(p)
            for f in [os.path.basename(p)] + [
                f
                for f in sorted(os.listdir(d))
                if f.lower().startswith(SKIP_NAMES)
                and os.path.isfile(os.path.join(d, f))
            ]:  # with the folder's licence and source notes
                top = os.path.relpath(p, plugins).split(os.sep)[0]
                out[f"import/{top}/{f}"] = os.path.join(d, f)
    for name in SAMPLE_LEGACY:
        d = os.path.join(legacy, name)
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if os.path.isfile(os.path.join(d, f)):
                out[f"legacy/{name}/{f}"] = os.path.join(d, f)
    return out


def legacy_projects(legacy, qa):
    """(name, folder, files by suffix, visible) for each folder holding legacy KiCad files: the
    legacy demos of the importer data and the legacy schematics of the eeschema QA data."""
    out = []
    roots = [(legacy, "legacy")] + ([(qa, "qa")] if qa else [])
    for base, tag in roots:
        for d, dirs, files in os.walk(base):
            dirs.sort()
            rel = os.path.relpath(d, base)
            if tag == "qa" and rel.split(os.sep)[0] in ("plugins", "io"):
                continue  # gEDA, Eagle, Altium... schematics are not KiCad's legacy format
            by = {}
            for f in sorted(files):
                ext = f.rsplit(".", 1)[-1].lower() if "." in f else ""
                if ext in ("sch", "lib", "brd", "mod"):
                    if ext == "sch" and not Path(d, f).read_bytes()[:40].startswith(
                        b"EESchema Schematic"
                    ):
                        continue
                    if ext == "lib" and not Path(d, f).read_bytes()[:20].startswith(
                        b"EESchema-LIBRARY"
                    ):
                        continue
                    by.setdefault(ext, []).append(f)
            if by:
                visible = tag == "legacy" and rel.split(os.sep)[0] in SAMPLE_LEGACY
                out.append((f"{tag}-legacy/{rel}", d, by, visible))
    return out


def top_sheets(d, schs):
    """Legacy schematics no other schematic of the folder uses as a sheet."""
    used = set()
    for f in schs:
        for line in Path(d, f).read_text(errors="replace").splitlines():
            if line.startswith("F1 "):
                used.add(line.split('"')[1] if '"' in line else "")
    return [f for f in schs if f not in used]


def build_more(
    demos,
    templates,
    qa,
    qa_pcb,
    projects,
    qa_boards,
    pcb_mutations,
    sch_mutations,
    splice,
    seeds=1,
):
    cases = []

    def add(**c):
        c.setdefault("keep", "models")
        cases.append(c)

    # 3D exports and renders of the demo (visible) and template (hidden) boards.
    projs = projects(demos, "demo") + projects(templates, "template")
    for name, d, stem, has_sch, boards in projs:
        hidden = name.startswith("template/")
        for b in boards:
            if os.path.getsize(os.path.join(d, b)) > MAX_3D:
                continue
            bname = name if b == stem + ".kicad_pcb" else f"{name}/{b}"
            mesh = MESH if os.path.getsize(os.path.join(d, b)) <= MAX_MESH else []
            for a in STEP + mesh + PDF3D + RENDER:
                add(
                    family=family_of(a),
                    kind="command",
                    hidden=hidden,
                    project=bname,
                    src=d,
                    argv=a + [b],
                )
            text = Path(d, b).read_text()
            for mname in EDITS_3D:
                new = pcb_mutations[mname](text)
                if new is None or new == text:
                    continue
                for a in (STEP[0], STEP[2], MESH[4], RENDER[0], RENDER[1]):
                    add(
                        family=family_of(a),
                        kind="edit:" + mname,
                        hidden=True,
                        project=bname,
                        src=d,
                        argv=a + [b],
                        patch={b: splice(text, new)},
                    )
        # python-bom on each schematic, and on edits of it.
        if has_sch:
            top = stem + ".kicad_sch"
            for a in PYBOM:
                add(
                    family="python-bom",
                    kind="command",
                    hidden=hidden,
                    project=name,
                    src=d,
                    argv=a + [top],
                )
            text = Path(d, top).read_text()
            for mname in (
                "del_symbol",
                "value",
                "footprint",
                "dnp",
                "add_field",
                "in_bom",
                "dup_ref",
                "value_expr",
                "truncate",
            ):
                new = sch_mutations[mname](text)
                if new is None or new == text:
                    continue
                add(
                    family="python-bom",
                    kind="edit:" + mname,
                    hidden=True,
                    project=name,
                    src=d,
                    argv=PYBOM[0] + [top],
                    patch={top: splice(text, new)},
                )
    # KiCad's QA boards (hidden): a STEP, a GLB and a render of each.
    for name, d, b in qa_boards(qa_pcb) if qa_pcb else []:
        if os.path.getsize(os.path.join(d, b)) > MAX_3D:
            continue
        for a in (STEP[0], STEP[2], MESH[4], RENDER[0]):
            add(
                family=family_of(a),
                kind="qa",
                hidden=True,
                project=name,
                src=d,
                argv=a + [b],
                stem=b[: -len(".kicad_pcb")],
            )
    # Imports of KiCad's importer test data; one file of each folder is a visible sample.
    plugins = os.path.join(qa_pcb, "plugins") if qa_pcb else ""
    for fmt, p, visible in import_files(plugins):
        n = os.path.basename(p)
        for i, opts in enumerate(IMPORT_OPTS):
            if i and not (visible or rng.random() < 0.3):
                continue
            fmts = [fmt] + (["auto"] if fmt != "auto" and i == 0 else [])
            for f in fmts:
                add(
                    family="import",
                    kind="import",
                    hidden=not visible,
                    project=f"import/{os.path.relpath(p, plugins)}",
                    copy={n: p},
                    keep="all",
                    argv=[
                        "pcb",
                        "import",
                        "--format",
                        f,
                        *opts,
                        "-o",
                        "out/board.kicad_pcb",
                        n,
                    ],
                )
        if visible:
            add(
                family="import",
                kind="import",
                hidden=False,
                project=f"import/{os.path.relpath(p, plugins)}",
                copy={n: p},
                keep="all",
                argv=["pcb", "import", n],
            )
    # Legacy files in the commands that read them.
    legacy = os.path.join(plugins, "legacy_demos")
    for name, d, by, visible in legacy_projects(legacy, qa):
        for s in top_sheets(d, by.get("sch", [])):
            for a in (
                ["sch", "erc", "-o", "out/erc.rpt"],
                ["sch", "erc", "--format", "json", "-o", "out/erc.json"],
                ["sch", "export", "netlist", "-o", "out/net.net"],
                [
                    "sch",
                    "export",
                    "netlist",
                    "--format",
                    "kicadxml",
                    "-o",
                    "out/net.xml",
                ],
                ["sch", "export", "bom", "-o", "out/bom.csv"],
                ["sch", "export", "python-bom", "-o", "out/bom.xml"],
                ["sch", "export", "svg", "-o", "out/svg"],
                ["sch", "export", "pdf", "-o", "out/sch.pdf"],
                ["sch", "upgrade", "--force"],
            ):
                add(
                    family="legacy",
                    kind="legacy",
                    hidden=not visible,
                    project=name,
                    src=d,
                    keep="all",
                    argv=a + [s],
                )
        for lib in by.get("lib", []):
            for a in (
                ["sym", "upgrade", "-o", "out/lib.kicad_sym"],
                ["sym", "export", "svg", "-o", "out/svg"],
            ):
                add(
                    family="legacy",
                    kind="legacy",
                    hidden=not visible,
                    project=name,
                    src=d,
                    keep="all",
                    argv=a + [lib],
                )
        for b in by.get("brd", []):
            for a in (
                ["pcb", "drc", "-o", "out/drc.rpt"],
                ["pcb", "export", "gerbers", "-o", "out/gerber/"],
                ["pcb", "export", "drill", "-o", "out/drill/"],
                ["pcb", "export", "pos", "-o", "out/pos.txt"],
                [
                    "pcb",
                    "export",
                    "svg",
                    "-l",
                    "F.Cu,Edge.Cuts",
                    "--mode-single",
                    "-o",
                    "out/board.svg",
                ],
                ["pcb", "export", "step", "-o", "out/board.step"],
                ["pcb", "upgrade", "--force"],
            ):
                add(
                    family="legacy",
                    kind="legacy",
                    hidden=not visible,
                    project=name,
                    src=d,
                    keep="all",
                    argv=a + [b],
                )
        for m in by.get("mod", []):
            for a in (
                ["fp", "upgrade", "-o", "out/lib.pretty"],
                ["fp", "export", "svg", "-o", "out/svg/"],
            ):
                add(
                    family="legacy",
                    kind="legacy",
                    hidden=not visible,
                    project=name,
                    src=d,
                    keep="all",
                    argv=a + [m],
                )
    # Usage errors of the new commands, on the first demo with a board.
    bdemo = next((p for p in projs if p[4]), None)
    for a in USAGE if bdemo else []:
        add(
            family=family_of(a) or "import",
            kind="usage",
            hidden=False,
            project=bdemo[0],
            src=bdemo[1],
            argv=a,
        )
    for i, c in enumerate(cases):
        c["id"] = f"n{i:05d}"
    return cases
