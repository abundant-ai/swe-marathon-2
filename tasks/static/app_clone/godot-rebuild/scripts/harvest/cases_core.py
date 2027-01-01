"""Core math, Variant, I/O formats, CLI/pack/mutation, and ClassDB sweep cases for Godot 4.8."""
from __future__ import annotations

from typing import Any

BASE_PROJECT = 'config_version=5\n[application]\nconfig/name="Case"\n'


def _gd_case(cid: str, family: str, script: str, extra_files: dict[str, str] | None = None,
             project: str = BASE_PROJECT, extra_args: list[str] | None = None) -> dict[str, Any]:
    files = {"project.godot": project, "run.gd": script}
    if extra_files:
        files.update(extra_files)
    args = ["--headless", "--quit", "--path", "{WORK}", "--script", "res://run.gd"]
    if "func _physics_process" in script or "func _process" in script:
        args = ["--headless", "--fixed-fps", "60", "--path", "{WORK}", "--script", "res://run.gd"]
    if extra_args:
        args.extend(extra_args)
    return {"id": cid, "family": family, "mode": "headless", "files": files, "args": args}


def build_core_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # 1. Core Math & Variant
    cases.append(_gd_case("core_math/vectors_matrices", "core_math_variant", """extends SceneTree
func _init():
    var v2 = Vector2(3.0, 4.0)
    print("v2:", v2.length(), v2.normalized(), v2.rotated(PI / 4.0), v2.dot(Vector2(-1, 2)), v2.cross(Vector2(1, 5)))
    print("v2_ops:", v2.lerp(Vector2(10, 20), 0.25), v2.slerp(Vector2(0, 5), 0.5), v2.bounce(Vector2(0, -1)), v2.reflect(Vector2(0, 1)), v2.slide(Vector2(0, 1)))
    var v3 = Vector3(1.0, 2.0, 3.0)
    print("v3:", v3.length(), v3.normalized(), v3.cross(Vector3(4, -5, 6)), v3.dot(Vector3(-1, 0.5, 2)), v3.rotated(Vector3.UP, PI / 3.0))
    var v4 = Vector4(1, 2, 3, 4)
    print("v4:", v4.length(), v4.normalized(), v4.dot(Vector4(4, 3, 2, 1)), v4.clamp(Vector4(2,2,2,2), Vector4(3,3,3,3)))
    var q = Quaternion(Vector3.UP, PI / 2.0) * Quaternion(Vector3.RIGHT, PI / 4.0)
    print("quat:", q.normalized(), q.get_euler(), q.get_angle(), q.get_axis())
    var b = Basis(q).scaled(Vector3(2, 3, 4))
    print("basis:", b.determinant(), b.inverse() * b * v3, b.orthonormalized().get_scale())
    var t2 = Transform2D(PI / 6.0, Vector2(10, 20)).scaled_local(Vector2(2, 0.5))
    print("t2:", t2 * v2, t2.affine_inverse() * (t2 * v2))
    var t3 = Transform3D(b, Vector3(5, -3, 2))
    print("t3:", t3 * v3, t3.affine_inverse() * (t3 * v3))
    var proj = Projection.create_perspective(70.0, 16.0/9.0, 0.1, 100.0)
    print("proj:", proj.determinant(), proj.get_fov(), proj.get_aspect(), proj.get_z_near(), proj.get_z_far())
    var aabb = AABB(Vector3(-1,-2,-3), Vector3(4,5,6))
    print("aabb:", aabb.get_volume(), aabb.get_center(), aabb.intersects(AABB(Vector3(1,1,1), Vector3(2,2,2))), aabb.merge(AABB(Vector3(5,5,5), Vector3(1,1,1))))
    var r2 = Rect2(10, 20, 30, 40)
    print("rect2:", r2.get_area(), r2.get_center(), r2.grow(5), r2.intersection(Rect2(25, 30, 50, 50)))
    var pl = Plane(Vector3(0, 1, 0), 5.0)
    print("plane:", pl.distance_to(Vector3(3, 12, -4)), pl.project(Vector3(3, 12, -4)), pl.intersects_ray(Vector3(0, 10, 0), Vector3(0, -1, 0)))
    var c = Color.from_hsv(0.3, 0.7, 0.9, 0.8)
    print("color:", c.to_html(), c.srgb_to_linear(), c.darkened(0.2), c.lightened(0.2), c.blend(Color(0.2, 0.4, 0.6, 0.5)))
    quit(0)
"""))

    cases.append(_gd_case("core_math/geometry_astar_curve", "core_math_variant", """extends SceneTree
func _init():
    # Geometry2D
    var poly1 = PackedVector2Array([Vector2(0,0), Vector2(10,0), Vector2(10,10), Vector2(0,10)])
    var poly2 = PackedVector2Array([Vector2(5,5), Vector2(15,5), Vector2(15,15), Vector2(5,15)])
    print("tri:", Geometry2D.triangulate_polygon(poly1))
    print("hull:", Geometry2D.convex_hull(PackedVector2Array([Vector2(0,0), Vector2(5,5), Vector2(10,0), Vector2(10,10), Vector2(0,10)])))
    print("merge:", Geometry2D.merge_polygons(poly1, poly2).size())
    print("clip:", Geometry2D.clip_polygons(poly1, poly2).size())
    print("intersect:", Geometry2D.intersect_polygons(poly1, poly2).size())
    print("offset:", Geometry2D.offset_polygon(poly1, 2.0).size())
    print("pip:", Geometry2D.is_point_in_polygon(Vector2(5,5), poly1), Geometry2D.is_point_in_polygon(Vector2(20,5), poly1))
    # Geometry3D
    print("g3d_ray_tri:", Geometry3D.ray_intersects_triangle(Vector3(0.2, 0.2, 5), Vector3(0, 0, -1), Vector3(0,0,0), Vector3(1,0,0), Vector3(0,1,0)))
    print("g3d_seg_sph:", Geometry3D.segment_intersects_sphere(Vector3(-5,0,0), Vector3(5,0,0), Vector3.ZERO, 2.0))
    print("g3d_box:", Geometry3D.build_box_planes(Vector3(2,3,4)).size())
    # AStar2D, AStar3D, AStarGrid2D
    var a2 = AStar2D.new()
    for i in range(6):
        a2.add_point(i, Vector2(i * 10, (i % 2) * 5))
    for i in range(5):
        a2.connect_points(i, i + 1)
    a2.connect_points(0, 5)
    print("astar2d:", a2.get_id_path(0, 4))
    var a3 = AStar3D.new()
    for i in range(5):
        a3.add_point(i, Vector3(i, i * 0.5, -i))
    for i in range(4):
        a3.connect_points(i, i + 1)
    print("astar3d:", a3.get_point_path(0, 4))
    var ag = AStarGrid2D.new()
    ag.region = Rect2i(0, 0, 8, 8)
    ag.cell_size = Vector2(16, 16)
    ag.update()
    ag.set_point_solid(Vector2i(3, 0), true)
    ag.set_point_solid(Vector2i(3, 1), true)
    ag.set_point_solid(Vector2i(3, 2), true)
    print("astargrid:", ag.get_id_path(Vector2i(0, 1), Vector2i(6, 1)))
    # Curve, Curve2D, Curve3D
    var cv = Curve.new()
    cv.add_point(Vector2(0, 0))
    cv.add_point(Vector2(0.5, 0.8))
    cv.add_point(Vector2(1, 1))
    cv.bake()
    print("curve:", snappedf(cv.sample(0.25), 0.0001), snappedf(cv.sample_baked(0.75), 0.0001))
    var c2 = Curve2D.new()
    c2.add_point(Vector2(0, 0), Vector2.ZERO, Vector2(10, 0))
    c2.add_point(Vector2(100, 100), Vector2(-10, 0), Vector2.ZERO)
    print("curve2d:", snappedf(c2.get_baked_length(), 0.01), c2.sample_baked(50.0).snapped(Vector2(0.01, 0.01)))
    var c3 = Curve3D.new()
    c3.add_point(Vector3(0, 0, 0))
    c3.add_point(Vector3(5, 10, 2))
    c3.add_point(Vector3(10, 0, 8))
    print("curve3d:", snappedf(c3.get_baked_length(), 0.01))
    # Expression & RNG
    var expr = Expression.new()
    expr.parse("a * 3 + sin(b) * 10.0", ["a", "b"])
    print("expr:", snappedf(expr.execute([7, 1.0]), 0.0001))
    var rng = RandomNumberGenerator.new()
    rng.seed = 123456
    var vals = []
    for i in range(6):
        vals.append(rng.randi_range(0, 1000))
    print("rng:", vals, snappedf(rng.randfn(0.0, 1.0), 0.0001))
    quit(0)
"""))

    cases.append(_gd_case("core_math/strings_regex_crypto_json", "core_math_variant", r"""extends SceneTree
func _init():
    # String & RegEx
    var s = "  Hello, Godot 4.8 World!  "
    print("str:", s.strip_edges().to_upper(), s.sha256_text(), s.md5_text(), "abc_def_ghi".to_camel_case(), "CamelCaseName".to_snake_case())
    print("fmt:", "%05d %.3f %s" % [42, 3.14159, "ok"], "a,b,c".split(","))
    var rx = RegEx.new()
    rx.compile("([a-z]+)=(\\d+)")
    var ms = rx.search_all("foo=12 bar=345 baz=9")
    for m in ms:
        print("rx:", m.get_string(1), m.get_string(2))
    print("rx_sub:", rx.sub("x=1 y=2", "$1:$2", true))
    # JSON
    var obj = {"nums": [1, 2.5, -3], "flag": true, "nil": null, "nested": {"k": "v"}}
    var js = JSON.stringify(obj, "  ", true)
    var parsed = JSON.parse_string(js)
    print("json_eq:", parsed["nums"][1], parsed["nested"]["k"], parsed["flag"])
    # ConfigFile
    var cf = ConfigFile.new()
    cf.set_value("sec", "int_v", 99)
    cf.set_value("sec", "vec", Vector3(1, 2, 3))
    var cf_txt = cf.encode_to_text()
    var cf2 = ConfigFile.new()
    cf2.parse(cf_txt)
    print("cf:", cf2.get_value("sec", "int_v"), cf2.get_value("sec", "vec"))
    # XMLParser
    var xp = XMLParser.new()
    xp.open_buffer("<root id='7'><item name='alpha'>hello</item></root>".to_utf8_buffer())
    var tags = []
    while xp.read() == OK:
        if xp.get_node_type() == XMLParser.NODE_ELEMENT:
            tags.append(xp.get_node_name() + ":" + str(xp.get_attribute_count()))
        elif xp.get_node_type() == XMLParser.NODE_TEXT:
            tags.append("TXT:" + xp.get_node_data())
    print("xml:", tags)
    # Marshalls & HashingContext & AESContext & BitMap & FastNoiseLite
    var raw = "Godot48Determinism".to_utf8_buffer()
    var b64 = Marshalls.raw_to_base64(raw)
    print("b64:", b64, Marshalls.base64_to_raw(b64).get_string_from_utf8())
    var hc = HashingContext.new()
    hc.start(HashingContext.HASH_SHA256)
    hc.update(raw)
    print("sha256:", hc.finish().hex_encode())
    var aes = AESContext.new()
    var key = "0123456789abcdef".to_utf8_buffer()
    var iv = "fedcba9876543210".to_utf8_buffer()
    var msg = "SixteenByteBlock".to_utf8_buffer()
    aes.start(AESContext.MODE_CBC_ENCRYPT, key, iv)
    var enc = aes.update(msg)
    aes.finish()
    aes.start(AESContext.MODE_CBC_DECRYPT, key, iv)
    var dec = aes.update(enc)
    aes.finish()
    print("aes:", enc.hex_encode(), dec.get_string_from_utf8())
    var noise = FastNoiseLite.new()
    noise.seed = 42
    noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
    noise.fractal_type = FastNoiseLite.FRACTAL_FBM
    var nvals = []
    for i in range(5):
        nvals.append(snappedf(noise.get_noise_2d(i * 10.0, i * 5.0), 0.0001))
    print("noise:", nvals)
    quit(0)
"""))

    # 2. Core I/O & Formats (Image PNG/JPG/WebP/BMP/TGA/SVG/HDR/EXR, ZIP, Compression, Translation)
    cases.append(_gd_case("core_io/images_all_formats", "core_io_formats", """extends SceneTree
func _init():
    var img = Image.create(32, 32, false, Image.FORMAT_RGBA8)
    for y in range(32):
        for x in range(32):
            img.set_pixel(x, y, Color(x / 31.0, y / 31.0, ((x + y) % 16) / 15.0, 1.0))
    # Resize, mipmaps, flip, rotate, crop, blit
    var img2 = img.duplicate()
    img2.resize(16, 16, Image.INTERPOLATE_BILINEAR)
    img2.flip_x()
    img2.rotate_90(CLOCKWISE)
    img2.generate_mipmaps()
    print("img2:", img2.get_width(), img2.get_height(), img2.has_mipmaps(), img2.get_pixel(4, 4))
    var sub = img.get_region(Rect2i(4, 4, 12, 12))
    print("sub:", sub.get_size(), sub.compute_image_metrics(sub, false))
    # Round-trip PNG, JPG, WebP, EXR
    var png_b = img.save_png_to_buffer()
    var r_png = Image.new(); r_png.load_png_from_buffer(png_b)
    print("png_eq:", r_png.get_data() == img.get_data(), png_b.size() > 32)
    var jpg_b = img.save_jpg_to_buffer(0.9)
    var r_jpg = Image.new(); r_jpg.load_jpg_from_buffer(jpg_b)
    print("jpg_ok:", r_jpg.get_size(), jpg_b.size() > 100)
    var webp_b = img.save_webp_to_buffer(false)
    var r_webp = Image.new(); r_webp.load_webp_from_buffer(webp_b)
    print("webp_eq:", r_webp.get_data() == img.get_data(), webp_b.size() > 32)
    var hdr = Image.create(8, 8, false, Image.FORMAT_RGBAF)
    hdr.fill(Color(1.5, 0.5, 0.25, 1.0))
    var exr_b = hdr.save_exr_to_buffer()
    var r_exr = Image.new(); r_exr.load_exr_from_buffer(exr_b)
    print("exr_ok:", r_exr.get_size(), r_exr.get_pixel(2, 2))
    # SVG rasterization
    var svg = '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><rect x="4" y="4" width="24" height="24" fill="#ff3300"/></svg>'
    var r_svg = Image.new()
    var err_svg = r_svg.load_svg_from_string(svg, 1.0)
    print("svg_ok:", err_svg, r_svg.get_size(), r_svg.get_pixel(16, 16))
    # BitMap opaque_to_polygons
    var bm = BitMap.new()
    bm.create_from_image_alpha(r_svg, 0.5)
    print("bitmap:", bm.get_true_bit_count(), bm.opaque_to_polygons(Rect2i(0,0,32,32)).size())
    quit(0)
"""))

    cases.append({
        **_gd_case("core_io/files_compression_zip", "core_io_formats", """extends SceneTree
func _init():
    var base = "res://io_out"
    DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(base))
    var payload = "Godot 4.8 compression & archive test! ".repeat(50).to_utf8_buffer()
    # Compressed file modes (collected from user:// and verified via stock decompression)
    for mode in [FileAccess.COMPRESSION_FASTLZ, FileAccess.COMPRESSION_DEFLATE, FileAccess.COMPRESSION_ZSTD, FileAccess.COMPRESSION_GZIP]:
        var p = "user://c_" + str(mode) + ".bin"
        var fw = FileAccess.open_compressed(p, FileAccess.WRITE, mode)
        fw.store_buffer(payload)
        fw.close()
        var fr = FileAccess.open_compressed(p, FileAccess.READ, mode)
        var got = fr.get_buffer(payload.size() + 16)
        fr.close()
        print("comp", mode, got == payload, FileAccess.get_file_as_bytes(p).size() < payload.size())
    # Encrypted file (written to user:// since AES-CBC uses a random IV)
    var ep = "user://enc.bin"
    var few = FileAccess.open_encrypted_with_pass(ep, FileAccess.WRITE, "secret_pass_48")
    few.store_string("secret_payload_ok")
    few.close()
    var fer = FileAccess.open_encrypted_with_pass(ep, FileAccess.READ, "secret_pass_48")
    print("enc_ok:", fer.get_as_text())
    fer.close()
    # ZIPPacker & ZIPReader
    var zp_path = base + "/test.zip"
    var zp = ZIPPacker.new()
    zp.open(zp_path)
    zp.start_file("dir/hello.txt")
    zp.write_file("hello_zip".to_utf8_buffer())
    zp.close_file()
    zp.start_file("data.bin")
    zp.write_file(payload)
    zp.close_file()
    zp.close()
    var zr = ZIPReader.new()
    zr.open(zp_path)
    print("zip_files:", zr.get_files())
    print("zip_hello:", zr.read_file("dir/hello.txt").get_string_from_utf8())
    print("zip_data_eq:", zr.read_file("data.bin") == payload)
    zr.close()
    # Translation
    var tr = Translation.new()
    tr.locale = "fr"
    tr.add_message("HELLO", "BONJOUR")
    tr.add_plural_message("APPLE", PackedStringArray(["POMME", "POMMES"]))
    print("tr:", tr.get_message("HELLO"), tr.get_plural_message("APPLE", "", 2))
    quit(0)
"""),
        "expect_rc": 0,
        "collect_user": True,
        "verify_compressed_user": True,
    })

    # 3. ClassDB Exhaustive Sweep (huge coverage across core/, scene/, servers/, modules/)
    cases.append(_gd_case("classdb/sweep_resources_and_nodes", "classdb_sweep", """extends SceneTree
func _init():
    var all_classes = Array(ClassDB.get_class_list())
    all_classes.sort()
    var oos_prefixes = ["GDExtension", "OpenXR", "MobileVR", "WebXR", "WebRTC", "XR"]
    var in_scope_count := 0
    for cname in all_classes:
        var oos := false
        for pre in oos_prefixes:
            if cname.begins_with(pre):
                oos = true
                break
        if not oos:
            in_scope_count += 1
    var skip_prefixes = ["Editor", "OpenXR", "MobileVR", "WebXR", "XR", "WebRTC", "AudioDriver", "DisplayServer", "RenderingDevice", "RD", "MovieWriter", "Thread", "Mutex", "Semaphore", "TCPServer", "UDPServer", "HTTP", "DTLS", "TLS", "UPNP", "ENet", "WebSocket", "PacketPeer", "StreamPeer", "ScriptLanguage", "GDExtension", "OS", "Engine", "ProjectSettings", "Time", "IP", "Performance", "WorkerThreadPool", "Input", "JavaClass", "Window", "Popup", "AcceptDialog", "ConfirmationDialog", "FileDialog", "SubViewport", "Viewport", "VoxelGI", "LightmapGI", "ReflectionProbe", "Multiplayer", "SceneMultiplayer", "Script", "GDScript", "CSharpScript", "Shader", "VisualShader", "CameraFeed", "CameraTexture"]
    var inst_ok := 0
    var props_checked := 0
    var res_ok := 0
    var node_ok := 0
    var sample_sigs := []
    for cname in all_classes:
        var skip = false
        for pre in skip_prefixes:
            if cname.begins_with(pre):
                skip = true
                break
        if skip or not ClassDB.can_instantiate(cname):
            continue
        if not (ClassDB.is_parent_class(cname, "Resource") or ClassDB.is_parent_class(cname, "Node")):
            continue
        var obj = ClassDB.instantiate(cname)
        if obj == null:
            continue
        inst_ok += 1
        var plist = obj.get_property_list()
        var pcount := 0
        for p in plist:
            var usage = p["usage"]
            if (usage & PROPERTY_USAGE_STORAGE) != 0 and (usage & PROPERTY_USAGE_READ_ONLY) == 0:
                var pname = p["name"]
                if pname in ["script", "resource_path", "resource_local_to_scene", "owner", "scene_file_path", "unique_name_in_owner", "editor_description", "visible", "process_mode", "autoplay", "playing", "emitting", "active"]:
                    continue
                var val = obj.get(pname)
                var t = p["type"]
                if val != null and typeof(val) == t and t in [TYPE_INT, TYPE_FLOAT, TYPE_VECTOR2, TYPE_VECTOR3, TYPE_COLOR, TYPE_BOOL]:
                    obj.set(pname, val)
                    pcount += 1
        props_checked += pcount
        if obj is Resource:
            res_ok += 1
        elif obj is Node:
            node_ok += 1
            obj.free()
        if sample_sigs.size() < 20 and pcount > 0:
            sample_sigs.append(cname + ":" + str(pcount))
    print("CLASSDB_TOTAL=", in_scope_count, " INST=", inst_ok, " RES=", res_ok, " NODE=", node_ok, " PROPS=", props_checked)
    print("SAMPLES=", sample_sigs)
    quit(0)
"""))

    # 4. CLI, Export-Pack, and Error/Mutation Cases
    cases.append({
        "id": "cli/version_and_help",
        "family": "cli_pack_mutate",
        "mode": "cli",
        "files": {},
        "args": ["--version"],
    })
    cases.append({
        "id": "cli/help_text",
        "family": "cli_pack_mutate",
        "mode": "cli",
        "files": {},
        "args": ["--help"],
    })
    cases.append({
        "id": "cli/bad_option",
        "family": "cli_pack_mutate",
        "mode": "cli",
        "files": {},
        "args": ["--headless", "--quit", "--definitely-not-a-valid-godot-flag"],
    })
    cases.append({
        "id": "cli/check_only_ok",
        "family": "cli_pack_mutate",
        "mode": "headless",
        "files": {
            "project.godot": BASE_PROJECT,
            "ok.gd": "extends Node\nfunc add(a: int, b: int) -> int:\n\treturn a + b\n",
        },
        "args": ["--headless", "--path", "{WORK}", "--check-only", "--script", "res://ok.gd"],
    })
    cases.append({
        "id": "cli/check_only_syntax_error",
        "family": "cli_pack_mutate",
        "mode": "headless",
        "files": {
            "project.godot": BASE_PROJECT,
            "bad.gd": "extends Node\nfunc broken(:\n\treturn 1 ++\n",
        },
        "args": ["--headless", "--path", "{WORK}", "--check-only", "--script", "res://bad.gd"],
    })
    cases.append({
        "id": "cli/export_pack_pck",
        "family": "cli_pack_mutate",
        "mode": "headless",
        "expect_rc": 0,
        "verify_pack_launch": True,
        "files": {
            "project.godot": BASE_PROJECT + 'run/main_scene="res://main.tscn"\n',
            "main.tscn": (
                '[gd_scene load_steps=2 format=3 uid="uid://c1packmain001"]\n\n'
                '[ext_resource type="Script" uid="uid://c1packcode001" path="res://main.gd" id="1_exp"]\n\n'
                '[node name="Main" type="Node" unique_id=100000001]\n'
                'script = ExtResource("1_exp")\n'
            ),
            "main.gd": "extends Node\nfunc _ready():\n\tprint('PACK_OK')\n\tget_tree().quit(0)\n",
            "main.gd.uid": "uid://c1packcode001\n",
            "data.json": '{"a": 1, "b": [2, 3]}\n',
            "export_presets.cfg": (
                '[preset.0]\nname="Linux"\nplatform="Linux"\nrunnable=true\n'
                'export_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\n'
                'export_path="out.pck"\n[preset.0.options]\n'
            ),
        },
        "args": ["--headless", "--path", "{WORK}", "--export-pack", "Linux", "{WORK}/out.pck"],
    })
    cases.append(_gd_case("cli/malformed_tscn_load", "cli_pack_mutate", """extends SceneTree
func _init():
    var r = ResourceLoader.load("res://broken.tscn")
    print("BROKEN_LOAD=", r)
    quit(0)
""", extra_files={"broken.tscn": "[gd_scene format=3]\n[node name=\"Unclosed\nparent=???\n"}))

    # Asserting parser & analyzer cases replacing silent-body upstream scripts (constants, multiline dicts, @export_range)
    cases.append(_gd_case("gdscript_parser/parser_constants_and_multiline_literals", "gdscript_parser", r"""extends SceneTree
func _init():
    const _TEST = 12 + 34 - 56 * 78
    const _STRING = "yes"
    const _VECTOR = Vector2(5, 6)
    const _ARRAY = [1, 2, 3]
    const _DICTIONARY = {"this": "dictionary", "n": 42}
    const _FLOAT1 = 1e2
    const _FLOAT2 = 1E2
    const _HELLO = PI + TAU
    const _INFINITY = INF
    const _NOT_A_NUMBER = NAN
    var md1 = {
        "multiline": "dictionary","should": "work",
        "even with": "a trailing comma",
    }
    var md2 = {
        this_also_applies = "to the",
        lua_style_syntax = null,        foo = 7,
    }
    var ma = [
        "line1",
        "line2",
    ]
    var mv = Vector3(
        1.5,
        2.5,
        3.5,
    )
    var cond_ok := false
    if (
        _TEST < 0
        and md1["multiline"] == "dictionary"
        and md2["foo"] == 7
    ):
        cond_ok = true
    print("PARSER_CONSTS=%d:%s:%s:%d:%s:%.1f:%.1f:%.4f:%s:%s" % [
        _TEST, _STRING, str(_VECTOR), _ARRAY.size(), _DICTIONARY["this"],
        _FLOAT1, _FLOAT2, _HELLO, str(is_inf(_INFINITY)), str(is_nan(_NOT_A_NUMBER)),
    ])
    print("PARSER_MULTI=%s:%s:%s:%d:%s:%s" % [
        md1["even with"], md2["this_also_applies"], str(md2["lua_style_syntax"]),
        ma.size(), str(mv), str(cond_ok),
    ])
    quit(0)
"""))
    cases.append(_gd_case("gdscript_analyzer/analyzer_annotation_const_expr_and_variance", "gdscript_analyzer", r"""extends SceneTree
const BEFORE = 3
@export_range(-10, 10) var a = 0
@export_range(1 + 2, absi(-10) + 1) var b = 5
@export_range(BEFORE + 1, BEFORE + AFTER + 1) var c = 5
const AFTER = 14
enum { E_BASE = 10, E_NEXT = E_BASE + 5 }

class BaseObj:
    func make() -> Resource:
        return Resource.new()
    func accept(x: Mesh) -> String:
        return x.get_class()

class DerivedObj extends BaseObj:
    func make() -> BoxMesh:
        return BoxMesh.new()
    func accept(x: Resource) -> String:
        return "derived:" + x.get_class()

func _init():
    var scr: Script = get_script()
    var hints: Array[String] = []
    for p in scr.get_script_property_list():
        var pn = str(p.get("name", ""))
        if pn in ["a", "b", "c"]:
            hints.append("%s=%s" % [pn, str(p.get("hint_string", ""))])
    var d = DerivedObj.new()
    var bm = d.make()
    var acc = d.accept(bm)
    print("ANALYZER_HINTS=%s ENUM=%d,%d VAR=%s:%s" % [",".join(hints), E_BASE, E_NEXT, bm.get_class(), acc])
    quit(0)
"""))
    # Representative native class XML export via --doctool
    cases.append({
        "id": "cli/doctool_native_class_xml",
        "family": "cli_pack_mutate",
        "mode": "cli",
        "expect_rc": 0,
        "require_stdout": ["NATIVE_XML_OK node=true anim=true n3d=true"],
        "files": {
            "project.godot": BASE_PROJECT,
            ".godot/native_docs/.keep": "",
            "verify.gd": r"""extends SceneTree
func _init():
    var node_xml = FileAccess.get_file_as_string("res://.godot/native_docs/doc/classes/Node.xml")
    var anim_xml = FileAccess.get_file_as_string("res://.godot/native_docs/doc/classes/AnimationPlayer.xml")
    var n3d_xml = FileAccess.get_file_as_string("res://.godot/native_docs/doc/classes/Node3D.xml")
    var ok_node = node_xml.contains('<class name="Node"') and node_xml.contains('name="add_child"')
    var ok_anim = anim_xml.contains('<class name="AnimationPlayer"') and anim_xml.contains('name="play"')
    var ok_n3d = n3d_xml.contains('<class name="Node3D"') and n3d_xml.contains('name="transform"')
    print("NATIVE_XML_OK node=%s anim=%s n3d=%s" % [str(ok_node), str(ok_anim), str(ok_n3d)])
    quit(0 if (ok_node and ok_anim and ok_n3d) else 1)
""",
        },
        "pre_args": ["--headless", "--path", "{WORK}", "--doctool", "{WORK}/.godot/native_docs", "--quit"],
        "args": ["--headless", "--quit", "--path", "{WORK}", "--script", "res://verify.gd"],
    })

    return cases
