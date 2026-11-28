"""Runs inside the dedicated editor only; closing the editor stops the listener."""
import addon_utils
import bpy

if addon_utils.enable('blender_mcp', default_set=True) is None:
    raise RuntimeError('Could not enable the isolated Blender MCP add-on.')
prefs = bpy.context.preferences.addons['blender_mcp'].preferences
prefs.allow_remote_connections = False
prefs.bind_address = '127.0.0.1'
prefs.telemetry_consent = False
scene = bpy.context.scene
scene.blendermcp_port = 19876
scene.blendermcp_auto_start_server = False
for integration in ('polyhaven', 'sketchfab', 'polypizza', 'hyper3d', 'hunyuan3d', 'tripo', 'meshy', 'worldlabs'):
    setattr(scene, 'blendermcp_use_' + integration, False)
bpy.ops.blendermcp.start_server()
