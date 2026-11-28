# Local Blender assets

Run `setup-blender.bat` to install a clean, checksum-verified portable Blender 5.3.0 under the app's runtime folder. No system installation, add-on, live editor, MCP server, or model-server connection is required for background assets. The older experiments and their profiles are not used. Setup accepts `--archive PATH` for the official Windows x64 ZIP. For the separate, opt-in live editor see [Creative tools](creative-tools.md).

Turn on **Enable Blender asset tools** and **Enable execution tools** in Settings. The Video tools switch is independent. Use an ordinary project workspace, not the agent installation directory. Example request: *Create a teal tabletop radio with brass controls. Check the front, rear and top views, refine the proportions, then export both an editable Blend and a GLB.*

1. `blender_asset(action="schema")` returns the asset description schema and a small example. Write a workspace JSON description with the existing file tools. See [table-radio.json](examples/table-radio.json) for a complete example.
2. `blender_asset(action="preview", scene_path="assets/radio.json")` builds that revision and returns a labelled JPEG to the model. The user can inspect it in the Video inspector's job list. Edit the JSON and preview again for another take.
3. `blender_asset(action="export", preview_id="...", output="assets/radio.blend")` publishes that exact preview's editable scene. Repeat with a `.glb` destination for a self-contained mesh/material interchange file. There is no rebuild on export. Outputs use normal write approvals, external-edit checks, and backups. Pending is not saved. Clearing a preview job deletes its private exports; workspace files remain intact.

Coordinates are Z-up; rotations are XYZ Euler degrees. Boxes, UV spheres, cones, cylinders and tori support full local dimensions; meshes take local-space vertices and indexed faces. Tubes take a polyline and radius. Part names are retained, and materials support linear RGB, metalness and roughness. Blend files preserve editable curves and bevel modifiers. The preview cameras and lighting do not become part of either export. For procedural geometry, the regular **sandboxed** script tools can generate the JSON.

For separate screenshots, use e.g. `blender_asset(action="export", preview_id="...", view="front", output="renders/front.png")`. The available views are front three-quarter, rear three-quarter and top (keys: front, rear, top). New previews retain each original 400 by 400 render; no new render or script is required. Old preview jobs only retained the JPEG sheet: make a fresh preview to get the lossless originals.

## Read-only starter library

Search with `blender_asset(action="library", query="car")`, or omit the query to browse.
Preview with `action="preview", asset_id="office-human"`. The result includes mesh names,
credit and license. Export directly for an unmodified editable copy, or write this workspace
JSON and preview its `scene_path`:

```json
{"library_asset":"office-human","materials":{"Burgundy":{"color":[0.19,0.019,0.031]}},
 "library_edits":{"Tie":{"material":"Burgundy"}}}
```

Edits can set a named part's local offset, multiply its scale, or replace its material.
Additional ordinary scene objects are allowed. The exported Blend is fully mesh-editable;
the background tool does not run arbitrary Blender Python. A recipe starts from one
starter. The office worker is a static, unrigged A-pose with separate skin, eyes, hair,
brows, shirt, trousers, shoes and tie. The covered body is masked to avoid poke-through;
this is not a full undressed base. The other starters are a toy car, a tree and a trophy.

To extend the catalog manually, place a trusted standalone GLB and matching JSON sidecar in
`runtime/blender/library`. The basename is the ID (lowercase letters, digits and hyphens).
The JSON has string fields `title`, `tags` (space-separated), `credit`, `license`, `source`
and `sha256` for the GLB. Use stable, unique editable mesh object names. Embed all textures
and buffers; remove scene cameras and lights. Only private fingerprint-checked copies are
imported, never a workspace-provided binary or a linked .blend. There is no model-facing
install/update action. No MakeHuman addon or network access is required at run time.

The character uses CC0 MakeHuman HM08 and male macro targets, system meshes/textures,
[Suits 01](https://static.makehumancommunity.org/assets/assetpacks/suits01.html) tie and
[System clothes materials 01](https://static.makehumancommunity.org/assets/assetpacks/system_clothes_materials01.html)
white shirt. The offline curator utilities are `scripts/makehuman_starter.py` and
`scripts/pack_blender_starters.py`; ordinary installation here already contains the four GLBs.

## Execution boundary

Blender's Windows executable did not initialize in MXC on the tested machine (0xC0000022, even for `--version`). This opt-in tool is **not an OS sandbox for Blender**. A fixed, app-owned driver consumes bounded, validated geometry/material data only. It does not execute model-supplied Blender Python, accept arbitrary command-line flags, open external Blend files, resolve textures/URLs, or load user add-ons. Blender runs once per preview, with factory startup, automatic scripts disabled, offline mode, a private job directory, timeout and kill-on-close process group. Cycles renders on CPU with four threads. It exits after producing both formats and three views. No Blender code runs during export.
