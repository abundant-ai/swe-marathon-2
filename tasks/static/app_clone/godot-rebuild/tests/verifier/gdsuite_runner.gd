extends SceneTree

func _init():
	var args = OS.get_cmdline_user_args()
	if args.is_empty():
		quit(2)
		return
	var scr = load(args[0])
	if scr == null:
		print("LOAD_FAIL")
		quit(1)
		return
	var obj = scr.new()
	if obj == null:
		print("INST_FAIL")
		quit(1)
		return
	if obj.has_method("test"):
		obj.test()
	else:
		print("NO_TEST")
		quit(3)
		return
	var cmap: Dictionary = scr.get_script_constant_map()
	var sv = str(cmap.get("_V_SENTINEL", "none"))
	var ckeys = Array(cmap.keys())
	ckeys.sort()
	var parts: Array[String] = []
	for k in ckeys:
		if str(k) == "_V_SENTINEL":
			continue
		var val = cmap[k]
		parts.append("C:%s=%s" % [str(k), val.get_class() if val is Object else str(val)])
	var plist: Array = scr.get_script_property_list()
	for p in plist:
		parts.append(
			"P:%s:%s:%s:%s" % [
				str(p.get("name", "")),
				str(p.get("type", "")),
				str(p.get("hint", "")),
				str(p.get("hint_string", "")),
			]
		)
	var mlist: Array = scr.get_script_method_list()
	for m in mlist:
		var margs = m.get("args", [])
		parts.append("M:%s:%d" % [str(m.get("name", "")), margs.size() if margs is Array else 0])
	var hc = HashingContext.new()
	hc.start(HashingContext.HASH_SHA256)
	hc.update("\n".join(parts).to_utf8_buffer())
	print(
		"GDSUITE_OK cls=%s m=%d p=%d c=%d v=%s fp=%s" % [
			obj.get_class(),
			mlist.size(),
			plist.size(),
			ckeys.size(),
			sv,
			hc.finish().hex_encode().substr(0, 12),
		]
	)
	quit(0)
