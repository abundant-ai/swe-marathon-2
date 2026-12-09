#!/usr/bin/env python3
"""Writes scripts/cua/rubric.json (rubric v2): 16 criteria, each a list of binary checks.

A criterion's score is the share of its checks the judge finds to hold, so a submission that is
right in five of eight respects scores 5/8 there, not "PARTIAL". Every check compares the
submission with the reference after the same actions in both; NONCE marks a value the CUA agent
chooses itself while grading (not written anywhere beforehand) and uses in both programs.
Models: tests/cua/models (realistic, never shown to the solver) and the generated test models.
"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "rubric.json"

C = []


def crit(id, label, weight, setup, checks):
    C.append({"id": id, "label": label, "weight": weight, "setup": setup, "checks": checks})


crit("main_window", "Main window, toolbars, menus and status bar", 0.75,
     "Open `enclosure.scad` in both programs.", [
         "The window title is `enclosure.scad — OpenSCAD` (em dash) in both, as `/cua/bin/show titles` reports it.",
         "The editor toolbar has the same buttons in the same order as the reference's, its » overflow menu (when the window is too narrow for every button) lists the same entries, and hovering Save and Preview shows the same tooltips (a program shows tooltips only while its window has the input focus: run `/cua/bin/activate` first, then in each program move the pointer onto the button, move it a few pixels within the button and wait two seconds; if no tooltip shows, run `/cua/bin/activate` again and repeat before concluding there is none).",
         "The 3D view toolbar has the same buttons in the same order as the reference's, and hovering its Render button shows the same tooltip in both (run `/cua/bin/activate` first, then in each program move onto the button, move a few pixels within it and wait two seconds; run it again and repeat once before concluding there is no tooltip).",
         "The menu bar names File, Edit, Design, View, Window, Help, in that order, in both.",
         "File and Edit, opened in both, list the same items in the same order with the same shortcuts, separators and submenus (name every item).",
         "Design and View list the same items in the same order with the same shortcuts and the same checked states (name every item).",
         "Window and Help list the same items in the same order (name every item).",
         "The status bar shows the same viewport text (translate, rotate, distance) and the same version text as the reference, in the same places.",
     ])
crit("preview_render", "Preview, render and display modes on realistic models", 1.0,
     "`enclosure.scad`, then `gear.scad`, `vase.scad` and `modifiers.scad` (open each in both).", [
         "F5 on `enclosure.scad`: the box (steel blue) and the lid beside it (lighter blue, with the white `SENSOR-01` label) look like the reference's, with the same framing, background and axes.",
         "After that F5, the console shows the same lines as the reference's (the ECHO line with the enclosure size and style, the compile and CSG lines), apart from timings.",
         "F6 on `enclosure.scad`: the rendered model looks like the reference's render (shapes and colours), and the console prints the same render summary lines (top-level object, volumes; vertex and facet counts may differ).",
         "F5 and F6 on `gear.scad`: both gears with their teeth, bore and keyway look like the reference's, and the ECHO line with the pitch diameters, centre distance and ratio is the same.",
         "F5 on `vase.scad`: the revolved vase is drawn semi-transparent and the twisted one opaque, like the reference's, and the ECHO line is the same.",
         "F5 on `modifiers.scad`: the `#` cylinder is highlighted, the `%` sphere drawn as a transparent background object and the `*` sphere absent, like the reference's.",
         "F12 (thrown together) on `modifiers.scad` looks like the reference's, and View > Preview then returns both to the normal preview.",
         "View > Preview / Thrown Together / the render are reflected by the same checked items in the View menu as in the reference.",
     ])
crit("view_controls", "Camera presets, display toggles, mouse and viewport copies", 0.75,
     "`gear.scad` after F5. Perform each action identically in both (same keys; drags and scrolls with `xdotool` at the same point of each 3D view, same distances).", [
         "View > Top, Bottom, Left, Right, Front, Back and Diagonal each give the same viewpoint as the reference's (check all seven).",
         "Show Edges, Show Axes, Show Scale Markers and Show Crosshairs (check all four) each change the view like the reference's when toggled away from the default, and the View menu shows the same checked state.",
         "View > Orthogonal switches the projection like the reference's, and the View menu then shows Orthogonal checked instead of Perspective in both.",
         "After the same left-button drag in both, the status bar's rotation values are the same as the reference's (within 1 degree).",
         "After the same number of scroll-wheel steps in both, the status bar's distance is the same as the reference's (within 2 %).",
         "After the same right-button (pan) drag in both, the status bar's translation is the same as the reference's (within 2 %).",
         "View All and Reset View (both in the View menu; Reset View has no shortcut) give the same status bar values as the reference's.",
         "Edit > Copy Viewport Rotation, Translation and Distance put the same text on the clipboard as the reference's (run `/cua/bin/show clip` after each copy).",
     ])
crit("editor", "Editing: highlighting, folding, find and replace, comments, nudging, undo", 1.0,
     "`enclosure.scad`. To compare the editors' text, press Ctrl+A then Ctrl+C in each editor and run `/cua/bin/show clip`.", [
         "Keywords, built-in modules, numbers, strings, comments and the customizer comments are coloured the same way as in the reference, with line numbers and folding markers like the reference's.",
         "Folding the `shell` module (its marker in the margin) hides its body like the reference's, and unfolding restores it.",
         "Changing `inner_width = 60` to NONCE (a whole number from 35 to 140 you choose now) and pressing F5 updates the model and the ECHO line shows the outer width NONCE + 4 in both.",
         "Find and Replace (Ctrl+Alt+F): replacing every `SteelBlue` with `Tomato` turns the box tomato-red after F5, and the find bar shows the same fields and buttons as the reference's.",
         "Selecting the three lines starting at `module rounded_rect` and pressing Ctrl+D, then Ctrl+Shift+D, gives the same editor text as the reference after each step (`show clip`).",
         "Indent and Unindent (Edit menu) on the same selection give the same editor text as the reference (`show clip`).",
         "Alt+Up twice with the cursor in the number of `wall = 2` gives the same number as the reference (nudging).",
         "Undo back to the start and Redo once give the same editor text as the reference (`show clip`).",
     ])
crit("errors", "Warnings and errors across included files, the error log and jumping to them", 1.0,
     "`project/main.scad` (includes `params.scad`, uses `parts.scad`), then `enclosure.scad`.", [
         "F5 on `project/main.scad`: the console shows the same warnings as the reference's, with the same wording, file names and line numbers (the overwritten `count` in params.scad, the unknown variable in parts.scad), and the same ECHO lines.",
         "Window > Error Log lists the same rows (group, file, line, message) as the reference's.",
         "Clicking a warning's file link in the console, or double-clicking its row in the Error Log, opens or shows `parts.scad` at that line in the editor, as in the reference.",
         "Adding a last line `cube(NONCE` (NONCE a number you choose now, the parenthesis left open) to `main.scad` and pressing F5 gives the same parser error message and line number as the reference, and marks the line in the editor the same way.",
         "Removing the broken line and pressing F5 gives a clean preview again in both, with the same console lines as before the error.",
         "In `enclosure.scad`, setting `inner_width = 10` and pressing F5 fails the assertion with the same ERROR and TRACE lines as the reference's.",
         "With Edit > Preferences > Advanced > Stop on the first warning switched on, F5 on `project/main.scad` stops at the first warning with the same message as the reference's (switch it off again afterwards).",
     ])
crit("design_from_scratch", "Writing a parametric model from scratch", 1.0,
     "Start each program without a file (File > New after the welcome screen if one shows). Type the same text in both with `xdotool type`, line by line with Return, letting the editor indent.", [
         "Type a new model of about ten lines that you write now: a customizer-annotated parameter `size = NONCE; // [5:50]` (NONCE a whole number from 6 to 49), a module with a `for` loop and a `difference()`, and a call to it. The editor's text after typing (Ctrl+A, Ctrl+C, then `/cua/bin/show clip`) is the same in both, including the indentation the editor added.",
         "F5 shows the same model in both, and the console shows the same lines.",
         "Save As `scratch.scad` (in `/cua/sub` and `/cua/ref`) writes the file with the same content in both (`/cua/bin/show file scratch.scad`), and the window title changes to `scratch.scad — OpenSCAD`.",
         "Window > Customizer shows the `size` parameter with the value NONCE as a slider from 5 to 50, like the reference's.",
         "Changing `size` in the customizer to another value you choose updates the preview the same way in both.",
         "F6 then File > Export > STL writes `scratch.stl` in both; importing it in a new tab with `import(\"scratch.stl\");` and F6 shows the same shape and the same volume summary line as the reference's.",
     ])
crit("customizer", "Customizer on a realistic model, with parameter sets", 1.0,
     "`enclosure.scad`, Window > Customizer in both.", [
         "The panel shows the groups Box, Lid, Vents and Label (no Hidden group) and, for every parameter, the same kind of widget, label, description and value as the reference (name each parameter and its widget).",
         "Each of the four Show Details choices changes the panel the same way as in the reference.",
         "Setting `label` to NONCE (six letters you choose now) changes the lid's text in the preview in both.",
         "Setting `inner_height` to NONCE2 (a value from 10 to 80 on its 0.5 grid that you choose now) with its spin box updates the preview and the ECHO line identically in both.",
         "Choosing `Flat` for `lid_style` removes the snap rim from the lid in both.",
         "With Automatic Preview off, changing `vent_count` does not update the view until F5, as in the reference.",
         "Adding a parameter set named NONCE3 (a word you choose now) and saving writes `enclosure.json` next to the model in both, holding the set with the changed values (`/cua/bin/show file enclosure.json 60`).",
         "Switching back to the design default values and then to NONCE3 restores the values the same way as in the reference.",
     ])
crit("export", "Exports, their options dialogs, the written files and a round trip", 1.0,
     "`enclosure.scad` and `nameplate.scad` (copies in `/cua/sub` and `/cua/ref`). Inspect written files with `/cua/bin/show file`, `show zip` and `show pdf`.", [
         "File > Export lists the same formats in the same order as the reference's (name each).",
         "After F6 on `enclosure.scad`, exporting STL, OFF and OBJ each opens a save dialog and writes the named file in both; each file is a valid mesh of that format (`show file` on each).",
         "The 3MF export options dialog shows the same fields, choices and defaults as the reference's; choosing the unit `inch` writes a 3MF whose model file declares `unit=\"inch\"` in both (`/cua/bin/show zip FILE 3D/3dmodel.model`).",
         "Export as Image writes a PNG of the view in both (`show file`).",
         "After F6 on `nameplate.scad`, exporting STL, OFF and 3MF (each one) refuses with the same message as the reference's.",
         "Exporting SVG shows the same options dialog (fields and defaults) as the reference's and writes an SVG in both; `show file` shows an `<svg` element with the same width and height in each.",
         "Exporting DXF writes a DXF in both; `show file` shows the same DXF section header lines in each.",
         "Exporting PDF shows the same options dialog as the reference's; with paper size A4 and landscape chosen, `/cua/bin/show pdf` reports the same page size for both files.",
         "F7 (export as STL) on a rendered 3D model writes the file through the same dialog flow as the reference's.",
     ])
crit("two_d", "2D models: display, render, customizer text", 0.5,
     "`nameplate.scad`.", [
         "F5 shows the flat nameplate with its engraved text, ring groove and two holes like the reference's (2D display, colour, framing).",
         "F6 shows the 2D render like the reference's, and the console prints the same summary lines.",
         "Setting `name` to NONCE (eight capital letters you choose now) in the customizer changes the engraved text in both.",
         "Setting `hole_d` to its maximum changes the holes in both the same way.",
     ])
crit("animate", "Animation: panel, playback, stepping and frame dumps", 0.5,
     "`anim.scad`, Window > Animate.", [
         "The panel shows Time, FPS and Steps fields, the Dump Pictures check box and the control buttons in the same arrangement as the reference's.",
         "With FPS 5 and Steps 8, the cube moves around the origin and the console echoes `t` values that are all multiples of 1/8 (0, 0.125, 0.25, ...) in both (playback timing may skip some; compare the values, not the exact sequence).",
         "Pausing and the step buttons (forward, back, first, last) set the same Time values as in the reference.",
         "With Dump Pictures on for one cycle of 8 steps, the program writes the same number of frame images with the same names as the reference (`ls`).",
     ])
crit("docks", "Error log, font list, colour list and viewport control", 0.75,
     "`project/main.scad` after F5.", [
         "Window > Error Log shows the same columns, the same rows and the same Show filter as the reference's; filtering to warnings only gives the same rows.",
         "Window > Font List shows the same columns and filter fields; filtering for `Liberation Mono` shows the same rows (their order follows the font configuration and may differ).",
         "Window > Color List shows the colour swatches with the same filter, sort and selection controls; filtering for `steel` shows the same colours.",
         "Window > Viewport Control shows the same groups of camera fields; entering the same rotation in both moves the view the same way.",
         "The docks can be closed and reopened from the Window menu in both, which shows their checked state like the reference's.",
     ])
crit("preferences", "Preferences pages, defaults, effects and persistence", 0.5,
     "Edit > Preferences in both.", [
         "The pages are 3D View, Editor, 3D Print, Advanced, Axes, Buttons, Mouse and Dialogs in that order, in both.",
         "3D View and Editor pages show the same groups, labels, controls and defaults as the reference's (name each control).",
         "3D Print, Advanced and Axes pages show the same groups, labels, controls and defaults as the reference's.",
         "Buttons, Mouse and Dialogs pages show the same groups, labels, controls and defaults as the reference's.",
         "Choosing the colour scheme `Sunset` changes the 3D view at once, as in the reference.",
         "Changing the editor font size changes the editor at once, as in the reference.",
         "After quitting and restarting, the colour scheme and font size are kept in both.",
     ])
crit("files_tabs", "Welcome screen, tabs, recent files, reload and unsaved changes", 0.75,
     "Start each program without a file.", [
         "The welcome screen shows the same parts (recent files, examples, New / Open / Help) as the reference's.",
         "New, then Open of `gear.scad` and `vase.scad` give three tabs named like the reference's; Ctrl+Tab cycles them the same way.",
         "File > Recent Files lists the opened files in the same order as the reference's.",
         "Changing a file on disk with `bash` (append a line to `/cua/sub/gear.scad` and `/cua/ref/gear.scad`) and using File > Reload shows the new text in both.",
         "Closing a modified tab asks with the same text and buttons as the reference's dialog; Cancel keeps the tab.",
         "Quitting with unsaved changes asks the same question as the reference's; Discard quits.",
         "File > New Window opens a second main window in both.",
     ])
crit("design_windows", "AST, CSG tree and CSG products windows, validity check", 0.5,
     "`gear.scad` after F5. To compare a window's text, press Ctrl+A then Ctrl+C in it in each program and run `/cua/bin/show clip`.", [
         "Design > Display AST opens a window titled like the reference's whose text is the same as the reference's (`show clip`).",
         "Design > Display CSG Tree shows the same text as the reference's (`show clip`).",
         "Design > Display CSG Products shows the same text as the reference's (`show clip`).",
         "After F6, Design > Check Validity prints the same console line as the reference's.",
         "Design > Flush Caches then F6 prints the same console lines as the reference's, apart from timings.",
     ])
crit("measurement", "Measuring distances and angles", 0.5,
     "`enclosure.scad` after F6, View > Top in both, the same window size.", [
         "Design > Measure > Distance, then clicks on the same two corners of the box in both, prints a distance in the console like the reference's (within 2 %).",
         "Design > Measure > Angle with three clicks on the same points prints an angle like the reference's (within 2 degrees).",
         "Escape leaves measuring mode in both, and the 3D view's controls work again.",
     ])
crit("heavy_render", "A heavy render: progress, cancelling, responsiveness", 0.5,
     "`heavy.scad` (about 25 s to render). The progress count and how far a render gets before a cancel depend on timing: compare what is shown, not the numbers. Test cancelling in each program on its own: Design > Flush Caches, then F6, then the cancel button within one or two seconds; if a render finishes anyway, repeat once in that program. For the responsiveness check, save a shot of the open menu, of the closed menu and of the moved editor cursor, each taken while the progress bar is still showing in that program; if the render ends first, flush the caches, press F6 and do the rest.", [
         "F6 shows a progress indicator (a progress bar with a count and a cancel button) while rendering, like the reference's (the count itself may differ).",
         "During the render the window stays responsive, as in the reference: a menu opens and closes, and clicking in the editor moves its cursor.",
         "Cancelling a render early (as in the setup) stops it with the same console message as the reference's.",
         "Rendering again to the end shows the model like the reference's render, and the console prints the same summary lines (top-level object, volumes; counts may differ).",
     ])

rubric = {
    "task": "openscad-rebuild/gui",
    "version": 2,
    "description": "Comparative GUI rubric for the OpenSCAD rebuild (v2). The CUA runs the SUBMISSION "
                   "(/app/rebuild/bin/openscad) and the REFERENCE (/opt/gold/bin/openscad) side by side, "
                   "performs the same actions in both and reports, per check, whether the submission "
                   "behaves like the reference. A criterion's score is the share of its checks that hold. "
                   "Exact pixels do not matter (fonts, anti-aliasing and decorations may differ); layout, "
                   "content, behaviour, clipboard text and written files do.",
    "criteria": C,
}
OUT.write_text(json.dumps(rubric, indent=1, ensure_ascii=False) + "\n")
print(OUT, len(C), "criteria", sum(len(c["checks"]) for c in C), "checks")
