# Local creative tools

The local agent and Codex can use the same portable applications. They do not share permissions.

| Task | Local LM Agent | Codex in the llmstuff project |
|---|---|---|
| Build an asset without an editor | Enable Execution tools and Blender asset tools. Ask for three preview views, then export the accepted revision as .blend or .glb. | From local-lm-agent run `.venv/Scripts/python.exe -B -m app.render_asset PATH/scene.json new-folder`. The new folder next to the scene contains views.jpg, asset.blend and asset.glb. Existing output folders are refused. |
| Inspect or edit a live Blender scene | Enable Execution tools and Live Blender editor. Launch the dedicated editor manually. The first Python edit needs separate approval each run. | Launch the same dedicated editor manually; the project Blender MCP offers scene information, a viewport, and Python edits. |
| Create or test a Godot game | Enable Execution tools and Godot. Write scenes and scripts with workspace tools. Test with `godot_project` in an offline MXC copy of the named game folder; imports and runtime caches are discarded. | The existing Godot MCP offers project inspection, editor launch, play and debug output. Only use it on trusted projects: this is not the local agent's disposable sandbox. |

**Live editor:** Double-click `start-blender-live.bat` from the agent directory. Closing that editor stops its loopback listener. A normal Blender launch does not start it. The launcher uses factory startup, a separate user profile, no normal API keys and no cloud tools. The community [MCP for Blender](https://github.com/ahujasid/mcp-for-blender) uses an unauthenticated local socket at 127.0.0.1:19876: other programs running on the PC can connect while it is open. Safe mode is not OS isolation. Live Blender Python runs as your Windows user; saves do not use agent backups or ordinary workspace confirmations. Use background assets unless you need editor control.

**Guidance:** The three small skills are optional. Try `/media-workflows` for random versus visual picks, `/godot-projects` for a game or `/blender-assets` for a 3D asset. They advertise recipes, not permissions. To install on another machine, import selected folders from `workflow-skills` in the Skills tab. The shared user library is visible to Codex too.

**Godot playtests:** `godot_project(action="playtest", project="office_room", steps=["W","D"], frames=60)`
imports the project, starts its main scene with real graphics in the existing offline MXC container and
sends a labelled viewport sheet to the model. The same JPEG is available in the Video jobs inspector.
The first capture follows a short settle with no input; each later capture follows a key held for the
specified number of frames. Up to four sequential keys or waits are supported. Omit steps for an initial
view only. No desktop keys are sent; no real workspace files are modified. A near-uniform view is a
warning for inspection, not automatically a game error. A clean headless run is not a fallback for
a failed visual test. This is a bounded keyboard smoke test, not a live input session.

For conventional movement, request a playtest with `track_node="Player"` (relative to the scene; `.` means the root). This defaults to W/S/A/D; for arrow controls specify the four arrow names. Without an explicit track, directional inputs try a unique player-group node or character body. Read `direction_checks` alongside the frames. Measurements use the canvas at key-down for 2D, or the 3D camera's heading on the horizontal plane. Zero or ambiguous displacement is inconclusive. Tank steering, flight, gravity and collisions can require different tests.

**Godot starter assets:** In Settings > Godot and Blender paths, **Godot Storepacks folder** can point at any supported external pack library. Blank uses `libraries/godot/Storepacks` inside the agent install. To migrate the former sibling library or prepare a portable data-only copy, run `.venv\Scripts\python -B -m app.install_storepacks "D:\Art\Storepacks"` from the agent folder with your source path. The importer preserves asset IDs, required textures and license notices, omits projects/scripts/caches and never replaces an existing library. Alternatively set the field to the original folder without copying it. Neither choice changes the engine or grants scripts access to the library.

**Blender:** In the same settings section, select a trusted external blender.exe, or clear the field for the portable default. The background renderer, Storepacks model previews, CLI and dedicated live-editor launcher use this selection. There is no exact-version check; an incompatible CLI flag, Python API or add-on can still fail. See [Blender assets](blender-assets.md) for editable library starters.

**Recreate the installation** (from the agent directory in PowerShell, not a model run):

```powershell
.\setup-blender.bat
.\setup-godot.bat
uv venv runtime/blender-mcp/venv --python 3.13
uv pip install --python runtime/blender-mcp/venv/Scripts/python.exe mcp-for-blender==2.3.1
```

The Godot installer reuses a verified installation, otherwise fetches the pinned [official Godot 4.7.2 release](https://github.com/godotengine/godot-builds/releases/tag/4.7.2-stable). Pass an offline Windows x64 ZIP or matching EXE as its first argument to avoid downloading. Only the verified engine goes into runtime/godot/bin. Starter packs and [Codex's Godot MCP](https://github.com/Coding-Solo/godot-mcp) are separate; the local agent needs neither for a playtest. For Codex, adapt the example paths in [the MCP configuration template](codex-creative-tools.toml) to a trusted project and reopen it.
