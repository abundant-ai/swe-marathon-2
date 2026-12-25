"""The visible widgets of the running program, as its accessibility interface (AT-SPI) reports them.

a11y_dump.py SCOPE   (DBUS_SESSION_BUS_ADDRESS names the session's bus)

One line per widget a user can see and read, in screen order (rows top to bottom, a row being
widgets whose tops are within ROW pixels; left to right within a row): a coarse role, the widget's
text, and the stable AT-SPI observable subset exposed by Qt 6 / OpenSCAD 2026.11-RC1 (a menu item's
shortcut, checked/unchecked when CHECKABLE is exposed, disabled, a spin box's value, a slider's
position in its range, combo/entry/spin text, and a button's tooltip). Containers, sizes, positions,
and widget nesting are left out so different implementations that show the same controls produce the
same lines. Visual menu checkmarks, status bar text, and non-button tooltips not exposed consistently
through Qt 6 AT-SPI are verified separately by the CUA rubric and persisted settings checks.

SCOPE: main     the main window's menu bar, toolbars and tab bars (not its docks or status bar)
       popup    the open menus (and submenus)
       dock:N   the dock titled N (Customizer, Animate, Error Log, ...)
       dialog   the windows other than the main window (dialogs, the welcome screen)
Prints nothing when no program answers. Bounded in size and time: the program is the submission.
"""

import html
import re
import signal
import sys

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi

MAX_NODES, MAX_LINES, TIMEOUT = 20000, 3000, 25
ROW = 8  # pixels: widgets whose tops differ by less are on one row
ROLES = {
    "menu item": "menuitem",
    "check menu item": "menuitem",
    "radio menu item": "menuitem",
    "menu": "menu",
    "push button": "button",
    "button": "button",
    "toggle button": "button",
    "push button menu": "button",
    "check box": "checkbox",
    "radio button": "radio",
    "combo box": "combo",
    "label": "label",
    "page tab": "tab",
    "spin button": "spin",
    "slider": "slider",
    "column header": "header",
    "table column header": "header",
    "heading": "label",
    "list item": "item",
    "table cell": "item",
    "tree item": "item",
    "entry": "entry",
    "password text": "entry",
    "separator": "separator",
}
TAGS = re.compile(r"<[^>]+>")
SPACE = re.compile(r"\s+")


def clean(s):
    return SPACE.sub(" ", html.unescape(TAGS.sub(" ", s or ""))).strip()


def showing(a):
    try:
        return a.get_state_set().contains(Atspi.StateType.SHOWING)
    except Exception:  # noqa: BLE001
        return False


def line(a, kind):
    st = a.get_state_set()
    name = clean(a.get_name())
    parts = [kind, name]
    if kind == "menuitem":
        try:
            act = a.get_action_iface()
            kb = (
                act.get_key_binding(0)
                if act is not None and act.get_n_actions()
                else ""
            )
            kb = (
                kb.split(";")[-1] if kb else ""
            )  # "mnemonic;sequence;shortcut": the shortcut
            if kb:
                parts.append("shortcut=" + kb)
        except Exception:  # noqa: BLE001, S110
            pass
    if kind in ("button", "checkbox", "radio", "menuitem") and st.contains(
        Atspi.StateType.CHECKABLE
    ):
        parts.append("checked" if st.contains(Atspi.StateType.CHECKED) else "unchecked")
    if kind in ("spin", "slider"):
        try:
            v = a.get_value_iface()
            if v is not None and kind == "spin":
                parts.append(f"value={v.get_current_value():g}")
            elif (
                v is not None
            ):  # where the handle sits: the internal scale is the program's own
                lo, hi = v.get_minimum_value(), v.get_maximum_value()
                parts.append(
                    f"position={(v.get_current_value() - lo) / (hi - lo):.2f}"
                    if hi > lo
                    else "position=0"
                )
        except Exception:  # noqa: BLE001, S110
            pass
    if kind in ("combo", "entry", "spin"):
        try:
            t = a.get_text_iface()
            if t is not None:
                s = clean(t.get_text(0, min(t.get_character_count(), 200)))
                if s and s != name:
                    parts.append("text=" + s)
        except Exception:  # noqa: BLE001, S110
            pass
    if kind == "button":
        d = clean(a.get_description())
        if d and d != name:
            parts.append("tip=" + d)
    if not st.contains(Atspi.StateType.ENABLED) and kind != "separator":
        parts.append("disabled")
    return " | ".join(parts)


def pos(a):
    try:
        e = a.get_component_iface().get_extents(Atspi.CoordType.SCREEN)
        return (e.y, e.x)
    except Exception:  # noqa: BLE001
        return (1 << 30, 1 << 30)


def screen_order(items):
    """Lines in reading order: rows (tops within ROW pixels) top to bottom, each left to right."""
    items = sorted(items, key=lambda t: t[0])
    rows, out = [], []
    for it in items:
        if rows and it[0][0] - rows[-1][0][0][0] < ROW:
            rows[-1].append(it)
        else:
            rows.append([it])
    for r in rows:
        out += [s for _, s in sorted(r, key=lambda t: t[0][1])]
    return out


def walk(a, out, budget, skip_frames=False, skip_status=False, top=True):
    if a is None or budget[0] <= 0 or len(out) >= MAX_LINES:
        return
    budget[0] -= 1
    try:
        role = a.get_role_name()
    except Exception:  # noqa: BLE001
        return
    if not top and (
        role == "popup menu"
        or (skip_frames and role in ("frame", "dialog"))
        or (skip_status and role == "status bar")
    ):
        return
    if not showing(a) and role != "popup menu":
        return
    kind = ROLES.get(role)
    if kind and kind != "separator":
        try:
            s = line(a, kind)
        except Exception:  # noqa: BLE001
            s = None
        if s and s.split(" | ", 1)[-1]:
            out.append((pos(a), s))
    elif kind == "separator":
        out.append((pos(a), "separator"))
    for i in range(min(a.get_child_count(), 2000)):
        walk(a.get_child_at_index(i), out, budget, skip_frames, skip_status, top=False)


def find(a, pred, found, budget):
    if a is None or budget[0] <= 0:
        return
    budget[0] -= 1
    try:
        if pred(a):
            found.append(a)
            return
        for i in range(min(a.get_child_count(), 2000)):
            find(a.get_child_at_index(i), pred, found, budget)
    except Exception:  # noqa: BLE001
        return


def main():
    scope = sys.argv[1]
    signal.signal(signal.SIGALRM, lambda *_: (print("\n".join(OUT)), sys.exit(0)))
    signal.alarm(TIMEOUT)
    desk = Atspi.get_desktop(0)
    apps = [desk.get_child_at_index(i) for i in range(desk.get_child_count())]
    wins = [
        w
        for app in apps
        if app is not None
        for w in (app.get_child_at_index(i) for i in range(app.get_child_count()))
        if w is not None
    ]

    def is_main(w):
        return w.get_role_name() == "frame" and any(
            w.get_child_at_index(i) is not None
            and w.get_child_at_index(i).get_role_name() == "menu bar"
            for i in range(w.get_child_count())
        )

    budget = [MAX_NODES]

    def emit(node, **kw):
        items = []
        walk(node, items, budget, **kw)
        OUT.extend(screen_order(items))

    if scope == "main":
        for w in wins:
            if is_main(w) and showing(w):
                emit(w, skip_frames=True, skip_status=True)
                break
    elif scope == "popup":
        menus = []
        for w in wins:
            find(
                w,
                lambda a: a.get_role_name() == "popup menu" and showing(a),
                menus,
                budget,
            )
        for m in sorted(menus, key=pos):  # a menu, then its open submenus
            emit(m)
    elif scope.startswith("dock:"):
        title = scope[5:]
        docks = []
        for w in wins:
            if is_main(w):
                find(
                    w,
                    lambda a, win=w: (
                        a.get_role_name() == "frame"
                        and a is not win
                        and clean(a.get_name()) == title
                    ),
                    docks,
                    budget,
                )
        for d in docks[:1]:
            emit(d)
    elif scope == "dialog":
        for w in sorted(
            (w for w in wins if not is_main(w) and showing(w)),
            key=lambda w: clean(w.get_name()),
        ):
            OUT.append(f"window | {clean(w.get_name())}")
            emit(w)
    else:
        raise SystemExit(f"unknown scope {scope}")
    signal.alarm(0)
    print("\n".join(OUT))


OUT = []
if __name__ == "__main__":
    main()
