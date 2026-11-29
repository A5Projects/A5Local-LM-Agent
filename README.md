# A5 Local LM Agent

A Windows desktop workflow for using a local language model to work on files. A Python service serves the browser UI on localhost and connects to LM Studio or an OpenAI-compatible endpoint such as Strata. You choose the workspace, model server and tools; the model server and language model are not included.

**Intended use:** one person working interactively on their own machine. This is not a production agent harness, a multi-user service or a security boundary for hostile workloads. Keep the control API on loopback, review proposed actions and keep independent backups. Enabling trusted script execution or live Blender control gives code access under your Windows account.

<img width="1200" height="700" alt="image" src="https://github.com/user-attachments/assets/318e65e1-dab8-483e-aa36-d9749f413ea9" />


## Overview

| Area | What it does |
| --- | --- |
| Files and chat | Read and edit workspace files, approve changes, inspect backups and run logs, and continue work across chat turns. |
| Longer tasks | Stage larger writes in chunks, compact context, and resume from checkpoints. Results depend on the model's tool-call support. |
| Images and browser | Inspect individual images or folders using contact sheets and caption sidecars. Preview local HTML separately from the model-operated browser. |
| Optional creative tools | Edit and inspect video with FFmpeg and Remotion; transcribe or narrate audio; create or render Blender assets; import and playtest Godot projects. |
| Skills and execution | Load approved `SKILL.md` instructions. Python and Node helpers can use the optional Windows execution sandbox on supported builds. |

## Install, update and run

1. On Windows x64 with Python 3.13 installed, [download the Windows agent ZIP](https://raw.githubusercontent.com/A5Projects/A5Local-LM-Agent/windows-release/local-agent.zip), extract it to a **new folder**, and open `install.bat`. Press Enter for **Agent only**, choose individual extras, or select **Everything**.
2. Start your local model server and open `run.bat`. The browser UI defaults to `http://127.0.0.1:8765`.
3. For an existing installation, stop the agent and open **`update.bat`**. It preserves settings, chats and workspaces and skips matching files and installed components. Do not unpack a new ZIP over an existing installation. By default an update touches only the agent. Selecting Everything does not enable tool permissions.

`run.bat` can also bootstrap the core directly from an extracted source release. It does not check a release feed or run pip when the installed core requirements already match.

**Installation layout:** `runtime/` holds tool runtimes and their drivers. Optional Godot art lives in `libraries/godot/Storepacks/` by default; games belong in your selected workspace, not beside the engine. `data/` is private application state. Keep both data and workspaces across updates; neither belongs in a public release. See [creative tool setup](docs/creative-tools.md) for optional installs and migration from an older layout.

See [Windows installer and release guide](docs/windows-installer.md) for update sources, unattended use, backups and how to publish your own release feed.

For local video editing and optional offline Whisper transcription, see [Local video tools and editing by speech](docs/local-video.md#editing-by-speech-optional). Whisper is a separate one-time install (`setup-whisper.bat`); ordinary video editing does not need it.

## Other local model servers

At the top of Settings, select **OpenAI-compatible**, then save. The default URL is `http://127.0.0.1:8080/v1`, suitable for the local Strata server. Leave the token and model ID blank to use its loaded model without authentication. Other compatible servers may require an exact model ID or their own token.

LM Studio retains its separate connection, credentials, selected model, and context override. Switching providers takes effect on the next run. Generic mode never invokes LM Studio model loading or MCP, and uses the server's sampling defaults. The app still applies response limits and context rollover. Automatic context detection recognizes Strata's reported active context; use the generic context override for servers that do not report it (otherwise the fallback is 100K).

The top-bar refresh button checks the generic server connection and reported model. When web search is enabled with LM Studio MCP selected, generic mode uses built-in DuckDuckGo; switching back restores MCP. Explicit alternative search providers are preserved.

### Direct local MCP search

Select **Local Web Search MCP** in Settings to use an installed [mrkrsl/web-search-mcp](https://github.com/mrkrsl/web-search-mcp) directly in either model-server mode. Under Web-search settings, set its built `dist/index.js` path and Node.js executable, then use **Test MCP connection**. The installation needs its own npm dependencies and Playwright browsers; LM Studio does not need to run. The connection test lists tools without performing a web search or saving settings.

The app exposes lightweight `web_search` summaries and a separate `read_web_page` tool, caps returned text, and closes each owned MCP process after its operation (including cancellation/timeouts). It never falls back to Valyu. The installed server and its LM Studio configuration are not modified. Numeric fields in Settings round to the nearest allowed step and stay within bounds when leaving the field or saving; Close discards edits without browser validation blocking it.

Run `python -B -m unittest tests.test_local_web_mcp tests.test_web_search_routing tests.test_model_providers` for provider checks, and `python -B tests/check_search_settings.py` for isolated browser verification of rounding, save/close, and MCP configuration.

For isolated developer verification, run `python -B tests/check_provider_switch.py --live` with the server on port 8080. This uses separate app data and a disposable workspace, checks the settings UI with headless Edge, and tests the live tool and image workflow. It does not modify normal chats or settings.

## Safety model

- Ordinary file tools remain limited to the configured workspace root. Approved skills have a separate read-only resource resolver; copying resources into the workspace uses normal write approvals and backups.
- Path escape protection cannot be disabled from the UI.
- File and web content is treated as untrusted context in the system prompt.
- In-workspace write/delete confirmations can be changed from the UI.
- Deleting pre-existing files is disabled by default; unchanged files recorded as agent-created have a separate permission, enabled by default.
- Execution tools remain opt-in. Python and Node helpers default to native Windows isolation; HTML checks retain the separate browser policy. Script outputs pass through workspace write/delete permissions and backups.
- The browser agent is opt-in. It uses isolated ephemeral Edge contexts, never the normal Edge profile, and defaults to approved localhost origins only.
- Public browser actions block login, account, purchase, publishing, destructive, upload, and general form-submission flows.
- Browser `file://` navigation is always blocked. Approved downloads and local-app uploads remain workspace-scoped.

## Agent Skills

The **Skills** inspector uses standard [Agent Skills](https://agentskills.io/specification) folders: `SKILL.md` with optional `scripts`, `references`, and `assets`. No conversion into prompt presets is needed. Modes, extra prompts, model providers and tool permissions continue to apply.

### Find and install

Discovery checks the active workspace's `.agents/skills` then `.claude/skills`, followed by `~/.agents/skills`, `~/.claude/skills`, then additional library roots in configured order. It does not walk arbitrary parent directories. Duplicate names use that order; shadowed entries remain visible. Approve a source once in **Sources**, or approve an individual skill before use. Disabled/unapproved skills are not advertised to the model.

**Import** accepts local folders, ZIP/`.skill` archives and public GitHub repository or `/tree/ref/subfolder` URLs. Preview and select skills before installation. The default destination is the shared `~/.agents/skills`; choose **This workspace** for project-only installs. Imported folders preserve supporting files. Downloads are limited to 100 MiB, extraction to 500 MiB and 10,000 entries; traversal, escaping links and unsafe archive entries are rejected. Nothing runs during discovery or installation.

Reimport is an explicit update with conflict confirmation, not an automatic update. Replaced content is retained under app data `skill_imports/backup-*`. GitHub imports record a pinned revision; installs record file hashes. Managed uninstall refuses to delete edited or newly added files. Externally managed skills can only be disabled here. Shared-library changes also affect other tools using that folder.

### Use in a chat

- Use the composer skill picker or start the prompt with `/skill-name arguments`. Multiple leading slash-command lines are supported; slash-like text later in prose or code is not interpreted.
- Alternatively select a skill in **Skills**, enter arguments, and choose **Use in chat**. Importing/enabling a skill and activating it in a chat are separate actions.
- The model sees a short catalog and can call `activate_skill` when relevant. Full instructions load only upon activation; references and images load through `read_skill_resource` as needed. `copy_skill_resource` copies a single template or asset into the workspace with standard approval/backup behavior.
- Active-skill chips persist across follow-ups and restarts until removed. The next run refreshes edited instructions with a version-change notice; an in-progress run keeps its snapshot. Missing, disabled, unapproved or unsupported skills are not silently reused.
- Active instructions are protected, deduplicated and included in context estimates through staged writing, recovery and repeated compaction. If they cannot fit alongside the current request and tools, the run stops with the estimated cost instead of silently truncating them.
- Rerun removes activations originating only from the replaced attempt. Branches inherit state through the branch point; clones copy selections independently. Audit logs are not replayed as instructions.

### Choosing slideshow inputs

- For random selection, `sample_images(path, count)` returns distinct paths of immediate image files without copying the project or attaching any pixels. For visual selection, use a managed folder with `process_all=false` and inspect its labelled contact sheets.
- `import_remotion_assets(project, inputs)` copies just the named media into the project's `public/` folder with ordinary backups and write permissions. Reference the returned filenames with `staticFile()` after publication.
- Check the exported MP4 with `inspect_video_frames(inputs, transition_start, transition_duration)` (seconds). The tool samples the requested transition, attaches decoded frames, and reports changes between consecutive samples. Other scene motion can change these measurements too.

### Compatibility and execution

Safe YAML frontmatter supports standard metadata and common Claude fields: `disable-model-invocation`, `user-invocable`, `argument-hint`, `$ARGUMENTS`, `$ARGUMENTS[n]`, `$n`, and `${CLAUDE_SKILL_DIR}`. Simple files without metadata use their folder name and first nonempty instruction line as the description. Invalid files produce diagnostics. Names should use lowercase letters, digits and hyphens, matching their directory. `$0` is the first argument; quoted arguments preserve spaces. Missing indexed arguments become empty strings.

`allowed-tools` never enables tools or grants permission. Model overrides produce a warning and do not switch models. Claude hooks, `context: fork`, subagent configuration, and dynamic `!`-backtick shell injection are blocked with diagnostics, not silently executed inline. See [Claude-specific extensions](https://code.claude.com/docs/en/skills). Skills do not install dependencies, runtimes or missing MCP tools.

Bundled `.py`, `.js`, `.mjs` and `.cjs` helpers are available through `run_skill_script` only with **Enable execution tools** on. Python uses the configured interpreter; **Skill Node interpreter** defaults to `node`. Helpers share the script sandbox described below, including read-only skill resources, bounded output, timeouts and process-tree cleanup. Discovery and resource reading do not execute them. No shell-string execution or dependency-install automation is added.

### Script sandbox

**Execution settings > Script isolation** defaults to **Sandboxed**. Native Windows MXC ProcessContainer runs Python checks/tests/scripts and Node skill helpers in a private project copy, not in the original workspace. Runtimes, skill resources and existing `node_modules` directories are read-only. Private home/temp directories replace the user's environment; saved server tokens and other inherited credentials are not passed to scripts. Graphics primitives remain available for Pillow, but clipboard, input injection, other-window handles and desktop control are restricted.

One-time setup on another computer: run `runtime/execution/setup.ps1`. It installs pinned MXC 1.0.1 and a checksum-verified app-local Node 24.22.2 launcher, without replacing system Node. No installation occurs during model runs. Windows 11 native PSEC support is required (25H2 build 26200.9278 or the corresponding supported release). Use **Test sandbox** to verify actual file, dependency, child-process and network enforcement. The first helper execution also verifies the environment. A failed or unsupported sandbox blocks execution; it never silently falls back to trusted mode.

**Script network** is independent of browser settings. The initial approved-local list contains the configured loopback model servers; removing entries persists. Scripts use a loopback HTTP/CONNECT proxy, with MXC/WFP blocking direct socket bypasses. Python's normal HTTP clients honor the injected proxy variables; Node receives `NODE_USE_ENV_PROXY`. Raw TCP/UDP clients and libraries that ignore proxy settings remain blocked, even after internet approval. Local approvals grant access to the whole service/port, not read-only API access. The agent control port is never allowed and API tokens are not forwarded. Public HTTP(S) requires an explicit run-scoped Actions approval; LAN, network shares and unapproved local destinations remain blocked. **Revoke script internet** closes current proxy connections and removes the grant. Grants expire on completion, stop, error or shutdown. Existing host services can be tested; sandbox-hosted long-running development servers are not exposed by this execution runner.

Working copies are reused per chat/workspace/scope and synchronized before each execution. Use relative paths in scripts; an optional `scope` selects a smaller project directory and becomes the working directory. Internal agent state, backups, Git metadata, venvs, common credential stores, `.env` files (except example/sample/template files) and disposable caches are excluded, and links are not followed. This does not identify secrets hardcoded in ordinary project source files. More than 10 GiB of inputs requires approval or a narrower scope. Workspace changes are hashed, backed up, checked for external edits, and published through existing permissions. Required confirmations appear as one change set with a bounded text diff; forbidden deletions are not approved by that button. Failed/cancelled scripts retain partial output for review but do not automatically save it. New files published through this path receive normal agent-created provenance. Execution metadata/output artifacts live under app `data/execution`, outside the model's accessible working copy; audit logs remain available.

When an implicit scope exceeds the configured limit (default 10 GiB), no project files are copied and no user approval is queued. The model must select a scope explicitly. If that scope is still large, the inline approval identifies the source, estimated size, file count and operation. Declining that copy does not disable smaller scoped scripts.

The advanced **Trusted / unrestricted** option restores ordinary user-level execution and bypasses script isolation and file-tool confirmations. It requires an explicit user setting change. This boundary covers contained helpers and their descendants, not external MCP services, the model server, the user's system browser or the optional live Blender editor. See [Local creative tools](docs/creative-tools.md) for Blender, Godot and their permissions.

Verification: `python -B -m unittest tests.test_execution` exercises publication and policy logic. Set `RUN_NATIVE_SANDBOX=1` to include disposable native Windows enforcement, Python/Pillow/tests, Node helpers and cancellation checks. `python -B tests/check_execution_ui.py` checks settings, live approvals and revocation at desktop/narrow widths without a live model call.

Library/import/source management APIs under `/api/skills` and chat activation APIs under `/api/chats/{chat_id}/skills` require local app control requests. Send APIs also accept optional `skills: [{"id": "skill-id-or-name", "arguments": "..."}]`; older clients need no changes. Installation and source-management operations are never model tools.

Verification: `python -B -m unittest tests.test_skills` covers deterministic model, context, storage and safety behavior. `python -B tests/check_skills_ui.py` uses headless Edge, an isolated database, a temporary home/library and no live model generation.

## Workspace HTML previews

`check_html_file` and `browser_open_workspace_file` use directory-preserving, workspace-pinned HTTP URLs. Relative scripts, styles, module imports, images and data requests resolve against the file's folder, including after switching the active workspace. No project-side URL rewriting is needed. These routes are read-only, prevent filesystem escapes, and disable caching so reloading also refreshes dependencies. Root-relative paths such as `/js/app.js` still refer to the server root; use project-relative paths or a dedicated development server for apps that require hosting at `/`.

The **Preview** panel uses a separate loopback, file-only server with the same directory layout, normally port 8766. If that port is occupied, a free port is selected and saved so future previews keep their storage origin. Its independent **Preview network** selector offers **Local only**, **Local + approved assets**, and **Unrestricted network**. Local modes permit the configured **Preview local servers** (default LLM ports 1234 and 8080); the server must also allow CORS from the preview origin. Asset hosts are shared with the model browser, but changing preview policy never changes model permissions. Existing Follow settings are migrated to their previous effective local policy. The preview address field accepts workspace-relative file paths, not arbitrary websites.

Interactive previews have their own localStorage and can contact approved local servers; Safe mode blocks scripts. The file-only server has no app APIs or write handlers. The agent rejects cross-origin API requests and embedding its UI. **Open full tab** keeps the separate preview origin and its restrictions. **System browser** opens the original workspace HTML file directly as a `file://` URL, without the agent's preview sandbox or network policy. The external browser's own local-file/CORS rules still apply; apps that require HTTP serving may need a normal development server. Preview storage is shared among previews on that origin, not with the agent app or the direct local-file view. Nested frames, workers and service workers remain disabled in previews. Preview links expire on restart; reopen the file to refresh them. Unrestricted allows public/private network requests and may transmit uploaded data; it is not an OS sandbox. CSP is not a general-purpose network firewall.

The **Browser** inspector and standalone dashboard have a URL field governed by the model browser's network policy. **Take control** enables human screenshot clicks, wheel scrolling, text entry and navigation keys in that same isolated session. Stop any active run first. Model browser tools are blocked until **Return control**; the page, cookies, local state and latest observation remain available to subsequent model turns. Manual screenshots refresh while visible and reuse one artifact rather than filling the disk. Human verification may still reject headless Edge; this is manual input, not CAPTCHA automation. No normal Edge/Firefox profile is opened.

HTML checks now report `http_errors` and `diagnostics_passed`; missing assets, failed requests and console/page errors no longer produce a clean pass. An intentional fallback (for example, a missing local Three.js copy followed by a successful CDN load) can still produce a failed diagnostic check, so inspect the details.

Verification: `python -B -m unittest tests.test_workspace_preview tests.test_browser_agent`, and `python -B tests/check_workspace_preview.py --live-assets` for isolated headless Edge checks using a real Three.js CDN. No model generation is needed.

## Long tasks, context and file continuations

During a run, the reply shows the current activity and elapsed time. The context meter starts with the estimated input for that round and updates with server-reported usage when available. Its marker indicates the automatic rollover threshold. Each rollover records the estimated size before and after compaction. Expand **Thinking** to follow the latest reasoning text when the model streams it. Compatible Strata servers also show prompt-reading progress and cached tokens when they report them.

**Tool call rounds** is the initial budget. **Auto-extend while progressing** is on by default: recent verified file changes, new reads/sources, browser states or other new tool evidence can earn another 50 rounds. The separate **Absolute round ceiling** defaults to 500 across ordinary and staged rounds (never below the initial budget). Turn auto-extension off for a strict ordinary-round budget; staged transfers retain their separate allowance, subject to the same absolute ceiling. The former hidden 100-round clamp is removed.

Loop checks compare outcomes, not just tool names. Unchanged reads, reworded searches returning the same URLs, repeated failures, short repeating tool/result cycles and writes oscillating between known versions trigger a warning and three recovery rounds. Tests after actual edits and different files are not penalized merely for reusing a tool. Repetitions within a single bulk call response are also suppressed. Ambiguous productive-looking loops can still reach the absolute ceiling; this is a heuristic, not a judgment of code quality. Events appear in live status, traces and logs.

Budget/loop stops retain drafts, a verified checkpoint and a final status report. **Continue +50 rounds** on the latest paused result starts a bounded continuation in the same chat without duplicating the original prompt or clearing an unsent composer draft. It reuses saved task/checkpoint information, not a replay of old tool calls. Old checkpoints cannot be resumed after newer messages; continue normally or branch instead. No workspace changes are rolled back.

Enter `/compact` in the composer and press Enter (or Send) to queue a manual context checkpoint. It runs before the next model round, including during an active run; when idle it runs before processing your next prompt. The command itself is not sent to the model or added to the chat. It also appears in slash-command suggestions. Existing attachments and active skills are left unchanged.

The top bar's red **Eject** button unloads the selected LM Studio model without clearing its selection or chat history. **Auto** saves a global preference (off by default) to eject after each complete run, including stopped/failed runs, never between tool calls or staged writes. Changes to Auto apply to subsequent runs. Overlapping LM Studio runs defer ejection until the server is idle in this app. The selected model can be loaded again by LM Studio's usual on-request loading; with loaded/default selection, choose a specific model for reliable reloading. Both controls remain visible but disabled in OpenAI-compatible/Strata mode. Unloading uses LM Studio's native model API and its configured credentials. Unload failures are reported in the status/logs without discarding the answer. Activity outside this app cannot be detected by this guard.

Normal tool verbosity retains full results (within the tools' own read/output limits) and all unsummarized dialogue while the prompt fits. **Recent messages after compaction** controls the verbatim dialogue tail, not a hard cutoff on history. Explicit Compact verbosity still trims outputs early.

Automatic context rollover uses the detected/overridden context capacity, reserves space for the next response and triggers at the configured percentage of the remaining prompt budget. It merges a continuation memo with a verified checkpoint of file operations, pending approvals, active writes, image-batch paths/progress and browser state. Multiple rollovers are supported. If a transcript is already too large for one summary request, historical records are summarized in ordered segments. The current request, active image batches and the latest browser observation are preserved; older visual payloads can be re-read. Completed image batches retain manifest checkpoints rather than their expensive pixels.

For large generated files:

- Start `start_file_write` at the intended final path; supply an optional section/interface `plan`. Separate part files are not necessary.
- Previously written chunks stay visible while space permits. After compaction the app reloads staged source, or an outline plus beginning/end and exact read offsets when it is too large. `read_staged_file` remains available during the transfer.
- Drafts are editable during transfer: `patch_staged_file` applies exact edits; `rewind_staged_file` removes a bad suffix at a UTF-8 byte boundary. Both retain the previous version in `.agent_write_sessions/<session>.recovery/` and report the new byte offset. Draft repairs are immediate; destination writes still respect **Confirm writes**. Updated source replaces stale draft snapshots in model context.
- `pause_file_write` keeps unfinished source and returns to normal project tools (including other files, tests and browser tools). Resume explicitly later. `finish_file_write` can finalize a complete draft without needing another content block.
- Blocks append contiguously. Copy the supplied `offset_bytes` into each block to reject stale/replayed appends. End at line boundaries; the newline before the end marker is preserved. `finish=false` is respected even if a block contains a closing HTML tag.
- A complete `write_file(path, content)` call for an active draft is also accepted through staged finalization, not rejected merely for using the normal writing tool. The path must match exactly (or be omitted with one unambiguous active draft), and any existing staged source must be an unchanged prefix of the submitted full file. Suffix-only or conflicting content is rejected without changing the draft/destination. Cut-off responses cannot trigger this recovery. Approvals, backups, external-edit checks and changed-file reporting stay in place. Repeated starts reuse the active draft; workflow errors and draft listings include concrete next steps and pause arguments.
- Rejected responses are retained in full (visible text plus a JSON record including reasoning/diagnostics), rather than losing their endings. The trace and `list_file_writes`/`read_staged_file` identify these files. Inspect `response_path` with `read_file`; `recover_staged_response` can append an explicit character range without regenerating it, provided the session/offset match and the draft has not changed. Recovery never auto-finalizes. Retained output is untrusted source data, not instructions.
- Interrupted writes have chat-scoped manifests in `.agent_write_sessions`. Use `list_file_writes`, inspect the source, then `start_file_write` with the same `path` and `resume_session_id`. Nothing resumes automatically in another chat. Legacy temporary files without a manifest are not guessed/imported.
- `assemble_files` joins existing UTF-8 parts in the listed order without sending their full contents through the model again. Parts are retained. Assembly and finalization use the existing write approvals/backups; changed staged content or concurrent destination edits are rejected.
- Finalization replaces the destination atomically on the same filesystem. It confirms storage, not program correctness: the agent is instructed to inspect/test the actual result afterward.

`read_file` text ranges and tail reads can reach beyond the configured per-read limit into larger source files. Empty reasoning-only responses receive bounded tool-enabled recovery attempts before a final report is requested. Output-cutoff and malformed-frame retries request smaller staged chunks with specific diagnostics. Draft reads are not limited to eight calls: repeated non-progress tool cycles, consecutive failures and the overall round limit still stop runaway runs.

Separate server reasoning fields are authoritative. Literal thinking/control tags inside code examples or quoted strings do not create additional thinking panels, and inline reasoning envelopes are parsed only at response boundaries. Streaming transport preserves the server's original fields instead of stripping tags from partial chunks. If a server appears to split or stop inside a quoted control-token example, the app retains the exact returned fields in `model_response_boundary_error` operation logs and attempts bounded recovery from verified tool results. Broken fragments are not replayed as instructions. This cannot repair the server's parser or reconstruct text it never returned; exhausted recovery reports incomplete work instead of presenting the fragment as success.

Every no-answer/no-tool response is also retained in `model_no_action_response` logs, including finish reason and context usage. If bounded recovery fails, the result always starts with an explicit **Run stopped** notice, even when the model then supplies a readable status summary. Message metadata and the run log retain the actual recovery-exhaustion reason; successful earlier file operations remain intact. Run-start logs record the selected mode, available tool names and active skill identities to help distinguish configuration changes from server generation failures.

Regression tests (isolated temporary workspaces; no live model calls):

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_*.py"
```

## Defaults

### Deletion and chat favorites

- **Delete agent-created files** is on by default and needs no per-file approval. Ownership is recorded only when an agent mutation tool creates a new file (including approved writes, finalized staged writes, skill copies, caption batches and published sandbox outputs). It persists per workspace across chats/restarts. Existing files from before this feature and files created outside the sandbox publication path are unknown/protected, not retroactively claimed.
- **Delete existing files** remains off by default. When enabled, **Confirm existing-file deletes** is on by default. Saved pre-existing permission choices are preserved. Overwriting an existing file never changes its category; externally changed agent files also become protected. Both categories retain backups. Folder deletion checks every descendant; mixed/unknown or empty folders require the protected permission. Recursive links/junctions and the workspace root remain blocked.
- Right-click a chat and choose **Add to favorites**. Favorites have a small star and sort above ordinary chats, with recent activity ordering within each group. **Remove from favorites** restores ordinary sorting. Favorites persist; new branches/clones are independent and start unfavorited.

### Connection defaults

- LM Studio base URL: `http://127.0.0.1:1234/v1`
- OpenAI-compatible base URL: `http://127.0.0.1:8080/v1`
- App URL: `http://127.0.0.1:8765`
- Workspace: `workspace/` inside this project
- Data store: `data/agent.db`
