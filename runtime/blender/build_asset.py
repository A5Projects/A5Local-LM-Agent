"""App-owned Blender driver. Only the normalized scene.json in the private cwd is input."""
import json
import math
from pathlib import Path

import bpy
from mathutils import Matrix, Vector


work = Path.cwd()
spec = json.loads((work / "scene.json").read_text(encoding="utf-8"))
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
if spec.get("library_asset"):
    bpy.ops.import_scene.gltf(filepath=str(work/"starter.glb"), merge_vertices=True)
    scene["Starter credit"] = spec["starter_credit"]
materials = {}
for name, values in spec["materials"].items():
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF")
    mat.diffuse_color = (*values["color"], 1)
    shader.inputs["Base Color"].default_value = mat.diffuse_color
    shader.inputs["Metallic"].default_value = values["metallic"]
    shader.inputs["Roughness"].default_value = values["roughness"]
    materials[name] = mat

for name, edit in spec.get("library_edits", {}).items():
    obj = scene.objects[name]
    obj.location += Vector(edit["offset"])
    obj.scale = [a*b for a,b in zip(obj.scale,edit["scale"])]
    if edit["material"]:
        obj.data = obj.data.copy() if obj.data.users > 1 else obj.data
        obj.data.materials.clear()
        obj.data.materials.append(materials[edit["material"]])

for part in spec["objects"]:
    kind, name = part["kind"], part["name"]
    if kind in {"mesh", "tube"}:
        if kind == "mesh":
            data = bpy.data.meshes.new(name)
            data.from_pydata(part["vertices"], [], part["faces"])
            data.validate()
            data.update()
        else:
            data = bpy.data.curves.new(name, "CURVE")
            data.dimensions = "3D"
            data.bevel_depth, data.bevel_resolution = part["radius"], 3
            data.use_fill_caps = True
            line = data.splines.new("POLY")
            line.points.add(len(part["points"]) - 1)
            for point, xyz in zip(line.points, part["points"]):
                point.co = (*xyz, 1)
        obj = bpy.data.objects.new(name, data)
        scene.collection.objects.link(obj)
    else:
        if kind == "box":
            bpy.ops.mesh.primitive_cube_add(size=1)
        elif kind == "sphere":
            bpy.ops.mesh.primitive_uv_sphere_add(radius=.5)
        elif kind in {"cylinder", "cone"}:
            bpy.ops.mesh.primitive_cone_add(vertices=48, radius1=.5, radius2=.5 if kind == "cylinder" else 0, depth=1)
        elif kind == "torus":
            bpy.ops.mesh.primitive_torus_add(major_radius=.38, minor_radius=.12)
        obj = bpy.context.object
        obj.name = name
        if part["size"]:
            factors = [size / dim for size, dim in zip(part["size"], obj.dimensions)]
            obj.data.transform(Matrix.Diagonal(Vector((*factors, 1))))
    obj.location = part["position"]
    obj.rotation_euler = [math.radians(angle) for angle in part["rotation_deg"]]
    if part["material"]:
        obj.data.materials.append(materials[part["material"]])
    if part["smooth"] and obj.type == "MESH":
        for face in obj.data.polygons:
            face.use_smooth = True
    if part["bevel"]:
        mod = obj.modifiers.new("Edge bevel", "BEVEL")
        mod.width, mod.segments = part["bevel"], 3

bpy.context.view_layer.update()
deps = bpy.context.evaluated_depsgraph_get()
corners = [ev.matrix_world @ Vector(p) for obj in scene.objects if obj.type in {"MESH","CURVE"}
           for ev in (obj.evaluated_get(deps),) for p in ev.bound_box]
center = Vector([(min(p[i] for p in corners) + max(p[i] for p in corners))/2 for i in range(3)])
radius = max(.01, max((p - center).length for p in corners))
for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        space = area.spaces.active
        space.region_3d.view_location = center
        space.region_3d.view_distance = radius * 3
        space.shading.color_type = "MATERIAL"

# Save only the authored asset. Lighting, camera and preview conversions are disposable.
if spec.get("library_asset"):
    bpy.ops.file.pack_all()
bpy.ops.wm.save_as_mainfile(filepath=str(work / "asset.blend"))
for obj in list(scene.objects):
    if obj.type == "CURVE":
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.convert(target="MESH")
bpy.ops.export_scene.gltf(filepath=str(work / "asset.glb"), export_format="GLB", export_apply=True, export_extras=bool(spec.get("library_asset")))

scene.render.engine = "CYCLES"
scene.cycles.device, scene.cycles.samples = "CPU", 12
scene.cycles.use_denoising = False
scene.render.resolution_x = scene.render.resolution_y = 400
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.world = bpy.data.worlds.new("Preview world")
scene.world.use_nodes = True
scene.world.node_tree.nodes["Background"].inputs["Color"].default_value = (.24, .26, .30, 1)
for direction, power in [((3, -4, 5), 3.2), ((-4, 2, 3), 2), ((1, 4, 1), .8)]:
    bpy.ops.object.light_add(type="SUN")
    light = bpy.context.object
    light.rotation_euler = (-Vector(direction)).to_track_quat("-Z", "Y").to_euler()
    light.data.energy = power
bpy.ops.object.camera_add()
cam = scene.camera = bpy.context.object
cam.data.type = "ORTHO"
cam.data.clip_start, cam.data.clip_end = .001, radius * 12 + 1
for i, direction in enumerate(((4, -6, 3.4), (-4, 6, 3), (0, 0, 1))):
    axis = Vector(direction).normalized()
    cam.location = center + axis * radius * 4
    rotation = (-axis).to_track_quat("-Z", "Y")
    cam.rotation_euler = rotation.to_euler()
    projected = [rotation.inverted() @ (p - center) for p in corners]
    cam.data.ortho_scale = max(.02, max(max(abs(p.x), abs(p.y)) for p in projected) * 2.22)
    scene.render.filepath = str(work / f"view{i}.png")
    bpy.ops.render.render(write_still=True)
