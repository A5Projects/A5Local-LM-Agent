# Windows installer and updater

Use Windows x64, Python 3.13 x64 (recommended for the tested speech wheels), a writable installation folder and a separately running model server. No administrator rights required. The browser agent uses an existing Microsoft Edge installation. The execution sandbox still requires a supported Windows build.

**New PC:** Extract `local-agent.zip` to a new directory. Run `install.bat`, then `run.bat`. **Existing PC:** Stop the agent (and any manually launched Blender editor) and use `update.bat`. For an older install without that button, extract the new ZIP elsewhere and run its `install.bat --target "D:\Existing Agent" --source "D:\Release Feed"`. Do not overlay the ZIP on a working installation.

Both commands offer the same choices:

- **Agent only (default):** app files and core Python dependencies. Does not fetch engine binaries, model weights or library assets.
- **Choose extras:** select one or more by number or name. Required dependencies are included.
- **Everything:** adds the execution sandbox, Godot, Storepacks, Blender, curated Blender starters, the optional live Blender connector, Remotion/FFmpeg, Whisper and both CPU narrators. External Blender and Storepacks selections are respected. An external model server, Codex plugins, permissions and active editor sessions are never configured by setup.

Examples in PowerShell, from the installation folder:

```powershell
.\update.bat --source "D:\Releases\local-agent" --mode core --dry-run
.\update.bat --source "D:\Releases\local-agent" --mode core --yes
.\install.bat --extras godot,storepacks,phonon --yes
.\update.bat --mode full --yes
```

**How updates work.** The [published Windows ZIP](https://raw.githubusercontent.com/A5Projects/A5Local-LM-Agent/windows-release/local-agent.zip) points to the repository's `windows-release` branch. For an older installation with no channel or a saved local feed, switch once with:

```powershell
.\update.bat --source https://raw.githubusercontent.com/A5Projects/A5Local-LM-Agent/windows-release --mode core
```

A feed is a local directory or a trusted HTTPS directory containing `release.json` and `objects/`. The explicitly chosen source is saved in `.install/state.json`. Without one, the updater uses the saved source, then the ZIP's channel, a local developer build at `dist/windows`, or asks for a source. A checkout without a channel can install its current version and native extras without a feed; absent starter libraries need a feed or an explicit external library.

For selected release files, the updater compares SHA-256 digests, verifies missing objects in the local cache and stages them before replacing anything. A repeated update still checks the release manifest but does not request matching file payloads. Upstream runtimes have separate local probes; unchanged ones skip their installers. The displayed release payload excludes third-party downloads such as Blender, browser binaries and pip/npm dependencies. A failed optional setup can be retried.

**Your files.** The updater never replaces settings, chats, runtime job logs, workspaces, external asset libraries or installed user skills. Before replacing application files it snapshots an existing SQLite chat database and settings into `.install/backups` and keeps copies of replaced files. Unmanaged files are never pruned. A modified previously managed file causes a conflict instead of silent replacement; set it aside and reapply the change if appropriate. The first upgrade of a legacy installation has no ownership history: it backs up colliding release files. Do not remove `.install/state.json` between versions. Backups may contain personal credentials; do not publish them. Dependency installation and application database migrations are not one atomic transaction; if an upgrade fails, stop the app before restoring any backup.

## Publish a release

From the maintainer checkout, build into a dedicated distribution directory:

```powershell
py -3.13 -B installer/release.py --out dist/windows --version 1.0.0 --channel https://your-host.example/local-agent --libraries starters storepacks
```

For this repository, use `https://raw.githubusercontent.com/A5Projects/A5Local-LM-Agent/windows-release` as the channel. Commit the generated ZIP, manifest and objects together on the feed branch; keep older objects available for clients that have just read an earlier manifest. For other static hosts, upload objects first and replace the manifest last. A feed must serve the actual bytes, not HTML download pages. Use a folder path for local tests. Only build reviewed libraries; `--libraries` is opt-in. The builder itself does not publish.

The ZIP contains allowlisted app sources and setup recipes, not your development directory or preinstalled third-party programs. Engines, npm dependencies and CPU voices are obtained by their respective recipes. Phonon uses the pinned [Gradium runner](https://github.com/gradium-ai/xn-ptts/releases/tag/v0.7.1); Scylla uses the pinned source revision and verifies the LiteRT model files. The installer trusts the publisher of the HTTPS feed (or whoever controls a selected local directory). File checksums detect corruption, not a malicious publisher; there is no independent release signing key in this version.
