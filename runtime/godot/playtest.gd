extends Node
## Installed as an autoload in the disposable project only. No desktop input.

func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	call_deferred("_test")

func _test() -> void:
	var folder: String = get_script().resource_path.get_base_dir()
	var plan: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(folder + "/plan.json"))
	var keys: Array = ["Wait"] + plan["steps"]
	for index in keys.size():
		var key := str(keys[index])
		var motion := {}
		if key in ["W", "A", "S", "D", "Up", "Left", "Down", "Right"]:
			motion = _start_motion(str(plan.get("track_node", "")))
		if key != "Wait":
			_send_key(key, true)
		for tick in int(plan["frames"]):
			await get_tree().process_frame
		await RenderingServer.frame_post_draw
		_report_motion(index, motion)
		var image := get_viewport().get_texture().get_image()
		if image == null or image.is_empty():
			push_error("Godot playtest: viewport supplied no pixels")
			get_tree().quit(2)
			return
		var ratio := minf(1.0, minf(768.0/image.get_width(), 540.0/image.get_height()))
		if ratio < 1:
			image.resize(maxi(1, roundi(image.get_width()*ratio)), maxi(1, roundi(image.get_height()*ratio)), Image.INTERPOLATE_BILINEAR)
		if image.save_png(folder + "/frame%d.png" % index) != OK:
			push_error("Godot playtest: could not save viewport frame")
			get_tree().quit(2)
			return
		var camera := get_viewport().get_camera_3d()
		if camera:
			print("Playtest frame ", index, ": camera ", camera.get_path(), " at ", camera.global_position)
		if key != "Wait":
			_send_key(key, false)
	get_tree().quit()

func _start_motion(path: String) -> Dictionary:
	var scene := get_tree().current_scene
	if scene == null:
		return {}
	var actor: Node
	if not path.is_empty():
		actor = scene.get_node_or_null(NodePath(path))
	else:
		var players: Array[Node] = []
		for candidate in get_tree().get_nodes_in_group("player"):
			if scene == candidate or scene.is_ancestor_of(candidate):
				players.append(candidate)
		if players.is_empty():
			if scene is CharacterBody2D or scene is CharacterBody3D:
				players.append(scene)
			for type_name in ["CharacterBody2D", "CharacterBody3D"]:
				players.append_array(scene.find_children("*", type_name, true, false))
		if players.size() == 1:
			actor = players[0]
	if actor is Node2D:
		return {"actor":actor, "start":actor.global_position, "canvas":actor.get_canvas_transform()}
	if actor is Node3D:
		var camera := actor.get_viewport().get_camera_3d()
		if camera:
			var right := camera.global_transform.basis.x
			right.y = 0.0
			if right.length_squared() > 0.001:
				return {"actor":actor, "start":actor.global_position, "right":right.normalized()}
	return {}

func _report_motion(index: int, motion: Dictionary) -> void:
	if not is_instance_valid(motion.get("actor")):
		return
	var actor: Node = motion.actor
	if not actor.is_inside_tree():
		return
	var sample := {"step":index, "node":str(actor.get_path())}
	if actor is Node2D:
		var canvas: Transform2D = motion.canvas
		var offset: Vector2 = canvas * actor.global_position - canvas * Vector2(motion.start)
		sample.merge({"space":"2D", "right":offset.x, "forward":-offset.y})
	elif actor is Node3D:
		var offset: Vector3 = actor.global_position - Vector3(motion.start)
		var right: Vector3 = motion.right
		sample.merge({"space":"3D", "right":offset.dot(right), "forward":offset.dot(Vector3.UP.cross(right))})
	print("AGENT_MOTION ", JSON.stringify(sample))

func _send_key(key: String, pressed: bool) -> void:
	var event := InputEventKey.new()
	event.keycode = OS.find_keycode_from_string(key)
	event.physical_keycode = event.keycode
	event.pressed = pressed
	Input.parse_input_event(event)
	Input.flush_buffered_events()
