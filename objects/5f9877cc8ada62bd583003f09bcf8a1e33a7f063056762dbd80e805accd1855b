---
name: godot-projects
description: Create or test Godot 4 games, GDScript scenes and sprites using a local project. Use for checking imports or diagnosing scene startup, not general image editing.
---

Keep the game in its own folder containing `project.godot`. Inspect the existing main scene, renderer and resource paths before changing an existing game.

For starter art, use `godot_asset_library(action="search", query="tree model")` if offered. Preview candidates by asset_id; import only the chosen asset with its project folder. Use the returned res:// path only once ready_in_project is true (or after approval). Dependencies and applicable license notices travel with the copy. Never search for or execute starter scripts to fetch art.

In Local LM Agent use ordinary workspace tools for edits; `godot_project(action="inspect", project=...)` lists scenes. For fast startup diagnostics use `run`; it checks import and script execution, not graphics. For a playable game use `godot_project(action="playtest", project="game", steps=["W","D"], frames=45)` before finishing. Pick keys that match the actual controls, or omit steps for a screenshot only. Every playtest starts a fresh offline copy; an optional project-relative `scene` selects a level. Inspect the initial frame *before* judging later input frames. If the screen starts blank or a wall fills the view, inspect camera placement/occlusion, fix the project and repeat. Changed pixels alone do not prove that controls work. Report what you tested; if the renderer failed, do not claim a visual pass.

For games with directional movement, check all four intended keys before calling the controls correct. Use `track_node="Player"` (actual scene-relative path) and `steps=["W","S","A","D"]` or the four arrow keys. Inspect `direction_checks`: 2D uses screen axes; 3D uses the camera's horizontal heading at key-down. Investigate mismatches; a blocked player, steering instead of strafing, or no identifiable target is not evidence of inverted input.

In Codex, if the Godot MCP tools are present, inspect the project, run a trusted scene, check debug output, then stop the game you launched. Use a visible playtest for visual claims. Do not copy the engine, store packs, or a generated .godot cache into the game.
