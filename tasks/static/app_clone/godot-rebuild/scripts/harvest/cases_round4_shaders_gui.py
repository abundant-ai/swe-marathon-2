"""Harvest Round 4A: deep coverage for VisualShader, ShaderLanguage, TextEdit, CodeEdit,
LineEdit, RichTextLabel, Tree, GraphEdit, PopupMenu, ColorPicker, ItemList, TabBar, FileDialog."""
from __future__ import annotations

from typing import Any

from cases_core import _gd_case
from cases_media import _movie_case


def build_round4_shaders_gui_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # 1. Exhaustive VisualShaderNode codegen sweep across all registered VisualShaderNode subclasses
    cases.append(_gd_case("render_3d/visual_shader_full_codegen", "render_3d", r"""extends SceneTree
func _init():
    var node_classes = Array(ClassDB.get_inheriters_from_class("VisualShaderNode"))
    node_classes.sort()
    var instantiated := 0
    var codegen_ok := 0
    var enum_variants := 0
    var code_hash_acc := 0

    var modes = [
        [VisualShader.MODE_SPATIAL, [VisualShader.TYPE_VERTEX, VisualShader.TYPE_FRAGMENT, VisualShader.TYPE_LIGHT]],
        [VisualShader.MODE_CANVAS_ITEM, [VisualShader.TYPE_VERTEX, VisualShader.TYPE_FRAGMENT, VisualShader.TYPE_LIGHT]],
        [VisualShader.MODE_PARTICLES, [VisualShader.TYPE_START, VisualShader.TYPE_PROCESS, VisualShader.TYPE_COLLIDE]],
        [VisualShader.MODE_SKY, [VisualShader.TYPE_SKY]],
        [VisualShader.MODE_FOG, [VisualShader.TYPE_FOG]],
    ]

    for cls in node_classes:
        if not ClassDB.can_instantiate(cls):
            continue
        instantiated += 1
        var vs = VisualShader.new()
        vs.set_mode(VisualShader.MODE_SPATIAL)
        var node = ClassDB.instantiate(cls)
        if node == null:
            continue
        vs.add_node(VisualShader.TYPE_FRAGMENT, node, Vector2(-200, 0), 2)
        vs.connect_nodes_forced(VisualShader.TYPE_FRAGMENT, 2, 0, VisualShader.NODE_ID_OUTPUT, 0)
        var code = vs.code
        if code.length() > 0:
            codegen_ok += 1
            code_hash_acc = (code_hash_acc * 31 + code.length()) % 1000000007

        # Exercise enum-valued properties (operator, function, op_type, mode, condition, etc.)
        for prop in node.get_property_list():
            if prop["hint"] == PROPERTY_HINT_ENUM and prop["type"] == TYPE_INT:
                var pname: String = prop["name"]
                if pname in ["operator", "function", "op_type", "mode", "condition", "source", "texture_type", "type", "comparison"]:
                    var opts = String(prop["hint_string"]).split(",")
                    var lim = mini(opts.size(), 16)
                    for i in range(lim):
                        node.set(pname, i)
                        var c2 = vs.code
                        if c2.length() > 0:
                            enum_variants += 1
                    break

    # Also test all 5 VisualShader modes with valid vertex/fragment/light/particles/sky/fog graphs
    var mode_ok := 0
    for m in modes:
        var vs = VisualShader.new()
        vs.set_mode(m[0])
        for stype in m[1]:
            var cc = VisualShaderNodeColorConstant.new()
            cc.constant = Color(0.4, 0.6, 0.8)
            vs.add_node(stype, cc, Vector2(-100, 0), 2)
            vs.connect_nodes_forced(stype, 2, 0, VisualShader.NODE_ID_OUTPUT, 0)
        if vs.code.length() > 20:
            mode_ok += 1

    # Varying + expression + reroute + parameter ref
    var vs2 = VisualShader.new()
    vs2.add_varying("v_custom", VisualShader.VARYING_MODE_VERTEX_TO_FRAG_LIGHT, VisualShader.VARYING_TYPE_VECTOR_3D)
    var vset = VisualShaderNodeVaryingSetter.new(); vset.varying_name = "v_custom"
    var vget = VisualShaderNodeVaryingGetter.new(); vget.varying_name = "v_custom"
    var expr = VisualShaderNodeExpression.new()
    expr.expression = "out_v = in_a * 0.5 + vec3(0.25);"
    expr.add_input_port(0, VisualShaderNode.PORT_TYPE_VECTOR_3D, "in_a")
    expr.add_output_port(0, VisualShaderNode.PORT_TYPE_VECTOR_3D, "out_v")
    var gexpr = VisualShaderNodeGlobalExpression.new()
    gexpr.expression = "vec3 helper_fn(vec3 x) { return x * 0.5; }"
    var rr = VisualShaderNodeReroute.new()
    var fpar = VisualShaderNodeFloatParameter.new(); fpar.parameter_name = "gain"
    var pref = VisualShaderNodeParameterRef.new(); pref.parameter_name = "gain"
    vs2.add_node(VisualShader.TYPE_VERTEX, vset, Vector2(0, 0), 2)
    vs2.add_node(VisualShader.TYPE_FRAGMENT, gexpr, Vector2(-400, -100), 2)
    vs2.add_node(VisualShader.TYPE_FRAGMENT, vget, Vector2(-300, 0), 3)
    vs2.add_node(VisualShader.TYPE_FRAGMENT, rr, Vector2(-200, 0), 4)
    vs2.add_node(VisualShader.TYPE_FRAGMENT, expr, Vector2(-100, 0), 5)
    vs2.add_node(VisualShader.TYPE_FRAGMENT, fpar, Vector2(-300, 150), 6)
    vs2.add_node(VisualShader.TYPE_FRAGMENT, pref, Vector2(-150, 150), 7)
    vs2.connect_nodes_forced(VisualShader.TYPE_FRAGMENT, 3, 0, 4, 0)
    vs2.connect_nodes_forced(VisualShader.TYPE_FRAGMENT, 4, 0, 5, 0)
    vs2.connect_nodes_forced(VisualShader.TYPE_FRAGMENT, 5, 0, VisualShader.NODE_ID_OUTPUT, 0)
    var c_vs2 = vs2.code
    print("VS_SWEEP inst=%d ok=%d enum_var=%d modes=%d has_varying=%s has_shader=%s" % [
        instantiated, codegen_ok, enum_variants, mode_ok, str("v_custom" in c_vs2), str("shader_type" in c_vs2)
    ])
    quit(0)
"""))

    # 2. Comprehensive ShaderLanguage test: all 5 shader types, preprocessor, structs, arrays, control flow, errors
    cases.append(_gd_case("render_3d/shader_language_all_modes", "render_3d", r'''extends SceneTree
func _init():
    var valid_shaders = {
        "spatial_full": """shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_burley, specular_schlick_ggx;
#define SCALE_F 2.0
#define ADD2(a, b) ((a) + (b))
#ifdef SCALE_F
const float K_DEF = 1.5;
#else
const float K_DEF = 0.0;
#endif
#ifndef MISSING_MACRO
const int K_ARR[4] = {1, 2, 3, 4};
#endif
struct Payload {
    vec3 tint;
    float weight;
    mat2 rot;
};
group_uniforms surface;
uniform vec4 base_col : source_color = vec4(0.8, 0.3, 0.2, 1.0);
uniform float rough : hint_range(0.0, 1.0, 0.01) = 0.4;
uniform sampler2D albedo_tex : source_color, filter_linear_mipmap, repeat_enable;
uniform sampler2D norm_tex : hint_normal;
uniform int mode_id : hint_enum("A", "B", "C") = 1;
instance uniform vec3 inst_tint = vec3(1.0);
varying vec3 v_pos;
varying flat int v_flag;

void modify_payload(inout Payload p, out float norm_len) {
    p.tint = clamp(p.tint * K_DEF, vec3(0.0), vec3(1.0));
    norm_len = length(p.tint);
}

vec3 compute_col(vec2 uv, int m) {
    float acc = 0.0;
    for (int i = 0; i < 4; i++) {
        acc += float(K_ARR[i]) * 0.1;
    }
    int k = 0;
    while (k < 3) {
        acc += 0.05;
        k++;
    }
    do {
        k--;
    } while (k > 0);
    switch (m) {
        case 0: return vec3(acc, uv.x, uv.y);
        case 1: return mix(base_col.rgb, vec3(uv, acc), rough);
        default: return vec3(smoothstep(0.1, 0.9, uv.x));
    }
}

void vertex() {
    v_pos = VERTEX * SCALE_F;
    v_flag = mode_id;
    VERTEX.y += sin(VERTEX.x + float(K_ARR[0])) * 0.05;
}

void fragment() {
    Payload p = Payload(compute_col(UV, v_flag), rough, mat2(vec2(1.0, 0.0), vec2(0.0, 1.0)));
    float nl = 0.0;
    modify_payload(p, nl);
    vec2 ruv = p.rot * UV;
    vec4 t = texture(albedo_tex, ruv);
    float d = determinant(mat3(1.0)) + float(bitfieldExtract(15, 1, 2));
    uint pk = packHalf2x16(vec2(0.25, 0.75));
    vec2 up = unpackHalf2x16(pk);
    ALBEDO = ADD2(p.tint, t.rgb * 0.1) * inst_tint + vec3(up.x * 0.001 + d * 0.0001);
    ROUGHNESS = clamp(nl * 0.5, 0.05, 1.0);
    METALLIC = 0.2;
}

void light() {
    float ndl = max(dot(NORMAL, LIGHT), 0.0);
    DIFFUSE_LIGHT += ALBEDO * LIGHT_COLOR * ATTENUATION * ndl;
}
""",
        "canvas_item_full": """shader_type canvas_item;
render_mode blend_mix, unshaded;
uniform vec4 tint : source_color = vec4(1.0);
uniform float wave : hint_range(0.0, 10.0) = 2.0;
uniform sampler2D screen_tex : hint_screen_texture, filter_linear;
void vertex() {
    VERTEX += vec2(sin(VERTEX.y * 0.1) * wave, 0.0);
}
void fragment() {
    vec4 c = texture(TEXTURE, UV);
    vec4 sc = texture(screen_tex, SCREEN_UV);
    vec2 g = fwidth(UV);
    COLOR = mix(c * tint, sc, 0.1) + vec4(g, 0.0, 0.0) * 0.01;
}
void light() {
    LIGHT = vec4(LIGHT_COLOR.rgb * COLOR.rgb * LIGHT_ENERGY, LIGHT_COLOR.a);
}
""",
        "particles_full": """shader_type particles;
render_mode keep_data;
uniform float speed = 3.0;
void start() {
    VELOCITY = vec3(0.0, speed, 0.0);
    COLOR = vec4(1.0, 0.5, 0.2, 1.0);
}
void process() {
    VELOCITY.y -= 9.8 * DELTA;
    TRANSFORM[3].xyz += VELOCITY * DELTA;
}
""",
        "sky_full": """shader_type sky;
uniform vec3 top_col : source_color = vec3(0.1, 0.3, 0.8);
uniform vec3 hor_col : source_color = vec3(0.8, 0.85, 0.9);
void sky() {
    float t = clamp(EYEDIR.y * 0.5 + 0.5, 0.0, 1.0);
    COLOR = mix(hor_col, top_col, pow(t, 0.6));
}
""",
        "fog_full": """shader_type fog;
uniform float dens : hint_range(0.0, 2.0) = 0.25;
void fog() {
    DENSITY = dens * clamp(1.0 - WORLD_POSITION.y * 0.1, 0.0, 1.0);
    ALBEDO = vec3(0.7, 0.8, 0.9);
}
""",
    }

    var keys = valid_shaders.keys()
    keys.sort()
    for k in keys:
        var sh = Shader.new()
        sh.code = valid_shaders[k]
        var ulist = sh.get_shader_uniform_list()
        print("SHADER %s mode=%d uniforms=%d" % [k, sh.get_mode(), ulist.size()])

    # Intentional invalid shaders to exercise ShaderLanguage diagnostics/error recovery
    var bad_shaders = [
        "shader_type unknown_mode;\nvoid fragment() {}",
        "shader_type spatial;\nvoid fragment() { ALBEDO = vec2(1.0); }",
        "shader_type spatial;\nvoid fragment() { float x = undeclared_var + 1.0; }",
        "shader_type spatial;\nvoid fragment() { vec3 a = vec3(1.0); float b = a.xyzw; }",
        "shader_type spatial;\nconst float C = 1.0;\nvoid fragment() { C = 2.0; }",
        "shader_type spatial;\nvoid f() { f(); }\nvoid fragment() { f(); }",
        "shader_type spatial;\n#if 1\nvoid fragment() {}",
        "shader_type spatial;\nuniform float bad : hint_range(1, 2, 3, 4);\nvoid fragment() {}",
        "shader_type spatial;\nvoid fragment() { int a[-2]; }",
        "shader_type spatial;\nvoid fragment() { return 1.0; }",
    ]
    var bad_count := 0
    for code in bad_shaders:
        var sh = Shader.new()
        sh.code = code
        bad_count += 1
    print("BAD_SHADERS_TESTED=%d" % bad_count)
    quit(0)
'''))

    # 3. Deep TextEdit + CodeEdit + LineEdit programmatic API sweep
    cases.append(_gd_case("gui/text_edit_code_edit_line_edit", "gui_controls", r"""extends SceneTree
func _init():
    var te = TextEdit.new()
    root.add_child(te)
    te.size = Vector2(400, 240)
    te.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
    te.text = "alpha beta gamma\nsecond line with foo bar\nthird line foo\nfourth line\nfifth line"
    te.add_gutter(0)
    te.set_gutter_type(0, TextEdit.GUTTER_TYPE_STRING)
    te.set_gutter_name(0, "marks")
    te.set_line_gutter_text(0, 0, "*")
    te.set_line_gutter_clickable(0, 0, true)
    te.set_line_background_color(1, Color(0.2, 0.2, 0.3))
    var s1 = te.search("foo", TextEdit.SEARCH_WHOLE_WORDS, 0, 0)
    var s2 = te.search("foo", TextEdit.SEARCH_BACKWARDS, 4, 0)
    te.set_caret_line(0); te.set_caret_column(6)
    var c2 = te.add_caret(1, 7)
    te.insert_text_at_caret("INSERT_")
    te.merge_overlapping_carets()
    te.select(0, 0, 0, 5)
    var sel = te.get_selected_text()
    te.delete_selection()
    te.undo()
    te.redo()
    te.undo()
    te.begin_complex_operation()
    te.swap_lines(0, 1)
    te.end_complex_operation()
    te.undo()
    var wc = te.get_word_at_pos(Vector2(10, 10))
    var lc = te.get_line_count()
    te.remove_secondary_carets()
    te.remove_line_at(te.get_line_count() - 1)
    print("TE lines=%d sel=%s s1=%s s2=%s c2=%d wc_len=%d" % [
        lc, sel, str(s1), str(s2), c2, wc.length()
    ])

    var ce = CodeEdit.new()
    root.add_child(ce)
    ce.size = Vector2(420, 260)
    ce.gutters_draw_line_numbers = true
    ce.gutters_draw_fold_gutter = true
    ce.gutters_draw_breakpoints_gutter = true
    ce.gutters_draw_bookmarks = true
    ce.gutters_draw_executing_lines = true
    ce.code_completion_enabled = true
    ce.auto_brace_completion_enabled = true
    ce.line_folding = true
    ce.add_comment_delimiter("#", "", true)
    ce.add_string_delimiter("\"", "\"", false)
    var hl = CodeHighlighter.new()
    hl.number_color = Color(0.5, 0.9, 0.6)
    hl.symbol_color = Color(0.8, 0.8, 0.8)
    hl.function_color = Color(0.4, 0.7, 1.0)
    hl.add_keyword_color("func", Color(1.0, 0.4, 0.5))
    hl.add_keyword_color("return", Color(1.0, 0.4, 0.5))
    hl.add_member_keyword_color("position", Color(0.7, 0.9, 1.0))
    hl.add_color_region("#", "", Color(0.5, 0.5, 0.5), true)
    ce.syntax_highlighter = hl
    ce.text = "# header comment\nfunc greet(name: String) -> String:\n\tvar msg := \"hello \" + name\n\treturn msg\n\nfunc other():\n\tpass\n"
    ce.set_line_as_breakpoint(2, true)
    ce.set_line_as_bookmarked(1, true)
    ce.set_line_as_executing(3, true)
    ce.fold_line(1)
    var folded1 = ce.is_line_folded(1)
    ce.unfold_line(1)
    ce.fold_all_lines()
    ce.unfold_all_lines()
    ce.indent_lines()
    ce.unindent_lines()
    ce.duplicate_lines()
    ce.move_lines_down()
    ce.move_lines_up()
    var in_c = ce.is_in_comment(0, 4)
    var in_s = ce.is_in_string(2, 16)
    ce.add_code_completion_option(CodeEdit.KIND_FUNCTION, "greet", "greet()")
    ce.add_code_completion_option(CodeEdit.KIND_VARIABLE, "msg", "msg")
    ce.update_code_completion_options(false)
    var opts = ce.get_code_completion_options()
    ce.cancel_code_completion()
    print("CE bp=%s bm=%s folded=%s in_c=%d in_s=%d opts=%d" % [
        str(ce.get_breakpointed_lines()), str(ce.get_bookmarked_lines()),
        str(folded1), in_c, in_s, opts.size()
    ])

    var le = LineEdit.new()
    root.add_child(le)
    le.max_length = 40
    le.placeholder_text = "Enter name"
    le.clear_button_enabled = true
    le.text = "GodotEngine"
    le.caret_column = 5
    le.insert_text_at_caret("_4.8_")
    le.select(0, 5)
    var lsel = le.get_selected_text()
    le.delete_text(5, 10)
    le.secret = true
    le.secret_character = "*"
    le.secret = false
    print("LE text=%s sel=%s len=%d" % [le.text, lsel, le.text.length()])
    quit(0)
"""))

    # 4. RichTextLabel, Tree, GraphEdit, PopupMenu, ColorPicker, ItemList, TabBar, FileDialog
    cases.append(_gd_case("gui/rich_tree_graph_popup_picker_widgets", "gui_controls", r"""extends SceneTree
func _init():
    # RichTextLabel with full BBCode + push/pop stack
    var rtl = RichTextLabel.new()
    root.add_child(rtl)
    rtl.size = Vector2(400, 300)
    rtl.bbcode_enabled = true
    rtl.parse_bbcode(
        "[b]Bold[/b] [i]Italic[/i] [u]Under[/u] [s]Strike[/s] [code]x=1[/code]\n" +
        "[color=#ff4422]Red[/color] [bgcolor=#223344]BG[/bgcolor] [outline_size=2][outline_color=#000000]Out[/outline_color][/outline_size]\n" +
        "[center]Centered[/center][right]Right[/right][indent]Indented[/indent]\n" +
        "[url=https://example.org]Link[/url]\n" +
        "[ul]one\ntwo[/ul][ol]first\nsecond[/ol]\n" +
        "[table=2][cell]K1[/cell][cell]V1[/cell][cell]K2[/cell][cell]V2[/cell][/table]"
    )
    rtl.push_bold(); rtl.add_text(" +pushed"); rtl.pop()
    rtl.push_color(Color(0.2, 0.8, 0.4)); rtl.add_text(" green"); rtl.pop()
    var img = Image.create(8, 8, false, Image.FORMAT_RGBA8); img.fill(Color(0.9, 0.2, 0.2))
    var tex = ImageTexture.create_from_image(img)
    rtl.add_image(tex, 8, 8)
    print("RTL parsed_len=%d lines=%d" % [rtl.get_parsed_text().length(), rtl.get_line_count()])

    # Tree: multi-column, checkboxes, ranges, buttons, metadata, collapse/expand
    var tree = Tree.new()
    root.add_child(tree)
    tree.size = Vector2(400, 260)
    tree.columns = 3
    tree.column_titles_visible = true
    tree.set_column_title(0, "Node")
    tree.set_column_title(1, "Enabled")
    tree.set_column_title(2, "Weight")
    var troot = tree.create_item()
    troot.set_text(0, "Root")
    for i in range(5):
        var it = tree.create_item(troot)
        it.set_text(0, "Item_%d" % i)
        it.set_cell_mode(1, TreeItem.CELL_MODE_CHECK)
        it.set_checked(1, i % 2 == 0)
        it.set_cell_mode(2, TreeItem.CELL_MODE_RANGE)
        it.set_range_config(2, 0.0, 100.0, 0.5)
        it.set_range(2, float(i) * 12.5)
        it.set_metadata(0, {"id": i})
        it.set_tooltip_text(0, "Tip %d" % i)
        it.add_button(0, tex, i)
        if i == 2:
            var sub = tree.create_item(it)
            sub.set_text(0, "Child_2A")
            it.collapsed = true
            it.collapsed = false
    troot.get_first_child().select(0)
    var sel_it = tree.get_selected()
    print("TREE cols=%d sel=%s chk0=%s rng3=%.1f" % [
        tree.columns, sel_it.get_text(0),
        str(troot.get_first_child().is_checked(1)),
        troot.get_child(3).get_range(2)
    ])

    # GraphEdit + GraphNode connections
    var ge = GraphEdit.new()
    root.add_child(ge)
    ge.size = Vector2(400, 240)
    ge.snapping_enabled = true
    ge.minimap_enabled = true
    var gn1 = GraphNode.new(); gn1.name = "A"; gn1.title = "Source"; gn1.add_child(Label.new())
    gn1.set_slot(0, false, 0, Color.WHITE, true, 0, Color.GREEN)
    var gn2 = GraphNode.new(); gn2.name = "B"; gn2.title = "Filter"; gn2.add_child(Label.new())
    gn2.set_slot(0, true, 0, Color.GREEN, true, 1, Color.CYAN)
    var gn3 = GraphNode.new(); gn3.name = "C"; gn3.title = "Sink"; gn3.add_child(Label.new())
    gn3.set_slot(0, true, 1, Color.CYAN, false, 0, Color.WHITE)
    ge.add_child(gn1); ge.add_child(gn2); ge.add_child(gn3)
    ge.connect_node("A", 0, "B", 0)
    ge.connect_node("B", 0, "C", 0)
    var c1 = ge.get_connection_list().size()
    ge.arrange_nodes()
    ge.disconnect_node("A", 0, "B", 0)
    var c2 = ge.get_connection_list().size()
    print("GRAPH conns=%d->%d connBC=%s" % [c1, c2, str(ge.is_node_connected("B", 0, "C", 0))])

    # PopupMenu
    var pm = PopupMenu.new()
    root.add_child(pm)
    pm.add_item("Open", 10)
    pm.add_check_item("Grid", 11)
    pm.add_radio_check_item("Snap A", 12)
    pm.add_radio_check_item("Snap B", 13)
    pm.add_separator("More")
    pm.add_multistate_item("Cycle", 3, 1, 14)
    pm.set_item_checked(1, true)
    pm.toggle_item_checked(1)
    pm.set_item_disabled(0, true)
    pm.set_item_metadata(2, "snap_a")
    var sub_pm = PopupMenu.new(); sub_pm.name = "Sub"
    sub_pm.add_item("Nested", 99)
    pm.add_child(sub_pm)
    pm.add_submenu_node_item("Tools", sub_pm, 15)
    print("POPUP count=%d chk1=%s dis0=%s meta2=%s" % [
        pm.item_count, str(pm.is_item_checked(1)), str(pm.is_item_disabled(0)), str(pm.get_item_metadata(2))
    ])

    # ColorPicker + ItemList + TabBar + FileDialog
    var cp = ColorPicker.new()
    root.add_child(cp)
    cp.color = Color(0.25, 0.6, 0.85, 0.9)
    for m in [ColorPicker.MODE_RGB, ColorPicker.MODE_HSV, ColorPicker.MODE_RAW, ColorPicker.MODE_OKHSL]:
        cp.color_mode = m
    for sh in [ColorPicker.SHAPE_HSV_RECTANGLE, ColorPicker.SHAPE_HSV_WHEEL, ColorPicker.SHAPE_VHS_CIRCLE, ColorPicker.SHAPE_OKHSL_CIRCLE]:
        cp.picker_shape = sh
    cp.add_preset(Color.RED); cp.add_preset(Color.BLUE)
    var npres = cp.get_presets().size()
    cp.erase_preset(Color.RED)

    var il = ItemList.new(); root.add_child(il)
    il.add_item("Zebra"); il.add_item("Alpha", tex); il.add_item("Middle")
    il.sort_items_by_text()
    il.select(1)
    var il_sel = il.get_item_text(il.get_selected_items()[0])

    var tb = TabBar.new(); root.add_child(tb)
    tb.add_tab("One"); tb.add_tab("Two"); tb.add_tab("Three")
    tb.move_tab(0, 2)
    tb.current_tab = 1
    tb.set_tab_disabled(2, true)
    var tb_t = tb.get_tab_title(tb.current_tab)

    var fd = FileDialog.new(); root.add_child(fd)
    fd.file_mode = FileDialog.FILE_MODE_OPEN_FILE
    fd.access = FileDialog.ACCESS_RESOURCES
    fd.filters = PackedStringArray(["*.tscn ; Scenes", "*.gd ; Scripts"])
    fd.current_dir = "res://"
    fd.invalidate()
    print("WIDGETS cp_pres=%d->%d il=%s tb=%s fd_f=%d" % [
        npres, cp.get_presets().size(), il_sel, tb_t, fd.filters.size()
    ])
    quit(0)
"""))

    # 5. Visual movie render of CodeEdit + RichTextLabel + Tree + GraphEdit + ColorPicker (triggers _draw()!)
    cases.append(_movie_case("gui/render_complex_widgets_movie", "gui_controls", r"""extends Control
func _ready():
    size = Vector2(320, 240)
    var bg = ColorRect.new(); bg.color = Color(0.12, 0.14, 0.18); bg.size = size
    add_child(bg)

    var ce = CodeEdit.new()
    ce.position = Vector2(4, 4); ce.size = Vector2(152, 112)
    ce.gutters_draw_line_numbers = true
    ce.gutters_draw_breakpoints_gutter = true
    var hl = CodeHighlighter.new()
    hl.add_keyword_color("func", Color(1.0, 0.45, 0.55))
    hl.number_color = Color(0.6, 1.0, 0.7)
    ce.syntax_highlighter = hl
    ce.text = "func run(n):\n\tvar x = 42\n\treturn x * n"
    ce.set_line_as_breakpoint(1, true)
    add_child(ce)

    var rtl = RichTextLabel.new()
    rtl.position = Vector2(162, 4); rtl.size = Vector2(154, 112)
    rtl.bbcode_enabled = true
    rtl.parse_bbcode("[b]Report[/b]\n[color=#55ddff]Active[/color]\n[table=2][cell]A[/cell][cell]10[/cell][cell]B[/cell][cell]20[/cell][/table]")
    add_child(rtl)

    var tree = Tree.new()
    tree.position = Vector2(4, 122); tree.size = Vector2(152, 114)
    tree.columns = 2; tree.column_titles_visible = true
    tree.set_column_title(0, "Item"); tree.set_column_title(1, "On")
    var r = tree.create_item(); r.set_text(0, "Scene")
    for i in range(3):
        var c = tree.create_item(r)
        c.set_text(0, "N%d" % i)
        c.set_cell_mode(1, TreeItem.CELL_MODE_CHECK)
        c.set_checked(1, i != 1)
    add_child(tree)

    var ge = GraphEdit.new()
    ge.position = Vector2(162, 122); ge.size = Vector2(154, 114)
    ge.minimap_enabled = false
    var g1 = GraphNode.new(); g1.name = "G1"; g1.title = "In"; g1.position_offset = Vector2(10, 10)
    g1.add_child(Label.new()); g1.set_slot(0, false, 0, Color.WHITE, true, 0, Color.GREEN)
    var g2 = GraphNode.new(); g2.name = "G2"; g2.title = "Out"; g2.position_offset = Vector2(80, 30)
    g2.add_child(Label.new()); g2.set_slot(0, true, 0, Color.GREEN, false, 0, Color.WHITE)
    ge.add_child(g1); ge.add_child(g2)
    ge.connect_node("G1", 0, "G2", 0)
    add_child(ge)
""", root_type="Control", frames=3))

    return cases
