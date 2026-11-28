---
name: blender-assets
description: Build and verify editable Blender or GLB assets, or inspect a specifically requested live Blender editor. Distinguishes reproducible background exports from live scene edits.
---

For a reusable model, search `blender_asset(action="library", query="human")` (or car, tree, prop). Preview a result by asset_id to see its views and exact part names. To edit a copy, write a workspace scene JSON such as `{"library_asset":"office-human","materials":{"Silk":{"color":[0.19,0.019,0.031]}},"library_edits":{"Tie":{"material":"Silk"}}}`. Preview the scene_path. Edits affect only the copy. Do not look outside the workspace for a starter or assume that a static character is rigged.

For a custom design or additions use `blender_asset(action="schema")`. Preview front/rear/top, adjust geometry or materials, then export the accepted preview ID as .blend or .glb. For Godot interchange prefer .glb. A preview is not an exported file.

For requested render images in Local LM Agent, reuse the accepted preview_id with action="export", view="front", "rear", or "top" and a workspace .png output path. Repeat for each requested view. Do not write a Python helper, look for a system Blender, or rerender the scene just to save its views.

In Codex in the llmstuff project, use the same background renderer without the live editor: from local-lm-agent run `.venv/Scripts/python.exe -B -m app.render_asset PATH/scene.json new-folder`. Inspect views.jpg; the original front.png, rear.png and top.png are beside asset.blend and asset.glb. A working scene example is docs/examples/table-radio.json.

For a request about the already-open scene use live editor tools only if offered. Inspect the scene before editing, name new objects, and check the viewport after the edit. In Local LM Agent use `blender_live` (scene, edit, look); in Codex use the Blender MCP equivalents. An edit changes the running editor; do not report a saved asset until it is actually saved. If the editor does not reply, inspect before retrying: the first edit may have happened. Do not switch to live host Python to get around a rejected permission.
