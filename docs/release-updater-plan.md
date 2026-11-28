# Windows release and updater plan

Original design and future hardening checklist. The installer, update entry point, component selection and content-addressed release builder now exist. For current behavior and limitations see [Windows installer and release guide](windows-installer.md). No updater during model runs.

## Installation choices

| Menu choice | New installation | Existing installation |
|---|---|---|
| Agent only (default) | Agent UI, core tools, Python venv and pinned core dependencies | Update only the agent and changed core dependencies; leave optional installs and external tools alone |
| Select components | Add selected components and required dependencies | Show installed, missing, external and up-to-date components; update only the selection and required dependencies |
| Full | Install all supported optional components | Bring all managed components to the selected release. Do not modify external installs or enable permissions |

Use one installer implementation. A small release ZIP and `update.bat` invoke it; `run.bat` starts the installed version and bootstraps the core on first use. Show required downloads and installed space before confirmation. A model server remains user-managed.

## Components and gaps today

- Core: the launcher now adopts an existing matching venv offline. Side-by-side venv replacement on interpreter changes remains a future improvement.
- Execution: package the pinned Node/MXC launcher separately. Detect host support; fail only the dependent tools when unavailable.
- Godot engine: `setup-godot.bat` now supports verified reuse, pinned download and offline installation. Storepacks is a separate optional data source at `libraries/godot/Storepacks` or an explicit external location. Keep it separate from engine updates.
- Blender: keep the checksum-verified portable option, or reuse a user-selected installation. Track background rendering, curated starter assets and opt-in live MCP separately. Do not install add-ons into a normal editor profile.
- Video: Remotion, FFmpeg and the rendering browser are distinct from Godot and Blender. Reuse the lockfile, pinned browser/runtime and cached downloads. List transitive downloads in the preview.
- Speech: Whisper, Phonon and Scylla now have separate install choices. The installer fetches verified model files and installs the Scylla CPU runtime in private packages; the older offline audition importer remains available.
- Browser tools: include their browser runtime or detect a compatible existing installation as an explicit dependency. Optional tools should report exactly which component is missing and how to add it.

## Release and update safety

1. Build from an explicit source allowlist, never by zipping the working directory. Exclude settings, credentials, databases, logs, workspaces, backups, editor/browser profiles, local archives, venvs and downloaded runtimes. Audit third-party asset/model notices before distributing anything; fetch separately where appropriate.
2. Publish a versioned release and authenticated manifest with upstream revisions, trusted download URLs, SHA-256 digests, dependencies, supported hosts, download sizes and extracted sizes. Fail closed on mismatch; no implicit “latest” dependencies.
3. Inventory and show a dry run. Cache by digest. Download to staging, validate contents, check space and run component probes before activation. Keep the previous working version on failures; skip already-current components.
4. Update only installer-owned files. Preserve chats, settings, workspace folders, user-edited skills and external paths. Refuse an in-place swap while the agent or an owned renderer is running. Back up the database before migrations; roll back code and data together when needed.
5. Release gate: on a clean Windows account, test agent-only offline startup after install, selected/full installs, missing optional components, moving an install, upgrading an existing user profile, and interrupted downloads/failed migrations. Verify agent-only updates never fetch optional components.

First milestone: publishable core ZIP, release manifest and agent-only install/update tested on a second PC. Add optional components incrementally; do not promise a working Full install until each can bootstrap without this development machine.
