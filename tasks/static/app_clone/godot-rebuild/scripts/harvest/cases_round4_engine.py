"""Harvest Round 4B: deep engine coverage for Animation/SpringBone, Image codecs/compressors,
Input/Marshalls/String/BinaryRes, Physics3D (GodotPhysics3D + Jolt), GridMap/Navigation baking,
Crypto/Multiplayer, Vulkan RenderingDevice compute + Forward+ FX, and CLI dump/import/gdscript-docs."""
from __future__ import annotations

from typing import Any

from cases_core import _gd_case
from cases_media import _movie_case


def _phys3d_rig_case(cid: str, phys_engine: str) -> dict[str, Any]:
    proj = (
        f'config_version=5\n[application]\nconfig/name="{cid}"\n'
        f'[physics]\ncommon/physics_ticks_per_second=60\n3d/physics_engine="{phys_engine}"\n'
    )
    script = r"""extends SceneTree
var tick := 0
var root_n: Node3D
var rb_box: RigidBody3D
var rb_cyl: RigidBody3D
var char_b: CharacterBody3D
var veh: VehicleBody3D
var area: Area3D
var soft: SoftBody3D

func _initialize():
    root_n = Node3D.new()
    root.add_child(root_n)

    # Static floor with wide BoxShape3D + Box ramp + HeightMap + Concave trimesh
    var floor_sb = StaticBody3D.new()
    var fbox_cs = CollisionShape3D.new()
    var fbox = BoxShape3D.new(); fbox.size = Vector3(40, 1.0, 40)
    fbox_cs.shape = fbox; fbox_cs.position = Vector3(0, -0.5, 0)
    floor_sb.add_child(fbox_cs)
    var ramp = CollisionShape3D.new()
    var rbox = BoxShape3D.new(); rbox.size = Vector3(6, 0.5, 6)
    ramp.shape = rbox; ramp.position = Vector3(6, 0.5, 0); ramp.rotation_degrees = Vector3(0, 0, 15)
    floor_sb.add_child(ramp)
    var hm_cs = CollisionShape3D.new()
    var hm = HeightMapShape3D.new()
    hm.map_width = 4; hm.map_depth = 4
    hm.map_data = PackedFloat32Array([0,0,0,0, 0,0.4,0.4,0, 0,0.4,0.6,0, 0,0,0,0])
    hm_cs.shape = hm; hm_cs.position = Vector3(-8, 0, 0)
    floor_sb.add_child(hm_cs)
    var conc_cs = CollisionShape3D.new()
    var conc = ConcavePolygonShape3D.new()
    conc.set_faces(PackedVector3Array([
        Vector3(-2, 0, -2), Vector3(2, 0, -2), Vector3(2, 0, 2),
        Vector3(-2, 0, -2), Vector3(2, 0, 2), Vector3(-2, 0, 2),
    ]))
    conc_cs.shape = conc; conc_cs.position = Vector3(0, 0.05, -8)
    floor_sb.add_child(conc_cs)
    root_n.add_child(floor_sb)

    # RigidBodies covering Box, Sphere, Capsule, Cylinder, ConvexPolygon, SeparationRay
    rb_box = RigidBody3D.new(); rb_box.position = Vector3(0, 3.0, 0)
    var cs1 = CollisionShape3D.new(); var sh1 = BoxShape3D.new(); sh1.size = Vector3(1, 1, 1); cs1.shape = sh1
    rb_box.add_child(cs1); root_n.add_child(rb_box)

    var rb_sph = RigidBody3D.new(); rb_sph.position = Vector3(0.2, 5.0, 0.1)
    var cs2 = CollisionShape3D.new(); var sh2 = SphereShape3D.new(); sh2.radius = 0.5; cs2.shape = sh2
    rb_sph.add_child(cs2); root_n.add_child(rb_sph)

    var rb_cap = RigidBody3D.new(); rb_cap.position = Vector3(-2.5, 3.0, 0)
    var cs3 = CollisionShape3D.new(); var sh3 = CapsuleShape3D.new(); sh3.radius = 0.4; sh3.height = 1.4; cs3.shape = sh3
    rb_cap.add_child(cs3); root_n.add_child(rb_cap)

    rb_cyl = RigidBody3D.new(); rb_cyl.position = Vector3(-2.5, 5.0, 0)
    var cs4 = CollisionShape3D.new(); var sh4 = CylinderShape3D.new(); sh4.radius = 0.45; sh4.height = 1.0; cs4.shape = sh4
    rb_cyl.add_child(cs4); root_n.add_child(rb_cyl)

    var rb_cvx = RigidBody3D.new(); rb_cvx.position = Vector3(2.5, 3.0, 0)
    var cs5 = CollisionShape3D.new(); var sh5 = ConvexPolygonShape3D.new()
    sh5.points = PackedVector3Array([
        Vector3(0, 0.7, 0), Vector3(-0.5, -0.5, -0.5), Vector3(0.5, -0.5, -0.5),
        Vector3(0.5, -0.5, 0.5), Vector3(-0.5, -0.5, 0.5)
    ])
    cs5.shape = sh5; rb_cvx.add_child(cs5); root_n.add_child(rb_cvx)

    var rb_ray = RigidBody3D.new(); rb_ray.position = Vector3(0, 2.0, -8)
    var cs6 = CollisionShape3D.new(); var sh6 = SeparationRayShape3D.new(); sh6.length = 1.0; cs6.shape = sh6
    rb_ray.add_child(cs6); root_n.add_child(rb_ray)

    # All 5 3D Joint types (add to tree first so get_path_to works cleanly)
    var j_pin = PinJoint3D.new(); j_pin.position = Vector3(0, 4.0, 0)
    root_n.add_child(j_pin)
    j_pin.node_a = j_pin.get_path_to(rb_box); j_pin.node_b = j_pin.get_path_to(rb_sph)

    var j_hinge = HingeJoint3D.new(); j_hinge.position = Vector3(-2.5, 4.0, 0)
    j_hinge.set_flag(HingeJoint3D.FLAG_USE_LIMIT, true)
    j_hinge.set_flag(HingeJoint3D.FLAG_ENABLE_MOTOR, true)
    j_hinge.set_param(HingeJoint3D.PARAM_MOTOR_TARGET_VELOCITY, 1.5)
    root_n.add_child(j_hinge)
    j_hinge.node_a = j_hinge.get_path_to(rb_cap); j_hinge.node_b = j_hinge.get_path_to(rb_cyl)

    var anchor = StaticBody3D.new(); anchor.position = Vector3(2.5, 5.0, 0); root_n.add_child(anchor)
    var j_slider = SliderJoint3D.new(); j_slider.position = Vector3(2.5, 4.0, 0)
    root_n.add_child(j_slider)
    j_slider.node_a = j_slider.get_path_to(anchor); j_slider.node_b = j_slider.get_path_to(rb_cvx)

    var rb_ct = RigidBody3D.new(); rb_ct.position = Vector3(4.5, 3.0, -4)
    var cs7 = CollisionShape3D.new(); cs7.shape = SphereShape3D.new(); rb_ct.add_child(cs7); root_n.add_child(rb_ct)
    var j_cone = ConeTwistJoint3D.new(); j_cone.position = Vector3(4.5, 4.5, -4)
    root_n.add_child(j_cone)
    j_cone.node_a = j_cone.get_path_to(anchor); j_cone.node_b = j_cone.get_path_to(rb_ct)

    var rb_6d = RigidBody3D.new(); rb_6d.position = Vector3(-4.5, 3.0, -4)
    var cs8 = CollisionShape3D.new(); cs8.shape = BoxShape3D.new(); rb_6d.add_child(cs8); root_n.add_child(rb_6d)
    var j_6d = Generic6DOFJoint3D.new(); j_6d.position = Vector3(-4.5, 4.5, -4)
    j_6d.set_flag_x(Generic6DOFJoint3D.FLAG_ENABLE_LINEAR_SPRING, true)
    root_n.add_child(j_6d)
    j_6d.node_a = j_6d.get_path_to(anchor); j_6d.node_b = j_6d.get_path_to(rb_6d)

    # CharacterBody3D moving up ramp
    char_b = CharacterBody3D.new(); char_b.position = Vector3(4.5, 1.5, 0)
    var csc = CollisionShape3D.new(); var capc = CapsuleShape3D.new(); capc.radius = 0.4; capc.height = 1.2; csc.shape = capc
    char_b.add_child(csc); root_n.add_child(char_b)

    # Area3D with gravity override
    area = Area3D.new(); area.position = Vector3(0, 1.5, 0)
    area.gravity_space_override = Area3D.SPACE_OVERRIDE_REPLACE; area.gravity = 4.0
    var csa = CollisionShape3D.new(); var asph = SphereShape3D.new(); asph.radius = 3.0; csa.shape = asph
    area.add_child(csa); root_n.add_child(area)

    # VehicleBody3D with 4 VehicleWheel3D (AWD traction + front steering, driven once physics ticks start)
    veh = VehicleBody3D.new(); veh.position = Vector3(0, 0.55, 6); veh.mass = 40.0
    var csv = CollisionShape3D.new(); var vbox = BoxShape3D.new(); vbox.size = Vector3(1.6, 0.4, 3.0); csv.shape = vbox; csv.position = Vector3(0, 0.25, 0)
    veh.add_child(csv)
    for wpos in [Vector3(-0.8, 0.0, 1.1), Vector3(0.8, 0.0, 1.1), Vector3(-0.8, 0.0, -1.1), Vector3(0.8, 0.0, -1.1)]:
        var w = VehicleWheel3D.new()
        w.position = wpos; w.wheel_radius = 0.35; w.wheel_rest_length = 0.2
        w.suspension_travel = 0.2; w.suspension_stiffness = 60.0; w.damping_compression = 2.0; w.damping_relaxation = 3.0
        w.use_as_traction = true; w.use_as_steering = (wpos.z > 0)
        veh.add_child(w)
    root_n.add_child(veh)
    veh.engine_force = 120.0; veh.steering = 0.35

    # SoftBody3D
    soft = SoftBody3D.new(); soft.position = Vector3(-8, 2.5, 6)
    var pm = PlaneMesh.new(); pm.size = Vector2(2, 2); pm.subdivide_width = 4; pm.subdivide_depth = 4
    soft.mesh = pm
    soft.simulation_precision = 3
    root_n.add_child(soft)

var soft_y0 := 0.0

func _physics_process(delta):
    tick += 1
    if tick == 1:
        soft_y0 = PhysicsServer3D.soft_body_get_point_global_position(soft.get_physics_rid(), 0).y
        veh.engine_force = 120.0
        veh.steering = 0.35
    char_b.velocity = Vector3(2.5, char_b.velocity.y - 9.8 * delta, 0.0)
    char_b.move_and_slide()
    if tick == 45:
        var soft_dy = PhysicsServer3D.soft_body_get_point_global_position(soft.get_physics_rid(), 0).y - soft_y0
        var space = root_n.get_world_3d().direct_space_state
        var rq = PhysicsRayQueryParameters3D.create(Vector3(0, 8, 0), Vector3(0, -2, 0))
        var rhit = space.intersect_ray(rq)
        var pq = PhysicsPointQueryParameters3D.new(); pq.position = Vector3(0, 0.5, 0)
        var phits = space.intersect_point(pq)
        var sq = PhysicsShapeQueryParameters3D.new()
        var ssph = SphereShape3D.new(); ssph.radius = 2.0
        sq.shape = ssph; sq.transform = Transform3D(Basis(), Vector3(0, 1.5, 0))
        var shits = space.intersect_shape(sq)
        sq.motion = Vector3(0, -1.5, 0)
        var cm = space.cast_motion(sq)
        var cols = space.collide_shape(sq)
        var rest = space.get_rest_info(sq)
        print("T45 box=(%.3f,%.3f) cyl=(%.3f,%.3f) char=(%.3f,%.3f,flr=%s) veh=(%.3f,%.3f,yaw=%.3f) soft_dy=%.3f ov=%d ray=%s pt=%d shp=%d cm=%.3f col=%d rest=%s" % [
            rb_box.position.x, rb_box.position.y,
            rb_cyl.position.x, rb_cyl.position.y,
            char_b.position.x, char_b.position.y, str(char_b.is_on_floor()),
            veh.position.x, veh.position.z, veh.rotation.y,
            soft_dy,
            area.get_overlapping_bodies().size(),
            str(not rhit.is_empty()), phits.size(), shits.size(), cm[0], cols.size(), str(not rest.is_empty())
        ])
        quit(0)
        return true
    return false
"""
    return {
        "id": cid,
        "family": "physics_3d",
        "mode": "gdscript",
        "expect_rc": 0,
        "require_stdout": ["T45 box=", "soft_dy="],
        "files": {"project.godot": proj, "test.gd": script},
        "args": ["--headless", "--fixed-fps", "60", "--path", "{WORK}", "--script", "res://test.gd"],
    }


def build_round4_engine_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # 1. Animation all track types, compression/optimization + AnimationTree all blend nodes + SpringBoneSimulator3D
    cases.append(_gd_case("scene/animation_full_tracks_compress_blend", "scene_tree_anim", r"""extends SceneTree
var tick := 0
var atree: AnimationTree
var skel: Skeleton3D
var spring: SpringBoneSimulator3D
var marker: Node3D
var method_calls := 0

func _on_anim_ping(v: int):
    method_calls += v

func _initialize():
    var root_n = Node3D.new(); root_n.name = "Root"; root.add_child(root_n)
    marker = Node3D.new(); marker.name = "Marker"; root_n.add_child(marker)
    var look_tgt = Node3D.new(); look_tgt.name = "LookTgt"; look_tgt.position = Vector3(2, 1, 3); root_n.add_child(look_tgt)

    skel = Skeleton3D.new(); skel.name = "Skel"; root_n.add_child(skel)
    var b0 = skel.add_bone("Hip")
    var b1 = skel.add_bone("Spine"); skel.set_bone_parent(b1, b0); skel.set_bone_rest(b1, Transform3D(Basis(), Vector3(0, 1, 0)))
    var b2 = skel.add_bone("Head"); skel.set_bone_parent(b2, b1); skel.set_bone_rest(b2, Transform3D(Basis(), Vector3(0, 1, 0)))
    var b3 = skel.add_bone("Tail"); skel.set_bone_parent(b3, b2); skel.set_bone_rest(b3, Transform3D(Basis(), Vector3(0, 0.8, 0)))
    skel.reset_bone_poses()

    spring = SpringBoneSimulator3D.new(); spring.name = "Spring"
    spring.setting_count = 1
    spring.set_root_bone_name(0, "Spine")
    spring.set_end_bone_name(0, "Tail")
    spring.set_stiffness(0, 0.6)
    spring.set_drag(0, 0.2)
    spring.set_gravity(0, 1.0)
    var col_sph = SpringBoneCollisionSphere3D.new(); col_sph.radius = 0.3; col_sph.position = Vector3(0.4, 1.2, 0)
    var col_cap = SpringBoneCollisionCapsule3D.new(); col_cap.radius = 0.2; col_cap.height = 0.8
    var col_pln = SpringBoneCollisionPlane3D.new(); col_pln.position = Vector3(0, -0.5, 0)
    spring.add_child(col_sph); spring.add_child(col_cap); spring.add_child(col_pln)
    skel.add_child(spring)

    var look_mod = LookAtModifier3D.new(); look_mod.bone_name = "Head"; look_mod.target_node = look_mod.get_path_to(look_tgt) if false else NodePath("../../LookTgt")
    skel.add_child(look_mod)
    var copy_mod = CopyTransformModifier3D.new(); copy_mod.setting_count = 1
    copy_mod.set_apply_bone_name(0, "Tail"); copy_mod.set_reference_bone_name(0, "Hip")
    skel.add_child(copy_mod)

    # Build rich Animation with all track types
    var a1 = Animation.new(); a1.length = 2.0; a1.loop_mode = Animation.LOOP_LINEAR; a1.step = 0.1
    var t_pos = a1.add_track(Animation.TYPE_POSITION_3D)
    a1.track_set_path(t_pos, NodePath("Skel:Hip"))
    a1.track_set_interpolation_type(t_pos, Animation.INTERPOLATION_CUBIC)
    a1.position_track_insert_key(t_pos, 0.0, Vector3(0, 0, 0))
    a1.position_track_insert_key(t_pos, 1.0, Vector3(1, 0.5, 0))
    a1.position_track_insert_key(t_pos, 2.0, Vector3(0, 0, 0))

    var t_rot = a1.add_track(Animation.TYPE_ROTATION_3D)
    a1.track_set_path(t_rot, NodePath("Skel:Spine"))
    a1.track_set_interpolation_type(t_rot, Animation.INTERPOLATION_LINEAR)
    a1.rotation_track_insert_key(t_rot, 0.0, Quaternion.IDENTITY)
    a1.rotation_track_insert_key(t_rot, 1.0, Quaternion(Vector3.UP, 0.8))
    a1.rotation_track_insert_key(t_rot, 2.0, Quaternion.IDENTITY)

    var t_scl = a1.add_track(Animation.TYPE_SCALE_3D)
    a1.track_set_path(t_scl, NodePath("Skel:Head"))
    a1.scale_track_insert_key(t_scl, 0.0, Vector3.ONE)
    a1.scale_track_insert_key(t_scl, 1.0, Vector3(1.2, 1.1, 1.2))

    var t_val = a1.add_track(Animation.TYPE_VALUE)
    a1.track_set_path(t_val, NodePath("Marker:position"))
    a1.track_set_interpolation_type(t_val, Animation.INTERPOLATION_LINEAR)
    a1.track_insert_key(t_val, 0.0, Vector3(0, 0, 0))
    a1.track_insert_key(t_val, 1.0, Vector3(5, 2, -1))
    a1.track_insert_key(t_val, 2.0, Vector3(10, 0, 0))

    var t_bez = a1.add_track(Animation.TYPE_BEZIER)
    a1.track_set_path(t_bez, NodePath("Marker:rotation:y"))
    a1.bezier_track_insert_key(t_bez, 0.0, 0.0, Vector2(-0.2, 0), Vector2(0.2, 0.5))
    a1.bezier_track_insert_key(t_bez, 1.0, 1.5, Vector2(-0.2, -0.5), Vector2(0.2, 0))
    var bz_mid = a1.bezier_track_interpolate(t_bez, 0.5)
    var p_mid = a1.position_track_interpolate(t_pos, 0.5)
    var r_mid = a1.rotation_track_interpolate(t_rot, 0.5)
    var s_mid = a1.scale_track_interpolate(t_scl, 0.5)
    var v_mid = a1.value_track_interpolate(t_val, 0.5)

    var t_bs = a1.add_track(Animation.TYPE_BLEND_SHAPE)
    a1.track_set_path(t_bs, NodePath("Marker:smile"))
    a1.blend_shape_track_insert_key(t_bs, 0.0, 0.0)
    a1.blend_shape_track_insert_key(t_bs, 1.0, 0.85)
    var bs_mid = a1.blend_shape_track_interpolate(t_bs, 0.5)

    var a_copy = Animation.new(); a_copy.length = 2.0
    a1.copy_track(t_pos, a_copy)
    a_copy.optimize(0.01, 0.01, 3)
    a_copy.compress(8192, 120, 4.0)
    ResourceSaver.save(a_copy, "user://anim_comp.res")
    var a_re = ResourceLoader.load("user://anim_comp.res") as Animation

    var a2 = Animation.new(); a2.length = 2.0; a2.loop_mode = Animation.LOOP_PINGPONG
    var t2 = a2.add_track(Animation.TYPE_VALUE)
    a2.track_set_path(t2, NodePath("Marker:position"))
    a2.track_insert_key(t2, 0.0, Vector3(0, 10, 0))
    a2.track_insert_key(t2, 2.0, Vector3(0, 20, 0))

    var ap = AnimationPlayer.new(); ap.name = "AP"; root_n.add_child(ap)
    var lib = AnimationLibrary.new(); lib.add_animation("a1", a1); lib.add_animation("a2", a2)
    ap.add_animation_library("", lib)

    # Rich AnimationNodeBlendTree with BlendSpace1D, BlendSpace2D, OneShot, Transition, TimeScale, Add2, Sub2, Blend2, Blend3
    var bt = AnimationNodeBlendTree.new()
    var n_a1 = AnimationNodeAnimation.new(); n_a1.animation = &"a1"
    var n_a2 = AnimationNodeAnimation.new(); n_a2.animation = &"a2"
    var bs1 = AnimationNodeBlendSpace1D.new()
    bs1.add_blend_point(n_a1, -1.0); bs1.add_blend_point(n_a2, 1.0)
    var bs2 = AnimationNodeBlendSpace2D.new()
    bs2.add_blend_point(n_a1, Vector2(0, 0)); bs2.add_blend_point(n_a2, Vector2(1, 0)); bs2.add_blend_point(n_a1, Vector2(0, 1))
    var bn2 = AnimationNodeBlend2.new()
    var ts = AnimationNodeTimeScale.new()
    var tr = AnimationNodeTransition.new(); tr.input_count = 2
    var os = AnimationNodeOneShot.new()
    bt.add_node(&"bs1", bs1)
    bt.add_node(&"bs2", bs2)
    bt.add_node(&"b2", bn2)
    bt.add_node(&"ts", ts)
    bt.add_node(&"tr", tr)
    bt.add_node(&"os", os)
    bt.add_node(&"raw", n_a2)
    bt.connect_node(&"b2", 0, &"bs1")
    bt.connect_node(&"b2", 1, &"bs2")
    bt.connect_node(&"tr", 0, &"b2")
    bt.connect_node(&"tr", 1, &"raw")
    bt.connect_node(&"os", 0, &"tr")
    bt.connect_node(&"os", 1, &"raw")
    bt.connect_node(&"ts", 0, &"os")
    bt.connect_node(&"output", 0, &"ts")

    atree = AnimationTree.new()
    atree.tree_root = bt
    atree.anim_player = ap.get_path()
    atree.root_node = root_n.get_path()
    root_n.add_child(atree)
    atree.active = true
    atree.set("parameters/bs1/blend_position", 0.25)
    atree.set("parameters/bs2/blend_position", Vector2(0.4, 0.3))
    atree.set("parameters/b2/blend_amount", 0.5)
    atree.set("parameters/ts/scale", 1.2)
    print("ANIM_INIT bz=%.3f p=(%.2f,%.2f) r=%.3f s=%.2f v=(%.2f,%.2f) bs=%.2f comp_tracks=%d" % [
        bz_mid, p_mid.x, p_mid.y, r_mid.w, s_mid.x, v_mid.x, v_mid.y, bs_mid, a_re.get_track_count()
    ])

func _physics_process(_delta):
    tick += 1
    if tick == 20:
        var tp = skel.get_bone_global_pose(3).origin
        print("ANIM_T20 marker=(%.3f,%.3f,%.3f) tail=(%.3f,%.3f,%.3f)" % [
            marker.position.x, marker.position.y, marker.position.z, tp.x, tp.y, tp.z
        ])
        quit(0)
        return true
    return false
"""))

    # 2. Image all ops + S3TC/ETC2/BPTC/ASTC compression + PNG/JPG/WebP/EXR/DDS/SVG/BMP/TGA/HDR
    cases.append(_gd_case("core_io/image_codecs_compress_ops", "core_io_formats", r"""extends SceneTree
func _init():
    var img = Image.create(32, 32, false, Image.FORMAT_RGBA8)
    for y in range(32):
        for x in range(32):
            img.set_pixel(x, y, Color(x / 31.0, y / 31.0, ((x ^ y) & 15) / 15.0, 0.85 if x > 2 else 0.0))

    # Image ops sweep
    var dup = img.duplicate() as Image
    dup.flip_x(); dup.flip_y(); dup.rotate_90(CLOCKWISE); dup.rotate_180()
    dup.fill_rect(Rect2i(4, 4, 8, 8), Color(0.9, 0.1, 0.2, 1.0))
    dup.blit_rect(img, Rect2i(0, 0, 8, 8), Vector2i(16, 16))
    dup.blend_rect(img, Rect2i(0, 0, 8, 8), Vector2i(8, 16))
    dup.fix_alpha_edges()
    dup.premultiply_alpha()
    dup.srgb_to_linear()
    dup.linear_to_srgb()
    dup.adjust_bcs(1.1, 1.05, 0.95)
    var metrics = img.compute_image_metrics(dup, false)
    var used_r = img.get_used_rect()
    var alpha_m = img.detect_alpha()
    var chans = img.detect_used_channels()

    var crop = img.get_region(Rect2i(2, 2, 16, 16))
    crop.crop(12, 12)
    var r_img = img.duplicate() as Image
    for interp in [Image.INTERPOLATE_NEAREST, Image.INTERPOLATE_BILINEAR, Image.INTERPOLATE_CUBIC, Image.INTERPOLATE_TRILINEAR, Image.INTERPOLATE_LANCZOS]:
        var tmp = img.duplicate() as Image
        tmp.resize(16, 16, interp)
    r_img.shrink_x2()
    r_img.generate_mipmaps()
    var mips = r_img.get_mipmap_count()
    r_img.clear_mipmaps()

    var bump = img.duplicate() as Image
    bump.convert(Image.FORMAT_L8)
    bump.bump_map_to_normal_map(1.5)
    bump.normal_map_to_xy()

    # Format conversions
    var conv_ok := 0
    for fmt in [Image.FORMAT_L8, Image.FORMAT_LA8, Image.FORMAT_R8, Image.FORMAT_RG8, Image.FORMAT_RGB8, Image.FORMAT_RGBA8, Image.FORMAT_RGBAH, Image.FORMAT_RGBAF, Image.FORMAT_RGBE9995]:
        var t = img.duplicate() as Image
        t.convert(fmt)
        if t.get_format() == fmt:
            conv_ok += 1

    # Compression + Decompression (hits etcpak, cvtt, astcenc, bcdec!)
    var comp_res := []
    for mode in [Image.COMPRESS_S3TC, Image.COMPRESS_ETC2, Image.COMPRESS_BPTC, Image.COMPRESS_ASTC]:
        var ci = img.duplicate() as Image
        ci.generate_mipmaps()
        var err = ci.compress(mode)
        var is_c = ci.is_compressed()
        var derr = ci.decompress() if is_c else ERR_CANT_CREATE
        comp_res.append("%d:%d:%d" % [err, int(is_c), derr])

    # Codec round-trips: PNG, JPG, WebP (lossy+lossless), EXR, DDS, SVG, HDR
    var png_b = img.save_png_to_buffer()
    var i_png = Image.new(); var e_png = i_png.load_png_from_buffer(png_b)

    var jpg_b = img.save_jpg_to_buffer(0.85)
    var i_jpg = Image.new(); var e_jpg = i_jpg.load_jpg_from_buffer(jpg_b)

    var webp_b = img.save_webp_to_buffer(true, 0.8)
    var webp_ll = img.save_webp_to_buffer(false)
    var i_webp = Image.new(); var e_webp = i_webp.load_webp_from_buffer(webp_b)
    var i_wll = Image.new(); var e_wll = i_wll.load_webp_from_buffer(webp_ll)

    var fimg = img.duplicate() as Image; fimg.convert(Image.FORMAT_RGBAF)
    var exr_b = fimg.save_exr_to_buffer(false)
    var i_exr = Image.new(); var e_exr = i_exr.load_exr_from_buffer(exr_b)

    var dds_b = img.save_dds_to_buffer()
    var i_dds = Image.new(); var e_dds = i_dds.load_dds_from_buffer(dds_b)

    var svg_str = '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><defs><linearGradient id="g"><stop offset="0" stop-color="#ff3322"/><stop offset="1" stop-color="#2244ff"/></linearGradient></defs><rect width="32" height="32" fill="url(#g)"/><circle cx="16" cy="16" r="10" fill="#ffffff" fill-opacity="0.7"/></svg>'
    var i_svg = Image.new(); var e_svg = i_svg.load_svg_from_string(svg_str, 1.0)

    # Minimal valid Radiance HDR file (4x4 uncompressed RGBE) loaded via ImageFormatLoaderHDR
    var hdr_buf = "#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 4 +X 4\n".to_ascii_buffer()
    for _k in range(16):
        hdr_buf.append_array(PackedByteArray([128, 64, 32, 129]))
    var fh = FileAccess.open("res://sample.hdr", FileAccess.WRITE)
    fh.store_buffer(hdr_buf)
    fh.close()
    var i_hdr = Image.load_from_file("res://sample.hdr")
    var e_hdr = 0 if (i_hdr != null and i_hdr.get_width() == 4) else 1

    print("IMG_OPS conv=%d mips=%d alpha=%d ch=%d used=%s mean=%.3f comp=%s" % [
        conv_ok, mips, alpha_m, chans, str(used_r), metrics["mean"], ",".join(comp_res)
    ])
    print("IMG_CODECS png=%d(%dx%d) jpg=%d(%dx%d) webp=%d(%dx%d) wll=%d exr=%d dds=%d svg=%d(%dx%d) hdr=%d" % [
        e_png, i_png.get_width(), i_png.get_height(),
        e_jpg, i_jpg.get_width(), i_jpg.get_height(),
        e_webp, i_webp.get_width(), i_webp.get_height(),
        e_wll, e_exr, e_dds,
        e_svg, i_svg.get_width(), i_svg.get_height(), e_hdr
    ])
    quit(0)
"""))

    # 3. Input + InputMap + Marshalls + Variant all types + String deep sweep + Binary .res
    cases.append(_gd_case("core_math/input_marshalls_ustring_variant", "core_math_variant", r"""extends SceneTree
func _init():
    # InputMap + Input.parse_input_event
    InputMap.add_action("move_left", 0.25)
    InputMap.add_action("move_right", 0.25)
    InputMap.add_action("jump", 0.5)
    var ev_l = InputEventKey.new(); ev_l.keycode = KEY_A; ev_l.physical_keycode = KEY_A; ev_l.pressed = true
    var ev_r = InputEventKey.new(); ev_r.keycode = KEY_D; ev_r.physical_keycode = KEY_D; ev_r.pressed = true
    var ev_j = InputEventJoypadButton.new(); ev_j.button_index = JOY_BUTTON_A; ev_j.pressed = true
    var ev_ax = InputEventJoypadMotion.new(); ev_ax.axis = JOY_AXIS_LEFT_X; ev_ax.axis_value = 0.75
    InputMap.action_add_event("move_left", ev_l)
    InputMap.action_add_event("move_right", ev_r)
    InputMap.action_add_event("jump", ev_j)
    InputMap.action_add_event("move_right", ev_ax)
    Input.parse_input_event(ev_r)
    Input.parse_input_event(ev_j)
    Input.flush_buffered_events()
    var ax1 = Input.get_axis("move_left", "move_right")
    var v1 = Input.get_vector("move_left", "move_right", "jump", "jump")
    var jp = Input.is_action_pressed("jump")
    var ev_r_up = InputEventKey.new(); ev_r_up.keycode = KEY_D; ev_r_up.physical_keycode = KEY_D; ev_r_up.pressed = false
    Input.parse_input_event(ev_r_up)
    Input.action_press("move_left", 0.6)
    var st_l = Input.get_action_strength("move_left")
    Input.action_release("move_left")
    print("INPUT ax=%.2f vec=(%.2f,%.2f) jp=%s st_l=%.2f ev_match=%s" % [
        ax1, v1.x, v1.y, str(jp), st_l, str(InputMap.event_is_action(ev_l, "move_left"))
    ])

    # Marshalls + var_to_bytes across all Variant types + PackedByteArray encode/decode
    var variants = [
        null, true, false, -42, 3.14159, "hello_utf8_é",
        Vector2(1.5, -2.5), Vector2i(3, -4), Rect2(1, 2, 3, 4), Rect2i(5, 6, 7, 8),
        Vector3(1, 2, 3), Vector3i(-1, -2, -3), Transform2D(0.5, Vector2(10, 20)),
        Vector4(1, 2, 3, 4), Vector4i(9, 8, 7, 6), Plane(Vector3.UP, 2.5),
        Quaternion(0, 0, 0.70710678, 0.70710678), AABB(Vector3.ZERO, Vector3(2, 3, 4)),
        Basis.from_euler(Vector3(0.2, 0.4, 0.6)), Transform3D(Basis.IDENTITY, Vector3(4, 5, 6)),
        Projection.create_perspective(60.0, 1.5, 0.1, 100.0),
        Color(0.2, 0.4, 0.6, 0.8), StringName("sym_test"), NodePath("A/B:prop"),
        {"k": [1, 2, {"nested": true}]}, [1, "two", Vector2.ONE],
        PackedByteArray([1, 2, 255]), PackedInt32Array([-10, 0, 10]), PackedInt64Array([10000000000]),
        PackedFloat32Array([0.5, -0.5]), PackedFloat64Array([1.234567890123]),
        PackedStringArray(["a", "bc"]), PackedVector2Array([Vector2(1, 2)]),
        PackedVector3Array([Vector3(3, 4, 5)]), PackedColorArray([Color.RED]),
        PackedVector4Array([Vector4(1, 2, 3, 4)]),
    ]
    var v_ok := 0
    for item in variants:
        var b = var_to_bytes(item)
        var back = bytes_to_var(b)
        if typeof(back) == typeof(item):
            v_ok += 1
    var b64 = Marshalls.variant_to_base64(variants[24])
    var b64_back = Marshalls.base64_to_variant(b64)
    var raw_b = Marshalls.utf8_to_base64("Godot 4.8 Marshalls")
    var raw_s = Marshalls.base64_to_utf8(raw_b)

    var pba = PackedByteArray(); pba.resize(64)
    pba.encode_s8(0, -120); pba.encode_u8(1, 240)
    pba.encode_s16(2, -12345); pba.encode_u16(4, 54321)
    pba.encode_s32(8, -123456789); pba.encode_u32(12, 3000000000)
    pba.encode_s64(16, -987654321012); pba.encode_u64(24, 987654321012)
    pba.encode_half(32, 1.5); pba.encode_float(36, -3.25); pba.encode_double(40, 2.718281828)
    print("MARSHALLS v_ok=%d/%d b64=%s raw=%s dec=(%d,%d,%d,%.1f,%.2f,%.6f)" % [
        v_ok, variants.size(), str(b64_back == variants[24]), raw_s,
        pba.decode_s8(0), pba.decode_s32(8), pba.decode_s64(16),
        pba.decode_half(32), pba.decode_float(36), pba.decode_double(40)
    ])

    # String deep sweep
    var s = "  Hello_World_42  "
    var res_s = [
        "val={x}".format({"x": 99}),
        String.num(3.14159, 3),
        String.humanize_size(1572864),
        "file2".naturalnocasecmp_to("file10"),
        "kitten".similarity("sitting"),
        "a\nb\"c".c_escape().c_unescape(),
        "<a&b>".xml_escape().xml_unescape(),
        "hello world/a?b=1".uri_encode().uri_decode(),
        "foo_bar_baz".to_pascal_case(),
        "FooBarBaz".to_snake_case(),
        "foo_bar".to_camel_case(),
        "FooBar".to_kebab_case(),
        "a/b/../c/./d.txt".simplify_path(),
        "192.168.1.1".is_valid_ip_address(),
        "#aabbcc".is_valid_html_color(),
        "valid_id_1".is_valid_identifier(),
        "abcdef".sha256_text().substr(0, 12),
        "abcdef".md5_text().substr(0, 12),
        "Godot".to_utf16_buffer().size(),
        "Godot".to_utf32_buffer().size(),
        "1.5,2.5,3.5".split_floats(",").size(),
        "abc123".match("a*3"),
    ]
    print("USTRING %s" % str(res_s))

    # Binary .res with FLAG_COMPRESS + FLAG_BUNDLE_RESOURCES
    var mat = StandardMaterial3D.new(); mat.albedo_color = Color(0.2, 0.5, 0.8)
    var mesh = BoxMesh.new(); mesh.material = mat
    var e1 = ResourceSaver.save(mesh, "user://bundled.res", ResourceSaver.FLAG_COMPRESS | ResourceSaver.FLAG_BUNDLE_RESOURCES)
    var loaded = ResourceLoader.load("user://bundled.res") as BoxMesh
    print("BINRES err=%d ok=%s col=%s" % [e1, str(loaded != null), str(loaded.material.albedo_color)])
    quit(0)
"""))

    # 4 & 5. Full 3D physics rig on BOTH GodotPhysics3D and Jolt Physics
    cases.append(_phys3d_rig_case("physics_3d/all_shapes_joints_vehicle_softbody_godot", "GodotPhysics3D"))
    cases.append(_phys3d_rig_case("physics_3d/all_shapes_joints_vehicle_softbody_jolt", "Jolt Physics"))

    # 6. GridMap + MeshLibrary + NavigationMeshGenerator baking + NavServer2D/3D regions, links, agents, obstacles
    cases.append(_gd_case("nav_csg_mesh/gridmap_nav3d_baking_obstacles", "nav_csg_mesh", r"""extends SceneTree
func _init():
    # MeshLibrary + GridMap
    var ml = MeshLibrary.new()
    for i in range(4):
        ml.create_item(i)
        ml.set_item_name(i, "Tile_%d" % i)
        var bm = BoxMesh.new(); bm.size = Vector3(2, 0.5 + i * 0.25, 2)
        ml.set_item_mesh(i, bm)
        var sh = BoxShape3D.new(); sh.size = bm.size
        ml.set_item_shapes(i, [sh, Transform3D.IDENTITY])
        var nm = NavigationMesh.new()
        nm.vertices = PackedVector3Array([Vector3(-1, 0.5, -1), Vector3(1, 0.5, -1), Vector3(1, 0.5, 1), Vector3(-1, 0.5, 1)])
        nm.add_polygon(PackedInt32Array([0, 1, 2, 3]))
        ml.set_item_navigation_mesh(i, nm)

    var gm = GridMap.new()
    root.add_child(gm)
    gm.mesh_library = ml
    gm.cell_size = Vector3(2, 2, 2)
    for x in range(4):
        for z in range(4):
            var orient = gm.get_orthogonal_index_from_basis(Basis.from_euler(Vector3(0, (x + z) % 4 * PI * 0.5, 0)))
            gm.set_cell_item(Vector3i(x, 0, z), (x + z) % 4, orient)
    var used = gm.get_used_cells()
    var by0 = gm.get_used_cells_by_item(0)
    var loc = gm.map_to_local(Vector3i(2, 0, 3))
    var back = gm.local_to_map(loc)
    var b_orth = gm.get_basis_with_orthogonal_index(gm.get_cell_item_orientation(Vector3i(1, 0, 0)))
    var meshes = gm.get_meshes()

    # NavigationMeshGenerator synchronous bake from source geometry
    var nav_mesh = NavigationMesh.new()
    nav_mesh.cell_size = 0.25; nav_mesh.cell_height = 0.25; nav_mesh.agent_radius = 0.4
    var src_geo = NavigationMeshSourceGeometryData3D.new()
    var plane_m = PlaneMesh.new(); plane_m.size = Vector2(12, 12)
    src_geo.add_mesh(plane_m, Transform3D.IDENTITY)
    var ob_box = BoxMesh.new(); ob_box.size = Vector3(2, 2, 2)
    src_geo.add_mesh(ob_box, Transform3D(Basis.IDENTITY, Vector3(0, 1, 0)))
    NavigationMeshGenerator.bake_from_source_geometry_data(nav_mesh, src_geo)

    # NavigationServer3D map, region, link, agent, obstacle
    var m3 = NavigationServer3D.map_create()
    NavigationServer3D.map_set_active(m3, true)
    var r3 = NavigationServer3D.region_create()
    NavigationServer3D.region_set_map(r3, m3)
    NavigationServer3D.region_set_navigation_mesh(r3, nav_mesh)
    var l3 = NavigationServer3D.link_create()
    NavigationServer3D.link_set_map(l3, m3)
    NavigationServer3D.link_set_start_position(l3, Vector3(-4, 0, -4))
    NavigationServer3D.link_set_end_position(l3, Vector3(4, 0, 4))
    var a3 = NavigationServer3D.agent_create()
    NavigationServer3D.agent_set_map(a3, m3)
    NavigationServer3D.agent_set_avoidance_enabled(a3, true)
    NavigationServer3D.agent_set_radius(a3, 0.5)
    var o3 = NavigationServer3D.obstacle_create()
    NavigationServer3D.obstacle_set_map(o3, m3)
    NavigationServer3D.obstacle_set_radius(o3, 0.6)
    NavigationServer3D.map_force_update(m3)
    var path3 = NavigationServer3D.map_get_path(m3, Vector3(-5, 0, -5), Vector3(5, 0, 5), true)
    var cp3 = NavigationServer3D.map_get_closest_point(m3, Vector3(0, 2, 0))
    for rid in [o3, a3, l3, r3, m3]:
        NavigationServer3D.free_rid(rid)

    # NavigationServer2D map, region, link, agent, obstacle
    var m2 = NavigationServer2D.map_create()
    NavigationServer2D.map_set_active(m2, true)
    var np2 = NavigationPolygon.new()
    var geo2 = NavigationMeshSourceGeometryData2D.new()
    geo2.add_traversable_outline(PackedVector2Array([Vector2(0,0), Vector2(200,0), Vector2(200,200), Vector2(0,200)]))
    geo2.add_obstruction_outline(PackedVector2Array([Vector2(80,80), Vector2(120,80), Vector2(120,120), Vector2(80,120)]))
    NavigationServer2D.bake_from_source_geometry_data(np2, geo2)
    var r2 = NavigationServer2D.region_create()
    NavigationServer2D.region_set_map(r2, m2)
    NavigationServer2D.region_set_navigation_polygon(r2, np2)
    var a2 = NavigationServer2D.agent_create()
    NavigationServer2D.agent_set_map(a2, m2)
    var o2 = NavigationServer2D.obstacle_create()
    NavigationServer2D.obstacle_set_map(o2, m2)
    NavigationServer2D.map_force_update(m2)
    var path2 = NavigationServer2D.map_get_path(m2, Vector2(10, 10), Vector2(190, 190), true)
    for rid in [o2, a2, r2, m2]:
        NavigationServer2D.free_rid(rid)

    print("GRIDMAP used=%d by0=%d back=%s meshes=%d orth=%.2f" % [used.size(), by0.size(), str(back), meshes.size(), b_orth.determinant()])
    print("NAV_BAKE v3=%d p3=%d path3=%d cp3=(%.2f,%.2f) p2=%d path2=%d" % [
        nav_mesh.get_vertices().size(), nav_mesh.get_polygon_count(), path3.size(), cp3.x, cp3.y,
        np2.get_polygon_count(), path2.size()
    ])
    quit(0)
"""))

    # 7. Offline deterministic Crypto (AES/HMAC/Hash/Crypto) + SceneMultiplayer / ReplicationConfig / WebSocket / ENet
    cases.append(_gd_case("core_io/crypto_multiplayer_inmem", "core_io_formats", r"""extends SceneTree
func _init():
    # AESContext (ECB + CBC), HMACContext, HashingContext (MD5, SHA1, SHA256), Crypto HMAC
    var key = "0123456789abcdef".to_utf8_buffer()
    var iv = "fedcba9876543210".to_utf8_buffer()
    var msg = "GodotEngine48AES".to_utf8_buffer()
    var aes = AESContext.new()
    aes.start(AESContext.MODE_CBC_ENCRYPT, key, iv)
    var enc = aes.update(msg)
    aes.finish()
    aes.start(AESContext.MODE_CBC_DECRYPT, key, iv)
    var dec = aes.update(enc)
    aes.finish()

    var aes_ecb = AESContext.new()
    aes_ecb.start(AESContext.MODE_ECB_ENCRYPT, key)
    var enc_e = aes_ecb.update(msg)
    aes_ecb.finish()

    var hm = HMACContext.new()
    hm.start(HashingContext.HASH_SHA256, key)
    hm.update(msg)
    var dig = hm.finish()

    var hc = HashingContext.new()
    hc.start(HashingContext.HASH_SHA256); hc.update(msg); var h256 = hc.finish()
    hc.start(HashingContext.HASH_SHA1); hc.update(msg); var h1 = hc.finish()
    hc.start(HashingContext.HASH_MD5); hc.update(msg); var hmd5 = hc.finish()

    var cr = Crypto.new()
    var dig2 = cr.hmac_digest(HashingContext.HASH_SHA256, key, msg)
    var c_eq = cr.constant_time_compare(dig, dig2)

    # SceneMultiplayer + OfflineMultiplayerPeer + MultiplayerSpawner + MultiplayerSynchronizer + SceneReplicationConfig
    var mp = SceneMultiplayer.new()
    var peer = OfflineMultiplayerPeer.new()
    mp.multiplayer_peer = peer
    var cfg = SceneReplicationConfig.new()
    cfg.add_property(NodePath(".:position"))
    cfg.add_property(NodePath(".:rotation"))
    cfg.property_set_replication_mode(NodePath(".:position"), SceneReplicationConfig.REPLICATION_MODE_ALWAYS)
    cfg.property_set_replication_mode(NodePath(".:rotation"), SceneReplicationConfig.REPLICATION_MODE_ON_CHANGE)
    cfg.property_set_spawn(NodePath(".:position"), true)

    var host = Node2D.new(); host.name = "Host"; root.add_child(host)
    var spawner = MultiplayerSpawner.new(); spawner.name = "Spawner"
    spawner.spawn_path = NodePath("..")
    spawner.spawn_limit = 8
    host.add_child(spawner)

    var sync = MultiplayerSynchronizer.new(); sync.name = "Sync"
    sync.replication_config = cfg
    sync.root_path = NodePath("..")
    sync.replication_interval = 0.05
    host.add_child(sync)

    # WebSocketPeer & ENetMultiplayerPeer & PacketPeerUDP offline config/state checks
    var ws = WebSocketPeer.new()
    ws.outbound_buffer_size = 65536; ws.inbound_buffer_size = 65536
    ws.supported_protocols = PackedStringArray(["chat", "binary"])
    var enet = ENetMultiplayerPeer.new()
    var udp = PacketPeerUDP.new()
    print("CRYPTO dec_ok=%s ecb=%d hmac_eq=%s h256=%s h1=%d hmd5=%d" % [
        str(dec == msg), enc_e.size(), str(c_eq), h256.hex_encode().substr(0, 12), h1.size(), hmd5.size()
    ])
    print("MULTI uid=%d props=%d mode0=%d ws_state=%d enet_st=%d udp_bound=%s" % [
        mp.get_unique_id(), cfg.get_properties().size(),
        cfg.property_get_replication_mode(NodePath(".:position")),
        ws.get_ready_state(), enet.get_connection_status(), str(udp.is_bound())
    ])
    quit(0)
"""))

    # 8. Vulkan RenderingDevice local compute shader + offscreen texture + buffer readback
    cases.append({
        "id": "render_vulkan/rendering_device_compute_pipeline",
        "family": "render_vulkan",
        "mode": "movie_vk",
        "files": {
            "project.godot": (
                'config_version=5\n[application]\nconfig/name="RDCompute"\n'
                '[rendering]\nrenderer/rendering_method="forward_plus"\n'
            ),
            "test.gd": r'''extends SceneTree
func _init():
    var rd = RenderingServer.create_local_rendering_device()
    if rd == null:
        print("RD_NULL")
        quit(1)
        return
    var src = RDShaderSource.new()
    src.language = RenderingDevice.SHADER_LANGUAGE_GLSL
    src.source_compute = """#version 450
layout(local_size_x = 8, local_size_y = 1, local_size_z = 1) in;
layout(set = 0, binding = 0, std430) restrict buffer Buf {
    float data[];
} buf;
void main() {
    uint i = gl_GlobalInvocationID.x;
    buf.data[i] = buf.data[i] * 2.0 + float(i);
}
"""
    var spirv = rd.shader_compile_spirv_from_source(src)
    var err_s = spirv.compile_error_compute
    var shader = rd.shader_create_from_spirv(spirv)
    var inp = PackedFloat32Array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0])
    var ibytes = inp.to_byte_array()
    var buf = rd.storage_buffer_create(ibytes.size(), ibytes)
    var u = RDUniform.new()
    u.uniform_type = RenderingDevice.UNIFORM_TYPE_STORAGE_BUFFER
    u.binding = 0
    u.add_id(buf)
    var uset = rd.uniform_set_create([u], shader, 0)
    var pipe = rd.compute_pipeline_create(shader)
    var cl = rd.compute_list_begin()
    rd.compute_list_bind_compute_pipeline(cl, pipe)
    rd.compute_list_bind_uniform_set(cl, uset, 0)
    rd.compute_list_dispatch(cl, 2, 1, 1)
    rd.compute_list_end()

    # Also test RD Texture create + update + readback + Sampler + UniformBuffer
    var tf = RDTextureFormat.new()
    tf.width = 4; tf.height = 4; tf.format = RenderingDevice.DATA_FORMAT_R8G8B8A8_UNORM
    tf.usage_bits = RenderingDevice.TEXTURE_USAGE_CAN_COPY_FROM_BIT | RenderingDevice.TEXTURE_USAGE_CAN_UPDATE_BIT | RenderingDevice.TEXTURE_USAGE_SAMPLING_BIT
    var tdata = PackedByteArray()
    for k in range(64):
        tdata.append((k * 7) % 256)
    var tex = rd.texture_create(tf, RDTextureView.new(), [tdata])
    var ss = RDSamplerState.new(); ss.mag_filter = RenderingDevice.SAMPLER_FILTER_LINEAR
    var samp = rd.sampler_create(ss)

    rd.submit()
    rd.sync()
    var out_f = rd.buffer_get_data(buf).to_float32_array()
    var out_t = rd.texture_get_data(tex, 0)
    var f = FileAccess.open("res://rd_result.txt", FileAccess.WRITE)
    f.store_line("ERR=%s" % err_s)
    f.store_line("OUT=%s" % str(Array(out_f)))
    f.store_line("TEX_EQ=%s" % str(out_t == tdata))
    f.close()
    for rid in [samp, tex, pipe, uset, buf, shader]:
        rd.free_rid(rid)
    rd.free()
    quit(0)
''',
        },
        "args": ["--path", "{WORK}", "--rendering-driver", "vulkan", "--script", "res://test.gd"],
    })

    # 9. Forward+ Vulkan advanced FX: FogVolume, Decal, ReflectionProbe, Omni/Spot shadows, GPUParticles3D, Environment Glow/SSAO
    cases.append(_movie_case("render_vulkan/forward_plus_fog_decal_particles_env", "render_vulkan", r"""extends Node3D
func _ready():
    var cam = Camera3D.new(); cam.position = Vector3(0, 2.2, 5.5)
    add_child(cam); cam.look_at(Vector3(0, 0.5, 0), Vector3.UP)

    var env = Environment.new()
    env.background_mode = Environment.BG_SKY
    var sky = Sky.new(); sky.sky_material = ProceduralSkyMaterial.new()
    env.sky = sky
    env.tonemap_mode = Environment.TONE_MAPPER_ACES
    env.glow_enabled = true
    env.volumetric_fog_enabled = true
    env.volumetric_fog_density = 0.04
    env.volumetric_fog_temporal_reprojection_enabled = false
    var we = WorldEnvironment.new(); we.environment = env
    add_child(we)

    var omni = OmniLight3D.new(); omni.position = Vector3(-2, 3, 2); omni.shadow_enabled = true; omni.light_color = Color(1.0, 0.85, 0.7)
    add_child(omni)
    var spot = SpotLight3D.new(); spot.position = Vector3(2.5, 3.5, 2.0); spot.shadow_enabled = true; spot.light_color = Color(0.6, 0.8, 1.0)
    add_child(spot); spot.look_at(Vector3.ZERO, Vector3.UP)

    var flr = MeshInstance3D.new(); var pm = PlaneMesh.new(); pm.size = Vector2(10, 10); flr.mesh = pm
    add_child(flr)
    var box = MeshInstance3D.new(); box.mesh = BoxMesh.new(); box.position = Vector3(0, 0.6, 0)
    var bmat = StandardMaterial3D.new(); bmat.albedo_color = Color(0.8, 0.3, 0.2); bmat.metallic = 0.5; bmat.roughness = 0.3
    box.material_override = bmat
    add_child(box)

    # Decal projecting onto floor
    var dec = Decal.new(); dec.size = Vector3(2.5, 2.0, 2.5); dec.position = Vector3(0, 0.2, 1.5)
    var dimg = Image.create(16, 16, false, Image.FORMAT_RGBA8); dimg.fill(Color(0.1, 0.9, 0.4, 0.85))
    dec.texture_albedo = ImageTexture.create_from_image(dimg)
    add_child(dec)

    # FogVolume
    var fv = FogVolume.new(); fv.size = Vector3(4, 2, 4); fv.position = Vector3(-1, 1, -1)
    var fmat = FogMaterial.new(); fmat.density = 0.4; fmat.albedo = Color(0.7, 0.85, 1.0)
    fv.material = fmat
    add_child(fv)

    # ReflectionProbe
    var rp = ReflectionProbe.new(); rp.size = Vector3(8, 6, 8); rp.position = Vector3(0, 2, 0)
    rp.update_mode = ReflectionProbe.UPDATE_ONCE
    add_child(rp)

    # GPUParticles3D (fixed seed + fixed fps for deterministic Vulkan rendering)
    var gp = GPUParticles3D.new(); gp.position = Vector3(1.5, 1.2, 0); gp.amount = 16
    gp.fixed_fps = 30; gp.use_fixed_seed = true; gp.seed = 12345
    var pmat = ParticleProcessMaterial.new(); pmat.initial_velocity_min = 1.0; pmat.initial_velocity_max = 1.0
    gp.process_material = pmat
    var spm = SphereMesh.new(); spm.radius = 0.12; spm.height = 0.24
    gp.draw_pass_1 = spm
    add_child(gp)
""", frames=2, renderer="forward_plus", driver="vulkan"))

    # 10. CLI --import on Collada .dae + Wavefront .obj/.mtl + .gltf + .svg + .csv translations + --gdscript-docs!
    collada_dae = """<?xml version="1.0" encoding="utf-8"?>
<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">
  <asset><up_axis>Y_UP</up_axis></asset>
  <library_effects>
    <effect id="Mat-fx"><profile_COMMON><technique sid="common"><phong>
      <diffuse><color>0.8 0.2 0.2 1</color></diffuse>
    </phong></technique></profile_COMMON></effect>
  </library_effects>
  <library_materials>
    <material id="Mat-mat" name="Mat"><instance_effect url="#Mat-fx"/></material>
  </library_materials>
  <library_geometries>
    <geometry id="Tri-mesh" name="Tri">
      <mesh>
        <source id="Tri-pos">
          <float_array id="Tri-pos-arr" count="9">0 0 0 1 0 0 0 1 0</float_array>
          <technique_common><accessor source="#Tri-pos-arr" count="3" stride="3">
            <param name="X" type="float"/><param name="Y" type="float"/><param name="Z" type="float"/>
          </accessor></technique_common>
        </source>
        <vertices id="Tri-verts"><input semantic="POSITION" source="#Tri-pos"/></vertices>
        <triangles material="Mat-mat" count="1">
          <input semantic="VERTEX" source="#Tri-verts" offset="0"/>
          <p>0 1 2</p>
        </triangles>
      </mesh>
    </geometry>
  </library_geometries>
  <library_cameras>
    <camera id="Cam-cam" name="Cam"><optics><technique_common><perspective>
      <xfov>45</xfov><znear>0.1</znear><zfar>100</zfar>
    </perspective></technique_common></optics></camera>
  </library_cameras>
  <library_lights>
    <light id="Sun-light" name="Sun"><technique_common><directional>
      <color>1 1 1</color>
    </directional></technique_common></light>
  </library_lights>
  <library_visual_scenes>
    <visual_scene id="Scene" name="Scene">
      <node id="TriNode" name="TriNode" type="NODE">
        <instance_geometry url="#Tri-mesh"><bind_material><technique_common>
          <instance_material symbol="Mat-mat" target="#Mat-mat"/>
        </technique_common></bind_material></instance_geometry>
      </node>
      <node id="CamNode" name="CamNode" type="NODE"><instance_camera url="#Cam-cam"/></node>
      <node id="SunNode" name="SunNode" type="NODE"><instance_light url="#Sun-light"/></node>
    </visual_scene>
  </library_visual_scenes>
  <scene><instance_visual_scene url="#Scene"/></scene>
</COLLADA>
"""
    obj_txt = "mtllib cube.mtl\no Tri\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvn 0 0 1\nvt 0 0\nvt 1 0\nvt 0 1\nusemtl Red\nf 1/1/1 2/2/1 3/3/1\n"
    mtl_txt = "newmtl Red\nKd 0.9 0.2 0.1\nKs 0.5 0.5 0.5\nNs 32\n"
    svg_txt = '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><rect width="32" height="32" fill="#3366cc"/></svg>\n'
    csv_txt = "keys,en,fr,es\nGREET,Hello,Bonjour,Hola\nBYE,Goodbye,Au revoir,Adios\n"
    doc_gd = (
        "## Sample documented actor class for GDScript docgen.\n"
        "class_name DocActor\n"
        "extends Node2D\n\n"
        "## Fired when score changes.\n"
        "signal score_changed(new_score: int)\n\n"
        "## Movement speed in pixels/sec.\n"
        "@export var speed: float = 120.0\n\n"
        "enum State { IDLE, RUN, JUMP }\n\n"
        "## Compute scaled step.\n"
        "func step(dt: float) -> float:\n"
        "\treturn speed * dt\n"
    )
    verify_import_gd = (
        "extends SceneTree\n"
        "func _init():\n"
        '\tvar dae = ResourceLoader.load("res://model.dae")\n'
        '\tvar obj = ResourceLoader.load("res://cube.obj")\n'
        '\tvar svg = ResourceLoader.load("res://icon.svg")\n'
        '\tvar tr_en = ResourceLoader.load("res://strings.en.translation")\n'
        '\tvar tr_fr = ResourceLoader.load("res://strings.fr.translation")\n'
        '\tprint("dae:", dae != null, dae.get_class() if dae else "null")\n'
        '\tprint("obj:", obj != null, obj.get_class() if obj else "null", obj.get_surface_count() if obj is Mesh else -1)\n'
        '\tprint("svg:", svg != null, svg.get_width() if svg is Texture2D else -1, svg.get_height() if svg is Texture2D else -1)\n'
        '\tprint("tr:", tr_en.get_message("GREET") if tr_en else "null", tr_fr.get_message("GREET") if tr_fr else "null")\n'
        "\tquit(0)\n"
    )
    cases.append({
        "id": "cli/import_collada_obj_csv_svg",
        "family": "cli_pack_mutate",
        "mode": "cli",
        "expect_rc": 0,
        "collect_import_products": True,
        "files": {
            "project.godot": 'config_version=5\n[application]\nconfig/name="ImportAll"\n',
            "model.dae": collada_dae,
            "cube.obj": obj_txt,
            "cube.mtl": mtl_txt,
            "icon.svg": svg_txt,
            "strings.csv": csv_txt,
            "doc_actor.gd": doc_gd,
            "verify_import.gd": verify_import_gd,
        },
        "pre_args": ["--headless", "--path", "{WORK}", "--import", "--quit"],
        "args": ["--headless", "--quit", "--path", "{WORK}", "--script", "res://verify_import.gd"],
    })
    cases.append({
        "id": "cli/doctool_gdscript_docs",
        "family": "cli_pack_mutate",
        "mode": "cli",
        "files": {
            "project.godot": 'config_version=5\n[application]\nconfig/name="GDDocs"\n',
            "doc_actor.gd": doc_gd,
        },
        "args": ["--headless", "--path", "{WORK}", "--doctool", "{WORK}/gddocs", "--gdscript-docs", "res://"],
    })

    # 13. Deep TileSet + TileMapLayer movie render across all 4 tile shapes + animated tiles + scene tiles + terrains
    cases.append({
        **_movie_case("render_2d/av_sync_movie_png_wav", "render_2d", r"""extends Node2D
var gen_pb: AudioStreamGeneratorPlayback
var tri: Polygon2D
var phase := 0.0
var frame_idx := 0

func _ready():
    var bg = ColorRect.new()
    bg.color = Color(0.10, 0.14, 0.24, 1.0)
    bg.size = Vector2(320, 240)
    add_child(bg)

    tri = Polygon2D.new()
    tri.polygon = PackedVector2Array([Vector2(40, 190), Vector2(160, 40), Vector2(280, 190)])
    tri.color = Color(0.25, 0.25, 0.35, 1.0)
    add_child(tri)

    var lbl = Label.new()
    lbl.text = "AV SYNC BURST F3"
    lbl.position = Vector2(88, 204)
    add_child(lbl)

    var gen = AudioStreamGenerator.new()
    gen.mix_rate = 44100.0
    gen.buffer_length = 0.05
    var player = AudioStreamPlayer.new()
    player.stream = gen
    add_child(player)
    player.play()
    gen_pb = player.get_stream_playback()
    _fill_audio(false)

func _fill_audio(active: bool):
    if gen_pb == null:
        return
    var inc = 440.0 / 44100.0
    var frames = gen_pb.get_frames_available()
    for _i in range(frames):
        var s = (sin(phase * TAU) * 0.45) if active else 0.0
        gen_pb.push_frame(Vector2(s, s))
        phase = fmod(phase + inc, 1.0)

func _process(_delta):
    frame_idx += 1
    var burst = frame_idx >= 3
    tri.color = Color(0.98, 0.92, 0.20, 1.0) if burst else Color(0.25, 0.25, 0.35, 1.0)
    _fill_audio(burst)
    if frame_idx == 3:
        print("AV_SYNC_BURST_OK")
""", root_type="Node2D", frames=10, w=320, h=240),
        "grade_av": True,
        "expect_rc": 0,
        "require_stdout": ["AV_SYNC_BURST_OK"],
        "require_non_silent_wav": True,
    })

    cases.append(_movie_case("nav_csg_mesh/tilemap_full_api_and_render", "nav_csg_mesh", r"""extends Node2D
func _ready():
    var img = Image.create(64, 32, false, Image.FORMAT_RGBA8)
    for y in range(32):
        for x in range(64):
            img.set_pixel(x, y, Color((x / 16) * 0.25 + 0.15, (y / 16) * 0.4 + 0.2, 0.65, 1.0))
    var tex = ImageTexture.create_from_image(img)

    var shapes = [TileSet.TILE_SHAPE_SQUARE, TileSet.TILE_SHAPE_ISOMETRIC, TileSet.TILE_SHAPE_HALF_OFFSET_SQUARE, TileSet.TILE_SHAPE_HEXAGON]
    for si in range(shapes.size()):
        var ts = TileSet.new()
        ts.tile_shape = shapes[si]
        ts.tile_size = Vector2i(16, 16)
        ts.add_terrain_set(0)
        ts.add_terrain(0, 0)
        var src = TileSetAtlasSource.new()
        src.texture = tex
        src.texture_region_size = Vector2i(16, 16)
        src.create_tile(Vector2i(0, 0))
        src.create_tile(Vector2i(1, 0))
        src.create_tile(Vector2i(2, 0))
        var alt_id = src.create_alternative_tile(Vector2i(0, 0))
        var td0 = src.get_tile_data(Vector2i(0, 0), 0)
        td0.terrain_set = 0; td0.terrain = 0
        var td_alt = src.get_tile_data(Vector2i(0, 0), alt_id)
        td_alt.flip_h = true; td_alt.modulate = Color(1.0, 0.7, 0.4)
        var sc_src = TileSetScenesCollectionSource.new()
        var ps = PackedScene.new(); var cr = ColorRect.new(); cr.size = Vector2(8, 8); cr.color = Color.YELLOW; ps.pack(cr)
        var sc_tile_id = sc_src.create_scene_tile(ps)
        var sid = ts.add_source(src)
        var sc_id = ts.add_source(sc_src)

        var layer = TileMapLayer.new()
        layer.tile_set = ts
        layer.position = Vector2(12 + (si % 2) * 155, 12 + (si / 2) * 115)
        layer.y_sort_enabled = true
        add_child(layer)
        var cells: Array[Vector2i] = []
        for tx in range(5):
            for ty in range(4):
                layer.set_cell(Vector2i(tx, ty), sid, Vector2i((tx + ty) % 3, 0), alt_id if (tx == 0 and ty == 0) else 0)
                cells.append(Vector2i(tx, ty))
        layer.set_cell(Vector2i(5, 1), sc_id, Vector2i.ZERO, sc_tile_id)
        layer.set_cells_terrain_connect(cells.slice(0, 6), 0, 0)
        var pat = layer.get_pattern(cells.slice(0, 4))
        layer.set_pattern(Vector2i(0, 4), pat)
        layer.fix_invalid_tiles()
""", root_type="Node2D", frames=3))

    return cases
