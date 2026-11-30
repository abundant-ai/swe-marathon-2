"""Scripted GUI sessions for gui_driver.py (dataset v2: short sessions, one feature each).

Steps: ("mkey", k...) keys to the main window; ("key", k...) keys to the focused window;
("type", text); ("menu", m, letters...) alt+m then accelerator letters; ("path", p) fill
and accept a file dialog ({WORK} = the session's work folder); ("click"|"dclick", x, y[, b]);
("drag", x1, y1, x2, y2[, b]); ("scroll", x, y, n); ("wait", s); ("shot", name);
("shell", cmd); ("close_dialog",); ("dock", name); ("dialog",).
Captures (graded, saved as state/<name>.<ext>): ("clip", name[, "png"]) the clipboard;
("editor", name) the editor's text; ("console", name[, x, y]) the console's text;
("dlgtext", name) the focused dialog's text; ("titles", name) the visible windows' titles.
Each session has a family (gui-view, gui-editor, gui-design, gui-files, gui-panels).
Layout at 1280x800 (default window state): editor x<875, 3D view x 880-1280 y 18-535,
3D view toolbar y 549, console y 585-775.
"""
GL = (1080, 280)
TB3D = {"preview": (914, 549), "render": (976, 549), "viewall": (1045, 549), "zoomin": (1111, 549),
        "zoomout": (1184, 549)}
TBED = {"new": (37, 49), "open": (108, 49), "save": (167, 49), "undo": (222, 49), "redo": (271, 49),
        "unindent": (331, 49), "indent": (395, 49), "preview": (462, 49), "render": (524, 49)}


def view(p, image=True):
    """The viewport through Edit's Copy Viewport actions: rotation, translation, distance, FOV
    and (optionally) the image."""
    ops = [("menu", "e", "y"), ("clip", f"{p}-vpr"), ("menu", "e", "a"), ("clip", f"{p}-vpt"),
           ("menu", "e", "w", "Return"), ("clip", f"{p}-vpd"), ("menu", "e", "w", "w", "Return"),
           ("clip", f"{p}-vpf")]
    if image:
        ops += [("menu", "e", "g"), ("clip", f"{p}-img", "png")]
    return ops


def img(p):
    """The viewport image only (Edit > Copy Viewport Image)."""
    return [("menu", "e", "g"), ("clip", f"{p}-img", "png")]


def lines(*ls):
    """Type lines one by one, each ended with Return (the editor indents on its own)."""
    out = []
    for line in ls:
        out += [("type", line), ("key", "Return")]
    return out


SESSIONS = {}


def add(name, family, argv, ops, **kw):
    assert name not in SESSIONS, name
    SESSIONS[name] = {"family": family, "argv": argv, "ops": ops, **kw}


# ---------------------------------------------------------------- gui-view: viewport and rendering
add("v-start", "gui-view", ["solid.scad"], [("wait", 2)] + img("start"))
add("v-preview", "gui-view", ["solid.scad"], [("mkey", "F5"), ("wait", 2)] + img("f5"))
add("v-render", "gui-view", ["solid.scad"], [("mkey", "F6"), ("wait", 3)] + img("f6"))
add("v-thrown", "gui-view", ["solid.scad"], [("mkey", "F12"), ("wait", 2)] + img("f12"))
add("v-render-preview", "gui-view", ["solid.scad"],
    [("mkey", "F6"), ("wait", 3), ("mkey", "F9"), ("wait", 2)] + img("f9"))
add("v-edges", "gui-view", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("menu", "v", "s"), ("wait", 1)] + img("edges-preview")
    + [("mkey", "F6"), ("wait", 3)] + img("edges-render"))
add("v-axes", "gui-view", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("menu", "v", "x"), ("wait", 1), ("menu", "e", "g"), ("clip", "no-axes", "png"),
     ("menu", "v", "x"), ("menu", "v", "m"), ("wait", 1), ("menu", "e", "g"), ("clip", "scale-markers", "png"),
     ("menu", "v", "c"), ("wait", 1), ("menu", "e", "g"), ("clip", "crosshairs", "png")])
for key, letters in [("top", ("t",)), ("bottom", ("b",)), ("left", ("l",)), ("right", ("t",)),
                     ("front", ("f",)), ("back", ("k",)), ("diagonal", ("t",))]:
    then = {"right": [("mkey", "ctrl+7")], "diagonal": [("menu", "v", "d")]}.get(key, [])
    add(f"v-{key}", "gui-view", ["solid.scad"],
        [("mkey", "F5"), ("wait", 2), ("menu", "v", *letters), ("wait", 1)] + then + [("wait", 1)] + view(key))
add("v-presets-keys", "gui-view", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("menu", "v", "t"), ("mkey", "ctrl+5"), ("wait", 1)] + view("ctrl5", False)
    + [("mkey", "ctrl+8"), ("wait", 1)] + view("ctrl8", False) + [("mkey", "ctrl+0"), ("wait", 1)] + view("ctrl0", False))
add("v-center-all", "gui-view", ["multi.scad"],
    [("mkey", "F5"), ("wait", 2), ("drag", GL[0], GL[1], GL[0] - 60, GL[1] + 40, 3), ("wait", 1)] + view("panned")
    + [("menu", "v", "n"), ("wait", 1)] + view("center") + [("menu", "v", "a"), ("wait", 1)] + view("all")
    + [("menu", "v", "v"), ("wait", 1)] + view("reset"))
add("v-zoom", "gui-view", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("menu", "v", "i"), ("menu", "v", "i"), ("wait", 1)] + view("in")
    + [("menu", "v", "z"), ("menu", "v", "z"), ("menu", "v", "z"), ("wait", 1)] + view("out"))
add("v-projection", "gui-view", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("menu", "v", "o"), ("wait", 1)] + view("ortho")
    + [("menu", "v", "p"), ("wait", 1)] + view("persp"))
add("v-mouse-rotate", "gui-view", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("drag", GL[0], GL[1], GL[0] + 80, GL[1] + 40), ("wait", 1)] + view("rotated"))
add("v-mouse-pan", "gui-view", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("drag", GL[0], GL[1], GL[0] - 50, GL[1] + 30, 3), ("wait", 1)] + view("panned"))
add("v-mouse-zoom", "gui-view", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("scroll", GL[0], GL[1], 3), ("wait", 1)] + view("wheel-in")
    + [("scroll", GL[0], GL[1], -5), ("wait", 1)] + view("wheel-out")
    + [("drag", GL[0], GL[1], GL[0], GL[1] + 60, 2), ("wait", 1)] + view("middle-drag"))
add("v-toolbar", "gui-view", ["multi.scad"],
    [("click", *TB3D["preview"]), ("wait", 2), ("click", *TB3D["zoomin"]), ("click", *TB3D["zoomin"]), ("wait", 1)]
    + view("tb-zoomin") + [("click", *TB3D["viewall"]), ("wait", 1)] + view("tb-viewall")
    + [("click", *TB3D["zoomout"]), ("click", *TB3D["render"]), ("wait", 3)] + view("tb-render"))
for model, wait in [("plate2d", 3), ("multi", 3), ("ops3d", 6), ("text_all", 5), ("ops2d", 4), ("only2d_and_3d", 3)]:
    add(f"v-model-{model}", "gui-view", [f"{model}.scad"],
        [("mkey", "F5"), ("wait", wait), ("menu", "e", "g"), ("clip", "preview", "png"),
         ("mkey", "F6"), ("wait", wait + 2), ("menu", "e", "g"), ("clip", "render", "png")])
add("v-modifiers", "gui-view", ["empty.scad"],
    [("mkey", "ctrl+a"), ("key", "Delete")]
    + lines("#cube(5);", "%translate([8, 0, 0]) sphere(3);", "translate([-8, 0, 0]) cylinder(h = 4, r = 2);",
            "*translate([0, 8, 0]) cube(2);")
    + [("mkey", "F5"), ("wait", 3)] + img("modifiers")
    + [("mkey", "F12"), ("wait", 2), ("menu", "e", "g"), ("clip", "modifiers-thrown", "png")])
add("v-gui-args", "gui-view", ["{WORK}/text_all.scad", "--camera=10,0,0,60,0,30,120", "--colorscheme=Sunset"],
    [("mkey", "F5"), ("wait", 4)] + img("args"))
add("v-toolbars-hidden", "gui-view", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("menu", "v", "h"), ("menu", "v", "3"), ("wait", 1)] + img("no-toolbars"))

# ---------------------------------------------------------------- gui-editor: the code editor
add("e-type", "gui-editor", ["empty.scad"],
    [("mkey", "ctrl+End"), ("key", "Return")]
    + lines("module part(s = 5) {", "cube(s);", "if (s > 3) {", "sphere(s / 2);", "}", "}", "part(3);")
    + [("editor", "typed"), ("mkey", "F5"), ("wait", 2), ("console", "preview")])
add("e-comment", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+Home"), ("key", "Down", "shift+Down", "shift+Down"), ("menu", "e", "o"), ("editor", "commented"),
     ("menu", "e", "m"), ("editor", "uncommented"), ("mkey", "ctrl+d"), ("editor", "commented-key")])
add("e-indent", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+Home"), ("key", "Down", "shift+Down", "shift+Down", "shift+Down"),
     ("menu", "e", "i"), ("menu", "e", "i"), ("editor", "indented"), ("menu", "e", "n"), ("editor", "unindented"),
     ("click", *TBED["unindent"]), ("editor", "toolbar-unindent"), ("click", *TBED["indent"]), ("editor", "toolbar-indent")])
add("e-move-lines", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+Home"), ("key", "Down", "Down"), ("mkey", "ctrl+alt+Down", "ctrl+alt+Down"), ("editor", "down"),
     ("mkey", "ctrl+alt+Up"), ("editor", "up")])
add("e-tabs", "gui-editor", ["empty.scad"],
    [("mkey", "ctrl+End"), ("key", "Return"), ("type", "\tcube(1);\t// tab"), ("key", "Return"),
     ("type", "\t\tsphere(1);"), ("editor", "with-tabs"), ("menu", "e", "e"), ("editor", "converted")])
add("e-undo-redo", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+End")] + lines("cube(1);", "cube(2);", "cube(3);")
    + [("mkey", "ctrl+z", "ctrl+z"), ("editor", "undo2"), ("mkey", "ctrl+shift+z"), ("editor", "redo1"),
       ("menu", "e", "u"), ("menu", "e", "u"), ("editor", "menu-undo"), ("click", *TBED["redo"]), ("editor", "toolbar-redo"),
       ("click", *TBED["undo"]), ("editor", "toolbar-undo")])
add("e-clipboard", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+Home"), ("key", "Down", "shift+Down", "shift+Down"), ("mkey", "ctrl+x"), ("editor", "cut"),
     ("mkey", "ctrl+End"), ("mkey", "ctrl+v"), ("editor", "pasted"),
     ("mkey", "ctrl+Home"), ("key", "shift+End"), ("menu", "e", "c"), ("mkey", "ctrl+End"), ("menu", "e", "p"), ("menu", "e", "p"),
     ("editor", "copied")])
add("e-find", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+Home"), ("mkey", "ctrl+f"), ("wait", 1), ("type", "cube"), ("key", "Return"), ("key", "Escape"),
     ("type", "BOX"), ("editor", "found-replaced-by-typing")])
add("e-find-next", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+Home"), ("mkey", "ctrl+f"), ("wait", 1), ("type", "center"), ("key", "Return"), ("key", "Escape"),
     ("mkey", "ctrl+g"), ("type", "C1"), ("mkey", "ctrl+Home"), ("mkey", "ctrl+g", "ctrl+g"), ("mkey", "ctrl+shift+g"),
     ("type", "C2"), ("editor", "next-prev")])
add("e-replace", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+Home"), ("mkey", "ctrl+alt+f"), ("wait", 1), ("type", "true"), ("key", "Tab"), ("type", "false"),
     ("key", "Return"), ("key", "Escape"), ("editor", "replaced")])
add("e-use-selection", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+Home"), ("key", "Down", "Down", "Down"), ("key", "End"), ("key", "ctrl+shift+Left", "ctrl+shift+Left"),
     ("mkey", "ctrl+e"), ("mkey", "ctrl+Home"), ("mkey", "ctrl+g"), ("type", "@"), ("editor", "after-find")])
add("e-nudge", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+Home"), ("key", "End", "Left", "Left"), ("key", "alt+Up", "alt+Up", "alt+Up"), ("editor", "up3"),
     ("key", "Down", "Down", "Down", "End", "Left", "Left", "Left", "Left", "Left", "Left"), ("key", "alt+Down", "alt+Down"),
     ("editor", "down2")])
add("e-bookmarks", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+Home"), ("key", "Down"), ("mkey", "ctrl+F2"), ("key", "Down", "Down", "Down"), ("mkey", "ctrl+F2"),
     ("mkey", "ctrl+Home"), ("mkey", "F2"), ("type", "A"), ("mkey", "F2"), ("type", "B"), ("mkey", "shift+F2"), ("type", "C"),
     ("editor", "bookmarks")])
add("e-jump-error", "gui-editor", ["error_syntax.scad"],
    [("mkey", "F5"), ("wait", 2), ("mkey", "ctrl+Home"), ("mkey", "ctrl+alt+e"), ("type", "@"), ("editor", "at-error"),
     ("console", "errors")])
add("e-template", "gui-editor", ["empty.scad"],
    [("mkey", "ctrl+End"), ("key", "Return"), ("mkey", "alt+Insert"), ("wait", 1), ("key", "Down", "Return"), ("wait", 1),
     ("editor", "template")])
add("e-font-size", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+plus", "ctrl+plus", "ctrl+plus"), ("wait", 1), ("mkey", "ctrl+minus"), ("wait", 1),
     ("menu", "e", "s"), ("wait", 1)])
add("e-select-word", "gui-editor", ["solid.scad"],
    [("dclick", 130, 159), ("type", "WORD"), ("editor", "dclick-word"),
     ("mkey", "ctrl+Home"), ("key", "ctrl+Right", "ctrl+Right", "ctrl+Right", "shift+End"), ("type", "REST"),
     ("editor", "word-moves")])
add("e-title", "gui-editor", ["empty.scad"],
    [("titles", "fresh"), ("mkey", "ctrl+End"), ("type", "cube(2);"), ("titles", "modified"), ("mkey", "ctrl+s"), ("wait", 1),
     ("titles", "saved")])
add("e-save-as", "gui-editor", ["empty.scad"],
    [("mkey", "ctrl+End"), ("key", "Return"), ("type", "sphere(4);"), ("mkey", "ctrl+shift+s"), ("wait", 2),
     ("path", "{WORK}/saved-as.scad"), ("wait", 1), ("titles", "after"), ("type", " // more"), ("click", *TBED["save"]),
     ("wait", 1)])
add("e-autoindent-braces", "gui-editor", ["empty.scad"],
    [("mkey", "ctrl+End"), ("key", "Return")]
    + lines("for (i = [0:2])", "translate([i * 5, 0, 0]) {", "rotate(45)", "cube(2);", "}", "echo(\"done\");")
    + [("editor", "auto"), ("mkey", "F5"), ("wait", 2), ("console", "preview")])

# ---------------------------------------------------------------- gui-design: console, Design menu
for model, wait in [("solid", 3), ("warn", 3), ("values", 3), ("modules", 3), ("defines", 2), ("error_syntax", 2),
                    ("error_runtime", 2), ("error_include", 2), ("recursion", 4), ("deep_recursion_module", 4),
                    ("only2d_and_3d", 3), ("builtins_bad", 3), ("curves", 5), ("ops2d", 4), ("ops3d", 6),
                    ("text_all", 5), ("multi", 3), ("empty", 2), ("plate2d", 3), ("customizer", 2)]:
    add(f"d-{model}", "gui-design", [f"{model}.scad"],
        [("mkey", "F5"), ("wait", wait), ("console", "preview"), ("mkey", "F6"), ("wait", wait + 2), ("console", "render")])
add("d-check-validity", "gui-design", ["ops3d.scad"],
    [("mkey", "F6"), ("wait", 6), ("menu", "d", "c"), ("wait", 2), ("console", "validity")])
for key, letter in [("ast", "s"), ("csg-tree", "t"), ("csg-products", "o")]:
    add(f"d-{key}", "gui-design", ["modules.scad"],
        [("mkey", "F5"), ("wait", 3), ("menu", "d", letter), ("wait", 2), ("dlgtext", key), ("close_dialog",)])
add("d-flush", "gui-design", ["solid.scad"],
    [("mkey", "F6"), ("wait", 3), ("menu", "d", "f"), ("wait", 1), ("mkey", "F6"), ("wait", 3), ("console", "after-flush")])
add("d-reload", "gui-design", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("shell", "printf 'echo(\"appended\");\\ncube(1);\\n' >> {WORK}/solid.scad"),
     ("mkey", "F4"), ("wait", 3), ("editor", "reloaded"), ("console", "reloaded")])
add("d-auto-reload", "gui-design", ["plate2d.scad"],
    [("menu", "d", "a"), ("wait", 1), ("shell", "printf 'echo(\"auto\");\\nsquare(9);\\n' >> {WORK}/plate2d.scad"),
     ("wait", 4), ("editor", "auto-reloaded"), ("console", "auto-reloaded"), ("menu", "d", "a")])
add("d-toolbar", "gui-design", ["warn.scad"],
    [("click", *TBED["preview"]), ("wait", 3), ("console", "tb-preview"), ("click", *TBED["render"]), ("wait", 4),
     ("console", "tb-render")])
add("d-measure", "gui-design", ["solid.scad"],
    [("mkey", "F6"), ("wait", 3),
     ("menu", "d", "d"), ("wait", 1), ("click", 1000, 260), ("click", 1150, 300), ("wait", 1), ("console", "distance"),
     ("key", "Escape"),
     ("menu", "d", "a", "a", "Return"), ("wait", 1), ("click", 1000, 260), ("click", 1080, 230), ("click", 1150, 300),
     ("wait", 1), ("console", "angle"), ("key", "Escape")])
add("d-errors-sequence", "gui-design", ["error_syntax.scad"],
    [("mkey", "F5"), ("wait", 2),
     ("mkey", "ctrl+o"), ("wait", 2), ("path", "{WORK}/error_runtime.scad"), ("mkey", "F5"), ("wait", 2),
     ("mkey", "ctrl+o"), ("wait", 2), ("path", "{WORK}/recursion.scad"), ("mkey", "F5"), ("wait", 4),
     ("console", "all"), ("titles", "tabs")])

# ---------------------------------------------------------------- gui-files: files, tabs, exports
add("f-export3d", "gui-files", ["multi.scad"], [
    ("mkey", "F6"), ("wait", 3),
    ("menu", "f", "x", "s", "Return"), ("wait", 2), ("path", "{WORK}/out-ascii.stl"),
    ("menu", "f", "x", "s", "s", "Return"), ("wait", 2), ("path", "{WORK}/out-bin.stl"),
    ("menu", "f", "x", "o", "Return"), ("wait", 2), ("path", "{WORK}/out.obj"),
    ("menu", "f", "x", "o", "o", "Return"), ("wait", 2), ("path", "{WORK}/out.off"),
    ("menu", "f", "x", "w"), ("wait", 2), ("path", "{WORK}/out.wrl"),
    ("menu", "f", "x", "c"), ("wait", 2), ("path", "{WORK}/out.csg"),
    ("console", "exports")])
add("f-export-pov", "gui-files", ["multi.scad"], [
    ("mkey", "F6"), ("wait", 3), ("menu", "f", "x", "p", "Return"), ("wait", 3), ("console", "pov")])
add("f-export-3mf", "gui-files", ["multi.scad"], [
    ("mkey", "F6"), ("wait", 3), ("menu", "f", "x", "3"), ("wait", 2), ("key", "Return"), ("wait", 2),
    ("path", "{WORK}/out.3mf")])
add("f-export-image", "gui-files", ["multi.scad"], [
    ("mkey", "F5"), ("wait", 2), ("menu", "v", "t"), ("menu", "f", "x", "i"), ("wait", 2), ("path", "{WORK}/view.png"),
    ("mkey", "F6"), ("wait", 3), ("menu", "f", "x", "i"), ("wait", 2), ("path", "{WORK}/render.png")])
add("f-export-f7", "gui-files", ["solid.scad"], [
    ("mkey", "F6"), ("wait", 3), ("mkey", "F7"), ("wait", 2), ("path", "{WORK}/f7.stl")])
add("f-export-unrendered", "gui-files", ["solid.scad"], [
    ("mkey", "F5"), ("wait", 2), ("menu", "f", "x", "o", "Return"), ("wait", 4), ("path", "{WORK}/auto.obj"),
    ("wait", 2), ("console", "export-renders-first")])
add("f-export2d", "gui-files", ["plate2d.scad"], [
    ("mkey", "F6"), ("wait", 3),
    ("menu", "f", "x", "d"), ("wait", 2), ("path", "{WORK}/out.dxf"),
    ("menu", "f", "x", "v"), ("wait", 2), ("key", "Return"), ("wait", 2), ("path", "{WORK}/out.svg"),
    ("menu", "f", "x", "Up", "Up", "Return"), ("wait", 2), ("key", "Return"), ("wait", 2), ("path", "{WORK}/out.pdf")])
add("f-export2d-options", "gui-files", ["plate2d.scad"], [
    ("mkey", "F6"), ("wait", 3),
    ("menu", "f", "x", "Up", "Up", "Return"), ("wait", 2), ("key", "Tab", "Tab", "space", "Tab", "space"), ("key", "Return"),
    ("wait", 2), ("path", "{WORK}/opts.pdf")])
add("f-export-wrong-dim", "gui-files", ["plate2d.scad"], [
    ("mkey", "F6"), ("wait", 3), ("menu", "f", "x", "s", "Return"), ("wait", 2), ("close_dialog",), ("wait", 1),
    ("console", "stl-on-2d"), ("mkey", "ctrl+o"), ("wait", 2), ("path", "{WORK}/solid.scad"), ("mkey", "F6"), ("wait", 3),
    ("menu", "f", "x", "d"), ("wait", 2), ("close_dialog",), ("wait", 1), ("console", "dxf-on-3d")])
add("f-export-empty", "gui-files", ["empty.scad"], [
    ("mkey", "F6"), ("wait", 2), ("mkey", "F7"), ("wait", 2), ("close_dialog",), ("console", "empty")])
add("f-new-open", "gui-files", ["solid.scad"], [
    ("mkey", "ctrl+n"), ("wait", 1), ("type", "cube(3);"), ("titles", "new"), ("mkey", "ctrl+o"), ("wait", 2),
    ("path", "{WORK}/plate2d.scad"), ("wait", 2), ("titles", "opened"), ("editor", "opened"),
    ("mkey", "ctrl+Tab"), ("titles", "next-tab"), ("menu", "e", "r", "r", "Return"), ("titles", "prev-tab")])
add("f-save-copy", "gui-files", ["solid.scad"], [
    ("mkey", "ctrl+End"), ("type", "// edited"), ("menu", "f", "o", "o", "Return"), ("wait", 2),
    ("path", "{WORK}/copy.scad"), ("wait", 1), ("titles", "after-copy")])
add("f-save-all", "gui-files", ["solid.scad"], [
    ("mkey", "ctrl+End"), ("type", "// one"), ("mkey", "ctrl+o"), ("wait", 2), ("path", "{WORK}/plate2d.scad"), ("wait", 2),
    ("mkey", "ctrl+End"), ("type", "// two"), ("menu", "f", "a"), ("wait", 2), ("titles", "saved-all")])
add("f-close-tab", "gui-files", ["solid.scad"], [
    ("mkey", "ctrl+n"), ("wait", 1), ("type", "cube(1);"), ("mkey", "ctrl+w"), ("wait", 2), ("titles", "close-question"),
    ("key", "Tab"), ("key", "space"), ("wait", 1), ("titles", "after-discard")])
add("f-recent", "gui-files", ["solid.scad"], [
    ("mkey", "ctrl+o"), ("wait", 2), ("path", "{WORK}/plate2d.scad"), ("wait", 2),
    ("mkey", "ctrl+o"), ("wait", 2), ("path", "{WORK}/multi.scad"), ("wait", 2),
    ("menu", "f", "t"), ("wait", 1), ("key", "Down", "Return"), ("wait", 2), ("titles", "recent-opened")])
add("f-examples", "gui-files", ["solid.scad"], [
    ("menu", "f", "e"), ("wait", 1), ("key", "Right", "Return"), ("wait", 3), ("titles", "example"), ("editor", "example")])
add("f-new-window", "gui-files", ["solid.scad"], [
    ("menu", "f", "w", "Return"), ("wait", 3), ("titles", "two-windows")])
add("f-reload", "gui-files", ["solid.scad"], [
    ("shell", "printf 'sphere(7);\\n' > {WORK}/solid.scad"), ("mkey", "ctrl+r"), ("wait", 2), ("editor", "reloaded")])
add("f-tab-context", "gui-files", ["solid.scad"], [
    ("mkey", "ctrl+n"), ("wait", 1), ("mkey", "ctrl+n"), ("wait", 1),
    ("click", 40, 79, 3), ("wait", 1), ("key", "Down", "Return"), ("wait", 1), ("titles", "after-first"),
    ("click", 40, 79, 3), ("wait", 1), ("key", "Down", "Down", "Return"), ("wait", 1), ("titles", "after-second")])
add("f-welcome", "gui-files", [], [("type", "cylinder(h = 4, r = 2);"), ("titles", "new-file"), ("editor", "typed")],
    before_main=[("titles", "welcome"), ("click", 402, 282)])
add("f-toolbar-new-save", "gui-files", ["solid.scad"], [
    ("click", *TBED["new"]), ("wait", 1), ("type", "cube(9);"), ("click", *TBED["save"]), ("wait", 2),
    ("path", "{WORK}/toolbar.scad"), ("wait", 1), ("titles", "saved")])

# ---------------------------------------------------------------- gui-panels: docks, customizer, preferences
CON = (880, 700)  # the console when the customizer or another right-hand dock is open
add("p-customizer-slider", "gui-panels", ["customizer.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Customizer"), ("wait", 2),
    ("click", 1079, 154), ("key", "Right", "Right", "End"), ("wait", 2), ("console", "slider", *CON)])
add("p-customizer-spin", "gui-panels", ["customizer.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Customizer"), ("wait", 2),
    ("dclick", 1210, 136), ("key", "ctrl+a"), ("type", "35"), ("key", "Return"), ("wait", 2),
    ("dclick", 1210, 352), ("key", "ctrl+a"), ("type", "4.5"), ("key", "Tab"), ("wait", 2), ("console", "spins", *CON)])
add("p-customizer-combo", "gui-panels", ["customizer.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Customizer"), ("wait", 2),
    ("click", 1140, 208), ("wait", 1), ("key", "Down", "Return"), ("wait", 2),
    ("click", 1140, 310), ("wait", 1), ("key", "Down", "Down", "Return"), ("wait", 2),
    ("click", 1140, 426), ("wait", 1), ("key", "Down", "Return"), ("wait", 2), ("console", "combos", *CON)])
add("p-customizer-check-vector", "gui-panels", ["customizer.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Customizer"), ("wait", 2),
    ("click", 1268, 332), ("wait", 2),
    ("click", 1080, 388), ("key", "Up", "Up"), ("click", 1150, 388), ("key", "Down"), ("wait", 2), ("console", "check-vector", *CON)])
add("p-customizer-sets", "gui-panels", ["customizer.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Customizer"), ("wait", 2),
    ("dclick", 1210, 136), ("key", "ctrl+a"), ("type", "35"), ("key", "Return"), ("wait", 2),
    ("click", 1174, 84), ("wait", 2), ("type", "my set"), ("key", "Return"), ("wait", 2),
    ("click", 1080, 84), ("wait", 1), ("key", "Up", "Return"), ("wait", 2), ("console", "default-set", *CON),
    ("click", 1080, 84), ("wait", 1), ("key", "Down", "Return"), ("wait", 2), ("console", "my-set", *CON),
    ("mkey", "ctrl+s"), ("wait", 2)])
add("p-customizer-details", "gui-panels", ["customizer.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Customizer"), ("wait", 2),
    ("click", 1214, 58), ("wait", 1), ("key", "Down", "Return"), ("wait", 1),
    ("click", 1214, 58), ("wait", 1), ("key", "Down", "Return"), ("wait", 1), ("mkey", "ctrl+s"), ("wait", 1)])
AN = {"time": (954, 580), "fps": (1036, 580), "steps": (1124, 580), "dump": (1164, 580),
      "b1": (972, 622), "b2": (1026, 622), "b3": (1080, 622), "b4": (1134, 622), "b5": (1188, 622)}
add("p-animate-steps", "gui-panels", ["anim.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Animate"), ("wait", 2), ("click", 988, 763), ("wait", 1), ("shot", "animate"),
    ("dclick", *AN["fps"]), ("key", "ctrl+a"), ("type", "0"), ("key", "Tab"),
    ("dclick", *AN["steps"]), ("key", "ctrl+a"), ("type", "4"), ("key", "Tab"), ("wait", 2),
    ("click", *AN["b4"]), ("wait", 1), ("click", *AN["b4"]), ("wait", 1), ("click", *AN["b2"]), ("wait", 1),
    ("shot", "stepped"), ("click", 914, 763), ("wait", 1), ("console", "stepped", 1000, 650)])
add("p-animate-dump", "gui-panels", ["anim.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Animate"), ("wait", 2), ("click", 988, 763), ("wait", 1),
    ("dclick", *AN["steps"]), ("key", "ctrl+a"), ("type", "3"), ("key", "Tab"), ("click", *AN["dump"]), ("wait", 1),
    ("dclick", *AN["fps"]), ("key", "ctrl+a"), ("type", "5"), ("key", "Tab"), ("wait", 4), ("shot", "dumped"),
    ("dclick", *AN["fps"]), ("key", "ctrl+a"), ("type", "0"), ("key", "Tab"), ("click", *AN["dump"])])
add("p-animate-play", "gui-panels", ["anim.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Animate"), ("wait", 2), ("click", 988, 763), ("wait", 1),
    ("dclick", *AN["steps"]), ("key", "ctrl+a"), ("type", "5"), ("key", "Tab"),
    ("dclick", *AN["fps"]), ("key", "ctrl+a"), ("type", "0"), ("key", "Tab"),
    ("dclick", *AN["time"]), ("key", "ctrl+a"), ("type", "0.6"), ("key", "Return"), ("wait", 2)] + img("t06")
    + [("shot", "t06")])
add("p-viewport-control", "gui-panels", ["solid.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Viewport Control"), ("wait", 2), ("click", 1013, 763), ("wait", 1),
    ("dclick", 970, 697), ("key", "ctrl+a"), ("type", "5"), ("key", "Return"), ("wait", 1),
    ("dclick", 970, 726), ("key", "ctrl+a"), ("type", "-3"), ("key", "Return"), ("wait", 1), ("shot", "dock")] + view("dock"))
add("p-error-log", "gui-panels", ["warn.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Error Log"), ("wait", 1),
    ("dclick", 976, 516), ("wait", 1), ("type", "@"), ("editor", "jumped")])
add("p-font-list", "gui-panels", ["empty.scad"], [
    ("dock", "Font List"), ("wait", 2), ("click", 988, 763), ("wait", 1), ("shot", "fonts"), ("click", 1067, 653), ("type", "Liberation Mono"), ("wait", 1),
    ("shot", "filtered"), ("dclick", 950, 442), ("wait", 1), ("clip", "font-clip"), ("editor", "font-dclick")])
add("p-color-list", "gui-panels", ["empty.scad"], [
    ("dock", "Color List"), ("wait", 2), ("click", 991, 763), ("wait", 1),
    ("click", 1066, 531), ("type", "steel"), ("wait", 1), ("click", 986, 441), ("wait", 1), ("shot", "colors"),
    ("click", 1120, 695), ("key", "ctrl+a", "ctrl+c"), ("clip", "selected-name")])
add("p-docks-toggle", "gui-panels", ["solid.scad"], [
    ("dock", "Console"), ("dock", "Editor"), ("wait", 1), ("dock", "Editor"), ("dock", "Customizer"), ("dock", "Animate"),
    ("wait", 1)])
add("p-about", "gui-panels", ["solid.scad"], [
    ("menu", "h", "a"), ("wait", 2), ("dlgtext", "about"), ("titles", "about-titles"), ("key", "Escape"), ("wait", 1),
    ("close_dialog",)])

# Preferences: one session per page (positions at 1280x800), each graded on the settings it leaves.
def _combo(x, y, n=1):
    return [("click", x, y), ("wait", 0.5)] + [("key", "Down")] * n + [("key", "Return"), ("wait", 0.5)]


def _field(x, y, text):
    return [("dclick", x, y), ("key", "ctrl+a"), ("type", text), ("key", "Tab"), ("wait", 0.5)]


_PAGES = {"3d": (40, 30), "editor": (99, 30), "print": (159, 30), "advanced": (229, 30), "axes": (291, 30),
          "buttons": (347, 30), "mouse": (407, 30), "dialogs": (465, 30)}
_OPEN = [("menu", "e", "Up", "Return"), ("dialog",), ("wait", 1)]
_CLOSE = [("key", "Escape"), ("wait", 1)]
add("p-prefs-3d", "gui-panels", ["solid.scad"], _OPEN + [("click", 40, 110), ("key", "Down", "Down", "Down"), ("wait", 1)]
    + _CLOSE + [("mkey", "F5"), ("wait", 2), ("menu", "e", "g"), ("clip", "scheme", "png")])
_ed = [("click", *_PAGES["editor"]), ("wait", 1)]
for x, y in [(283, 152), (304, 207), (304, 233), (41, 568), (41, 595), (41, 621), (41, 716)]:
    _ed += [("click", x, y), ("wait", 0.3)]
for x, y in [(352, 125), (333, 260), (339, 345), (361, 375), (397, 444), (368, 472), (364, 501), (468, 501), (364, 743)]:
    _ed += _combo(x, y)
for x, y in [(315, 289), (315, 317), (484, 375), (488, 472)]:
    _ed += [("click", x, y), ("key", "Up", "Up"), ("wait", 0.3)]
_ed += _field(364, 689, "3")
add("p-prefs-editor", "gui-panels", ["solid.scad"], _OPEN + _ed + _CLOSE)
add("p-prefs-print", "gui-panels", ["solid.scad"], _OPEN + [("click", *_PAGES["print"]), ("wait", 1), ("click", 38, 130),
                                                           ("wait", 0.5)] + _combo(220, 158) + _CLOSE)
_adv = [("click", *_PAGES["advanced"]), ("wait", 1)]
for x, y in [(41, 125), (41, 179), (41, 399), (41, 425), (41, 477), (41, 503), (41, 597)]:
    _adv += [("click", x, y), ("wait", 0.3)]
for x, y in [(160, 247), (147, 372), (280, 372), (147, 653), (147, 721)]:
    _adv += _combo(x, y)
_adv += _field(228, 152, "5000") + _field(200, 275, "50") + _field(213, 303, "60") + _field(451, 529, "2") + _field(316, 625, "100")
add("p-prefs-advanced", "gui-panels", ["solid.scad"], _OPEN + _adv + _CLOSE)
add("p-prefs-axes", "gui-panels", ["solid.scad"], _OPEN + [("click", *_PAGES["axes"]), ("wait", 1), ("click", 364, 125),
                                                          ("click", 688, 125)] + _combo(219, 193, 2)
    + [("click", 801, 193), ("key", "Up"), ("click", 157, 396), ("key", "Up"), ("click", 164, 604), ("click", 705, 604),
       ("click", 232, 673), ("wait", 1)] + _CLOSE)
add("p-prefs-buttons", "gui-panels", ["solid.scad"], _OPEN + [("click", *_PAGES["buttons"]), ("wait", 1)]
    + _combo(300, 120) + _combo(300, 150) + _CLOSE)
add("p-prefs-mouse", "gui-panels", ["solid.scad"], _OPEN + [("click", *_PAGES["mouse"]), ("wait", 1)] + _combo(506, 102, 1)
    + _CLOSE + [("mkey", "F5"), ("wait", 2), ("drag", GL[0], GL[1], GL[0] + 80, GL[1] + 40), ("wait", 1)] + view("mouse"))
add("p-prefs-dialogs", "gui-panels", ["solid.scad"], _OPEN + [("click", *_PAGES["dialogs"]), ("wait", 1), ("click", 28, 120),
                                                             ("click", 28, 146), ("click", 28, 172), ("click", 28, 198)] + _CLOSE)
add("p-prefs-reload", "gui-panels", ["solid.scad"], [("mkey", "F5"), ("wait", 2)] + view("preset"),
    conf="[3dview]\ncolorscheme=Sunset\n[editor]\nfontsize=16\nshowWhitespace=1\n"
         "[advanced]\nconsoleMaxLines=10\nenableSoundNotification=false\n[view]\nperspective=false\n")

# Not graded: the outcome of a session that only opens a file and quits (the harvest compares
# every session's settings with it, so settings a do-nothing program leaves are not graded).
add("_baseline", None, ["solid.scad"], [("wait", 2)])
