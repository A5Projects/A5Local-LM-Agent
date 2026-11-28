"""Fixed inspection camera for a staged GLB from the approved starter library."""
from pathlib import Path

import bpy
from mathutils import Vector

work = Path.cwd()
source = (work / (work/'source-path.txt').read_text(encoding='utf-8')).resolve(strict=True)
if not source.is_relative_to(work/'source') or source.suffix.lower() != '.glb':
    raise ValueError('Expected a staged library GLB.')
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=str(source))
scene = bpy.context.scene
points = [obj.matrix_world @ Vector(p) for obj in scene.objects if obj.type == 'MESH' for p in obj.bound_box]
if not points:
    raise ValueError('No meshes to preview.')
center = Vector([(min(p[i] for p in points) + max(p[i] for p in points))*.5 for i in range(3)])
radius = max(.01, max((p-center).length for p in points))
bpy.ops.object.camera_add()
camera = scene.camera = bpy.context.object
direction = Vector((4,-6,4)).normalized()
camera.location = center + direction * radius * 3
camera.rotation_euler = (-direction).to_track_quat('-Z','Y').to_euler()
camera.data.type = 'ORTHO'
camera.data.ortho_scale = 2.15 * radius
camera.data.clip_start, camera.data.clip_end = .001, max(10, radius * 6)
bpy.ops.object.light_add(type='SUN')
bpy.context.object.rotation_euler = Vector((-3,4,-6)).to_track_quat('-Z','Y').to_euler()
bpy.context.object.data.energy = 3
scene.world = bpy.data.worlds.new('Studio')
scene.world.color = (.28,.28,.28)
scene.render.engine = 'CYCLES'
scene.cycles.device, scene.cycles.samples = 'CPU', 5
scene.cycles.use_denoising = False
scene.render.resolution_x = scene.render.resolution_y = 384
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = 'JPEG'
scene.render.filepath = str(work/'library.jpg')
bpy.ops.render.render(write_still=True)
