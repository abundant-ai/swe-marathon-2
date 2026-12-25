"""Scripted GUI sessions for gui_driver.py (dataset v2: short sessions, one feature each; dataset v4
adds the d4/e4/f4/v4/p4 sessions).

Steps: ("mkey", k...) keys to the main window; ("key", k...) keys to the focused window;
("type", text); ("menu", m, letters...) alt+m then accelerator letters; ("path", p) fill
and accept a file dialog ({WORK} = the session's work folder); ("click"|"dclick", x, y[, b]);
("drag", x1, y1, x2, y2[, b]); ("scroll", x, y, n); ("wait", s); ("shot", name);
("shell", cmd); ("close_dialog",); ("dock", name); ("dialog",).
Captures (graded, saved as state/<name>.<ext>): ("clip", name[, "png"]) the clipboard;
("editor", name) the editor's text; ("console", name[, x, y]) the console's text;
("dlgtext", name) the focused dialog's text; ("titles", name) the visible windows' titles;
("tree", name, scope) the visible widgets in scope (a11y_dump.py: main, popup, dock:N, dialog):
their roles, texts, shortcuts, checked and enabled states and values, as the accessibility
interface reports them. ("openmenu", letter[, keys...]) opens a menu and leaves it open.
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
add("v-start", "gui-view", ["solid.scad"], [("wait", 2), ("tree", "main", "main")] + img("start"))
add("v-menu-view", "gui-view", ["solid.scad"], [
    ("openmenu", "v"), ("tree", "menu-view", "popup"), ("key", "Escape", "Escape"),
    ("mkey", "ctrl+1"), ("mkey", "ctrl+2"), ("wait", 1),
    ("openmenu", "v"), ("tree", "menu-view-toggled", "popup"), ("key", "Escape", "Escape")])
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
add("e-menu-edit", "gui-editor", ["solid.scad"], [
    ("openmenu", "e"), ("tree", "menu-edit", "popup"), ("key", "Escape", "Escape"),
    ("mkey", "ctrl+f"), ("wait", 1), ("tree", "find-bar", "dock:Editor"), ("key", "Escape")])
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
add("d-menu-design", "gui-design", ["solid.scad"], [
    ("openmenu", "d"), ("tree", "menu-design", "popup"), ("key", "Escape", "Escape")])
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
    ("mkey", "F6"), ("wait", 3), ("menu", "f", "x", "3"), ("wait", 2), ("tree", "3mf-options", "dialog"),
    ("key", "Return"), ("wait", 2),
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
    ("menu", "f", "x", "Up", "Up", "Return"), ("wait", 2), ("tree", "pdf-options", "dialog"),
    ("key", "Tab", "Tab", "space", "Tab", "space"), ("key", "Return"),
    ("wait", 2), ("path", "{WORK}/opts.pdf")])
add("f-export-wrong-dim", "gui-files", ["plate2d.scad"], [
    ("mkey", "F6"), ("wait", 3), ("menu", "f", "x", "s", "Return"), ("wait", 2), ("close_dialog",), ("wait", 1),
    ("console", "stl-on-2d"), ("mkey", "ctrl+o"), ("wait", 2), ("path", "{WORK}/solid.scad"), ("mkey", "F6"), ("wait", 3),
    ("menu", "f", "x", "d"), ("wait", 2), ("close_dialog",), ("wait", 1), ("console", "dxf-on-3d")])
add("f-export-empty", "gui-files", ["empty.scad"], [
    ("mkey", "F6"), ("wait", 2), ("mkey", "F7"), ("wait", 2), ("close_dialog",), ("console", "empty")])
add("f-menu-file", "gui-files", ["solid.scad"], [
    ("openmenu", "f"), ("tree", "menu-file", "popup"), ("key", "Escape", "Escape")])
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
    before_main=[("titles", "welcome"), ("tree", "welcome", "dialog"), ("click", 402, 282)])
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
    ("tree", "customizer-set", "dock:Customizer"),
    ("click", 1080, 84), ("wait", 1), ("key", "Up", "Return"), ("wait", 2), ("console", "default-set", *CON),
    ("click", 1080, 84), ("wait", 1), ("key", "Down", "Return"), ("wait", 2), ("console", "my-set", *CON),
    ("mkey", "ctrl+s"), ("wait", 2)])
add("p-customizer-details", "gui-panels", ["customizer.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Customizer"), ("wait", 2), ("tree", "customizer", "dock:Customizer"),
    ("click", 1214, 58), ("wait", 1), ("key", "Down", "Return"), ("wait", 1), ("tree", "customizer-2", "dock:Customizer"),
    ("click", 1214, 58), ("wait", 1), ("key", "Down", "Return"), ("wait", 1), ("tree", "customizer-3", "dock:Customizer"),
    ("click", 1214, 58), ("wait", 1), ("key", "Down", "Return"), ("wait", 1), ("tree", "customizer-4", "dock:Customizer"),
    ("mkey", "ctrl+s"), ("wait", 1)])
AN = {"time": (954, 580), "fps": (1036, 580), "steps": (1124, 580), "dump": (1164, 580),
      "b1": (972, 622), "b2": (1026, 622), "b3": (1080, 622), "b4": (1134, 622), "b5": (1188, 622)}
add("p-animate-steps", "gui-panels", ["anim.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Animate"), ("wait", 2), ("click", 988, 763), ("wait", 1), ("shot", "animate"),
    ("tree", "animate", "dock:Animate"),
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
    ("dclick", 970, 726), ("key", "ctrl+a"), ("type", "-3"), ("key", "Return"), ("wait", 1), ("shot", "dock"),
    ("tree", "viewport-control", "dock:Viewport Control")] + view("dock"))
add("p-error-log", "gui-panels", ["warn.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Error Log"), ("wait", 1), ("tree", "error-log", "dock:Error Log"),
    ("dclick", 976, 516), ("wait", 1), ("type", "@"), ("editor", "jumped")])
add("p-font-list", "gui-panels", ["empty.scad"], [
    ("dock", "Font List"), ("wait", 2), ("click", 988, 763), ("wait", 1), ("shot", "fonts"), ("click", 1067, 653), ("type", "Liberation Mono"), ("wait", 1),
    ("shot", "filtered"), ("tree", "fonts-filtered", "dock:Font List"), ("dclick", 950, 442), ("wait", 1), ("clip", "font-clip"), ("editor", "font-dclick")])
add("p-color-list", "gui-panels", ["empty.scad"], [
    ("dock", "Color List"), ("wait", 2), ("click", 991, 763), ("wait", 1),
    ("click", 1066, 531), ("type", "steel"), ("wait", 1), ("click", 986, 441), ("wait", 1), ("shot", "colors"),
    ("tree", "colors", "dock:Color List"),
    ("click", 1120, 695), ("key", "ctrl+a", "ctrl+c"), ("clip", "selected-name")])
add("p-menu-window", "gui-panels", ["solid.scad"], [
    ("openmenu", "w"), ("tree", "menu-window", "popup"), ("key", "Escape", "Escape")])
add("p-menu-help", "gui-panels", ["solid.scad"], [
    ("openmenu", "h"), ("tree", "menu-help", "popup"), ("key", "Escape", "Escape")])
add("p-docks-toggle", "gui-panels", ["solid.scad"], [
    ("dock", "Console"), ("dock", "Editor"), ("wait", 1), ("dock", "Editor"), ("dock", "Customizer"), ("dock", "Animate"),
    ("wait", 1)])
add("p-about", "gui-panels", ["solid.scad"], [
    ("menu", "h", "a"), ("wait", 2), ("tree", "about", "dialog"), ("dlgtext", "about"), ("titles", "about-titles"), ("key", "Escape"), ("wait", 1),
    ("close_dialog",)])

# Preferences: one session per page (positions at 1280x800), each graded on the settings it leaves.
def _combo(x, y, n=1):
    return [("click", x, y), ("wait", 0.5)] + [("key", "Down")] * n + [("key", "Return"), ("wait", 0.5)]


def _field(x, y, text):
    return [("dclick", x, y), ("key", "ctrl+a"), ("type", text), ("key", "Tab"), ("wait", 0.5)]


_PAGES = {"3d": (40, 30), "editor": (99, 30), "print": (159, 30), "advanced": (229, 30), "axes": (291, 30),
          "buttons": (347, 30), "mouse": (407, 30), "dialogs": (465, 30)}
_OPEN = [("menu", "e", "Up", "Return"), ("dialog",), ("wait", 1)]


def _page(name):
    """Switch to a Preferences page and capture its widgets."""
    return [("click", *_PAGES[name]), ("wait", 1), ("tree", f"prefs-{name}", "dialog")]
_CLOSE = [("key", "Escape"), ("wait", 1)]
add("p-prefs-3d", "gui-panels", ["solid.scad"], _OPEN + _page("3d") + [("click", 40, 110), ("key", "Down", "Down", "Down"), ("wait", 1)]
    + _CLOSE + [("mkey", "F5"), ("wait", 2), ("menu", "e", "g"), ("clip", "scheme", "png")])
_ed = _page("editor")
for x, y in [(283, 152), (304, 207), (304, 233), (41, 568), (41, 595), (41, 621), (41, 716)]:
    _ed += [("click", x, y), ("wait", 0.3)]
for x, y in [(352, 125), (333, 260), (339, 345), (361, 375), (397, 444), (368, 472), (364, 501), (468, 501), (364, 743)]:
    _ed += _combo(x, y)
for x, y in [(315, 289), (315, 317), (484, 375), (488, 472)]:
    _ed += [("click", x, y), ("key", "Up", "Up"), ("wait", 0.3)]
_ed += _field(364, 689, "3")
add("p-prefs-editor", "gui-panels", ["solid.scad"], _OPEN + _ed + _CLOSE)
add("p-prefs-print", "gui-panels", ["solid.scad"], _OPEN + _page("print") + [("click", 38, 130),
                                                           ("wait", 0.5)] + _combo(220, 158) + _CLOSE)
_adv = _page("advanced")
for x, y in [(41, 125), (41, 179), (41, 399), (41, 425), (41, 477), (41, 503), (41, 597)]:
    _adv += [("click", x, y), ("wait", 0.3)]
for x, y in [(160, 247), (147, 372), (280, 372), (147, 653), (147, 721)]:
    _adv += _combo(x, y)
_adv += _field(228, 152, "5000") + _field(200, 275, "50") + _field(213, 303, "60") + _field(451, 529, "2") + _field(316, 625, "100")
add("p-prefs-advanced", "gui-panels", ["solid.scad"], _OPEN + _adv + _CLOSE)
add("p-prefs-axes", "gui-panels", ["solid.scad"], _OPEN + _page("axes") + [("click", 364, 125),
                                                          ("click", 688, 125)] + _combo(219, 193, 2)
    + [("click", 801, 193), ("key", "Up"), ("click", 157, 396), ("key", "Up"), ("click", 164, 604), ("click", 705, 604),
       ("click", 232, 673), ("wait", 1)] + _CLOSE)
add("p-prefs-buttons", "gui-panels", ["solid.scad"], _OPEN + _page("buttons")
    + _combo(300, 120) + _combo(300, 150) + _CLOSE)
add("p-prefs-mouse", "gui-panels", ["solid.scad"], _OPEN + _page("mouse") + _combo(506, 102, 1)
    + _CLOSE + [("mkey", "F5"), ("wait", 2), ("drag", GL[0], GL[1], GL[0] + 80, GL[1] + 40), ("wait", 1)] + view("mouse"))
add("p-prefs-dialogs", "gui-panels", ["solid.scad"], _OPEN + _page("dialogs") + [("click", 28, 120),
                                                             ("click", 28, 146), ("click", 28, 172), ("click", 28, 198)] + _CLOSE)
add("p-prefs-reload", "gui-panels", ["solid.scad"], [("mkey", "F5"), ("wait", 2)] + view("preset"),
    conf="[3dview]\ncolorscheme=Sunset\n[editor]\nfontsize=16\nshowWhitespace=1\n"
         "[advanced]\nconsoleMaxLines=10\nenableSoundNotification=false\n[view]\nperspective=false\n")

# ---------------------------------------------------------------- dataset v4: deeper sessions
# gui-design: the console on the language-message models, and the text windows on more models
for model, wait in [("msg_language", 3), ("msg_trace", 3), ("msg_modules", 3), ("msg_transforms", 3),
                    ("msg_extrude", 4), ("msg_deprecated", 3), ("msg_includes", 3), ("msg_specials", 3),
                    ("msg_geometry", 4), ("msg_numbers", 2), ("msg_strings", 2), ("msg_objects", 2),
                    ("msg_functions", 2), ("msg_recursion", 8), ("msg_syntax2", 2), ("msg_syntax5", 2),
                    ("cz_widgets", 3), ("msg_unicode", 3)]:
    add(f"d4-{model}", "gui-design", [f"{model}.scad"],
        [("mkey", "F5"), ("wait", wait), ("console", "preview"), ("mkey", "F6"), ("wait", wait + 2), ("console", "render")])
for model in ("ops3d", "msg_specials", "cz_widgets"):
    for key, letter in [("ast", "s"), ("csg-tree", "t"), ("csg-products", "o")]:
        add(f"d4-{key}-{model}", "gui-design", [f"{model}.scad"],
            [("mkey", "F5"), ("wait", 4), ("menu", "d", letter), ("wait", 2), ("dlgtext", key), ("close_dialog",)])
add("d4-menu-design-rendered", "gui-design", ["solid.scad"], [
    ("mkey", "F6"), ("wait", 3), ("openmenu", "d"), ("tree", "menu-design", "popup"), ("key", "Escape", "Escape")])
add("d4-error-then-fix", "gui-design", ["msg_syntax2.scad"], [
    ("mkey", "F5"), ("wait", 2), ("console", "error"), ("mkey", "ctrl+Home"), ("key", "End", "Left"),
    ("type", "]"), ("mkey", "F5"), ("wait", 2), ("console", "fixed"), ("editor", "fixed")])
add("d4-hardwarnings-conf", "gui-design", ["warn.scad"], [
    ("mkey", "F5"), ("wait", 3), ("console", "preview"), ("mkey", "F6"), ("wait", 4), ("console", "render")],
    conf="[advanced]\nenableHardwarnings=true\n")
add("d4-noautoclear-conf", "gui-design", ["warn.scad"], [
    ("mkey", "F5"), ("wait", 3), ("mkey", "F5"), ("wait", 3), ("console", "twice")],
    conf="[advanced]\nconsoleAutoClear=false\n")
add("d4-maxlines-conf", "gui-design", ["msg_language.scad"], [
    ("mkey", "F5"), ("wait", 3), ("console", "limited")],
    conf="[advanced]\nconsoleMaxLines=5\n")

# gui-editor: context menus, menus with a selection, settings that change editing
add("e4-context-menu", "gui-editor", ["solid.scad"], [
    ("click", 300, 220, 3), ("wait", 1), ("tree", "context", "popup"), ("key", "Escape")])
add("e4-context-menu-selection", "gui-editor", ["solid.scad"], [
    ("mkey", "ctrl+a"), ("click", 300, 160, 3), ("wait", 1), ("tree", "context-selected", "popup"), ("key", "Escape")])
add("e4-menu-edit-selected", "gui-editor", ["solid.scad"], [
    ("mkey", "ctrl+Home"), ("key", "shift+Down", "shift+Down"), ("openmenu", "e"), ("tree", "menu-edit-selected", "popup"),
    ("key", "Escape", "Escape")])
add("e4-menu-edit-modified", "gui-editor", ["solid.scad"], [
    ("mkey", "ctrl+End"), ("type", "cube(1);"), ("openmenu", "e"), ("tree", "menu-edit-undo", "popup"), ("key", "Escape", "Escape")])
add("e4-console-context", "gui-editor", ["warn.scad"], [
    ("mkey", "F5"), ("wait", 3), ("click", 1080, 680, 3), ("wait", 1), ("tree", "console-context", "popup"),
    ("key", "Escape")])
add("e4-find-replace-bar", "gui-editor", ["solid.scad"], [
    ("mkey", "ctrl+alt+f"), ("wait", 1), ("type", "cube"), ("tree", "replace-bar", "dock:Editor"), ("key", "Escape")])
add("e4-find-all", "gui-editor", ["solid.scad"], [
    ("mkey", "ctrl+Home"), ("mkey", "ctrl+alt+f"), ("wait", 1), ("type", "0"), ("key", "Tab"), ("type", "9"),
    ("key", "Tab", "Tab", "space"), ("wait", 1), ("key", "Escape"), ("editor", "replaced-all")])
add("e4-indent-tabs-conf", "gui-editor", ["empty.scad"],
    [("mkey", "ctrl+End"), ("key", "Return")] + lines("module m() {", "cube(1);", "if (true) {", "sphere(1);", "}", "}")
    + [("mkey", "ctrl+a"), ("menu", "e", "i"), ("editor", "tabs")],
    conf="[editor]\nindentStyle=Tabs\ntabWidth=6\n")
add("e4-no-autoindent-conf", "gui-editor", ["empty.scad"],
    [("mkey", "ctrl+End"), ("key", "Return")] + lines("module m() {", "cube(1);", "  if (true) {", "sphere(1);", "}", "}")
    + [("editor", "no-autoindent")],
    conf="[editor]\nautoIndent=false\n")
add("e4-backspace-unindent-conf", "gui-editor", ["empty.scad"],
    [("mkey", "ctrl+End"), ("key", "Return"), ("type", "module m() {"), ("key", "Return"), ("type", "cube(1);"),
     ("key", "Return", "BackSpace"), ("type", "x"), ("editor", "unindented")],
    conf="[editor]\nbackspaceUnindents=true\nindentWidth=3\n")
add("e4-nudge-conf", "gui-editor", ["solid.scad"],
    [("mkey", "ctrl+Home"), ("key", "End", "Left", "Left"), ("key", "alt+Up", "alt+Up"), ("editor", "nudged")],
    conf="[editor]\nenableNumberScrollWheel=false\n")
add("e4-comment-block", "gui-editor", ["modules.scad"], [
    ("mkey", "ctrl+Home"), ("key", "Down", "Down", "shift+Down", "shift+Down", "shift+End"), ("mkey", "ctrl+d"),
    ("editor", "commented"), ("mkey", "ctrl+d"), ("editor", "twice"), ("mkey", "ctrl+shift+d"), ("editor", "uncommented")])
add("e4-duplicate-lines", "gui-editor", ["solid.scad"], [
    ("mkey", "ctrl+Home"), ("key", "Down"), ("mkey", "ctrl+shift+Up"), ("editor", "after")])

# gui-files: submenus, tab bars, questions and option dialogs
add("f4-menu-export", "gui-files", ["solid.scad"], [
    ("openmenu", "f", "x"), ("tree", "menu-export", "popup"), ("key", "Escape", "Escape", "Escape"),
    ("mkey", "F6"), ("wait", 3), ("openmenu", "f", "x"), ("tree", "menu-export-rendered", "popup"),
    ("key", "Escape", "Escape", "Escape")])
add("f4-menu-examples", "gui-files", ["solid.scad"], [
    ("openmenu", "f", "e"), ("tree", "menu-examples", "popup"), ("key", "Right"), ("wait", 1),
    ("tree", "menu-examples-basics", "popup"), ("key", "Escape", "Escape", "Escape", "Escape")])
add("f4-menu-recent", "gui-files", ["solid.scad"], [
    ("mkey", "ctrl+o"), ("wait", 2), ("path", "{WORK}/plate2d.scad"), ("wait", 2),
    ("mkey", "ctrl+o"), ("wait", 2), ("path", "{WORK}/multi.scad"), ("wait", 2),
    ("openmenu", "f", "t"), ("tree", "menu-recent", "popup"), ("key", "Escape", "Escape", "Escape")])
add("f4-tabs", "gui-files", ["solid.scad"], [
    ("mkey", "ctrl+o"), ("wait", 2), ("path", "{WORK}/plate2d.scad"), ("wait", 2), ("mkey", "ctrl+n"), ("wait", 1),
    ("type", "cube(2);"), ("tree", "tabs", "main"), ("mkey", "ctrl+Tab"), ("wait", 1), ("tree", "tabs-next", "main")])
add("f4-tab-context-menu", "gui-files", ["solid.scad"], [
    ("mkey", "ctrl+n"), ("wait", 1), ("click", 40, 79, 3), ("wait", 1), ("tree", "tab-context", "popup"), ("key", "Escape")])
add("f4-close-question", "gui-files", ["solid.scad"], [
    ("mkey", "ctrl+End"), ("type", "// changed"), ("mkey", "ctrl+w"), ("wait", 2), ("tree", "close-question", "dialog"),
    ("titles", "question"), ("key", "Escape"), ("wait", 1), ("titles", "cancelled"), ("editor", "kept")])
add("f4-quit-question", "gui-files", ["solid.scad"], [
    ("mkey", "ctrl+End"), ("type", "// changed"), ("mkey", "ctrl+q"), ("wait", 2), ("tree", "quit-question", "dialog"),
    ("key", "Escape"), ("wait", 1), ("titles", "still-open")])
add("f4-reload-question", "gui-files", ["solid.scad"], [
    ("mkey", "ctrl+End"), ("type", "// changed"), ("shell", "printf 'sphere(2);\\n' > {WORK}/solid.scad"),
    ("mkey", "ctrl+r"), ("wait", 2), ("tree", "reload-question", "dialog"), ("key", "Escape"), ("wait", 1), ("editor", "kept")])
add("f4-export-svg-options", "gui-files", ["plate2d.scad"], [
    ("mkey", "F6"), ("wait", 3), ("menu", "f", "x", "v"), ("wait", 2), ("tree", "svg-options", "dialog"),
    ("key", "Escape"), ("wait", 1)])
add("f4-export-3mf-options", "gui-files", ["multi.scad"], [
    ("mkey", "F6"), ("wait", 3), ("menu", "f", "x", "3"), ("wait", 2),
    ("key", "Tab", "Down", "Tab", "Down", "Down"), ("wait", 1), ("tree", "3mf-options-changed", "dialog"),
    ("key", "Return"), ("wait", 2), ("path", "{WORK}/changed.3mf")])
add("f4-export-pdf-changed", "gui-files", ["plate2d.scad"], [
    ("mkey", "F6"), ("wait", 3), ("menu", "f", "x", "Up", "Up", "Return"), ("wait", 2),
    ("key", "Tab", "Down", "Down", "Tab", "Down"), ("wait", 1), ("tree", "pdf-options-changed", "dialog"),
    ("key", "Return"), ("wait", 2), ("path", "{WORK}/changed.pdf")])
add("f4-export-dialogs-off-conf", "gui-files", ["plate2d.scad"], [
    ("mkey", "F6"), ("wait", 3), ("menu", "f", "x", "v"), ("wait", 2), ("path", "{WORK}/direct.svg"), ("wait", 1),
    ("titles", "after")],
    conf="[export-svg]\nalways-show-dialog=false\n[export-pdf]\nalways-show-dialog=false\n")
add("f4-welcome-off-conf", "gui-files", [], [("titles", "no-welcome"), ("type", "cube(1);"), ("editor", "typed")],
    conf="[launcher]\nshowOnStartup=false\n")
add("f4-welcome-tree-recent", "gui-files", [], [("type", "x"), ("titles", "after")],
    before_main=[("tree", "welcome-recent", "dialog"), ("click", 402, 282)],
    conf="[General]\nrecentFileList=/tmp/gui/f4-welcome-tree-recent/work/solid.scad, /tmp/gui/f4-welcome-tree-recent/work/multi.scad\n")

# gui-view: mouse control in more forms, settings that change the view
add("v4-mouse-rotate-vertical", "gui-view", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("drag", GL[0], GL[1], GL[0], GL[1] - 90), ("wait", 1)] + view("vertical"))
add("v4-mouse-rotate-long", "gui-view", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("drag", GL[0] - 150, GL[1], GL[0] + 150, GL[1] + 10), ("wait", 1)] + view("long"))
add("v4-mouse-rotate-top", "gui-view", ["solid.scad"],
    [("mkey", "F5"), ("wait", 2), ("menu", "v", "t"), ("wait", 1), ("drag", GL[0], GL[1], GL[0] + 60, GL[1] + 60),
     ("wait", 1)] + view("from-top"))
add("v4-mouse-pan-ortho", "gui-view", ["multi.scad"],
    [("mkey", "F5"), ("wait", 2), ("menu", "v", "o"), ("wait", 1), ("drag", GL[0], GL[1], GL[0] + 70, GL[1] - 20, 3),
     ("wait", 1)] + view("ortho-pan") + [("scroll", GL[0], GL[1], 4), ("wait", 1)] + view("ortho-zoom"))
add("v4-mouse-dclick-center", "gui-view", ["multi.scad"],
    [("mkey", "F5"), ("wait", 2), ("dclick", 1150, 300), ("wait", 1)] + view("dclick"))
add("v4-mouse-sequence", "gui-view", ["ops3d.scad"],
    [("mkey", "F5"), ("wait", 5), ("drag", GL[0], GL[1], GL[0] + 40, GL[1] + 20), ("scroll", GL[0], GL[1], 2),
     ("drag", GL[0], GL[1], GL[0] - 30, GL[1] + 10, 3), ("drag", GL[0], GL[1], GL[0], GL[1] - 40, 2), ("wait", 1)]
    + view("sequence") + [("menu", "v", "v"), ("wait", 1)] + view("reset"))
add("v4-conf-view", "gui-view", ["solid.scad"], [("mkey", "F5"), ("wait", 2)] + view("conf"),
    conf="[view]\northogonalProjection=true\nshowAxes=false\nshowEdges=true\nshowCrosshairs=true\n")
add("v4-conf-scheme-render", "gui-view", ["multi.scad"], [("mkey", "F6"), ("wait", 3)] + img("nature"),
    conf="[3dview]\ncolorscheme=Nature\n")
add("v4-main-rendered", "gui-view", ["solid.scad"], [("mkey", "F6"), ("wait", 3), ("tree", "main-rendered", "main")])
add("v4-menu-view-ortho", "gui-view", ["solid.scad"], [
    ("menu", "v", "o"), ("menu", "v", "x"), ("menu", "v", "s"), ("wait", 1),
    ("openmenu", "v"), ("tree", "menu-view-changed", "popup"), ("key", "Escape", "Escape")])

# gui-panels: the customizer with every kind of widget, docks after changes
for model in ("cz_widgets", "cz_comments"):
    add(f"p4-customizer-{model}", "gui-panels", [f"{model}.scad"], [
        ("mkey", "F5"), ("wait", 3), ("dock", "Customizer"), ("wait", 2), ("tree", "customizer", "dock:Customizer"),
        ("click", 1214, 58), ("wait", 1), ("key", "Down", "Return"), ("wait", 1), ("tree", "customizer-2", "dock:Customizer"),
        ("click", 1214, 58), ("wait", 1), ("key", "Down", "Return"), ("wait", 1), ("tree", "customizer-3", "dock:Customizer"),
        ("click", 1214, 58), ("wait", 1), ("key", "Down", "Return"), ("wait", 1), ("tree", "customizer-4", "dock:Customizer")])
add("p4-customizer-sets-file", "gui-panels", ["cz_widgets.scad"], [
    ("mkey", "F5"), ("wait", 3), ("dock", "Customizer"), ("wait", 2), ("tree", "with-sets", "dock:Customizer"),
    ("click", 1080, 84), ("wait", 1), ("key", "Down", "Return"), ("wait", 2), ("tree", "set-applied", "dock:Customizer"),
    ("console", "set-applied", *CON)])
add("p4-error-log-many", "gui-panels", ["msg_language.scad"], [
    ("mkey", "F5"), ("wait", 3), ("dock", "Error Log"), ("wait", 1), ("tree", "error-log", "dock:Error Log")])
add("p4-error-log-modules", "gui-panels", ["msg_modules.scad"], [
    ("mkey", "F5"), ("wait", 3), ("dock", "Error Log"), ("wait", 1), ("tree", "error-log", "dock:Error Log")])
add("p4-menu-window-toggled", "gui-panels", ["solid.scad"], [
    ("dock", "Console"), ("dock", "Customizer"), ("dock", "Error Log"), ("wait", 1),
    ("openmenu", "w"), ("tree", "menu-window", "popup"), ("key", "Escape", "Escape")])
add("p4-animate-set", "gui-panels", ["anim.scad"], [
    ("mkey", "F5"), ("wait", 2), ("dock", "Animate"), ("wait", 2), ("click", 988, 763), ("wait", 1),
    ("dclick", *AN["steps"]), ("key", "ctrl+a"), ("type", "8"), ("key", "Tab"),
    ("dclick", *AN["time"]), ("key", "ctrl+a"), ("type", "0.25"), ("key", "Return"), ("wait", 2),
    ("tree", "animate-set", "dock:Animate"), ("console", "t025", 1000, 650)])
add("p4-viewport-control-after", "gui-panels", ["solid.scad"], [
    ("mkey", "F5"), ("wait", 2), ("menu", "v", "t"), ("wait", 1), ("dock", "Viewport Control"), ("wait", 2),
    ("click", 1013, 763), ("wait", 1), ("tree", "viewport-top", "dock:Viewport Control")])
for page in ("3d", "editor", "advanced", "dialogs"):
    add(f"p4-prefs-{page}-conf", "gui-panels", ["solid.scad"], _OPEN + _page(page) + _CLOSE,
        conf="[3dview]\ncolorscheme=Sunset\n[editor]\nfontsize=16\nshowWhitespaces=Always\ntabWidth=6\nindentStyle=Tabs\n"
             "enableLineNumbers=false\n[advanced]\nconsoleMaxLines=10\nconsoleAutoClear=false\nenableHardwarnings=true\n"
             "polysetCacheSizeMB=50\n[export-pdf]\nalways-show-dialog=false\n[launcher]\nshowOnStartup=false\n")

# Baseline session (family=None): opens a file and quits to capture default startup settings.
add("_baseline", None, ["solid.scad"], [("wait", 2)])

# Live-gold supplemental GUI sessions (recorded live against /opt/gold/bin/openscad during grading
# so pinned HuggingFace gold checkpoints remain untouched while closing coverage gaps such as
# real cut/copy/paste without clipboard clobbering).
LIVE_SESSIONS = {}


def add_live(name, family, argv, ops, checkpoints, **kw):
    assert name not in SESSIONS and name not in LIVE_SESSIONS, name
    LIVE_SESSIONS[name] = {
        "family": family,
        "argv": argv,
        "ops": ops,
        "checkpoints": list(checkpoints),
        **kw,
    }


add_live(
    "e-clipboard-live",
    "gui-editor",
    ["solid.scad"],
    [
        ("mkey", "ctrl+Home"),
        ("key", "Down", "shift+Down", "shift+Down"),
        ("mkey", "ctrl+x"),
        ("clip", "cut-clip", "txt", False),
        ("mkey", "ctrl+End"),
        ("key", "Return"),
        ("mkey", "ctrl+v"),
        ("editor", "after-cut-paste"),
        ("mkey", "ctrl+Home"),
        ("key", "shift+End"),
        ("mkey", "ctrl+c"),
        ("clip", "copy-clip", "txt", False),
        ("mkey", "ctrl+End"),
        ("key", "Return"),
        ("mkey", "ctrl+v"),
        ("key", "Return"),
        ("mkey", "ctrl+v"),
        ("editor", "after-copy-paste"),
    ],
    checkpoints=[
        "state:cut-clip.txt",
        "state:after-cut-paste.txt",
        "state:copy-clip.txt",
        "state:after-copy-paste.txt",
    ],
)
