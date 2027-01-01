"""SceneTree, Animation, GUI Controls, 2D/3D Physics (GodotPhysics & Jolt), Nav, CSG, TileMap, glTF cases."""
from __future__ import annotations

from typing import Any

from cases_core import BASE_PROJECT, _gd_case


def build_sim_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # 1. SceneTree, Signals, Groups, NodePath, PackedScene, Tween, AnimationPlayer & AnimationTree
    cases.append({
        **_gd_case("scene/tree_signals_groups_tween", "scene_tree_anim", """extends SceneTree
var ticks := 0
var log_events := []
var root_n: Node
var target: Node2D
var tw: Tween

func _initialize():
    root_n = Node.new(); root_n.name = "Root"
    root.add_child(root_n)
    target = Node2D.new(); target.name = "Hero"
    root_n.add_child(target)
    target.add_to_group("players")
    var child = Node2D.new(); child.name = "Weapon"
    child.position = Vector2(5, 10)
    target.add_child(child)

func _physics_process(_delta):
    ticks += 1
    if ticks == 1:
        print("get_node:", root_n.get_node("Hero/Weapon").position, "groups:", get_nodes_in_group("players").size())
        call_group("players", "set_position", Vector2(2, 3))
        print("after_group:", target.position)
        # Tween with chaining & parallel
        tw = create_tween()
        tw.set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_IN_OUT)
        tw.tween_property(target, "position", Vector2(100, 50), 0.5)
        tw.parallel().tween_property(target, "rotation", PI / 2.0, 0.5)
        tw.tween_callback(func(): log_events.append("TWEEN_DONE"))
    if ticks in [16, 31, 46]:
        print("T=", ticks, "pos=", target.position.snapped(Vector2(0.01, 0.01)), "rot=", snappedf(target.rotation, 0.001), "ev=", log_events)
    if ticks >= 46:
        quit(0)
        return true
    return false
"""),
        "expect_rc": 0,
        "require_stdout": ["groups:1", "after_group:(2.0, 3.0)"],
    })

    cases.append(_gd_case("scene/animation_player_and_tree", "scene_tree_anim", """extends SceneTree
var ticks := 0
var node_a: Node2D
var ap: AnimationPlayer
var at: AnimationTree

func _initialize():
    var r = Node.new(); r.name = "AnimRoot"
    root.add_child(r)
    node_a = Node2D.new(); node_a.name = "Actor"
    r.add_child(node_a)
    ap = AnimationPlayer.new(); ap.name = "AP"
    r.add_child(ap)

    var a1 = Animation.new(); a1.length = 1.0
    var t1 = a1.add_track(Animation.TYPE_VALUE)
    a1.track_set_path(t1, NodePath("Actor:position"))
    a1.track_insert_key(t1, 0.0, Vector2(0, 0))
    a1.track_insert_key(t1, 1.0, Vector2(100, 0))

    var a2 = Animation.new(); a2.length = 1.0
    var t2 = a2.add_track(Animation.TYPE_VALUE)
    a2.track_set_path(t2, NodePath("Actor:position"))
    a2.track_insert_key(t2, 0.0, Vector2(0, 0))
    a2.track_insert_key(t2, 1.0, Vector2(0, 100))

    var lib = AnimationLibrary.new()
    lib.add_animation("right", a1)
    lib.add_animation("down", a2)
    ap.add_animation_library("", lib)

    # AnimationTree with BlendTree blending 50/50
    at = AnimationTree.new()
    at.anim_player = NodePath("../AP")
    var bt = AnimationNodeBlendTree.new()
    var n_r = AnimationNodeAnimation.new(); n_r.animation = "right"
    var n_d = AnimationNodeAnimation.new(); n_d.animation = "down"
    var n_b = AnimationNodeBlend2.new()
    bt.add_node("r", n_r)
    bt.add_node("d", n_d)
    bt.add_node("blend", n_b)
    bt.connect_node("blend", 0, "r")
    bt.connect_node("blend", 1, "d")
    bt.connect_node("output", 0, "blend")
    at.tree_root = bt
    r.add_child(at)
    at.active = true
    at.set("parameters/blend/blend_amount", 0.5)

func _physics_process(_delta):
    ticks += 1
    if ticks in [15, 30, 60]:
        print("T=", ticks, "pos=", node_a.position.snapped(Vector2(0.05, 0.05)))
    if ticks >= 60:
        quit(0)
        return true
    return false
"""))

    # 2. GUI Controls Layout (headless container geometry & BBCode & Tree & ItemList)
    cases.append(_gd_case("gui/containers_and_widgets", "gui_controls", """extends SceneTree
var ticks := 0
var vbox: VBoxContainer
var grid: GridContainer
var rtl: RichTextLabel
var tree: Tree
var ilist: ItemList

func _initialize():
    var panel = PanelContainer.new()
    panel.size = Vector2(400, 300)
    root.add_child(panel)
    vbox = VBoxContainer.new()
    panel.add_child(vbox)
    var hbox = HBoxContainer.new()
    vbox.add_child(hbox)
    for i in range(3):
        var b = Button.new(); b.text = "Btn" + str(i); b.size_flags_horizontal = Control.SIZE_EXPAND_FILL
        hbox.add_child(b)
    grid = GridContainer.new(); grid.columns = 2
    vbox.add_child(grid)
    for i in range(4):
        var l = Label.new(); l.text = "Cell" + str(i)
        grid.add_child(l)
    rtl = RichTextLabel.new()
    rtl.bbcode_enabled = true
    rtl.text = "[b]Bold[/b] [i]Italic[/i] [color=red]Red[/color]"
    rtl.custom_minimum_size = Vector2(200, 40)
    vbox.add_child(rtl)
    tree = Tree.new(); tree.custom_minimum_size = Vector2(200, 60)
    var tr_root = tree.create_item()
    tr_root.set_text(0, "RootItem")
    var tr_c1 = tree.create_item(tr_root); tr_c1.set_text(0, "ChildA")
    var tr_c2 = tree.create_item(tr_root); tr_c2.set_text(0, "ChildB")
    vbox.add_child(tree)
    ilist = ItemList.new(); ilist.custom_minimum_size = Vector2(200, 40)
    ilist.add_item("Alpha"); ilist.add_item("Beta"); ilist.select(1)
    vbox.add_child(ilist)

func _process(_delta):
    ticks += 1
    if ticks >= 3:
        print("vbox_sz:", vbox.size, "grid_sz:", grid.size)
        print("rtl_parsed:", rtl.get_parsed_text())
        print("tree_root:", tree.get_root().get_text(0), "children:", tree.get_root().get_child_count())
        print("ilist_sel:", ilist.get_selected_items())
        quit(0)
        return true
    return false
"""))

    # 3. Physics 2D (RigidBody2D, CharacterBody2D, Area2D, PinJoint2D, RayCast2D)
    cases.append(_gd_case("physics_2d/rigid_char_area_ray_joint", "physics_2d", """extends SceneTree
var ticks := 0
var rb: RigidBody2D
var cb: CharacterBody2D
var rc: RayCast2D
var area_hits := 0

func _initialize():
    var r = Node2D.new(); root.add_child(r)
    # Sloped floor
    var fl = StaticBody2D.new()
    var fcs = CollisionShape2D.new()
    var frect = RectangleShape2D.new(); frect.size = Vector2(400, 20)
    fcs.shape = frect; fl.position = Vector2(0, 120); fl.rotation = 0.1
    fl.add_child(fcs); r.add_child(fl)
    # RigidBody2D
    rb = RigidBody2D.new(); rb.position = Vector2(-40, 0); rb.linear_velocity = Vector2(30, 0)
    var rcs = CollisionShape2D.new(); var circ = CircleShape2D.new(); circ.radius = 14.0
    rcs.shape = circ; rb.add_child(rcs); r.add_child(rb)
    # CharacterBody2D walking & sliding on floor
    cb = CharacterBody2D.new(); cb.position = Vector2(40, 80)
    var ccs = CollisionShape2D.new(); var cap = CapsuleShape2D.new(); cap.radius = 10; cap.height = 30
    ccs.shape = cap; cb.add_child(ccs); r.add_child(cb)
    # Area2D trigger
    var area = Area2D.new(); area.position = Vector2(40, 100)
    var acs = CollisionShape2D.new(); var arect = RectangleShape2D.new(); arect.size = Vector2(120, 60)
    acs.shape = arect; area.add_child(acs); r.add_child(area)
    area.body_entered.connect(func(_b): area_hits += 1)
    # RayCast2D
    rc = RayCast2D.new(); rc.position = Vector2(0, 0); rc.target_position = Vector2(0, 200)
    r.add_child(rc)

func _physics_process(delta):
    ticks += 1
    cb.velocity = Vector2(50, cb.velocity.y + 400.0 * delta)
    cb.move_and_slide()
    if ticks in [20, 50, 90]:
        print("T=%02d RB=(%.2f,%.2f) CB=(%.2f,%.2f,fl=%s) RAY=%s AREA=%d" % [
            ticks, rb.position.x, rb.position.y, cb.position.x, cb.position.y, str(cb.is_on_floor()),
            str(rc.is_colliding()), area_hits
        ])
    if ticks >= 90:
        quit(0)
        return true
    return false
"""))

    # 4. Physics 3D (BOTH GodotPhysics3D AND Jolt Physics!)
    for eng_slug, eng_name in [("godot3d", "GodotPhysics3D"), ("jolt3d", "Jolt Physics")]:
        proj = f'{BASE_PROJECT}[physics]\ncommon/physics_ticks_per_second=60\n3d/physics_engine="{eng_name}"\n'
        cases.append(_gd_case(f"physics_3d/{eng_slug}_bodies_ray_joint", "physics_3d", """extends SceneTree
var ticks := 0
var rb: RigidBody3D
var cb: CharacterBody3D
var rc: RayCast3D
var area_hits := 0

func _initialize():
    var r = Node3D.new(); root.add_child(r)
    var fl = StaticBody3D.new()
    var fcs = CollisionShape3D.new(); var fb = BoxShape3D.new(); fb.size = Vector3(20, 1, 20)
    fcs.shape = fb; fl.position = Vector3(0, -1, 0); fl.add_child(fcs); r.add_child(fl)
    rb = RigidBody3D.new(); rb.position = Vector3(-2, 3, 0); rb.linear_velocity = Vector3(1.0, 0, 0.5)
    var rcs = CollisionShape3D.new(); var sph = SphereShape3D.new(); sph.radius = 0.5
    rcs.shape = sph; rb.add_child(rcs); r.add_child(rb)
    cb = CharacterBody3D.new(); cb.position = Vector3(2, 1.5, 0)
    var ccs = CollisionShape3D.new(); var cap = CapsuleShape3D.new(); cap.radius = 0.4; cap.height = 1.4
    ccs.shape = cap; cb.add_child(ccs); r.add_child(cb)
    var area = Area3D.new(); area.position = Vector3(2, 0.5, 0)
    var acs = CollisionShape3D.new(); var ab = BoxShape3D.new(); ab.size = Vector3(4, 3, 4)
    acs.shape = ab; area.add_child(acs); r.add_child(area)
    area.body_entered.connect(func(_b): area_hits += 1)
    rc = RayCast3D.new(); rc.position = Vector3(0, 4, 0); rc.target_position = Vector3(0, -10, 0)
    r.add_child(rc)

func _physics_process(delta):
    ticks += 1
    cb.velocity = Vector3(1.5, cb.velocity.y - 9.8 * delta, 0)
    cb.move_and_slide()
    if ticks in [20, 50, 90]:
        print("T=%02d RB=(%.3f,%.3f,%.3f) CB=(%.3f,%.3f,fl=%s) RAY=%s AREA=%d" % [
            ticks, rb.position.x, rb.position.y, rb.position.z,
            cb.position.x, cb.position.y, str(cb.is_on_floor()),
            str(rc.is_colliding()), area_hits
        ])
    if ticks >= 90:
        quit(0)
        return true
    return false
""", project=proj))

    # 5. Navigation 2D/3D, CSG Booleans, TileMapLayer, SurfaceTool/MeshDataTool, GLTFDocument round-trip
    cases.append(_gd_case("nav_csg_mesh/csg_surfacetool_gltf", "nav_csg_mesh", """extends SceneTree
func _init():
    # SurfaceTool + MeshDataTool + ArrayMesh
    var st = SurfaceTool.new()
    st.begin(Mesh.PRIMITIVE_TRIANGLES)
    st.set_normal(Vector3(0, 0, 1))
    st.set_uv(Vector2(0, 0)); st.add_vertex(Vector3(0, 0, 0))
    st.set_uv(Vector2(1, 0)); st.add_vertex(Vector3(2, 0, 0))
    st.set_uv(Vector2(0, 1)); st.add_vertex(Vector3(0, 2, 0))
    st.index()
    var mesh = st.commit()
    var mdt = MeshDataTool.new()
    mdt.create_from_surface(mesh, 0)
    print("mdt:", mdt.get_vertex_count(), mdt.get_face_count(), mdt.get_edge_count())
    # CSG boolean subtraction
    var comb = CSGCombiner3D.new()
    var box = CSGBox3D.new(); box.size = Vector3(2, 2, 2)
    var hole = CSGCylinder3D.new(); hole.radius = 0.5; hole.height = 3.0; hole.operation = CSGShape3D.OPERATION_SUBTRACTION
    comb.add_child(box); comb.add_child(hole)
    root.add_child(comb)
    comb._update_shape()
    var csg_meshes = comb.get_meshes()
    print("csg_meshes:", csg_meshes.size(), csg_meshes[1].get_faces().size() if csg_meshes.size() >= 2 else 0)
    # GLTFDocument export + re-import round-trip (.glb)
    var mi = MeshInstance3D.new(); mi.name = "TriNode"; mi.mesh = mesh
    var gltf_doc = GLTFDocument.new()
    var gltf_state = GLTFState.new()
    gltf_doc.append_from_scene(mi, gltf_state)
    var glb = gltf_doc.generate_buffer(gltf_state)
    var gltf_state2 = GLTFState.new()
    var err = gltf_doc.append_from_buffer(glb, "", gltf_state2)
    var gen = gltf_doc.generate_scene(gltf_state2)
    print("gltf_ok:", err, "glb_bytes:", glb.size(), "gen_children:", gen.get_child_count() if gen else -1)
    if gen: gen.free()
    mi.free()
    # TileMapLayer & TileSet
    var ts = TileSet.new(); ts.tile_size = Vector2i(16, 16)
    var src = TileSetAtlasSource.new()
    var img = Image.create(64, 64, false, Image.FORMAT_RGBA8); img.fill(Color.GREEN)
    src.texture = ImageTexture.create_from_image(img)
    src.texture_region_size = Vector2i(16, 16)
    src.create_tile(Vector2i(0, 0))
    src.create_tile(Vector2i(1, 0))
    var sid = ts.add_source(src)
    var tml = TileMapLayer.new(); tml.tile_set = ts
    tml.set_cell(Vector2i(2, 3), sid, Vector2i(0, 0))
    tml.set_cell(Vector2i(3, 3), sid, Vector2i(1, 0))
    print("tilemap:", tml.get_used_cells(), tml.get_cell_atlas_coords(Vector2i(3, 3)))
    tml.free()
    quit(0)
"""))

    cases.append(_gd_case("nav_csg_mesh/navigation_2d_and_3d", "nav_csg_mesh", """extends SceneTree
var ticks := 0
var map2d: RID
var reg2d: RID
var map3d: RID
var reg3d: RID

func _initialize():
    # Navigation 2D
    map2d = NavigationServer2D.map_create()
    NavigationServer2D.map_set_active(map2d, true)
    reg2d = NavigationServer2D.region_create()
    NavigationServer2D.region_set_map(reg2d, map2d)
    var npoly = NavigationPolygon.new()
    npoly.add_outline(PackedVector2Array([Vector2(0,0), Vector2(200,0), Vector2(200,200), Vector2(0,200)]))
    npoly.make_polygons_from_outlines()
    NavigationServer2D.region_set_navigation_polygon(reg2d, npoly)
    NavigationServer2D.map_force_update(map2d)
    # Navigation 3D
    map3d = NavigationServer3D.map_create()
    NavigationServer3D.map_set_active(map3d, true)
    reg3d = NavigationServer3D.region_create()
    NavigationServer3D.region_set_map(reg3d, map3d)
    var nmesh = NavigationMesh.new()
    nmesh.vertices = PackedVector3Array([Vector3(0,0,0), Vector3(10,0,0), Vector3(10,0,10), Vector3(0,0,10)])
    nmesh.add_polygon(PackedInt32Array([0, 1, 2, 3]))
    NavigationServer3D.region_set_navigation_mesh(reg3d, nmesh)
    NavigationServer3D.map_force_update(map3d)

func _physics_process(_delta):
    ticks += 1
    var p2 = NavigationServer2D.map_get_path(map2d, Vector2(10, 10), Vector2(190, 180), true)
    var p3 = NavigationServer3D.map_get_path(map3d, Vector3(1, 0, 1), Vector3(9, 0, 9), true)
    if (p2.is_empty() or p3.is_empty()) and ticks < 40:
        return false
    print("nav2d:", p2.size(), p2[0] if not p2.is_empty() else Vector2.ZERO, p2[p2.size()-1] if not p2.is_empty() else Vector2.ZERO)
    print("nav3d:", p3.size(), p3[0] if not p3.is_empty() else Vector3.ZERO, p3[p3.size()-1] if not p3.is_empty() else Vector3.ZERO)
    NavigationServer2D.free_rid(reg2d)
    NavigationServer2D.free_rid(map2d)
    NavigationServer3D.free_rid(reg3d)
    NavigationServer3D.free_rid(map3d)
    quit(0)
    return true
"""))

    return cases
