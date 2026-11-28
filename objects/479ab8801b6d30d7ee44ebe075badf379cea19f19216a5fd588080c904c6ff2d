const state = {
  settings: null,
  modes: [],
  workspaces: [],
  extraPrompts: [],
  lmstudioModels: [],
  serverConnection: null,
  activeWorkspace: null,
  chats: [],
  currentChat: null,
  contextFiles: [],
  toolLog: [],
  messages: [],
  editingMessageId: null,
  isGenerating: false,
  activeRunView: null,
  modelControlBusy: false,
  autoEjectSaving: false,
  compactBusy: false,
  abortController: null,
  lastSummary: null,
  queuedPrompt: null,
  stopRequested: false,
  pendingActions: [],
  pendingError: "",
  pendingApprovalBusy: false,
  executionNetworkGrant: null,
  backups: [],
  appLogs: [],
  currentPreviewFile: null,
  previewRefreshToken: 0,
  htmlPreviewMode: "interactive",
  isUploadingContext: false,
  browserState: null,
  browserBookmarks: [],
  browserPollTimer: null,
  imageSessions: [],
  imageSession: null,
  imageItems: [],
  imagePage: 1,
  imagePages: 1,
  imageFilter: "",
  selectedImageItemId: null,
  imageSheetMode: false,
  imagePollTimer: null,
  contextMenuActions: [],
  fileTreeItems: [],
  fileSort: "name",
  expandedFolders: new Set(),
  expandedFoldersWorkspace: "",
  appStatus: null,
  appOnline: null,
  heartbeatTimer: null,
};

const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: options.body instanceof FormData ? {} : { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      detail = (await response.json()).detail || detail;
    } catch (_) {
      detail = await response.text();
    }
    throw new Error(detail);
  }
  return response.json();
}

function iconFor(item) {
  if (item.type === "directory") return "folder";
  if (item.kind === "image") return "image";
  if (item.kind === "pdf") return "pdf";
  if (item.kind === "document") return "file";
  if (item.kind === "text") return "file";
  return "box";
}

function svgIcon(name) {
  const paths = {
    folder: '<path d="M3 6h6l2 2h10v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    image: '<path d="M4 5h16v14H4z"/><path d="M8 13l2-2 3 3 2-2 3 4"/><circle cx="9" cy="9" r="1"/>',
    pdf: '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5"/><path d="M9 16h6"/>',
    file: '<path d="M7 3h8l4 4v14H7z"/><path d="M15 3v5h4"/>',
    box: '<path d="M4 7l8-4 8 4-8 4z"/><path d="M4 7v10l8 4 8-4V7"/><path d="M12 11v10"/>',
    trash: '<path d="M3 6h18M8 6V4h8v2M6 6l1 15h10l1-15"/>',
    chevron: '<path d="M9 6l6 6-6 6"/>',
    play: '<path d="m8 5 11 7-11 7Z"/>',
  };
  return `<svg viewBox="0 0 24 24">${paths[name] || paths.file}</svg>`;
}

function setStatus(text, ok = true) {
  const node = $("serverState");
  node.textContent = text;
  node.style.color = ok ? "var(--green)" : "var(--coral)";
}

function formatUptime(totalSeconds) {
  const seconds = Math.max(0, Number(totalSeconds || 0));
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days) return `${days}d ${hours}h ${minutes}m`;
  if (hours) return `${hours}h ${minutes}m`;
  if (minutes) return `${minutes}m`;
  return `${Math.floor(seconds)}s`;
}

function renderAppStatus() {
  const dot = $("appStateDot");
  const label = $("appStateText");
  const status = state.appStatus?.status || (state.appOnline === false ? "offline" : "checking");
  const labels = {
    idle: "Agent idle",
    generating: "Agent working",
    stopping: "Agent stopping",
    offline: "Agent offline",
    checking: "Agent checking",
  };
  if (dot) dot.className = `status-dot ${status === "idle" ? "online" : status === "generating" ? "busy" : status}`;
  if (label) label.textContent = labels[status] || "Agent online";

  const powerStatus = $("powerAgentStatus");
  const powerUptime = $("powerUptime");
  const powerBrowser = $("powerBrowserStatus");
  if (powerStatus) powerStatus.textContent = labels[status] || "Online";
  if (powerUptime) powerUptime.textContent = state.appOnline ? formatUptime(state.appStatus?.uptime_seconds) : "Unavailable";
  if (powerBrowser) {
    const browser = state.appStatus?.browser;
    powerBrowser.textContent = !state.appOnline
      ? "Unavailable"
      : browser?.engine_running
        ? `Edge running, ${browser.active_sessions || 0} session${browser.active_sessions === 1 ? "" : "s"}`
        : "Released";
  }

  const release = $("releaseBrowserResources");
  if (release) {
    const browser = state.appStatus?.browser;
    release.disabled = !state.appOnline
      || Number(state.appStatus?.active_generations || 0) > 0
      || (!browser?.engine_running && !browser?.active_sessions);
  }
  const shutdown = $("shutdownAgent");
  if (shutdown) shutdown.disabled = !state.appOnline || !state.appStatus?.shutdown_supported || status === "stopping";
  document.querySelectorAll(".top-tool-toggle input").forEach((input) => {
    input.disabled = state.appOnline === false ||
      (input.id === "topAllowVideoToolsInput" && !state.settings?.allow_execution_tools);
  });
  syncModelControls();
}

async function pollAppStatus() {
  clearTimeout(state.heartbeatTimer);
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 3500);
  try {
    const response = await fetch("/api/ping", { cache: "no-store", signal: controller.signal });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    state.appStatus = await response.json();
    state.appOnline = true;
  } catch (_) {
    state.appStatus = null;
    state.appOnline = false;
  } finally {
    clearTimeout(timeout);
    renderAppStatus();
    state.heartbeatTimer = window.setTimeout(pollAppStatus, document.hidden ? 30000 : 5000);
  }
}

function syncCapabilityToggles() {
  if (!state.settings) return;
  const values = {
    topAllowWebInput: Boolean(state.settings.allow_web_search),
    topAllowImageToolsInput: state.settings.allow_image_tools !== false,
    topAllowVideoToolsInput: Boolean(state.settings.allow_video_tools),
    topAllowBrowserToolsInput: Boolean(state.settings.allow_browser_tools),
  };
  for (const [id, checked] of Object.entries(values)) {
    const input = $(id);
    if (input) input.checked = checked;
  }
  $("topAllowWebInput").closest("label").title = `Web search: ${state.settings.effective_web_search_provider || state.settings.web_search_provider}`;
  $("topAllowVideoToolsInput").closest("label").title = state.settings.allow_execution_tools
    ? "Video tools: local editing, rendering, and optional speech transcription"
    : "Video tools are unavailable. Turn on “Enable execution tools” in Settings first.";
  renderAppStatus();
}

async function updateCapabilitySetting(key, checked, input) {
  const label = input.closest(".top-tool-toggle");
  label?.classList.add("is-saving");
  try {
    await savePartialSettings({ [key]: checked });
    fillSettings();
  } catch (error) {
    input.checked = !checked;
    window.alert(`Could not update the setting: ${error.message}`);
  } finally {
    label?.classList.remove("is-saving");
  }
}

async function loadHealth() {
  const health = await api("/api/health");
  state.settings = health.settings;
  state.workspaces = health.workspaces || [];
  if (Array.isArray(health.lmstudio?.models)) {
    state.lmstudioModels = normalizeModelList(health.lmstudio.models);
  }
  state.activeWorkspace = health.active_workspace || state.workspaces.find((item) => item.active) || null;
  renderModelSelectors();
  const server = health.server || health.lmstudio;
  const label = state.settings.model_provider === "openai" ? "API" : "LM";
  setStatus(server.ok ? `${label} online` : `${label} offline`, server.ok);
  $("serverState").title = server.error || server.base_url || "";
  fillSettings();
  renderWorkspaces();
}

async function loadModes() {
  state.modes = await api("/api/modes");
  const select = $("modeSelect");
  select.innerHTML = state.modes.map((mode) => `<option value="${mode.id}">${mode.name}</option>`).join("");
  select.value = state.settings?.active_mode || "plan";
  fillModeEditor();
}

async function loadExtraPrompts() {
  const data = await api("/api/extra-system-prompts");
  state.extraPrompts = data.items || [];
  renderExtraPromptPanel();
}

async function savePartialSettings(payload) {
  state.settings = await api("/api/settings", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  syncCapabilityToggles();
  updatePromptsTabIndicator();
}

function normalizeSettingsNumber(input) {
  if (input.disabled || input.value.trim() === "") return;
  let value = Number(input.value);
  if (!Number.isFinite(value)) return;
  const min = input.min === "" ? -Infinity : Number(input.min);
  const max = input.max === "" ? Infinity : Number(input.max);
  const step = input.step === "any" ? 0 : Number(input.step || 1);
  const base = Number.isFinite(min) ? min : Number(input.getAttribute("value") || 0);
  value = Math.max(min, Math.min(max, value));
  if (step > 0) {
    let units = Math.round((value - base) / step);
    if (Number.isFinite(min)) units = Math.max(units, Math.ceil((min - base) / step - 1e-9));
    if (Number.isFinite(max)) units = Math.min(units, Math.floor((max - base) / step + 1e-9));
    value = base + units * step;
  }
  input.value = String(Number(value.toFixed(10)));
}

function normalizeSettingsNumbers() {
  $("settingsDialog").querySelectorAll('input[type="number"]').forEach(normalizeSettingsNumber);
}

function localMcpSettings() {
  return {
    local_web_mcp_script: $("localMcpScriptInput").value.trim(),
    local_web_mcp_node: $("localMcpNodeInput").value.trim() || "node",
    local_web_mcp_timeout_seconds: Number($("localMcpTimeoutInput").value || 120),
    local_web_mcp_max_chars: Number($("localMcpContentInput").value || 12000),
  };
}

function optionalNumber(inputId) {
  const raw = $(inputId).value.trim();
  if (!raw) return null;
  const value = Number(raw);
  return Number.isFinite(value) ? value : null;
}

function normalizeModelList(items) {
  const names = [];
  for (const item of items || []) {
    const name = typeof item === "string" ? item : item.id || item.name || "";
    if (name && !names.includes(name)) names.push(name);
  }
  return names;
}

function renderModelSelectors() {
  const generic = state.settings?.model_provider === "openai";
  $("modelInput").classList.toggle("hidden", generic);
  $("genericModelStatus").classList.toggle("hidden", !generic);
  const refreshLabel = generic ? "Refresh server connection" : "Refresh models from LM Studio";
  $("refreshModels").title = refreshLabel;
  $("refreshModels").setAttribute("aria-label", refreshLabel);
  syncModelControls();
  renderServerConnection();
  const current = state.settings?.model || "";
  const recents = normalizeModelList(state.settings?.recent_models || []);
  const serverModels = state.lmstudioModels || [];
  const top = $("modelInput");
  const settingsSelect = $("settingsModelSelect");
  const html = modelOptionsHtml(current, recents, serverModels);
  if (top) {
    top.innerHTML = html;
    top.value = current;
  }
  if (settingsSelect) {
    settingsSelect.innerHTML = html;
    settingsSelect.value = current;
  }
  if ($("settingsModelCustomInput")) $("settingsModelCustomInput").value = "";
}

function syncModelControls() {
  const generic = state.settings?.model_provider === "openai";
  const running = state.isGenerating || Number(state.appStatus?.active_generations || 0) > 0;
  $("ejectModel").disabled = generic || running || state.modelControlBusy || state.appOnline === false;
  $("ejectModel").title = generic ? "Eject is available only for LM Studio"
    : running ? "Wait for active runs to finish before ejecting"
      : state.settings?.model ? `Eject ${state.settings.model}` : "Eject the loaded LM Studio model";
  if (!state.autoEjectSaving) $("autoEjectModel").checked = Boolean(state.settings?.auto_eject_model_after_run);
  $("autoEjectModel").disabled = generic || state.autoEjectSaving || state.appOnline === false;
  $("autoEjectLabel").title = generic ? "Auto-eject is available only for LM Studio"
    : "Eject the LM Studio model after the entire run finishes. Applies to new runs; selection is kept for the next prompt.";
}

async function ejectModel() {
  if ($("ejectModel").disabled) return;
  state.modelControlBusy = true;
  syncModelControls();
  try {
    const result = await api("/api/models/eject", {
      method: "POST", body: "{}",
      headers: { "Content-Type": "application/json", "X-Local-Agent-Control": "1" },
    });
    setStatus(result.unloaded_instance_ids?.length ? "LM model ejected" : "LM model already unloaded", true);
  } catch (error) {
    setStatus("Model eject failed", false);
    window.alert(error.message);
  } finally {
    state.modelControlBusy = false;
    syncModelControls();
  }
}

async function refreshModels(silent = false) {
  const button = $("refreshModels");
  button?.classList.add("is-loading");
  const generic = state.settings?.model_provider === "openai";
  const identity = activeServerIdentity();
  try {
    if (generic) {
      const result = await api("/api/server/connection");
      if (identity !== activeServerIdentity()) return;
      state.serverConnection = { ...result, identity };
      renderServerConnection();
      if (!result.ok) throw new Error(result.error || "Server connection failed.");
      setStatus("API online", true);
      $("serverState").title = result.base_url;
      return;
    }
    const result = await api("/api/models");
    if (identity !== activeServerIdentity()) return;
    if (!result.ok) throw new Error(result.error || "LM Studio model discovery failed.");
    state.lmstudioModels = normalizeModelList(result.models || []);
    const draftModel = $("settingsModelSelect").value;
    const draftCustom = $("settingsModelCustomInput").value;
    renderModelSelectors();
    if ($("settingsDialog").open) {
      $("settingsModelSelect").value = draftModel;
      $("settingsModelCustomInput").value = draftCustom;
    }
    setStatus("LM online", true);
  } catch (error) {
    if (identity !== activeServerIdentity()) return;
    setStatus(generic ? "API offline" : "LM offline", false);
    $("serverState").title = error.message;
    if (generic && !state.serverConnection?.error) {
      state.serverConnection = { identity, ok: false, error: error.message };
      renderServerConnection();
    }
    if (!silent) window.alert(error.message);
  } finally {
    button?.classList.remove("is-loading");
  }
}

function activeServerIdentity() {
  return JSON.stringify([state.settings?.model_provider || "lmstudio", state.settings?.openai_base_url,
    state.settings?.openai_model, state.settings?.openai_context_tokens, state.settings?.lmstudio_base_url]);
}

function renderServerConnection() {
  const connection = state.serverConnection?.identity === activeServerIdentity() ? state.serverConnection : null;
  const model = state.settings?.openai_model || connection?.model || "Server loaded/default";
  $("genericModelStatus").innerHTML = `<span>OpenAI-compatible · ${escapeHtml(model)}</span>`;
  $("genericModelStatus").title = `${model}\n${state.settings?.openai_base_url || ""}`;
  $("openaiConnectionStatus").textContent = connection
    ? connection.error || `${connection.model || "Server default"} · ${Number(connection.context_limit).toLocaleString()} tokens (${connection.context_source}). ${connection.warning || ""}`
    : "";
}

function settingsProvider() {
  return $("modelProviderOpenai").checked ? "openai" : "lmstudio";
}

function updateModelProviderFields() {
  const generic = settingsProvider() === "openai";
  $("lmstudioConnectionFields").classList.toggle("hidden", generic);
  $("lmstudioContextField").classList.toggle("hidden", generic);
  $("openaiConnectionFields").classList.toggle("hidden", !generic);
  updateWebProviderFields();
}

async function activateModelSelection(model) {
  if (state.settings?.model_provider === "openai") return;
  const previous = state.settings?.model || "";
  const top = $("modelInput");
  const settingsSelect = $("settingsModelSelect");
  if (top) top.disabled = true;
  if (settingsSelect) settingsSelect.disabled = true;
  state.modelControlBusy = true;
  syncModelControls();
  setStatus(model ? "Switching model" : "LM automatic", true);
  try {
    const result = await api("/api/models/activate", {
      method: "POST",
      body: JSON.stringify({ model }),
    });
    state.settings = result.settings;
    renderModelSelectors();
    setStatus("LM online", true);
    return result;
  } catch (error) {
    if (top) top.value = previous;
    if (settingsSelect) settingsSelect.value = previous;
    setStatus("Model switch failed", false);
    window.alert(error.message);
    throw error;
  } finally {
    state.modelControlBusy = false;
    syncModelControls();
    if (top) top.disabled = false;
    if (settingsSelect) settingsSelect.disabled = false;
  }
}

function modelOptionsHtml(current, recents, serverModels) {
  const recentSet = new Set(recents);
  const serverOnly = serverModels.filter((model) => !recentSet.has(model));
  const chunks = [`<option value="">Use LM Studio loaded/default</option>`];
  if (current && !recentSet.has(current) && !serverOnly.includes(current)) {
    chunks.push(`<optgroup label="Current"><option value="${escapeAttr(current)}">${escapeHtml(current)}</option></optgroup>`);
  }
  if (recents.length) {
    chunks.push(`<optgroup label="Recent">${recents.map((model) => `<option value="${escapeAttr(model)}">${escapeHtml(model)}</option>`).join("")}</optgroup>`);
  }
  if (serverOnly.length) {
    chunks.push(`<optgroup label="LM Studio">${serverOnly.map((model) => `<option value="${escapeAttr(model)}">${escapeHtml(model)}</option>`).join("")}</optgroup>`);
  }
  return chunks.join("");
}

function fillSettings() {
  if (!state.settings) return;
  renderModelSelectors();
  $("modelProviderOpenai").checked = state.settings.model_provider === "openai";
  $("modelProviderLmstudio").checked = state.settings.model_provider !== "openai";
  $("openaiBaseUrlInput").value = state.settings.openai_base_url || "http://127.0.0.1:8080/v1";
  $("openaiModelInput").value = state.settings.openai_model || "";
  $("openaiContextInput").value = state.settings.openai_context_tokens || 0;
  $("openaiTimeoutInput").value = state.settings.openai_request_timeout_seconds || 900;
  $("openaiTokenInput").value = "";
  $("openaiTokenInput").placeholder = state.settings.has_openai_api_key ? "Token saved; leave blank to keep it" : "No token required";
  $("clearOpenaiTokenInput").checked = false;
  $("baseUrlInput").value = state.settings.lmstudio_base_url;
  $("tokenInput").value = "";
  $("unloadOtherModelsInput").checked = Boolean(state.settings.unload_other_models_before_load);
  $("tokenInput").placeholder = state.settings.has_lmstudio_api_key
    ? "Token saved; leave blank to keep it"
    : "Optional bearer token";
  $("clearTokenInput").checked = false;
  $("valyuTokenInput").value = "";
  $("valyuTokenInput").placeholder = state.settings.has_valyu_api_key
    ? "Token saved; leave blank to keep it"
    : "Optional Valyu token";
  $("clearValyuTokenInput").checked = false;
  $("webProviderInput").value = state.settings.web_search_provider || "lmstudio_mcp";
  $("localMcpScriptInput").value = state.settings.local_web_mcp_script || "";
  $("localMcpNodeInput").value = state.settings.local_web_mcp_node || "node";
  $("localMcpTimeoutInput").value = state.settings.local_web_mcp_timeout_seconds || 120;
  $("localMcpContentInput").value = state.settings.local_web_mcp_max_chars || 12000;
  $("lmstudioTimeoutInput").value = state.settings.lmstudio_request_timeout_seconds || 900;
  $("webEndpointInput").value = state.settings.web_search_endpoint || "";
  $("webPluginInput").value = state.settings.lmstudio_web_search_plugin || "mcp/web-search";
  $("valyuSearchTypeInput").value = state.settings.valyu_search_type || "web";
  $("valyuResponseLengthInput").value = state.settings.valyu_response_length || "short";
  $("valyuSearchMaxPriceInput").value = state.settings.valyu_search_max_price ?? "";
  $("valyuContentsMaxPriceInput").value = state.settings.valyu_contents_max_price_dollars ?? "";
  $("valyuMaxCallsInput").value = state.settings.valyu_max_calls_per_turn || 3;
  $("maxHistoryMessagesInput").value = state.settings.max_history_messages || 6;
  $("maxToolRoundsInput").value = state.settings.max_tool_rounds || 20;
  $("autoExtendToolRoundsInput").checked = state.settings.auto_extend_tool_rounds;
  $("toolRoundHardLimitInput").value = state.settings.tool_round_hard_limit || 500;
  $("modelContextTokensInput").value = state.settings.model_context_tokens || 0;
  $("agentCompletionTokenLimitInput").value = state.settings.agent_completion_token_limit || 24576;
  $("stagedCompletionTokenLimitInput").value = state.settings.staged_completion_token_limit || 32768;
  $("contextRolloverEnabledInput").checked = state.settings.context_rollover_enabled !== false;
  $("contextRolloverThresholdInput").value = state.settings.context_rollover_threshold_percent || 85;
  $("contextRolloverSummaryInput").value = state.settings.context_rollover_summary_tokens || 6144;
  $("compactContextStatus").textContent = "";
  $("preferStagedWritesInput").checked = state.settings.prefer_staged_writes ?? true;
  $("maxWriteChunkCharsInput").value = state.settings.max_write_chunk_chars || 8000;
  $("toolResultVerbosityInput").value = state.settings.tool_result_verbosity || "normal";
  $("maxFileBytesInput").value = state.settings.max_file_bytes || 300000;
  $("pdfVisualMaxPagesInput").value = state.settings.pdf_visual_max_pages || 4;
  $("pdfVisualDpiInput").value = state.settings.pdf_visual_dpi || 144;
  $("pdfOcrMaxPagesInput").value = state.settings.pdf_ocr_max_pages || 4;
  $("pdfOcrDpiInput").value = state.settings.pdf_ocr_dpi || 180;
  $("imageFolderHandlingInput").value = state.settings.image_folder_handling || "auto";
  $("imageManagedThresholdInput").value = state.settings.image_managed_threshold || 20;
  $("imageBatchSizeInput").value = state.settings.image_batch_size || 8;
  $("imageContactSheetSizeInput").value = state.settings.image_contact_sheet_size || 20;
  $("imageModelEdgeInput").value = state.settings.image_model_max_edge || 1280;
  $("imageHighEdgeInput").value = state.settings.image_model_high_edge || 2048;
  $("allowImageToolsInput").checked = state.settings.allow_image_tools !== false;
  $("allowExecutionInput").checked = state.settings.allow_execution_tools || false;
  $("allowVideoInput").checked = state.settings.allow_video_tools || false;
  $("allowBlenderInput").checked = Boolean(state.settings.allow_blender_tools);
  $("allowBlenderLiveInput").checked = Boolean(state.settings.allow_blender_live_tools);
  $("allowGodotInput").checked = Boolean(state.settings.allow_godot_tools);
  for (const [id, key] of [["godotStorepacksDirInput","godot_storepacks_dir"], ["blenderExecutableInput","blender_executable"]]) {
    $(id).value = state.settings[key] || "";
    $(id).placeholder = state.settings["default_" + key] || "";
    $(id).title = $(id).value || $(id).placeholder;
  }
  $("videoTimeoutInput").value = state.settings.video_timeout_seconds || 900;
  $("videoConcurrencyInput").value = state.settings.video_render_concurrency || 2;
  const voices = "ariadne felix gwen ink kincade max orpheus poppy priya rex scylla stone thistle tuesday".split(" ");
  $("scyllaVoiceInput").replaceChildren(...voices.map(v => new Option(v[0].toUpperCase() + v.slice(1), v)));
  $("scyllaVoiceInput").value = state.settings.scylla_voice || "felix";
  $("scyllaQualityInput").value = state.settings.scylla_quality || "detailed";
  $("scyllaPaceInput").value = state.settings.scylla_pace ?? -0.5;
  $("executionModeInput").value = state.settings.execution_mode || "sandboxed";
  $("executionNetworkInput").value = state.settings.execution_network_policy || "approved-local";
  $("executionOriginsInput").value = (state.settings.execution_allowed_local_origins || []).join("\n");
  $("executionScopeInput").value = state.settings.execution_scope || ".";
  $("executionCopyLimitInput").value = state.settings.execution_copy_limit_gib || 10;
  $("allowBrowserToolsInput").checked = state.settings.allow_browser_tools || false;
  $("pythonInterpreterInput").value = state.settings.python_interpreter || "";
  $("skillNodeInterpreterInput").value = state.settings.skill_node_interpreter || "node";
  $("executionTimeoutInput").value = state.settings.execution_timeout_seconds || 30;
  $("executionMaxOutputInput").value = state.settings.execution_max_output_chars || 20000;
  $("browserNetworkPolicyInput").value = state.settings.browser_network_policy || "local-only";
  $("previewNetworkPolicyInput").value = state.settings.preview_network_policy || "follow-browser";
  $("previewAllowedOriginsInput").value = (state.settings.preview_allowed_local_origins || []).join("\n");
  $("browserIdleTimeoutInput").value = state.settings.browser_idle_timeout_minutes || 30;
  $("browserActionTimeoutInput").value = state.settings.browser_action_timeout_seconds || 30;
  $("browserAllowedOriginsInput").value = (state.settings.browser_allowed_local_origins || []).join("\n");
  $("browserAllowedAssetHostsInput").value = (state.settings.browser_allowed_asset_hosts || []).join("\n");
  $("browserScreenshotInput").checked = state.settings.browser_capture_screenshots ?? true;
  $("browserDownloadsInput").checked = state.settings.browser_allow_downloads ?? true;
  $("browserUploadsInput").checked = state.settings.browser_allow_local_uploads ?? true;
  $("confirmWritesInput").checked = state.settings.confirm_writes;
  $("confirmDeletesInput").checked = state.settings.confirm_deletes;
  $("allowDeleteInput").checked = state.settings.allow_delete;
  $("allowDeleteAgentCreatedInput").checked = state.settings.allow_delete_agent_created;
  $("allowWebInput").checked = state.settings.allow_web_search;
  updateModelProviderFields();
  updateBrowserPolicyWarning();
  fillModeEditor();
  renderExtraPromptPanel();
  syncCapabilityToggles();
}

function updateWebProviderFields() {
  const provider = $("webProviderInput").value || "lmstudio_mcp";
  const fallback = settingsProvider() === "openai" && provider === "lmstudio_mcp";
  $("effectiveWebProvider").textContent = fallback
    ? "Active provider: built-in DuckDuckGo. LM Studio MCP remains saved for LM Studio mode."
    : "";
  const isValyu = provider === "valyu";
  $("localMcpFields").classList.toggle("hidden", provider !== "local_mcp");
  $("webEndpointInput").disabled = provider !== "http_adapter";
  $("webPluginInput").disabled = provider !== "lmstudio_mcp" || fallback;
  $("valyuTokenInput").disabled = !isValyu;
  $("clearValyuTokenInput").disabled = !isValyu;
  $("valyuSearchTypeInput").disabled = !isValyu;
  $("valyuResponseLengthInput").disabled = !isValyu;
  $("valyuSearchMaxPriceInput").disabled = !isValyu;
  $("valyuContentsMaxPriceInput").disabled = !isValyu;
  $("valyuMaxCallsInput").disabled = !isValyu;
}

async function loadWorkspaces() {
  const data = await api("/api/workspaces");
  state.workspaces = data.items || [];
  state.activeWorkspace = data.active || state.workspaces.find((item) => item.active) || null;
  renderWorkspaces();
}

function renderWorkspaces() {
  const select = $("workspaceSelect");
  if (select) {
    select.innerHTML = state.workspaces
      .map((workspace) => `<option value="${workspace.id}">${escapeHtml(workspace.name)}</option>`)
      .join("");
    if (state.activeWorkspace) select.value = state.activeWorkspace.id;
  }
  const list = $("workspaceList");
  if (list) {
    list.innerHTML = state.workspaces
      .map(
        (workspace) => `
          <div class="workspace-row ${workspace.active ? "active" : ""}">
            <button type="button" data-activate-workspace="${workspace.id}">
              <strong>${escapeHtml(workspace.name)}</strong>
              <span>${escapeHtml(workspace.root_path)}</span>
            </button>
            <button type="button" class="danger-button compact-button" data-delete-workspace="${workspace.id}">Remove</button>
          </div>
        `
      )
      .join("");
  }
}

function applySavedLayout() {
  const sidebarWidth = localStorage.getItem("localAgent.sidebarWidth");
  const workspaceHeight = localStorage.getItem("localAgent.workspaceHeight");
  const imageDetailsHeight = Number(localStorage.getItem("localAgent.imageDetailsHeight"));
  if (sidebarWidth) document.documentElement.style.setProperty("--sidebar-width", `${sidebarWidth}px`);
  applySavedInspectorWidth();
  if (workspaceHeight) document.documentElement.style.setProperty("--workspace-height", `${workspaceHeight}px`);
  if (Number.isFinite(imageDetailsHeight) && imageDetailsHeight >= 24) {
    document.documentElement.style.setProperty("--image-details-height", `${imageDetailsHeight}px`);
  }
  setImageDetailsCollapsed(localStorage.getItem("localAgent.imageDetailsCollapsed") === "1");
}

function inspectorWidthLimit() {
  const app = $("app");
  const sidebarWidth = app.classList.contains("collapsed-sidebar") ? 0 : $("sidebar").getBoundingClientRect().width;
  const available = window.innerWidth - sidebarWidth - 12 - 420;
  return Math.max(280, Math.min(available, Math.floor(window.innerWidth * 0.72)));
}

function applySavedInspectorWidth() {
  const saved = Number(localStorage.getItem("localAgent.inspectorWidth"));
  if (!Number.isFinite(saved) || saved <= 0) return;
  document.documentElement.style.setProperty("--inspector-width", `${clamp(saved, 280, inspectorWidthLimit())}px`);
}

function fillModeEditor() {
  const select = $("modeEditorSelect");
  if (!select || !state.modes.length) return;
  const previous = select.value || state.settings?.active_mode || state.modes[0].id;
  select.innerHTML = state.modes.map((mode) => `<option value="${mode.id}">${escapeHtml(mode.name)}</option>`).join("");
  select.value = state.modes.some((mode) => mode.id === previous) ? previous : state.modes[0].id;
  renderSelectedModeEditor();
}

function renderSelectedModeEditor() {
  const selected = $("modeEditorSelect")?.value;
  const mode = state.modes.find((item) => item.id === selected);
  if (!mode) return;
  $("modeNameInput").value = mode.name || "";
  $("modeDescriptionInput").value = mode.description || "";
  $("modePromptInput").value = mode.system_prompt || "";
}

async function saveModePrompt() {
  const modeId = $("modeEditorSelect").value;
  await api(`/api/modes/${encodeURIComponent(modeId)}`, {
    method: "PUT",
    body: JSON.stringify({
      name: $("modeNameInput").value.trim(),
      description: $("modeDescriptionInput").value.trim(),
      system_prompt: $("modePromptInput").value,
    }),
  });
  await loadModes();
}

async function resetModePrompt() {
  const modeId = $("modeEditorSelect").value;
  await api(`/api/modes/${encodeURIComponent(modeId)}/reset`, { method: "POST", body: "{}" });
  await loadModes();
}

function activeExtraPrompt() {
  const selected = $("extraPromptSelect")?.value || state.settings?.active_extra_system_prompt_id || "";
  return state.extraPrompts.find((prompt) => prompt.id === selected) || null;
}

function renderExtraPromptPanel() {
  const select = $("extraPromptSelect");
  if (!select || !state.settings) return;
  const activeId = state.settings.active_extra_system_prompt_id || "";
  const options = [`<option value="">New / unsaved prompt</option>`].concat(
    state.extraPrompts.map((prompt) => `<option value="${escapeAttr(prompt.id)}">${escapeHtml(prompt.name || "Untitled prompt")}</option>`)
  );
  select.innerHTML = options.join("");
  select.value = state.extraPrompts.some((prompt) => prompt.id === activeId) ? activeId : "";
  $("extraPromptEnabled").checked = !!state.settings.extra_system_prompt_enabled;
  renderSelectedExtraPrompt();
  updatePromptsTabIndicator();
}

function renderSelectedExtraPrompt() {
  const prompt = activeExtraPrompt();
  $("extraPromptName").value = prompt?.name || "";
  $("extraPromptBehavior").value = prompt?.behavior || "append";
  $("extraPromptContent").value = prompt?.content || "";
  $("saveExtraPrompt").disabled = !prompt;
  $("deleteExtraPrompt").disabled = !prompt;
}

function updatePromptsTabIndicator() {
  const tab = $("promptsTabButton") || document.querySelector('.tab[data-tab="prompts"]');
  if (!tab || !state.settings) return;
  const prompt = state.extraPrompts.find((item) => item.id === state.settings.active_extra_system_prompt_id);
  const promptActive = !!state.settings.extra_system_prompt_enabled && !!prompt;
  const overrideActive = promptActive && prompt.behavior === "override_mode";
  tab.classList.toggle("extra-prompt-active", promptActive);
  tab.classList.toggle("override-active", overrideActive);
  tab.dataset.promptActive = String(promptActive);
  tab.dataset.overrideActive = String(overrideActive);
  $("promptOverrideDot")?.classList.toggle("hidden", !promptActive);
  const behaviorLabel = overrideActive ? "mode override" : "appended";
  tab.setAttribute("aria-label", promptActive ? `Prompts, extra system prompt ${behaviorLabel}` : "Prompts");
  tab.title = promptActive
    ? `Extra system prompt ${behaviorLabel}: ${prompt?.name || "extra system prompt"}`
    : "Prompts";
}

function extraPromptPayload() {
  return {
    name: $("extraPromptName").value.trim() || "Untitled prompt",
    content: $("extraPromptContent").value,
    behavior: $("extraPromptBehavior").value,
  };
}

async function selectExtraPrompt(promptId) {
  await savePartialSettings({ active_extra_system_prompt_id: promptId || "" });
  renderExtraPromptPanel();
}

async function persistExtraPromptBehavior() {
  const prompt = activeExtraPrompt();
  if (!prompt) {
    updatePromptsTabIndicator();
    return;
  }
  const behavior = $("extraPromptBehavior").value;
  if (prompt.behavior === behavior) {
    updatePromptsTabIndicator();
    return;
  }
  const result = await api(`/api/extra-system-prompts/${encodeURIComponent(prompt.id)}`, {
    method: "PATCH",
    body: JSON.stringify({ behavior }),
  });
  const index = state.extraPrompts.findIndex((item) => item.id === prompt.id);
  if (index >= 0 && result.prompt) state.extraPrompts[index] = result.prompt;
  updatePromptsTabIndicator();
}

async function saveExtraPrompt() {
  const prompt = activeExtraPrompt();
  if (!prompt) {
    await saveExtraPromptAs();
    return;
  }
  await api(`/api/extra-system-prompts/${encodeURIComponent(prompt.id)}`, {
    method: "PATCH",
    body: JSON.stringify(extraPromptPayload()),
  });
  await loadExtraPrompts();
}

async function saveExtraPromptAs() {
  const result = await api("/api/extra-system-prompts", {
    method: "POST",
    body: JSON.stringify(extraPromptPayload()),
  });
  state.settings = await api("/api/settings");
  state.extraPrompts = result.items || [];
  renderExtraPromptPanel();
}

async function deleteExtraPrompt() {
  const prompt = activeExtraPrompt();
  if (!prompt) return;
  await api(`/api/extra-system-prompts/${encodeURIComponent(prompt.id)}`, { method: "DELETE" });
  state.settings = await api("/api/settings");
  await loadExtraPrompts();
}

async function loadChats() {
  state.chats = await api("/api/chats");
  if (!state.currentChat && state.chats.length) state.currentChat = state.chats[0].id;
  renderChats();
  await loadCurrentChat();
}

function renderChats() {
  $("chatList").innerHTML = state.chats
    .map(
      (chat) => `
        <div class="chat-item ${chat.id === state.currentChat ? "active" : ""}" data-chat-item="${chat.id}">
          <button class="chat-select" data-chat="${chat.id}" title="${escapeAttr(chat.title)}">
            ${chat.favorite ? `<svg class="chat-favorite" viewBox="0 0 24 24" aria-label="Favorite"><path d="m12 3 2.8 5.7 6.3.9-4.6 4.4 1.1 6.3-5.6-3-5.6 3 1.1-6.3-4.6-4.4 6.3-.9Z"/></svg>` : ""}
            <span>${escapeHtml(chat.title)}</span>
          </button>
          <button class="chat-delete" data-delete-chat="${chat.id}" title="Delete chat" aria-label="Delete chat">
            <svg viewBox="0 0 24 24"><path d="M18 6L6 18M6 6l12 12"/></svg>
          </button>
        </div>
      `
    )
    .join("");
}

async function deleteChat(chatId) {
  const chat = state.chats.find((item) => item.id === chatId);
  const title = chat?.title || "this chat";
  if (!window.confirm(`Delete "${title}"? This removes the chat history, not workspace files.`)) return;
  await api(`/api/chats/${encodeURIComponent(chatId)}`, { method: "DELETE" });
  if (state.currentChat === chatId) {
    state.currentChat = null;
    state.messages = [];
    stopImagePolling();
    resetImagePanelState();
    $("messages").innerHTML = "";
  }
  await loadChats();
}

async function openChat(chatId) {
  state.currentChat = chatId;
  renderChats();
  await loadCurrentChat();
}

async function branchChatFromLatestPrompt(chatId) {
  const detail = await api(`/api/chats/${encodeURIComponent(chatId)}`);
  const prompt = [...(detail.messages || [])].reverse().find((message) => message.role === "user");
  if (!prompt) throw new Error("This chat has no prompt to branch from.");
  const result = await api(`/api/chats/${encodeURIComponent(chatId)}/branch`, {
    method: "POST",
    body: JSON.stringify({ message_id: prompt.id }),
  });
  state.currentChat = result.chat.id;
  await loadChats();
}

async function cloneChat(chatId) {
  const result = await api(`/api/chats/${encodeURIComponent(chatId)}/clone`, {
    method: "POST",
    body: "{}",
  });
  state.currentChat = result.chat.id;
  await loadChats();
}

async function renameChatFromList(chatId) {
  const chat = state.chats.find((item) => item.id === chatId);
  if (!chat) return;
  const title = window.prompt("Rename chat", chat.title);
  if (title === null || !title.trim()) return;
  await api(`/api/chats/${encodeURIComponent(chatId)}/rename`, {
    method: "POST",
    body: JSON.stringify({ title: title.trim() }),
  });
  await loadChats();
}

async function toggleChatFavorite(chatId) {
  const chat = state.chats.find((item) => item.id === chatId);
  if (!chat) return;
  await api(`/api/chats/${encodeURIComponent(chatId)}/favorite`, {
    method: "POST", body: JSON.stringify({ favorite: !chat.favorite }),
  });
  state.chats = await api("/api/chats");
  renderChats();
}

const contextIcons = {
  open: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  favorite: '<path d="m12 3 2.8 5.7 6.3.9-4.6 4.4 1.1 6.3-5.6-3-5.6 3 1.1-6.3-4.6-4.4 6.3-.9Z"/>',
  branch: '<path d="M6 4v7a3 3 0 0 0 3 3h9"/><path d="M14 10l4 4-4 4"/>',
  copy: '<rect x="8" y="8" width="11" height="11" rx="1"/><path d="M16 8V5H5v11h3"/>',
  rename: '<path d="M4 20h4l11-11-4-4L4 16z"/><path d="M13 7l4 4"/>',
  context: '<path d="M12 5v14M5 12h14"/>',
  gallery: '<rect x="3" y="4" width="8" height="7" rx="1"/><rect x="13" y="4" width="8" height="7" rx="1"/><rect x="3" y="13" width="8" height="7" rx="1"/><rect x="13" y="13" width="8" height="7" rx="1"/>',
  remove: '<path d="M5 12h14"/>',
  delete: '<path d="M5 7h14M9 7V4h6v3M8 10v9h8v-9"/>',
};

function closeContextMenu() {
  const menu = $("contextMenu");
  menu.classList.add("hidden");
  menu.innerHTML = "";
  state.contextMenuActions = [];
}

function showContextMenu(x, y, items) {
  const menu = $("contextMenu");
  state.contextMenuActions = items.filter((item) => !item.separator);
  let actionIndex = 0;
  menu.innerHTML = items
    .map((item) => {
      if (item.separator) return '<div class="context-menu-separator" role="separator"></div>';
      const index = actionIndex;
      actionIndex += 1;
      return `
        <button class="context-menu-item ${item.danger ? "danger" : ""}" type="button" role="menuitem"
          data-context-index="${index}" ${item.disabled ? "disabled" : ""}>
          <svg viewBox="0 0 24 24" aria-hidden="true">${contextIcons[item.icon] || contextIcons.open}</svg>
          <span>${escapeHtml(item.label)}</span>
        </button>
      `;
    })
    .join("");
  menu.classList.remove("hidden");
  menu.style.left = `${Math.max(8, x)}px`;
  menu.style.top = `${Math.max(8, y)}px`;
  const bounds = menu.getBoundingClientRect();
  menu.style.left = `${Math.max(8, Math.min(x, window.innerWidth - bounds.width - 8))}px`;
  menu.style.top = `${Math.max(8, Math.min(y, window.innerHeight - bounds.height - 8))}px`;
  menu.querySelector("button:not(:disabled)")?.focus({ preventScroll: true });
}

function contextCoordinates(event, target) {
  if (event.type === "contextmenu" && (event.clientX || event.clientY)) {
    return { x: event.clientX, y: event.clientY };
  }
  const bounds = target.getBoundingClientRect();
  return { x: bounds.left + 12, y: bounds.bottom - 2 };
}

function showChatContextMenu(event, chatId, target) {
  const point = contextCoordinates(event, target);
  showContextMenu(point.x, point.y, [
    { label: "Open", icon: "open", action: () => openChat(chatId) },
    { label: "Branch from latest prompt", icon: "branch", action: () => branchChatFromLatestPrompt(chatId) },
    { label: "Clone full chat", icon: "copy", action: () => cloneChat(chatId) },
    { label: "Rename", icon: "rename", action: () => renameChatFromList(chatId) },
    { label: state.chats.find((chat) => chat.id === chatId)?.favorite ? "Remove from favorites" : "Add to favorites", icon: "favorite", action: () => toggleChatFavorite(chatId) },
    { separator: true },
    { label: "Delete", icon: "delete", danger: true, action: () => deleteChat(chatId) },
  ]);
}

function showFileContextMenu(event, path, target, isDirectory = false) {
  const isAttached = state.contextFiles.includes(path);
  const point = contextCoordinates(event, target);
  const items = isDirectory
    ? [{ label: "Open in Images", icon: "gallery", action: () => openImageFolder(path, true) }]
    : [
        { label: "Preview", icon: "open", action: () => previewFile(path) },
        {
          label: isAttached ? "Remove from context" : "Add to context",
          icon: isAttached ? "remove" : "context",
          action: () => (isAttached ? removeContext(path) : addContext(path)),
        },
      ];
  showContextMenu(point.x, point.y, items);
}

async function loadCurrentChat() {
  const commandStatus = $("composerCommandStatus");
  if (commandStatus.dataset.chatId !== state.currentChat) commandStatus.textContent = "";
  if (!state.currentChat) return;
  const chatId = state.currentChat;
  const detail = await api(`/api/chats/${chatId}`);
  if (chatId !== state.currentChat) return;
  renderMessages(detail.messages);
  renderPending(detail.pending_actions);
  await window.SkillUI?.refresh();
  if (document.querySelector('.tab[data-tab="browser"]')?.classList.contains("active")) await loadBrowserState();
  if (document.querySelector('.tab[data-tab="images"]')?.classList.contains("active")) await loadImageSessions();
}

function updateBrowserPolicyWarning() {
  $("browserNetworkWarning")?.classList.toggle("hidden", $("browserNetworkPolicyInput")?.value !== "unrestricted");
}

async function loadBrowserBookmarks() {
  const result = await api("/api/browser/bookmarks");
  state.browserBookmarks = result.items || [];
  renderBrowserPanel();
}

async function loadBrowserState() {
  if (!state.currentChat) {
    state.browserState = null;
    renderBrowserPanel();
    return;
  }
  try {
    state.browserState = await api(`/api/browser/chats/${encodeURIComponent(state.currentChat)}`);
  } catch (error) {
    state.browserState = { active: false, status: "error", error: error.message };
  }
  renderBrowserPanel();
}

function renderBrowserPanel() {
  const browser = state.browserState || { active: false, status: "closed" };
  const active = Boolean(browser.active);
  if (document.activeElement !== $("browserAddress")) $("browserAddress").value = browser.url || "";
  window.browserManual?.render(browser);
  $("browserTitle").textContent = active ? browser.title || "Untitled page" : "Browser closed";
  $("browserUrl").textContent = active ? browser.url || "about:blank" : browser.error || "No active session";
  $("browserPolicy").textContent = String(browser.network_policy || state.settings?.browser_network_policy || "local-only").replaceAll("-", " ");
  $("browserKeepOpen").checked = Boolean(browser.keep_open);
  $("browserKeepOpen").disabled = !active;
  $("browserEmpty").classList.toggle("hidden", active && browser.screenshot_url);
  const screenshot = $("browserScreenshot");
  screenshot.classList.toggle("hidden", !active || !browser.screenshot_url);
  if (active && browser.screenshot_url) screenshot.src = `${browser.screenshot_url}${browser.screenshot_url.includes("?") ? "&" : "?"}t=${encodeURIComponent(browser.updated_at || Date.now())}`;
  $("browserDashboardLink").href = state.currentChat ? `/browser.html?chat_id=${encodeURIComponent(state.currentChat)}` : "#";
  $("browserSystemOpen").disabled = !browser.active || !/^https?:\/\//i.test(browser.url || "");
  for (const id of ["browserBack", "browserReload", "browserObserve", "browserFullPage", "browserClose"]) {
    $(id).disabled = !active;
  }
  $("browserAddBookmark").disabled = !active || !browser.url || !String(browser.url).startsWith("http");
  $("browserTabs").innerHTML = (browser.tabs || []).length
    ? browser.tabs.map((tab) => `<div class="browser-list-row ${tab.active ? "active" : ""}"><button type="button" data-browser-switch-tab="${escapeAttr(tab.id)}" title="${escapeAttr(tab.url)}">${escapeHtml(tab.url || "about:blank")}</button><button class="icon-button small" type="button" data-browser-close-tab="${escapeAttr(tab.id)}" title="Close tab" aria-label="Close tab"><svg viewBox="0 0 24 24"><path d="M18 6L6 18M6 6l12 12"/></svg></button></div>`).join("")
    : '<div class="muted">No open tabs</div>';
  $("browserDownloads").innerHTML = (browser.downloads || []).length
    ? browser.downloads.map((item) => `<a class="browser-download" href="${escapeAttr(item.preview_url)}" target="_blank" rel="noopener"><strong>${escapeHtml(item.name)}</strong><span>${escapeHtml(item.mime_type || item.source || "file")}</span></a>`).join("")
    : '<div class="muted">No downloads</div>';
  $("browserBookmarks").innerHTML = state.browserBookmarks.length
    ? state.browserBookmarks.map((item) => `<div class="browser-list-row"><button type="button" data-browser-open-bookmark="${escapeAttr(item.id)}" data-browser-bookmark-url="${escapeAttr(item.url)}"><strong>${escapeHtml(item.name)}</strong><span>${escapeHtml(item.url)}</span></button><button class="icon-button small" type="button" data-browser-delete-bookmark="${escapeAttr(item.id)}" title="Delete bookmark" aria-label="Delete bookmark"><svg viewBox="0 0 24 24"><path d="M3 6h18 M8 6V4h8v2 M6 6l1 15h10l1-15"/></svg></button></div>`).join("")
    : '<div class="muted">No bookmarks</div>';
  $("browserLog").textContent = JSON.stringify({
    status: browser.status,
    action_log: browser.action_log || [],
    console: browser.console || [],
    page_errors: browser.page_errors || [],
    failed_requests: browser.failed_requests || [],
  }, null, 2);
  document.querySelector('.tab[data-tab="browser"]')?.classList.toggle("session-active", active);
}

async function browserControl(action, extra = {}) {
  if (!state.currentChat) return;
  try {
    const result = await api(`/api/browser/chats/${encodeURIComponent(state.currentChat)}/control`, {
      method: "POST",
      body: JSON.stringify({ action, ...extra }),
    });
    if (result.ok === false) throw new Error(result.error || result.reason || "Browser action blocked");
    $("browserControlError").classList.add("hidden");
    if (result.kind === "browser_observation") await loadBrowserState();
    else {
      state.browserState = { ...(state.browserState || {}), ...result };
      renderBrowserPanel();
    }
  } catch (error) {
    $("browserControlError").textContent = error.message;
    $("browserControlError").classList.remove("hidden");
    state.browserState = { ...(state.browserState || {}), error: error.message, status: "error" };
    renderBrowserPanel();
  }
}

function startBrowserPolling() {
  stopBrowserPolling();
  loadBrowserState();
  state.browserPollTimer = window.setInterval(loadBrowserState, 1200);
}

function stopBrowserPolling() {
  if (state.browserPollTimer) window.clearInterval(state.browserPollTimer);
  state.browserPollTimer = null;
}

function imageSessionName(session) {
  const folder = String(session?.folder_path || ".").split(/[\\/]/).filter(Boolean).pop() || "Workspace";
  return `${folder} (${session?.counts?.complete || 0}/${session?.counts?.total || 0})`;
}

function resetImagePanelState() {
  state.imageSessions = [];
  state.imageSession = null;
  state.imageItems = [];
  state.imagePage = 1;
  state.imagePages = 1;
  state.selectedImageItemId = null;
  state.imageSheetMode = false;
  renderImagePanel();
}

async function loadImageSessions() {
  if (!state.currentChat) {
    resetImagePanelState();
    return;
  }
  const result = await api(`/api/image-sessions/chats/${encodeURIComponent(state.currentChat)}`);
  state.imageSessions = result.items || [];
  const currentId = state.imageSession?.id;
  const selected = state.imageSessions.find((item) => item.id === currentId)
    || result.active
    || state.imageSessions[0]
    || null;
  if (!selected) {
    state.imageSession = null;
    state.imageItems = [];
    renderImagePanel();
    return;
  }
  await loadImageSessionDetail(selected.id);
}

async function pollImageSessions() {
  if (!state.currentChat || document.activeElement === $("imageCaption")) return;
  const result = await api(`/api/image-sessions/chats/${encodeURIComponent(state.currentChat)}`);
  const sessions = result.items || [];
  const selected = sessions.find((item) => item.id === state.imageSession?.id) || result.active || sessions[0] || null;
  state.imageSessions = sessions;
  if (!selected) {
    if (state.imageSession) resetImagePanelState();
    return;
  }
  if (!state.imageSession || selected.id !== state.imageSession.id || selected.updated_at !== state.imageSession.updated_at) {
    await loadImageSessionDetail(selected.id);
  }
}

async function loadImageSessionDetail(sessionId, options = {}) {
  if (!state.currentChat || !sessionId) return;
  const page = options.page || state.imagePage || 1;
  const status = options.status ?? state.imageFilter ?? "";
  const result = await api(
    `/api/image-sessions/${encodeURIComponent(sessionId)}?chat_id=${encodeURIComponent(state.currentChat)}&status=${encodeURIComponent(status)}&page=${page}&page_size=48`
  );
  state.imageSession = result.session;
  state.imageItems = result.items || [];
  state.imagePage = result.page || 1;
  state.imagePages = result.pages || 1;
  if (!state.imageItems.some((item) => item.id === state.selectedImageItemId)) {
    state.selectedImageItemId = state.imageItems[0]?.id || null;
    state.imageSheetMode = false;
  }
  const index = state.imageSessions.findIndex((item) => item.id === state.imageSession.id);
  if (index >= 0) state.imageSessions[index] = state.imageSession;
  renderImagePanel();
}

function selectedImageItem() {
  return state.imageItems.find((item) => item.id === state.selectedImageItemId) || null;
}

function imageStatusLabel(status) {
  return {
    pending: "Pending",
    active: "Active",
    complete: "Complete",
    missing: "Missing",
    skipped: "Skipped",
    conflict: "Conflict",
    error: "Error",
  }[status] || status || "Unknown";
}

function renderImagePanel() {
  const sessionSelect = $("imageSessionSelect");
  sessionSelect.innerHTML = state.imageSessions.length
    ? state.imageSessions.map((session) => `<option value="${escapeAttr(session.id)}">${escapeHtml(imageSessionName(session))}</option>`).join("")
    : '<option value="">No image sessions</option>';
  sessionSelect.disabled = !state.imageSessions.length;
  if (state.imageSession) sessionSelect.value = state.imageSession.id;
  sessionSelect.title = sessionSelect.selectedOptions[0]?.textContent || "Managed image session";
  $("imageOpenTab").disabled = !state.currentChat;

  const session = state.imageSession;
  $("imageSessionEmpty").classList.toggle("hidden", Boolean(session));
  $("imageSessionContent").classList.toggle("hidden", !session);
  document.querySelector('.tab[data-tab="images"]')?.classList.toggle("session-active", Boolean(session));
  if (!session) return;

  $("imageSessionPath").textContent = session.folder_path || ".";
  const counts = session.counts || {};
  const countEntries = [
    ["Total", counts.total || 0, "total"],
    ["Pending", counts.pending || 0, "pending"],
    ["Complete", counts.complete || 0, "complete"],
    ["Missing", counts.missing || 0, "missing"],
    ["Skipped", counts.skipped || 0, "skipped"],
    ["Conflicts", counts.conflict || 0, "conflict"],
    ["Errors", counts.error || 0, "error"],
  ];
  $("imageCounts").innerHTML = countEntries
    .map(([label, value, status]) => `<div class="image-count image-status-${status}"><strong>${value}</strong><span>${label}</span></div>`)
    .join("");
  $("imageFilter").value = state.imageFilter;
  $("imagePageLabel").textContent = `${state.imagePage} / ${state.imagePages}`;
  $("imagePagePrevious").disabled = state.imagePage <= 1;
  $("imagePageNext").disabled = state.imagePage >= state.imagePages;

  $("imageGallery").innerHTML = state.imageItems.length
    ? state.imageItems.map((item) => `
        <button class="image-thumb ${item.id === state.selectedImageItemId && !state.imageSheetMode ? "selected" : ""} image-status-${escapeAttr(item.status)}"
          type="button" data-image-item="${escapeAttr(item.id)}" title="${escapeAttr(item.error || item.path)}">
          <img src="${escapeAttr(item.thumbnail_url)}" loading="lazy" alt="" />
          <span class="image-thumb-name"><b>${item.ordinal}</b>${escapeHtml(item.name)}</span>
          <span class="image-thumb-status">${escapeHtml(imageStatusLabel(item.status))}</span>
        </button>
      `).join("")
    : '<div class="empty-state image-gallery-empty">No images match this filter.</div>';

  const item = selectedImageItem();
  const preview = $("imageSelectedPreview");
  const placeholder = $("imageSelectedPlaceholder");
  if (state.imageSheetMode) {
    const sheetSize = Math.max(1, Number(session.contact_sheet_size || 20));
    const page = item ? Math.ceil(Number(item.ordinal || 1) / sheetSize) : 1;
    preview.src = `/api/image-sessions/${encodeURIComponent(session.id)}/contact-sheets/${page}?chat_id=${encodeURIComponent(state.currentChat)}&t=${encodeURIComponent(session.updated_at || Date.now())}`;
    preview.alt = `Contact sheet ${page}`;
    preview.classList.remove("hidden");
    placeholder.classList.add("hidden");
    $("imageMetadata").textContent = `Contact sheet ${page} of ${Math.max(1, Math.ceil((counts.total || 0) / sheetSize))}`;
  } else if (item) {
    const joiner = item.raw_url.includes("?") ? "&" : "?";
    preview.src = `${item.raw_url}${joiner}t=${encodeURIComponent(item.mtime || session.updated_at || Date.now())}`;
    preview.alt = item.name;
    preview.classList.remove("hidden");
    placeholder.classList.add("hidden");
    $("imageMetadata").innerHTML = `
      <strong>${escapeHtml(item.name)}</strong>
      <span>${item.width || "?"} x ${item.height || "?"} · ${escapeHtml(item.image_mode || item.extension || "image")} · ${formatBytes(item.size)}</span>
      <span>${escapeHtml(imageStatusLabel(item.status))}${item.frames > 1 ? ` · ${item.frames} frames` : ""}</span>
      ${item.error ? `<span class="error-text">${escapeHtml(item.error)}</span>` : ""}
    `;
  } else {
    preview.removeAttribute("src");
    preview.classList.add("hidden");
    placeholder.classList.remove("hidden");
    $("imageMetadata").textContent = "";
  }

  $("imagePrevious").disabled = !item || state.imageItems.indexOf(item) <= 0;
  $("imageNext").disabled = !item || state.imageItems.indexOf(item) >= state.imageItems.length - 1;
  $("imageContactSheet").classList.toggle("active", state.imageSheetMode);
  const sidecarMode = session.completion_rule === "matching_sidecar";
  $("imageCaptionLabel").classList.toggle("hidden", !sidecarMode || !item || state.imageSheetMode);
  $("imageSaveCaption").classList.toggle("hidden", !sidecarMode || !item || state.imageSheetMode);
  if (sidecarMode && item && document.activeElement !== $("imageCaption")) {
    $("imageCaption").value = item.summary || "";
    $("imageCaptionLabel").title = item.output_path || "Matching caption sidecar";
  }
  $("imageManifestJson").href = session.manifest_json_url || "#";
  $("imageManifestCsv").href = session.manifest_csv_url || "#";
}

async function ensureImageChat() {
  if (state.currentChat) return state.currentChat;
  const chat = await api("/api/chats", { method: "POST", body: "{}" });
  state.currentChat = chat.id;
  await loadChats();
  return state.currentChat;
}

async function openImageFolder(path, forceManaged = true) {
  const chatId = await ensureImageChat();
  const payload = {
    path,
    handling: forceManaged ? "managed" : $("imageHandlingOverride").value,
    completion_rule: $("imageCompletionRule").value,
    sidecar_extension: $("imageSidecarExtension").value.trim() || ".txt",
    process_all: true,
  };
  const result = await api(`/api/image-sessions/chats/${encodeURIComponent(chatId)}`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
  activateTab("images");
  if (!result.managed) {
    window.alert(`This folder contains ${result.count || 0} direct-child images and is using Direct handling. Choose Managed to open it in the Images viewer.`);
    return;
  }
  state.imageSession = result;
  state.imagePage = 1;
  state.imageFilter = "";
  state.selectedImageItemId = null;
  $("imageFolderPath").value = path;
  await loadImageSessions();
}

async function activateImageSession(sessionId) {
  if (!state.currentChat || !sessionId) return;
  await api(`/api/image-sessions/${encodeURIComponent(sessionId)}/activate?chat_id=${encodeURIComponent(state.currentChat)}`, {
    method: "POST",
    body: "{}",
  });
  state.imageSession = state.imageSessions.find((item) => item.id === sessionId) || null;
  state.imagePage = 1;
  state.selectedImageItemId = null;
  state.imageSheetMode = false;
  await loadImageSessions();
}

function navigateSelectedImage(delta) {
  const item = selectedImageItem();
  const index = state.imageItems.indexOf(item);
  const next = state.imageItems[index + delta];
  if (!next) return;
  state.selectedImageItemId = next.id;
  state.imageSheetMode = false;
  renderImagePanel();
}

async function saveSelectedCaption() {
  const session = state.imageSession;
  const item = selectedImageItem();
  const content = $("imageCaption").value.trim();
  if (!session || !item || !content) {
    window.alert("Enter a caption before saving the sidecar.");
    return;
  }
  await api(`/api/image-sessions/${encodeURIComponent(session.id)}/items/${encodeURIComponent(item.id)}/sidecar?chat_id=${encodeURIComponent(state.currentChat)}`, {
    method: "PUT",
    body: JSON.stringify({ content }),
  });
  await loadImageSessionDetail(session.id);
}

async function rescanActiveImageSession() {
  if (!state.imageSession || !state.currentChat) return;
  await api(`/api/image-sessions/${encodeURIComponent(state.imageSession.id)}/rescan?chat_id=${encodeURIComponent(state.currentChat)}`, {
    method: "POST",
    body: "{}",
  });
  await loadImageSessions();
}

async function deleteActiveImageSession() {
  if (!state.imageSession || !state.currentChat) return;
  if (!window.confirm("Close this managed image session? Source images and caption sidecars will not be deleted.")) return;
  await api(`/api/image-sessions/${encodeURIComponent(state.imageSession.id)}?chat_id=${encodeURIComponent(state.currentChat)}`, { method: "DELETE" });
  state.imageSession = null;
  state.selectedImageItemId = null;
  await loadImageSessions();
}

function startImagePolling() {
  stopImagePolling();
  loadImageSessions();
  state.imagePollTimer = window.setInterval(pollImageSessions, 2500);
}

function stopImagePolling() {
  if (state.imagePollTimer) window.clearInterval(state.imagePollTimer);
  state.imagePollTimer = null;
}

function renderMessages(messages) {
  state.messages = messages;
  const root = $("messages");
  const refreshingLiveRun = state.activeRunView?.node.parentNode === root && state.activeRunView.chatId === state.currentChat;
  const previousScroll = root.scrollTop;
  const follow = !refreshingLiveRun || root.scrollHeight - root.clientHeight - previousScroll < 40;
  const rendered = [];
  for (let index = 0; index < messages.length;) {
    if (!isApprovalReceipt(messages[index])) {
      rendered.push(renderMessage(messages[index], index++));
      continue;
    }
    const start = index;
    while (index < messages.length && isApprovalReceipt(messages[index])) index += 1;
    const receipts = messages.slice(start, index);
    if (receipts.length === 1) {
      rendered.push(renderMessage(receipts[0], start));
      continue;
    }
    const files = [...new Map(receipts.flatMap(message => message.metadata?.changed_files || []).map(file => [file.path, file])).values()];
    rendered.push(`<article class="message assistant approval-summary" aria-label="Approval summary">
      <div class="message-chrome"><span class="message-label">Approvals</span></div>
      <div class="message-content">Approved ${receipts.length} actions.</div>
      ${renderChangedFiles(files)}
      <details class="approval-receipts"><summary>Individual receipts (${receipts.length})</summary>
        ${receipts.map((message, offset) => renderMessage(message, start + offset)).join("")}
      </details>
    </article>`);
  }
  root.innerHTML = rendered.join("");
  if (state.activeRunView?.chatId === state.currentChat) root.append(state.activeRunView.node);
  root.scrollTop = follow ? root.scrollHeight : previousScroll;
}

function isApprovalReceipt(message) {
  return message.role === "assistant" && !!message.metadata?.action_result;
}

function renderApprovalReceipt(result) {
  const operation = String(result.operation || "file action").replaceAll("_", " ");
  return `<p>Approved: ${escapeHtml(operation)}.</p>
    <details class="approval-result-details"><summary>Technical details</summary><pre class="trace-pre">${escapeHtml(JSON.stringify(result, null, 2))}</pre></details>`;
}

function renderMessage(message, index) {
  const isPrompt = message.role === "user";
  const canRerun = isPrompt || previousPromptFor(index);
  const hasPendingActions = !isPrompt && Array.isArray(message.metadata?.pending_action_ids) && message.metadata.pending_action_ids.length > 0;
  const body = state.editingMessageId === message.id && isPrompt
    ? renderPromptEditor(message)
    : `<div class="message-content">${isPrompt ? escapeHtml(message.content) : isApprovalReceipt(message) ? renderApprovalReceipt(message.metadata.action_result) : renderAssistantContent(message.content, message.metadata?.reasoning, message.metadata?.agent_trace)}</div>`;
  const changedFiles = isPrompt ? "" : renderChangedFiles(message.metadata?.changed_files || []);
  return `
    <article class="message ${message.role} ${message.metadata?.error ? "error" : ""}" data-message-id="${message.id}" data-index="${index}">
      <div class="message-chrome">
        <span class="message-label">${isPrompt ? "Prompt" : "Result"}</span>
        <div class="message-actions">
          ${canRerun ? actionButton("rerun", "Rerun", "M20 11a8 8 0 1 0-2.3 5.7M20 11V5m0 6h-6") : ""}
          ${actionButton("branch", "Branch from here", "M6 3v6a4 4 0 0 0 4 4h4M14 7l4 4-4 4M6 21v-6")}
          ${actionButton("copy", "Copy", "M8 8h10v12H8z M6 16H4V4h10v2")}
          ${isPrompt ? actionButton("edit", "Edit", "M12 20h9 M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z") : ""}
          ${hasPendingActions ? actionButton("cancel-pending", "Cancel approval request and delete this result", "M18 6L6 18M6 6l12 12") : ""}
          ${actionButton("delete", "Delete", "M3 6h18 M8 6V4h8v2 M6 6l1 15h10l1-15")}
        </div>
      </div>
      ${body}
      ${!isPrompt ? LiveProgress.savedSummary(message.metadata?.activity, message.metadata?.agent_trace) : ""}
      ${changedFiles}
      ${message.metadata?.run_checkpoint?.resumable && index === state.messages.length - 1 ? `<div class="run-checkpoint"><button class="secondary-button compact-button" data-message-action="continue" title="Continue this task with up to 50 more rounds; workspace changes and drafts are retained.">${svgIcon("play")} Continue +50 rounds</button></div>` : ""}
      ${isPrompt ? "" : `
        <div class="message-chrome message-footer">
          <span class="message-label">Result</span>
          <div class="message-actions">
            ${canRerun ? actionButton("rerun", "Rerun", "M20 11a8 8 0 1 0-2.3 5.7M20 11V5m0 6h-6") : ""}
            ${actionButton("branch", "Branch from here", "M6 3v6a4 4 0 0 0 4 4h4M14 7l4 4-4 4M6 21v-6")}
            ${actionButton("copy", "Copy", "M8 8h10v12H8z M6 16H4V4h10v2")}
            ${hasPendingActions ? actionButton("cancel-pending", "Cancel approval request and delete this result", "M18 6L6 18M6 6l12 12") : ""}
            ${actionButton("delete", "Delete", "M3 6h18 M8 6V4h8v2 M6 6l1 15h10l1-15")}
          </div>
        </div>
      `}
    </article>
  `;
}

function renderChangedFiles(files) {
  if (!Array.isArray(files) || !files.length) return "";
  const renderItem = (item) => {
    const path = String(item?.path || "");
    if (!path) return "";
    const changeType = ["created", "modified", "deleted"].includes(item.change_type) ? item.change_type : "modified";
    const content = `${svgIcon(changeType === "deleted" ? "trash" : "file")}<span class="changed-file-path">${escapeHtml(path)}</span><span class="changed-file-kind ${changeType}">${escapeHtml(changeType)}</span>`;
    return changeType === "deleted"
      ? `<div class="changed-file deleted-file" title="${escapeAttr(path)}">${content}</div>`
      : `<button class="changed-file" type="button" data-changed-file="${escapeAttr(path)}" title="Preview ${escapeAttr(path)}">${content}</button>`;
  };
  const visible = files.slice(0, 6).map(renderItem).join("");
  const remaining = files.slice(6).map(renderItem).join("");
  return `
    <section class="message-changes" aria-label="Changed files">
      <div class="message-changes-title">Files changed <span>${files.length}</span></div>
      <div class="changed-files-list">${visible}</div>
      ${remaining ? `<details class="changed-files-more"><summary>Show ${files.length - 6} more</summary><div class="changed-files-list">${remaining}</div></details>` : ""}
    </section>
  `;
}

function renderPromptEditor(message) {
  return `
    <div class="message-edit">
      <textarea class="edit-textarea" data-edit-input="${message.id}">${escapeHtml(message.content)}</textarea>
      <div class="edit-actions">
        <button class="secondary-button" data-edit-cancel="${message.id}">Cancel</button>
        <button class="secondary-button" data-edit-save="${message.id}">Save</button>
        <button class="primary-button" data-edit-rerun="${message.id}">Save + Rerun</button>
      </div>
    </div>
  `;
}

function actionButton(action, title, path) {
  return `
    <button class="message-action" data-message-action="${action}" title="${title}" aria-label="${title}">
      <svg viewBox="0 0 24 24"><path d="${path}"/></svg>
    </button>
  `;
}

function previousPromptFor(index) {
  for (let i = index - 1; i >= 0; i -= 1) {
    if (state.messages[i]?.role === "user") return state.messages[i];
  }
  return null;
}

async function loadTree() {
  const data = await api("/api/workspace/tree?max_depth=5");
  loadExpandedFolders();
  renderTree(data.items, $("fileTree"));
}

function renderTree(items, container) {
  state.fileTreeItems = items || [];
  container.innerHTML = sortedTreeItems(items).map((item) => renderTreeItem(item)).join("");
}

function sortedTreeItems(items) {
  const values = [...(items || [])];
  if ($("fileSearch")?.value.trim()) return values;
  const compareName = (left, right) => String(left.name || "").localeCompare(String(right.name || ""), undefined, { sensitivity: "base", numeric: true });
  return values.sort((left, right) => {
    const directoryOrder = Number(left.type !== "directory") - Number(right.type !== "directory");
    if (directoryOrder) return directoryOrder;
    if (state.fileSort === "date-desc") return (Number(right.modified_at) - Number(left.modified_at)) || compareName(left, right);
    if (state.fileSort === "date-asc") return (Number(left.modified_at) - Number(right.modified_at)) || compareName(left, right);
    if (state.fileSort === "size-desc" && left.type !== "directory") return (Number(right.size) - Number(left.size)) || compareName(left, right);
    if (state.fileSort === "size-asc" && left.type !== "directory") return (Number(left.size) - Number(right.size)) || compareName(left, right);
    return compareName(left, right);
  });
}

function renderTreeItem(item) {
  const isDirectory = item.type === "directory";
  const expanded = isDirectory && state.expandedFolders.has(item.path);
  const children = item.children?.length
    ? `<div class="tree-children ${expanded ? "" : "hidden"}">${sortedTreeItems(item.children).map((child) => renderTreeItem(child)).join("")}</div>`
    : "";
  return `
    <div class="tree-node">
      <button class="tree-row ${isDirectory ? "directory" : "file"}" data-path="${escapeAttr(item.path)}" data-type="${item.type}"
        ${isDirectory ? `aria-expanded="${expanded}"` : ""}>
        <span class="tree-caret ${expanded ? "expanded" : ""}" aria-hidden="true">${isDirectory && item.children?.length ? svgIcon("chevron") : ""}</span>
        ${svgIcon(iconFor(item))}
        <span>${escapeHtml(item.name)}</span>
      </button>
      ${children}
    </div>
  `;
}

function loadFileSortPreference() {
  const saved = localStorage.getItem("localAgent.fileSort") || "name";
  state.fileSort = ["name", "date-desc", "date-asc", "size-desc", "size-asc"].includes(saved) ? saved : "name";
  if ($("fileSort")) $("fileSort").value = state.fileSort;
  updateFileSortControl();
}

function updateFileSortControl() {
  const select = $("fileSort");
  const control = $("fileSortControl");
  if (!select || !control) return;
  const label = select.options[select.selectedIndex]?.text || "Name";
  control.title = `Sort files: ${label}`;
  control.classList.toggle("active", select.value !== "name");
}

function expandedFolderStorageKey() {
  return `local-agent-expanded-folders:${state.activeWorkspace?.id || "default"}`;
}

function loadExpandedFolders() {
  const workspaceId = state.activeWorkspace?.id || "default";
  if (state.expandedFoldersWorkspace === workspaceId) return;
  state.expandedFoldersWorkspace = workspaceId;
  try {
    const saved = JSON.parse(localStorage.getItem(expandedFolderStorageKey()) || "[]");
    state.expandedFolders = new Set(Array.isArray(saved) ? saved : []);
  } catch (_) {
    state.expandedFolders = new Set();
  }
}

function toggleFolder(path) {
  if (state.expandedFolders.has(path)) state.expandedFolders.delete(path);
  else state.expandedFolders.add(path);
  localStorage.setItem(expandedFolderStorageKey(), JSON.stringify([...state.expandedFolders]));
  renderTree(state.fileTreeItems, $("fileTree"));
}

async function searchFiles(query) {
  if (!query.trim()) {
    await loadTree();
    return;
  }
  const data = await api(`/api/workspace/search?q=${encodeURIComponent(query)}&max_results=30`);
  const items = data.results.map((result) => ({
    name: `${result.name} (${Math.round(result.score)})`,
    path: result.path,
    type: "file",
    kind: result.kind,
  }));
  renderTree(items, $("fileTree"));
}

async function previewFile(path) {
  const preview = $("filePreview");
  preview.innerHTML = `<div class="empty-state">Loading</div>`;
  const file = await api(`/api/workspace/file?path=${encodeURIComponent(path)}`);
  state.currentPreviewFile = file;
  state.previewRefreshToken = Date.now();
  const backButton = state.lastSummary
    ? `<button class="secondary-button" data-back-summary="1">Back</button>`
    : "";
  const refreshButton = `<button class="icon-button small" type="button" data-refresh-preview="1" title="Reload previewed file" aria-label="Reload previewed file"><svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7M20 11V5m0 6h-6"/></svg></button>`;
  const addButton = `<button class="secondary-button" data-add-context="${escapeAttr(file.path)}">Add to context</button>`;
  const head = `<div class="preview-head"><div class="preview-title">${escapeHtml(file.path)}</div><div class="preview-actions">${backButton}${refreshButton}${addButton}</div></div>`;
  if (file.kind === "image") {
    preview.innerHTML = `${head}<img src="${escapeAttr(cacheBustedPreviewUrl(file.raw_url))}" alt="${escapeAttr(file.path)}" />`;
  } else if (file.kind === "html") {
    renderHtmlPreview(file, state.htmlPreviewMode || "interactive", head);
  } else if (file.kind === "pdf") {
    const rawUrl = cacheBustedPreviewUrl(`/api/workspace/raw?path=${encodeURIComponent(file.path)}`);
    preview.innerHTML = `
      ${head}
      <iframe
        class="pdf-preview-frame"
        src="${escapeAttr(rawUrl)}"
        title="${escapeAttr(file.path)}"
        referrerpolicy="no-referrer"
      ></iframe>
      <details class="extracted-source">
        <summary>Extracted text</summary>
        <pre>${escapeHtml(file.content || "")}</pre>
      </details>
    `;
  } else if (file.kind === "document") {
    preview.innerHTML = `${head}<pre>${escapeHtml(file.content || "No text extracted.")}</pre>`;
  } else if (file.kind === "binary") {
    if (/\.(mp4|webm|mov|mp3|wav|ogg|m4a)$/i.test(file.path)) {
      const tag = /\.(mp3|wav|ogg|m4a)$/i.test(file.path) ? "audio" : "video";
      preview.innerHTML = `${head}<${tag} controls preload="metadata" style="width:100%" src="/api/workspace/raw?path=${encodeURIComponent(file.path)}"></${tag}><button class="secondary-button compact-button" id="openMediaVideo">Open in Video</button>`;
      $("openMediaVideo").onclick = () => window.VideoUI?.openMedia(file.path);
    } else preview.innerHTML = `${head}<div class="empty-state">Binary file</div>`;
  } else {
    preview.innerHTML = `${head}<pre>${escapeHtml(file.content || "")}</pre>`;
  }
}

function cacheBustedPreviewUrl(url) {
  if (!url) return "";
  const separator = url.includes("?") ? "&" : "?";
  return `${url}${separator}preview_t=${encodeURIComponent(state.previewRefreshToken || Date.now())}`;
}

async function openSystemBrowser(url, workspacePath = null) {
  try {
    await api("/api/system-browser/open", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Local-Agent-Control": "1" },
      body: JSON.stringify(workspacePath !== null
        ? { path: workspacePath }
        : { url: new URL(url, window.location.href).href }),
    });
  } catch (error) { alert(`Could not open system browser: ${error.message}`); }
}

function renderHtmlPreview(file, mode = "interactive", headHtml = "") {
  state.htmlPreviewMode = mode === "safe" ? "safe" : "interactive";
  const preview = $("filePreview");
  const rawUrl = cacheBustedPreviewUrl(file.preview_url);
  const previewPolicy = state.settings?.preview_network_policy || "follow-browser";
  const effectivePolicy = {"local-assets": "Local + approved assets", "unrestricted": "Unrestricted network"}[file.preview_network_policy] || "Local only";
  const sandbox = state.htmlPreviewMode === "interactive"
    ? "allow-same-origin allow-scripts allow-forms allow-downloads allow-modals allow-pointer-lock"
    : "";
  const backButton = state.lastSummary
    ? `<button class="secondary-button" data-back-summary="1">Back</button>`
    : "";
  const refreshButton = `<button class="icon-button small" type="button" data-refresh-preview="1" title="Reload previewed file" aria-label="Reload previewed file"><svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7M20 11V5m0 6h-6"/></svg></button>`;
  const head = headHtml || `<div class="preview-head"><div class="preview-title">${escapeHtml(file.path)}</div><div class="preview-actions">${backButton}${refreshButton}<button class="secondary-button" data-add-context="${escapeAttr(file.path)}">Add to context</button></div></div>`;
  preview.innerHTML = `
    ${head}
    <form class="preview-address-row" data-preview-address-form><input aria-label="Workspace HTML path" name="path" value="${escapeAttr(file.path)}" placeholder="Workspace HTML path" /><button class="secondary-button" type="submit">Open</button></form>
    <div class="html-preview-toolbar" role="toolbar" aria-label="HTML preview mode">
      <button class="secondary-button ${state.htmlPreviewMode === "interactive" ? "active" : ""}" type="button" data-html-preview-mode="interactive">Interactive</button>
      <button class="secondary-button ${state.htmlPreviewMode === "safe" ? "active" : ""}" type="button" data-html-preview-mode="safe">Safe</button>
      <a class="secondary-button html-open-link" href="${escapeAttr(rawUrl)}" target="_blank" rel="noopener noreferrer">Open full tab</a>
      <button class="secondary-button" type="button" data-system-browser-path="${escapeAttr(file.path)}" title="Open the original local HTML file in your system-default browser, without preview restrictions">System browser</button>
      <label class="html-preview-network">Preview network
        <select data-preview-network aria-label="Preview network">
          <option value="local-only" ${previewPolicy === "local-only" ? "selected" : ""}>Local only</option>
          <option value="local-assets" ${previewPolicy === "local-assets" ? "selected" : ""}>Local + approved assets</option>
          <option value="unrestricted" ${previewPolicy === "unrestricted" ? "selected" : ""}>Unrestricted network</option>
        </select>
      </label>
      <button class="secondary-button" type="button" data-preview-settings>Asset settings</button>
    </div>
    <p class="html-preview-note">${escapeHtml(effectivePolicy)} · Separate preview origin. ${state.htmlPreviewMode === "safe" ? "Scripts disabled." : "Own browser storage; approved local servers allowed."}${previewPolicy === "unrestricted" ? " Pages may send data to public and private servers." : ""}</p>
    <iframe
      class="html-preview-frame"
      src="${escapeAttr(rawUrl)}"
      title="${escapeAttr(file.path)}"
      sandbox="${escapeAttr(sandbox)}"
      referrerpolicy="no-referrer"
    ></iframe>
    <details class="html-source">
      <summary>Source</summary>
      <pre>${escapeHtml(file.content || "")}</pre>
    </details>
  `;
}

async function refreshWorkspaceIndex(showPreview = true) {
  if (showPreview) {
    activateTab("preview");
    $("filePreview").innerHTML = `<div class="empty-state">Indexing workspace</div>`;
  }
  const summary = await api("/api/workspace/index", { method: "POST", body: "{}" });
  if (showPreview) renderWorkspaceSummary(summary, "Workspace index refreshed");
  return summary;
}

async function showWorkspaceSummary() {
  activateTab("preview");
  $("filePreview").innerHTML = `<div class="empty-state">Loading workspace summary</div>`;
  const summary = await api("/api/workspace/summary");
  renderWorkspaceSummary(summary, "Workspace summary");
}

function renderWorkspaceSummary(summary, title) {
  state.lastSummary = { summary, title };
  const kindRows = Object.entries(summary.by_kind || {})
    .map(([kind, count]) => `<span class="stat-pill">${escapeHtml(kind)} ${count}</span>`)
    .join("");
  const extensionRows = Object.entries(summary.by_extension || {})
    .slice(0, 10)
    .map(([extension, count]) => `<span class="stat-pill">${escapeHtml(extension)} ${count}</span>`)
    .join("");
  const recent = renderSummaryFiles(summary.recent_files || []);
  const largest = renderSummaryFiles(summary.largest_files || []);
  $("filePreview").innerHTML = `
    <div class="summary-panel">
      <div class="preview-head">
        <div>
          <div class="preview-title">${escapeHtml(title)}</div>
          <div class="preview-meta">${escapeHtml(summary.indexed_at ? `Indexed ${summary.indexed_at}` : "Index ready")}</div>
        </div>
        <button class="secondary-button" data-refresh-index="1">Refresh</button>
      </div>
      <pre class="summary-text">${escapeHtml(summary.summary_text || "")}</pre>
      <div class="summary-stats">
        <div><strong>${summary.file_count || 0}</strong><span>files</span></div>
        <div><strong>${formatBytes(summary.total_bytes || 0)}</strong><span>total size</span></div>
        <div><strong>${summary.skipped || 0}</strong><span>skipped</span></div>
      </div>
      <div class="summary-group">
        <h3>Kinds</h3>
        <div class="stat-pills">${kindRows || `<span class="muted">No indexed files</span>`}</div>
      </div>
      <div class="summary-group">
        <h3>Extensions</h3>
        <div class="stat-pills">${extensionRows || `<span class="muted">No extensions</span>`}</div>
      </div>
      <div class="summary-grid">
        <section>
          <h3>Recent</h3>
          ${recent}
        </section>
        <section>
          <h3>Largest</h3>
          ${largest}
        </section>
      </div>
    </div>
  `;
}

function renderSummaryFiles(files) {
  if (!files.length) return `<div class="empty-list">No files</div>`;
  return `
    <div class="summary-file-list">
      ${files
        .map(
          (file) => `
            <button class="summary-file" data-path="${escapeAttr(file.path)}" data-type="file">
              <span>${escapeHtml(file.path)}</span>
              <small>${escapeHtml(file.kind)} &middot; ${formatBytes(file.size || 0)}</small>
            </button>
          `
        )
        .join("")}
    </div>
  `;
}

function addContext(path) {
  if (!state.contextFiles.includes(path)) {
    state.contextFiles.push(path);
  }
  renderContext();
}

function removeContext(path) {
  state.contextFiles = state.contextFiles.filter((item) => item !== path);
  renderContext();
}

function renderContext() {
  $("contextBar").innerHTML = state.contextFiles
    .map(
      (path) => `
        <span class="context-pill">
          ${escapeHtml(path)}
          <button data-remove-context="${escapeAttr(path)}" title="Remove context" aria-label="Remove context">x</button>
        </span>
      `
    )
    .join("");
}

async function suggestContext() {
  const message = $("messageInput").value.trim();
  if (!message) {
    $("contextSuggestions").innerHTML = `<span class="muted">Type a prompt first so I can suggest matching workspace files.</span>`;
    return;
  }
  const data = await api(`/api/context/suggest?q=${encodeURIComponent(message)}&max_results=6`);
  const root = $("contextSuggestions");
  const results = data.results || [];
  root.innerHTML = results.length
    ? results.map((item) => `
        <button class="context-suggestion" data-add-context="${escapeAttr(item.path)}">
          <strong>${escapeHtml(item.name || item.path)}</strong>
          <span>${escapeHtml(item.excerpt || item.path || "")}</span>
        </button>
      `).join("")
    : `<span class="muted">No context suggestions</span>`;
}

async function streamChat(path, payload, onEvent, signal) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      detail = (await response.json()).detail || detail;
    } catch (_) {
      detail = await response.text();
    }
    throw new Error(detail);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const events = buffer.split("\n\n");
    buffer = events.pop() || "";
    for (const rawEvent of events) {
      const lines = rawEvent.split("\n").filter((line) => line.startsWith("data:"));
      if (!lines.length) continue;
      const data = lines.map((line) => line.slice(5).trim()).join("\n");
      if (!data) continue;
      onEvent(JSON.parse(data));
    }
  }
}

function tokenNumber(value) {
  const number = Number(value || 0);
  return Number.isFinite(number) ? Math.max(0, Math.round(number)).toLocaleString() : "0";
}

async function requestContextCompaction(status = $("composerCommandStatus")) {
  if (state.compactBusy) return false;
  if (!state.currentChat) {
    status.textContent = "Open a chat first.";
    return false;
  }
  const chatId = state.currentChat;
  status.dataset.chatId = chatId;
  state.compactBusy = true;
  try {
    const result = await api(`/api/chats/${chatId}/compact-context`, { method: "POST", body: "{}" });
    if (state.currentChat !== chatId) return false;
    status.textContent = result.active_generation
      ? "Compaction queued for the next model round."
      : "Compaction queued before the next prompt is processed.";
    return true;
  } catch (error) {
    status.textContent = `Compaction failed: ${error.message}`;
    return false;
  } finally {
    state.compactBusy = false;
  }
}

function isCompactCommand() {
  return $("messageInput").value.trim() === "/compact";
}

async function runComposerCommand() {
  const input = $("messageInput");
  if (await requestContextCompaction() && isCompactCommand()) {
    input.value = "";
    input.dispatchEvent(new Event("input"));
  }
}

async function sendMessage(options = {}) {
  if (!options.existingMessage && !options.continueMessage && isCompactCommand()) return runComposerCommand();
  if (state.isGenerating) return;
  const input = $("messageInput");
  const existingMessage = options.existingMessage || null;
  const continuing = options.continueMessage || null;
  const message = continuing ? "Continue the interrupted task (+50 rounds)." : existingMessage ? String(existingMessage.content || "").trim() : input.value.trim();
  const contextFiles = continuing ? [] : existingMessage
    ? [...(existingMessage.metadata?.context_files || [])]
    : [...state.contextFiles];
  if (!message || !state.currentChat) return;
  $("composerCommandStatus").textContent = "";
  if (!existingMessage && !continuing) input.value = "";
  const root = $("messages");
  if (!existingMessage) {
    const userNode = document.createElement("article");
    userNode.className = "message user";
    userNode.innerHTML = `<div class="message-chrome"><span class="message-label">Prompt</span></div><div class="message-content">${escapeHtml(message)}</div>`;
    root.appendChild(userNode);
  }
  const pendingNode = document.createElement("article");
  pendingNode.className = "message assistant";
  pendingNode.innerHTML = `<div class="message-chrome"><span class="message-label">Result</span></div><div class="message-content"></div>`;
  root.appendChild(pendingNode);
  const chatId = state.currentChat;
  state.activeRunView = { chatId, node: pendingNode };
  const progress = LiveProgress.mount(pendingNode.querySelector(".message-content"), root, state.settings);
  root.scrollTop = root.scrollHeight;
  state.abortController = new AbortController();
  state.stopRequested = false;
  setGenerating(true);
  try {
    let result = null;
    await streamChat(
      `/api/chats/${chatId}/send-stream`,
      {
        message,
        context_files: contextFiles,
        existing_message_id: existingMessage?.id || null,
        continue_message_id: continuing?.id || null,
      },
      (event) => {
        progress.update(event);
        if (event.type === "skill" && state.currentChat === chatId) window.SkillUI?.refreshActive();
        if (event.rollover && state.currentChat === chatId) $("composerCommandStatus").textContent = "";
        if (event.type === "execution_approval" && state.currentChat === chatId) {
          api(`/api/chats/${chatId}/pending`).then(items => { if (state.currentChat === chatId) renderPending(items); }).catch(error => setStatus(error.message, false));
        }
        if (event.type === "model_lifecycle") setStatus(event.text, event.ok);
        if (event.type === "error") throw new Error(event.error || "Generation failed.");
        if (event.type === "final") { result = event.result; state.executionNetworkGrant = null; }
      },
      state.abortController.signal
    );
    if (!result) throw new Error("No final response received.");
    state.activeRunView = null;
    pendingNode.innerHTML = `<div class="message-chrome"><span class="message-label">Result</span></div><div class="message-content">${renderAssistantContent(result.assistant, result.reasoning, result.agent_trace)}</div>`;
    if (state.currentChat === chatId) {
      state.toolLog = result.tool_log || [];
      $("toolLog").textContent = JSON.stringify(state.toolLog, null, 2);
      renderExecutionArtifacts();
      renderPending(result.pending_actions || []);
    }
    await loadChats();
  } catch (error) {
    state.activeRunView = null;
    pendingNode.classList.add("error");
    const content = state.stopRequested || error.name === "AbortError" ? "Stopped." : `Error: ${escapeHtml(error.message)}`;
    pendingNode.innerHTML = `<div class="message-chrome"><span class="message-label">Result</span></div><div class="message-content">${content}</div>`;
    await loadCurrentChat();
  } finally {
    progress.stop();
    try {
      const query = $("fileSearch").value.trim();
      if (query) await searchFiles(query);
      else await loadTree();
    } catch (_) {
      // A file-list refresh should never leave the composer stuck.
    }
    state.abortController = null;
    state.stopRequested = false;
    state.executionNetworkGrant = null;
    renderPendingNotice();
    setGenerating(false);
    runQueuedPrompt();
  }
}

async function handleSendButton() {
  if (isCompactCommand()) return runComposerCommand();
  if (state.isGenerating) {
    await stopGeneration();
    return;
  }
  sendMessage();
}

function queueCurrentPrompt() {
  const input = $("messageInput");
  const message = input.value.trim();
  if (!message) return;
  state.queuedPrompt = {
    message,
    contextFiles: [...state.contextFiles],
  };
  input.value = "";
  renderQueueStatus();
}

function renderQueueStatus() {
  const node = $("queueStatus");
  if (!state.queuedPrompt) {
    node.innerHTML = "";
    return;
  }
  node.innerHTML = `
    <span>Queued next prompt</span>
    <button data-clear-queue="1" title="Clear queued prompt" aria-label="Clear queued prompt">x</button>
  `;
}

function pendingDescription(action) {
  const p = {...action.payload, ...action.preview};
  if (action.action_type === "execution_permission" && p.kind === "blender_live") {
    return {title:"Allow live Blender edits for this run?", target:"Dedicated local editor",
      detail:p.reason, approve:"Allow live edits", decline:"Decline edits"};
  }
  if (action.action_type === "execution_permission" && p.kind === "large_copy") {
    const size = (p.bytes / 1024 ** 3).toFixed(2) + " GiB";
    const count = Number.isInteger(p.file_count) ? p.file_count.toLocaleString() + " files. " : "";
    return {title: "Copy " + size + " into the script sandbox?", target: p.scope,
      detail: [p.reason, count + "Originals stay in place; the working copy can remain on disk."].filter(Boolean).join(". "),
      approve: "Approve " + size + " copy", decline: "Decline copy"};
  }
  if (action.action_type === "execution_permission" && p.kind === "internet") {
    return {title: "Allow scripts public internet access for this run?", target: p.reason,
      detail: "Scripts could send project data. LAN and unapproved local services stay blocked.", approve: "Allow internet", decline: "Decline access"};
  }
  const labels = {create: "Create file", modify: "Modify file", truncate: "Truncate file", delete: "Delete",
    delete_file: "Delete", image_sidecars: "Write caption sidecars", execution_changes: "Apply file changes"};
  const label = labels[p.operation] || labels[action.action_type] || action.action_type.replaceAll("_", " ");
  const paths = (p.files || []).filter(f => f.state !== "applied").slice(0, 3).map(f => f.path).join(", ");
  return {title: label, target: p.path || paths, detail: p.summary || p.error || "",
    approve: "Approve " + label.toLowerCase(), decline: "Decline"};
}

function renderPendingNotice() {
  const node = $("pendingNotice");
  if (!node) return;
  const grant = state.executionNetworkGrant?.chat_id === state.currentChat ? state.executionNetworkGrant : null;
  const revoke = grant ? '<button class="danger-button compact-button" data-revoke-execution="1" title="Close script internet connections and revoke access for the rest of this run">Revoke script internet</button>' : '';
  if (!state.pendingActions.length) {
    node.innerHTML = revoke + (state.pendingError ? `<span class="preview-error">${escapeHtml(state.pendingError)}</span>` : "");
    return;
  }
  const count = state.pendingActions.length;
  const first = pendingDescription(state.pendingActions[0]);
  node.innerHTML = `
    <div class="inline-approval-copy"><strong>${count > 1 ? `Next of ${count}: ` : ""}${escapeHtml(first.title)}</strong>
      ${first.target ? `<code>${escapeHtml(first.target)}</code>` : ""}
      ${first.detail ? `<span>${escapeHtml(first.detail)}</span>` : ""}</div>
    <button class="secondary-button compact-button" data-review-pending="1">Review</button>
    <button class="primary-button compact-button" data-approve-first-pending="1">${escapeHtml(first.approve)}</button>
    ${count > 1 ? `<button class="primary-button compact-button" data-approve-all-pending="1" title="Approve only the requests currently shown in this chat">Approve all (${count})</button>` : ""}
    <button class="danger-button compact-button" data-cancel-first-pending="1">${escapeHtml(first.decline)}</button>
    ${state.pendingError ? `<span class="preview-error">${escapeHtml(state.pendingError)}</span>` : ""}
    ${revoke}
  `;
  node.querySelectorAll("button:not([data-review-pending])").forEach(button => { button.disabled = state.pendingApprovalBusy; });
}

async function runQueuedPrompt() {
  if (!state.queuedPrompt) return;
  const queued = state.queuedPrompt;
  state.queuedPrompt = null;
  renderQueueStatus();
  await sendPrompt(queued.message, queued.contextFiles);
}

async function stopGeneration() {
  state.stopRequested = true;
  const chatId = state.activeRunView?.chatId || state.currentChat;
  const controller = state.abortController;
  if (chatId) {
    try {
      await api(`/api/chats/${chatId}/stop`, { method: "POST", body: "{}" });
    } catch {
      controller?.abort();
    }
  }
}

function setGenerating(isGenerating) {
  state.isGenerating = isGenerating;
  syncModelControls();
  const button = $("sendButton");
  button.classList.toggle("stop-button", isGenerating);
  button.title = isGenerating
    ? "Click: stop\nCtrl+Enter: queue next prompt"
    : "Enter: send\nShift+Enter: new line\nCtrl+Enter while running: queue next";
  button.setAttribute("aria-label", isGenerating ? "Stop" : "Send");
  button.innerHTML = isGenerating
    ? `<svg viewBox="0 0 24 24"><path d="M7 7h10v10H7z"/></svg><span class="send-tooltip">Click stops<br />Ctrl+Enter queues</span>`
    : `<svg viewBox="0 0 24 24"><path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4 20-7z"/></svg><span class="send-tooltip">Enter sends<br />Shift+Enter newline<br />Ctrl+Enter queues</span>`;
}

async function rerunMessage(index) {
  const message = state.messages[index];
  const prompt = message?.role === "user" ? message : previousPromptFor(index);
  if (!prompt) return;
  await rerunPrompt(prompt);
}

async function rerunPrompt(prompt, editedContent = null) {
  if (!prompt || !state.currentChat || state.isGenerating) return;
  const prepared = await api(`/api/chats/${encodeURIComponent(state.currentChat)}/rerun`, {
    method: "POST",
    body: JSON.stringify({ message_id: prompt.id, edited_content: editedContent }),
  });
  state.currentChat = prepared.chat.id;
  state.editingMessageId = null;
  await loadChats();
  await loadCurrentChat();
  await sendMessage({ existingMessage: prepared.prompt });
}

async function branchMessage(index) {
  const message = state.messages[index];
  if (!message || !state.currentChat) return;
  let editedContent = null;
  if (state.editingMessageId === message.id && message.role === "user") {
    const input = document.querySelector(`[data-edit-input="${CSS.escape(message.id)}"]`);
    editedContent = input?.value.trim() || null;
  }
  const result = await api(`/api/chats/${state.currentChat}/branch`, {
    method: "POST",
    body: JSON.stringify({ message_id: message.id, edited_content: editedContent }),
  });
  state.currentChat = result.chat.id;
  state.editingMessageId = null;
  await loadChats();
}

async function sendPrompt(message, contextFiles = state.contextFiles) {
  if (!message.trim() || !state.currentChat) return;
  $("messageInput").value = message;
  const oldContext = state.contextFiles;
  state.contextFiles = contextFiles;
  renderContext();
  await sendMessage();
  state.contextFiles = oldContext;
  renderContext();
}

async function copyMessage(index) {
  const message = state.messages[index];
  if (!message) return;
  await navigator.clipboard.writeText(message.content);
}

async function deleteMessage(id) {
  await api(`/api/messages/${id}`, { method: "DELETE" });
  await loadCurrentChat();
}

async function savePrompt(id) {
  const input = document.querySelector(`[data-edit-input="${CSS.escape(id)}"]`);
  if (!input) return null;
  const content = input.value.trim();
  if (!content) return null;
  const result = await api(`/api/messages/${id}`, {
    method: "PATCH",
    body: JSON.stringify({ content }),
  });
  state.editingMessageId = null;
  await loadCurrentChat();
  return result.message;
}

function renderPending(actions) {
  state.pendingActions = actions;
  renderPendingNotice();
  const root = $("pendingActions");
  const errorHtml = state.pendingError ? `<div class="pending-card error-card">${escapeHtml(state.pendingError)}</div>` : "";
  if (!actions.length) {
    root.innerHTML = errorHtml + `<div class="empty-state">No pending actions</div>`;
    return;
  }
  const bulkHtml = actions.length > 1 ? `<div class="pending-actions-row"><button class="primary-button compact-button" data-approve-all-pending="1" title="Approve only the requests currently shown in this chat">Approve all (${actions.length})</button></div>` : "";
  root.innerHTML = errorHtml + bulkHtml + actions
    .map(
      (action) => `
        <div class="pending-card">
          <div class="pending-head">
            <div>
              <strong>${escapeHtml(action.action_type)}</strong>
              <div class="pending-path">${escapeHtml(action.preview?.path || action.payload?.path || "")}</div>
            </div>
            <span class="pending-status">Pending</span>
          </div>
          ${renderActionPreview(action)}
          <details class="pending-raw">
            <summary>Raw action</summary>
            <pre>${escapeHtml(JSON.stringify(action.payload, null, 2))}</pre>
          </details>
          <div class="pending-actions-row">
            <button class="primary-button" data-approve="${action.id}">Approve</button>
            <button class="danger-button" data-reject="${action.id}">Cancel</button>
          </div>
        </div>
      `
    )
    .join("");
  root.querySelectorAll("button").forEach(button => { button.disabled = state.pendingApprovalBusy; });
}

function renderExecutionArtifacts() {
  const root = $("executionArtifacts");
  if (!root) return;
  const artifacts = [];
  for (const entry of state.toolLog || []) {
    const result = entry.result || {};
    if (result.screenshot_path) {
      artifacts.push({
        path: result.screenshot_path,
        title: `${entry.tool || "Execution"} screenshot`,
      });
    }
  }
  root.innerHTML = artifacts.length
    ? artifacts.map((artifact) => `
      <div class="backup-row">
        <div>
          <strong>${escapeHtml(artifact.title)}</strong>
          <span>${escapeHtml(artifact.path)}</span>
        </div>
        <button class="secondary-button compact-button" data-preview-artifact="${escapeAttr(artifact.path)}">Preview</button>
      </div>
    `).join("")
    : "";
}

function renderActionPreview(action) {
  const preview = action.preview;
  if (!preview) {
    return `<div class="pending-preview muted">No preview available.</div>`;
  }
  if (!preview.ok) {
    return `<div class="pending-preview preview-error">${escapeHtml(preview.error || "Preview failed.")}</div>`;
  }
  if (preview.operation === "execution_permission") {
    if (preview.kind === "blender_live") return `<div class="pending-preview"><strong>Allow live Blender edits for this run?</strong><p>${escapeHtml(preview.reason)}</p></div>`;
    const warning = preview.kind === "internet"
      ? "Allow scripts public HTTP(S) access for this run? Scripts may send project data. LAN, unapproved localhost and the agent API stay blocked."
      : `Copy ${(preview.bytes / 1024 ** 3).toFixed(1)} GiB into the isolated working copy for this run?`;
    return `<div class="pending-preview"><strong>${escapeHtml(warning)}</strong><p>${escapeHtml(preview.reason || "")}</p></div>`;
  }
  if (preview.operation === "execution_changes") {
    return `<div class="pending-preview"><strong>${escapeHtml(preview.summary)}</strong><pre class="diff-preview">${(preview.files || []).map(item => escapeHtml(`${item.change_type}: ${item.path} [${item.state}]${item.reason ? " - " + item.reason : ""}`)).join("\n")}</pre>${preview.diff ? `<details><summary>Text changes${preview.diff_truncated ? " (truncated)" : ""}</summary><pre class="diff-preview">${renderDiff(preview.diff)}</pre></details>` : ""}</div>`;
  }
  if (preview.diff) {
    return `
      <div class="pending-preview">
        <div class="preview-summary">${escapeHtml(preview.summary || "")}</div>
        <pre class="diff-preview">${renderDiff(preview.diff)}</pre>
        ${preview.diff_truncated ? `<div class="preview-note">Diff truncated for display.</div>` : ""}
      </div>
    `;
  }
  if (preview.directory_entries?.length) {
    return `
      <div class="pending-preview">
        <div class="preview-summary">${escapeHtml(preview.summary || "")}</div>
        <pre class="diff-preview">${preview.directory_entries.map((entry) => `<span class="diff-delete">- ${escapeHtml(entry)}</span>`).join("\n")}</pre>
        ${preview.truncated ? `<div class="preview-note">Directory listing truncated.</div>` : ""}
      </div>
    `;
  }
  return `
    <div class="pending-preview">
      <div class="preview-summary">${escapeHtml(preview.summary || "No text diff available.")}</div>
    </div>
  `;
}

function renderDiff(diff) {
  return diff
    .split("\n")
    .map((line) => {
      const escaped = escapeHtml(line);
      if (line.startsWith("+") && !line.startsWith("+++")) return `<span class="diff-add">${escaped}</span>`;
      if (line.startsWith("-") && !line.startsWith("---")) return `<span class="diff-delete">${escaped}</span>`;
      if (line.startsWith("@@")) return `<span class="diff-hunk">${escaped}</span>`;
      if (line.startsWith("+++") || line.startsWith("---")) return `<span class="diff-file">${escaped}</span>`;
      return `<span>${escaped}</span>`;
    })
    .join("\n");
}

async function approveAction(id) {
  await approvePendingActions([id]);
}

async function approveAllPendingActions() {
  if (state.pendingApprovalBusy || state.pendingActions.length < 2) return;
  const actions = state.pendingActions.slice();
  const types = actions.map(action => { const d = pendingDescription(action); return [d.title, d.target].filter(Boolean).join(": "); }).join("\n");
  if (!confirm(`Approve all ${actions.length} pending actions in this chat?\n\nActions: ${types}\n\nOnly these existing requests will be approved. Future requests still need approval.`)) return;
  await approvePendingActions(actions.map(action => action.id));
}

async function approvePendingActions(ids) {
  if (state.pendingApprovalBusy || !ids.length) return;
  const chatId = state.currentChat;
  state.pendingApprovalBusy = true;
  state.pendingError = "";
  renderPending(state.pendingActions);
  let completed = 0;
  try {
    for (const id of ids) {
      if (state.currentChat !== chatId) break;
      const approval = await api(`/api/actions/${id}/approve`, { method: "POST", body: "{}" });
      if (approval.result?.kind === "internet") state.executionNetworkGrant = approval.result;
      completed += 1;
      if (state.currentChat === chatId) {
        state.pendingActions = state.pendingActions.filter(action => action.id !== id);
        renderPending(state.pendingActions);
      }
    }
  } catch (error) {
    if (state.currentChat === chatId) {
      state.pendingError = `Approval stopped after ${completed} of ${ids.length} actions: ${error.message}. Remaining requests were not approved.`;
    }
  } finally {
    if (state.currentChat === chatId) {
      try {
        await loadTree();
        if (!state.isGenerating) await loadCurrentChat();
      } catch (error) {
        state.pendingError = [state.pendingError, `Refresh failed: ${error.message}. ${completed} action(s) completed; reload to check the current status.`].filter(Boolean).join(" ");
      }
    }
    state.pendingApprovalBusy = false;
    renderPending(state.pendingActions);
  }
}

async function approveFirstPendingAction() {
  const action = state.pendingActions[0];
  if (!action) return;
  await approveAction(action.id);
  showPendingActions();
}

async function cancelAction(id) {
  if (state.pendingApprovalBusy) return;
  state.pendingError = "";
  try {
    await api(`/api/actions/${id}/cancel`, { method: "POST", body: "{}" });
    if (state.isGenerating) renderPending(await api(`/api/chats/${state.currentChat}/pending`));
    else await loadCurrentChat();
  } catch (error) {
    state.pendingError = `Cancel failed: ${error.message}`;
    renderPending(state.pendingActions);
  }
}

async function cancelFirstPendingAction() {
  const action = state.pendingActions[0];
  if (!action) return;
  await cancelAction(action.id);
  showPendingActions();
}

async function cancelPendingMessage(index) {
  if (state.pendingApprovalBusy) return;
  const message = state.messages[index];
  const ids = message?.metadata?.pending_action_ids || [];
  for (const id of ids) {
    await api(`/api/actions/${id}/cancel`, { method: "POST", body: "{}" }).catch(() => {});
  }
  if (message?.id) await deleteMessage(message.id);
}

async function rejectAction(id) {
  if (state.pendingApprovalBusy) return;
  state.pendingError = "";
  try {
    await api(`/api/actions/${id}/reject`, { method: "POST", body: "{}" });
    if (state.isGenerating) renderPending(await api(`/api/chats/${state.currentChat}/pending`));
    else await loadCurrentChat();
  } catch (error) {
    state.pendingError = `Reject failed: ${error.message}`;
    renderPending(state.pendingActions);
  }
}

function showPendingActions() {
  $("app").classList.remove("collapsed-inspector");
  $("showInspector").classList.add("hidden");
  activateTab("actions");
}

async function loadLogs() {
  const data = await api("/api/logs?limit=200");
  state.appLogs = data.items || [];
  $("backupList").innerHTML = "";
  $("toolLog").textContent = JSON.stringify({ tool_log: state.toolLog, app_logs: state.appLogs }, null, 2);
}

async function loadBackups() {
  const data = await api("/api/backups");
  state.backups = data.items || [];
  $("backupList").innerHTML = state.backups.length
    ? state.backups.map((backup) => `
        <div class="backup-row">
          <div>
            <strong>${escapeHtml(backup.original_path)}</strong>
            <span>${escapeHtml(backup.operation)} · ${escapeHtml(backup.created_at)}${backup.restored_at ? " · restored" : ""}</span>
          </div>
          <button class="secondary-button compact-button" data-restore-backup="${backup.id}">Restore</button>
        </div>
      `).join("")
    : `<div class="empty-state">No backups yet</div>`;
  $("toolLog").textContent = JSON.stringify({ backups: state.backups }, null, 2);
  activateTab("log");
}

async function restoreBackup(id) {
  await api(`/api/backups/${id}/restore`, { method: "POST", body: "{}" });
  await loadTree();
  await loadBackups();
}

async function uploadFiles(files) {
  if (!files.length) return;
  const form = new FormData();
  [...files].forEach((file) => form.append("files", file));
  form.append("target_dir", "");
  await api("/api/workspace/upload", { method: "POST", body: form });
  await loadTree();
}

async function uploadContextFiles(files) {
  const list = [...(files || [])].filter((file) => file && file.size >= 0);
  if (!list.length || state.isUploadingContext) return;
  state.isUploadingContext = true;
  $("contextSuggestions").innerHTML = `<span class="muted">Attaching ${list.length} file${list.length === 1 ? "" : "s"}...</span>`;
  try {
    const form = new FormData();
    list.forEach((file) => form.append("files", file));
    const result = await api("/api/context/upload", { method: "POST", body: form });
    for (const path of result.files || []) addContext(path);
    $("contextSuggestions").innerHTML = `<span class="muted">Attached ${result.files?.length || 0} file${(result.files?.length || 0) === 1 ? "" : "s"} to this prompt.</span>`;
    setTimeout(() => {
      if ($("contextSuggestions").textContent.startsWith("Attached")) $("contextSuggestions").innerHTML = "";
    }, 2200);
  } catch (error) {
    $("contextSuggestions").innerHTML = `<span class="muted">Attach failed: ${escapeHtml(error.message)}</span>`;
  } finally {
    state.isUploadingContext = false;
    $("contextUploadInput").value = "";
  }
}

function clipboardFiles(event) {
  const items = [...(event.clipboardData?.items || [])];
  const files = [];
  for (const item of items) {
    if (item.kind !== "file") continue;
    const file = item.getAsFile();
    if (!file) continue;
    files.push(file.name ? file : namedClipboardFile(file));
  }
  return files;
}

async function normalizeClipboardFiles(files) {
  const normalized = [];
  for (const file of files) {
    if (file.type?.startsWith("image/")) {
      normalized.push(await normalizeClipboardImage(file));
    } else {
      normalized.push(file);
    }
  }
  return normalized;
}

async function normalizeClipboardImage(file) {
  const maxSide = 2048;
  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
    const width = Math.max(1, Math.round(bitmap.width * scale));
    const height = Math.max(1, Math.round(bitmap.height * scale));
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(bitmap, 0, 0, width, height);
    bitmap.close?.();
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
    if (!blob) return namedClipboardFile(file);
    return new File([blob], `clipboard-${new Date().toISOString().replace(/[:.]/g, "-")}.png`, { type: "image/png" });
  } catch (_) {
    return namedClipboardFile(file);
  }
}

function namedClipboardFile(file) {
  const extension = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "text/html": ".html",
    "text/plain": ".txt",
  }[file.type] || "";
  return new File([file], `clipboard-${new Date().toISOString().replace(/[:.]/g, "-")}${extension}`, { type: file.type || "application/octet-stream" });
}

function bindEvents() {
  $("newChat").addEventListener("click", async () => {
    const chat = await api("/api/chats", { method: "POST", body: "{}" });
    state.currentChat = chat.id;
    await loadChats();
  });

  $("workspaceButton").addEventListener("click", async () => {
    await loadWorkspaces();
    $("workspaceDialog").showModal();
  });

  $("workspaceSelect").addEventListener("change", async (event) => {
    await api(`/api/workspaces/${event.target.value}/activate`, { method: "POST", body: "{}" });
    state.currentChat = null;
    state.contextFiles = [];
    stopImagePolling();
    resetImagePanelState();
    renderContext();
    await loadHealth();
    await loadChats();
    await loadTree();
  });

  $("chatList").addEventListener("click", async (event) => {
    const deleteButton = event.target.closest("[data-delete-chat]");
    if (deleteButton) {
      event.stopPropagation();
      await deleteChat(deleteButton.dataset.deleteChat);
      return;
    }
    const button = event.target.closest("[data-chat]");
    if (!button) return;
    await openChat(button.dataset.chat);
  });

  $("chatList").addEventListener("contextmenu", (event) => {
    const item = event.target.closest("[data-chat-item]");
    if (!item) return;
    event.preventDefault();
    showChatContextMenu(event, item.dataset.chatItem, item);
  });

  $("chatList").addEventListener("keydown", (event) => {
    if (event.key !== "ContextMenu" && !(event.shiftKey && event.key === "F10")) return;
    const button = event.target.closest("[data-chat]");
    if (!button) return;
    event.preventDefault();
    showChatContextMenu(event, button.dataset.chat, button);
  });

  $("fileTree").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-path]");
    if (!button) return;
    if (button.dataset.type === "directory") {
      toggleFolder(button.dataset.path);
      return;
    }
    await previewFile(button.dataset.path);
  });

  $("fileTree").addEventListener("contextmenu", (event) => {
    const button = event.target.closest("[data-path]");
    if (!button) return;
    event.preventDefault();
    showFileContextMenu(event, button.dataset.path, button, button.dataset.type === "directory");
  });

  $("fileTree").addEventListener("keydown", (event) => {
    if (event.key !== "ContextMenu" && !(event.shiftKey && event.key === "F10")) return;
    const button = event.target.closest("[data-path]");
    if (!button) return;
    event.preventDefault();
    showFileContextMenu(event, button.dataset.path, button, button.dataset.type === "directory");
  });

  $("contextMenu").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-context-index]");
    if (!button) return;
    const item = state.contextMenuActions[Number(button.dataset.contextIndex)];
    closeContextMenu();
    try {
      await item?.action?.();
    } catch (error) {
      window.alert(error.message || "The action could not be completed.");
    }
  });

  $("contextMenu").addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeContextMenu();
      return;
    }
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    const buttons = [...$("contextMenu").querySelectorAll("button:not(:disabled)")];
    const current = buttons.indexOf(document.activeElement);
    const delta = event.key === "ArrowDown" ? 1 : -1;
    buttons[(current + delta + buttons.length) % buttons.length]?.focus();
  });

  document.addEventListener("pointerdown", (event) => {
    if (!event.target.closest("#contextMenu")) closeContextMenu();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeContextMenu();
  });
  window.addEventListener("resize", closeContextMenu);
  window.addEventListener("blur", closeContextMenu);

  $("filePreview").addEventListener("click", async (event) => {
    const external = event.target.closest("[data-system-browser], [data-system-browser-path]");
    if (external) { await openSystemBrowser(external.dataset.systemBrowser, external.dataset.systemBrowserPath ?? null); return; }
    if (event.target.closest("[data-preview-settings]")) {
      fillSettings();
      $("settingsDialog").showModal();
      const section = $("browserAllowedAssetHostsInput").closest("details");
      section.open = true;
      $("browserAllowedAssetHostsInput").scrollIntoView({ block: "center" });
      $("browserAllowedAssetHostsInput").focus();
      return;
    }
    const refresh = event.target.closest("[data-refresh-preview]");
    if (refresh && state.currentPreviewFile?.path) {
      await previewFile(state.currentPreviewFile.path);
      return;
    }
    const htmlMode = event.target.closest("[data-html-preview-mode]");
    if (htmlMode && state.currentPreviewFile?.kind === "html") {
      renderHtmlPreview(state.currentPreviewFile, htmlMode.dataset.htmlPreviewMode);
      return;
    }
    const button = event.target.closest("[data-add-context]");
    if (button) addContext(button.dataset.addContext);
  });

  $("filePreview").addEventListener("change", async (event) => {
    const select = event.target.closest("[data-preview-network]");
    if (!select || state.currentPreviewFile?.kind !== "html") return;
    select.disabled = true;
    try {
      if (select.value === "unrestricted" && !confirm("Allow this preview to contact public and private servers? Uploaded data can leave the preview. Agent API access remains blocked.")) {
        select.value = state.settings.preview_network_policy;
        return;
      }
      await savePartialSettings({ preview_network_policy: select.value });
      await previewFile(state.currentPreviewFile.path);
    } catch (error) {
      select.value = state.settings?.preview_network_policy || "follow-browser";
      window.alert(`Could not change preview network: ${error.message}`);
    } finally {
      select.disabled = false;
    }
  });

  $("contextSuggestions").addEventListener("click", (event) => {
    const button = event.target.closest("[data-add-context]");
    if (button) {
      addContext(button.dataset.addContext);
      button.remove();
    }
  });

  $("contextBar").addEventListener("click", (event) => {
    const button = event.target.closest("[data-remove-context]");
    if (button) removeContext(button.dataset.removeContext);
  });

  $("contextUploadInput").addEventListener("change", async (event) => {
    await uploadContextFiles(event.target.files);
  });
  bindComposerAttachments();
  $("sendButton").addEventListener("click", handleSendButton);
  $("messageInput").addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey) return;
    event.preventDefault();
    if (isCompactCommand()) {
      runComposerCommand();
      return;
    }
    if ((event.ctrlKey || event.metaKey) && state.isGenerating) {
      queueCurrentPrompt();
      return;
    }
    if (state.isGenerating) return;
    sendMessage();
  });
  $("queueStatus").addEventListener("click", (event) => {
    if (!event.target.closest("[data-clear-queue]")) return;
    state.queuedPrompt = null;
    renderQueueStatus();
  });

  $("refreshTree").addEventListener("click", loadTree);
  $("fileSort").addEventListener("change", (event) => {
    state.fileSort = event.target.value;
    localStorage.setItem("localAgent.fileSort", state.fileSort);
    updateFileSortControl();
    renderTree(state.fileTreeItems, $("fileTree"));
  });
  $("openWorkspaceFolder").addEventListener("click", async () => {
    await api("/api/workspace/open-folder", { method: "POST", body: "{}" });
  });
  $("summaryWorkspace").addEventListener("click", showWorkspaceSummary);
  $("indexWorkspace").addEventListener("click", () => refreshWorkspaceIndex(true));
  $("uploadInput").addEventListener("change", (event) => uploadFiles(event.target.files));
  bindDropUpload();
  bindPaneResizers();
  bindComposerResizer();
  bindImageDetailsPane();
  bindWorkspaceControls();
  $("fileSearch").addEventListener("input", debounce((event) => searchFiles(event.target.value), 250));

  $("modeSelect").addEventListener("change", async (event) => {
    await savePartialSettings({ active_mode: event.target.value });
  });

  $("modelInput").addEventListener("change", async (event) => {
    try {
      await activateModelSelection(event.target.value);
    } catch (_) {
      // The helper restores the prior selection and reports the server error.
    }
  });

  $("refreshModels").addEventListener("click", () => refreshModels(false));
  $("ejectModel").addEventListener("click", ejectModel);
  $("autoEjectModel").addEventListener("change", async (event) => {
    const checked = event.target.checked;
    state.autoEjectSaving = true;
    syncModelControls();
    try {
      await savePartialSettings({ auto_eject_model_after_run: checked });
    } catch (error) {
      window.alert(`Could not update auto-eject: ${error.message}`);
    } finally {
      state.autoEjectSaving = false;
      syncModelControls();
    }
  });
  $("settingsButton").addEventListener("click", () => {
    fillSettings();
    $("settingsDialog").showModal();
    refreshModels(true);
    api("/api/execution/status").then(result => {
      $("executionSandboxStatus").textContent = result.verified ? "Sandbox verified for saved runtime settings" : result.ok ? "Available; enforcement test runs before execution" : result.error || "Sandbox unavailable";
    }).catch(error => { $("executionSandboxStatus").textContent = error.message; });
  });
  $("modelProviderLmstudio").addEventListener("change", updateModelProviderFields);
  $("modelProviderOpenai").addEventListener("change", updateModelProviderFields);
  $("appPowerButton").addEventListener("click", () => {
    renderAppStatus();
    $("powerDialog").showModal();
    pollAppStatus();
  });
  $("topAllowWebInput").addEventListener("change", (event) => {
    updateCapabilitySetting("allow_web_search", event.target.checked, event.target);
  });
  $("topAllowImageToolsInput").addEventListener("change", (event) => {
    updateCapabilitySetting("allow_image_tools", event.target.checked, event.target);
  });
  $("topAllowVideoToolsInput").addEventListener("change", (event) => {
    updateCapabilitySetting("allow_video_tools", event.target.checked, event.target);
  });
  $("topAllowBrowserToolsInput").addEventListener("change", (event) => {
    updateCapabilitySetting("allow_browser_tools", event.target.checked, event.target);
  });
  $("releaseBrowserResources").addEventListener("click", async () => {
    if (!window.confirm("Close all isolated browser sessions and release Edge resources?")) return;
    try {
      await api("/api/app/release-browser", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Local-Agent-Control": "1" },
        body: "{}",
      });
      state.browserState = null;
      renderBrowserState();
      await pollAppStatus();
    } catch (error) {
      window.alert(`Could not release browser resources: ${error.message}`);
    }
  });
  $("shutdownAgent").addEventListener("click", async () => {
    if (!window.confirm("Shut down the local agent and its Python process? Active generation will be stopped.")) return;
    try {
      const result = await api("/api/app/shutdown", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Local-Agent-Control": "1" },
        body: "{}",
      });
      state.appStatus = { ...(state.appStatus || {}), ...result, status: "stopping" };
      renderAppStatus();
      $("powerDialog").close();
    } catch (error) {
      window.alert(`Could not shut down the agent: ${error.message}`);
    }
  });
  $("suggestContext").addEventListener("click", suggestContext);
  $("refreshLogs").addEventListener("click", loadLogs);
  $("copyLogs").addEventListener("click", () => navigator.clipboard.writeText($("toolLog").textContent || ""));
  $("refreshBackups").addEventListener("click", loadBackups);
  $("backupList").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-restore-backup]");
    if (button) await restoreBackup(button.dataset.restoreBackup);
  });
  $("executionArtifacts").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-preview-artifact]");
    if (button) await previewFile(button.dataset.previewArtifact);
  });
  $("modeEditorSelect").addEventListener("change", renderSelectedModeEditor);
  $("extraPromptEnabled").addEventListener("change", async (event) => {
    if (event.target.checked) await persistExtraPromptBehavior();
    await savePartialSettings({ extra_system_prompt_enabled: event.target.checked });
    renderExtraPromptPanel();
  });
  $("extraPromptSelect").addEventListener("change", async (event) => {
    await selectExtraPrompt(event.target.value);
  });
  $("extraPromptBehavior").addEventListener("change", persistExtraPromptBehavior);
  $("saveExtraPrompt").addEventListener("click", saveExtraPrompt);
  $("saveExtraPromptAs").addEventListener("click", saveExtraPromptAs);
  $("deleteExtraPrompt").addEventListener("click", deleteExtraPrompt);
  $("webProviderInput").addEventListener("change", updateWebProviderFields);
  $("browserNetworkPolicyInput").addEventListener("change", updateBrowserPolicyWarning);
  $("browserBack").addEventListener("click", () => browserControl("back"));
  $("browserAddressForm").addEventListener("submit", (event) => { event.preventDefault(); browserControl("open", { url: $("browserAddress").value.trim() }); });
  window.browserManual = bindManualBrowser({ root: $("browserManual"), screenshot: $("browserScreenshot"), chatId: () => state.currentChat, refresh: loadBrowserState, visible: () => document.querySelector('.tab[data-tab="browser"]')?.classList.contains("active") });
  $("filePreview").addEventListener("submit", async (event) => {
    if (!event.target.matches("[data-preview-address-form]")) return;
    event.preventDefault();
    const path = new FormData(event.target).get("path");
    try { await previewFile(String(path)); } catch (error) { alert(error.message); }
  });
  $("browserReload").addEventListener("click", () => browserControl("reload"));
  $("browserObserve").addEventListener("click", () => browserControl("observe"));
  $("browserSystemOpen").addEventListener("click", () => openSystemBrowser($("browserUrl").textContent));
  $("browserFullPage").addEventListener("click", () => browserControl("observe", { full_page: true }));
  $("browserKeepOpen").addEventListener("change", async (event) => {
    if (!state.currentChat) return;
    await api(`/api/browser/chats/${encodeURIComponent(state.currentChat)}/keep-open`, {
      method: "POST",
      body: JSON.stringify({ keep_open: event.target.checked }),
    });
    await loadBrowserState();
  });
  $("browserClose").addEventListener("click", async () => {
    if (!state.currentChat || !window.confirm("Close this chat's isolated browser session?")) return;
    await api(`/api/browser/chats/${encodeURIComponent(state.currentChat)}/close`, { method: "POST", body: "{}" });
    await loadBrowserState();
  });
  $("browserAddBookmark").addEventListener("click", async () => {
    const url = state.browserState?.url;
    if (!url) return;
    const name = window.prompt("Bookmark name", state.browserState?.title || url);
    if (!name) return;
    const result = await api("/api/browser/bookmarks", {
      method: "POST",
      body: JSON.stringify({ name, url }),
    });
    state.browserBookmarks = result.items || [];
    renderBrowserPanel();
  });
  $("browserTabs").addEventListener("click", async (event) => {
    const switchButton = event.target.closest("[data-browser-switch-tab]");
    const closeButton = event.target.closest("[data-browser-close-tab]");
    if (closeButton) await browserControl("close_tab", { tab_id: closeButton.dataset.browserCloseTab });
    else if (switchButton) await browserControl("switch_tab", { tab_id: switchButton.dataset.browserSwitchTab });
  });
  $("browserBookmarks").addEventListener("click", async (event) => {
    const openButton = event.target.closest("[data-browser-open-bookmark]");
    const deleteButton = event.target.closest("[data-browser-delete-bookmark]");
    if (deleteButton) {
      if (!window.confirm("Delete this browser bookmark?")) return;
      const result = await api(`/api/browser/bookmarks/${encodeURIComponent(deleteButton.dataset.browserDeleteBookmark)}`, { method: "DELETE" });
      state.browserBookmarks = result.items || [];
      renderBrowserPanel();
    } else if (openButton) {
      await browserControl("open", { url: openButton.dataset.browserBookmarkUrl });
    }
  });
  $("imageSessionSelect").addEventListener("change", (event) => activateImageSession(event.target.value));
  $("imageCreateSession").addEventListener("click", async () => {
    const path = $("imageFolderPath").value.trim();
    if (!path) {
      window.alert("Enter a workspace-relative image folder path.");
      return;
    }
    await openImageFolder(path, false);
  });
  $("imageCompletionRule").addEventListener("change", (event) => {
    $("imageSidecarExtension").disabled = event.target.value !== "matching_sidecar";
  });
  $("imageFilter").addEventListener("change", async (event) => {
    state.imageFilter = event.target.value;
    state.imagePage = 1;
    state.selectedImageItemId = null;
    if (state.imageSession) await loadImageSessionDetail(state.imageSession.id);
  });
  $("imageGallery").addEventListener("click", (event) => {
    const button = event.target.closest("[data-image-item]");
    if (!button) return;
    state.selectedImageItemId = button.dataset.imageItem;
    state.imageSheetMode = false;
    renderImagePanel();
  });
  $("imagePagePrevious").addEventListener("click", async () => {
    if (!state.imageSession || state.imagePage <= 1) return;
    state.selectedImageItemId = null;
    await loadImageSessionDetail(state.imageSession.id, { page: state.imagePage - 1 });
  });
  $("imagePageNext").addEventListener("click", async () => {
    if (!state.imageSession || state.imagePage >= state.imagePages) return;
    state.selectedImageItemId = null;
    await loadImageSessionDetail(state.imageSession.id, { page: state.imagePage + 1 });
  });
  $("imagePrevious").addEventListener("click", () => navigateSelectedImage(-1));
  $("imageNext").addEventListener("click", () => navigateSelectedImage(1));
  $("imageFit").addEventListener("click", () => {
    $("imageSelectedPreview").classList.remove("actual-size");
    $("imageFit").classList.add("active");
    $("imageActual").classList.remove("active");
  });
  $("imageActual").addEventListener("click", () => {
    $("imageSelectedPreview").classList.add("actual-size");
    $("imageActual").classList.add("active");
    $("imageFit").classList.remove("active");
  });
  $("imageContactSheet").addEventListener("click", () => {
    state.imageSheetMode = !state.imageSheetMode;
    renderImagePanel();
  });
  $("imageRescan").addEventListener("click", rescanActiveImageSession);
  $("imageSaveCaption").addEventListener("click", saveSelectedCaption);
  $("imageDeleteSession").addEventListener("click", deleteActiveImageSession);
  $("imageOpenTab").addEventListener("click", () => {
    if (state.currentChat) window.open(`/images.html?chat_id=${encodeURIComponent(state.currentChat)}`, "_blank", "noopener");
  });
  $("settingsModelSelect").addEventListener("change", () => {
    $("settingsModelCustomInput").value = "";
  });
  $("saveModePrompt").addEventListener("click", saveModePrompt);
  $("resetModePrompt").addEventListener("click", resetModePrompt);
  $("compactContextNow").addEventListener("click", () => requestContextCompaction($("compactContextStatus")));
  $("settingsDialog").addEventListener("change", (event) => {
    if (event.target.matches('input[type="number"]')) normalizeSettingsNumber(event.target);
  });
  $("testLocalMcp").addEventListener("click", async () => {
    $("testLocalMcp").disabled = true;
    $("localMcpStatus").textContent = "Connecting…";
    try {
      normalizeSettingsNumbers();
      const result = await api("/api/web-search/test-local-mcp", {method: "POST", body: JSON.stringify(localMcpSettings())});
      $("localMcpStatus").textContent = result.ok ? `Connected. Available tools: ${result.tools.join(", ")}` : result.error;
    } catch (error) {
      $("localMcpStatus").textContent = error.message;
    } finally {
      $("testLocalMcp").disabled = false;
    }
  });
  $("testExecutionSandbox").addEventListener("click", async () => {
    $("testExecutionSandbox").disabled = true;
    $("executionSandboxStatus").textContent = "Checking saved runtime settings...";
    try {
      const result = await api("/api/execution/self-test", {method: "POST", headers: {"X-Local-Agent-Control": "1"}});
      $("executionSandboxStatus").textContent = result.ok ? "Verified: files, child processes and network isolated" : result.error || "Sandbox verification failed";
    } catch (error) { $("executionSandboxStatus").textContent = error.message; }
    finally { $("testExecutionSandbox").disabled = false; }
  });
  $("saveSettings").addEventListener("click", async (event) => {
    event.preventDefault();
    if ($("executionModeInput").value === "trusted" && state.settings.execution_mode !== "trusted" && !confirm("Trusted scripts can access your personal files and network and bypass write/delete confirmations. Disable script sandboxing?")) return;
    normalizeSettingsNumbers();
    $("saveSettings").disabled = true;
    try {
      const previousModel = state.settings?.model || "";
      const selectedModel = $("settingsModelCustomInput").value.trim() || $("settingsModelSelect").value;
      const settingsPayload = {
        ...localMcpSettings(),
        model_provider: settingsProvider(),
        openai_base_url: $("openaiBaseUrlInput").value.trim(),
        openai_model: $("openaiModelInput").value.trim(),
        openai_context_tokens: Math.max(0, Number($("openaiContextInput").value || 0)),
        openai_request_timeout_seconds: Math.max(60, Number($("openaiTimeoutInput").value || 900)),
        clear_openai_api_key: $("clearOpenaiTokenInput").checked,
        lmstudio_base_url: $("baseUrlInput").value.trim(),
        unload_other_models_before_load: $("unloadOtherModelsInput").checked,
        lmstudio_request_timeout_seconds: Math.max(60, Number($("lmstudioTimeoutInput").value || 900)),
        web_search_provider: $("webProviderInput").value,
        web_search_endpoint: $("webEndpointInput").value.trim(),
        lmstudio_web_search_plugin: $("webPluginInput").value.trim() || "mcp/web-search",
        valyu_search_type: $("valyuSearchTypeInput").value,
        valyu_response_length: $("valyuResponseLengthInput").value,
        valyu_search_max_price: optionalNumber("valyuSearchMaxPriceInput"),
        valyu_contents_max_price_dollars: optionalNumber("valyuContentsMaxPriceInput"),
        valyu_max_calls_per_turn: Math.max(1, Number($("valyuMaxCallsInput").value || 3)),
        max_history_messages: Math.max(1, Number($("maxHistoryMessagesInput").value || 6)),
        max_tool_rounds: Math.max(1, Number($("maxToolRoundsInput").value || 20)),
        auto_extend_tool_rounds: $("autoExtendToolRoundsInput").checked,
        tool_round_hard_limit: Math.max(1, Number($("toolRoundHardLimitInput").value || 500)),
        model_context_tokens: Math.max(0, Number($("modelContextTokensInput").value || 0)),
        agent_completion_token_limit: Math.max(2048, Number($("agentCompletionTokenLimitInput").value || 24576)),
        staged_completion_token_limit: Math.max(4096, Number($("stagedCompletionTokenLimitInput").value || 32768)),
        context_rollover_enabled: $("contextRolloverEnabledInput").checked,
        context_rollover_threshold_percent: Math.max(60, Math.min(95, Number($("contextRolloverThresholdInput").value || 85))),
        context_rollover_summary_tokens: Math.max(2048, Math.min(16384, Number($("contextRolloverSummaryInput").value || 6144))),
        prefer_staged_writes: $("preferStagedWritesInput").checked,
        max_write_chunk_chars: Math.max(500, Number($("maxWriteChunkCharsInput").value || 8000)),
        tool_result_verbosity: $("toolResultVerbosityInput").value,
        max_file_bytes: Math.max(20000, Number($("maxFileBytesInput").value || 300000)),
        pdf_visual_max_pages: Math.max(1, Number($("pdfVisualMaxPagesInput").value || 4)),
        pdf_visual_dpi: Math.max(96, Number($("pdfVisualDpiInput").value || 144)),
        pdf_ocr_max_pages: Math.max(1, Number($("pdfOcrMaxPagesInput").value || 4)),
        pdf_ocr_dpi: Math.max(120, Number($("pdfOcrDpiInput").value || 180)),
        image_folder_handling: $("imageFolderHandlingInput").value,
        image_managed_threshold: Math.max(1, Math.min(200, Number($("imageManagedThresholdInput").value || 20))),
        image_batch_size: Math.max(1, Math.min(20, Number($("imageBatchSizeInput").value || 8))),
        image_contact_sheet_size: Math.max(4, Math.min(40, Number($("imageContactSheetSizeInput").value || 20))),
        image_model_max_edge: Math.max(512, Math.min(3072, Number($("imageModelEdgeInput").value || 1280))),
        image_model_high_edge: Math.max(512, Math.min(4096, Number($("imageHighEdgeInput").value || 2048))),
        allow_image_tools: $("allowImageToolsInput").checked,
        allow_execution_tools: $("allowExecutionInput").checked,
        allow_video_tools: $("allowVideoInput").checked,
        allow_blender_tools: $("allowBlenderInput").checked,
        allow_blender_live_tools: $("allowBlenderLiveInput").checked,
        allow_godot_tools: $("allowGodotInput").checked,
        godot_storepacks_dir: $("godotStorepacksDirInput").value.trim(),
        blender_executable: $("blenderExecutableInput").value.trim(),
        video_timeout_seconds: Number($("videoTimeoutInput").value) || 900,
        video_render_concurrency: Number($("videoConcurrencyInput").value) || 2,
        scylla_voice: $("scyllaVoiceInput").value,
        scylla_quality: $("scyllaQualityInput").value,
        scylla_pace: Number($("scyllaPaceInput").value),
        execution_mode: $("executionModeInput").value,
        execution_network_policy: $("executionNetworkInput").value,
        execution_allowed_local_origins: $("executionOriginsInput").value.split(/\r?\n/).map(value => value.trim()).filter(Boolean),
        execution_scope: $("executionScopeInput").value.trim() || ".",
        execution_copy_limit_gib: Number($("executionCopyLimitInput").value || 10),
        python_interpreter: $("pythonInterpreterInput").value.trim(),
        skill_node_interpreter: $("skillNodeInterpreterInput").value.trim() || "node",
        execution_timeout_seconds: Math.max(1, Number($("executionTimeoutInput").value || 30)),
        execution_max_output_chars: Math.max(1000, Number($("executionMaxOutputInput").value || 20000)),
        allow_browser_tools: $("allowBrowserToolsInput").checked,
        browser_network_policy: $("browserNetworkPolicyInput").value,
        preview_network_policy: $("previewNetworkPolicyInput").value,
        preview_allowed_local_origins: $("previewAllowedOriginsInput").value.split(/\r?\n/).map(v => v.trim()).filter(Boolean),
        browser_idle_timeout_minutes: Math.max(1, Math.min(240, Number($("browserIdleTimeoutInput").value || 30))),
        browser_action_timeout_seconds: Math.max(5, Math.min(120, Number($("browserActionTimeoutInput").value || 30))),
        browser_allowed_local_origins: $("browserAllowedOriginsInput").value.split(/\r?\n|,/).map((value) => value.trim()).filter(Boolean),
        browser_allowed_asset_hosts: $("browserAllowedAssetHostsInput").value.split(/\r?\n|,/).map((value) => value.trim()).filter(Boolean),
        browser_capture_screenshots: $("browserScreenshotInput").checked,
        browser_allow_downloads: $("browserDownloadsInput").checked,
        browser_allow_local_uploads: $("browserUploadsInput").checked,
        confirm_writes: $("confirmWritesInput").checked,
        confirm_deletes: $("confirmDeletesInput").checked,
        allow_delete: $("allowDeleteInput").checked,
        allow_delete_agent_created: $("allowDeleteAgentCreatedInput").checked,
        allow_web_search: $("allowWebInput").checked,
        clear_lmstudio_api_key: $("clearTokenInput").checked,
        clear_valyu_api_key: $("clearValyuTokenInput").checked,
      };
      const token = $("tokenInput").value.trim();
      if (token) settingsPayload.lmstudio_api_key = token;
      const openaiToken = $("openaiTokenInput").value.trim();
      if (openaiToken) settingsPayload.openai_api_key = openaiToken;
      const valyuToken = $("valyuTokenInput").value.trim();
      if (valyuToken) settingsPayload.valyu_api_key = valyuToken;
      await savePartialSettings(settingsPayload);
      state.serverConnection = null;
      if (settingsPayload.model_provider === "lmstudio" && selectedModel !== previousModel) {
        await activateModelSelection(selectedModel);
      }
      $("settingsDialog").close();
      await loadHealth();
      if (state.settings.model_provider === "openai") await refreshModels(true);
      await loadTree();
      if (state.currentPreviewFile?.kind === "html") await previewFile(state.currentPreviewFile.path);
    } catch (error) {
      window.alert(`Could not save settings: ${error.message}`);
    } finally {
      $("saveSettings").disabled = false;
    }
  });

  $("workspaceList").addEventListener("click", async (event) => {
    const activate = event.target.closest("[data-activate-workspace]");
    const remove = event.target.closest("[data-delete-workspace]");
    if (activate) {
      await api(`/api/workspaces/${activate.dataset.activateWorkspace}/activate`, { method: "POST", body: "{}" });
      $("workspaceDialog").close();
      state.currentChat = null;
      await loadHealth();
      await loadChats();
      await loadTree();
    }
    if (remove) {
      await api(`/api/workspaces/${remove.dataset.deleteWorkspace}`, { method: "DELETE" });
      await loadWorkspaces();
    }
  });
  $("createWorkspace").addEventListener("click", async () => {
    const rootPath = $("workspacePathInput").value.trim();
    if (!rootPath) return;
    await api("/api/workspaces", {
      method: "POST",
      body: JSON.stringify({ name: $("workspaceNameInput").value.trim(), root_path: rootPath }),
    });
    $("workspaceDialog").close();
    state.currentChat = null;
    await loadHealth();
    await loadChats();
    await loadTree();
  });
  $("pickWorkspaceFolder").addEventListener("click", async () => {
    const result = await api("/api/workspaces/pick-folder");
    if (result.path) $("workspacePathInput").value = result.path;
  });

  $("pendingActions").addEventListener("click", async (event) => {
    if (event.target.closest("[data-approve-all-pending]")) return approveAllPendingActions();
    const approve = event.target.closest("[data-approve]");
    const reject = event.target.closest("[data-reject]");
    if (approve) await approveAction(approve.dataset.approve);
    if (reject) await rejectAction(reject.dataset.reject);
  });

  $("pendingNotice").addEventListener("click", async (event) => {
    if (event.target.closest("[data-revoke-execution]")) {
      try {
        await api(`/api/chats/${state.currentChat}/execution/revoke`, {method: "POST", headers: {"X-Local-Agent-Control": "1"}});
        state.executionNetworkGrant = null;
        renderPendingNotice();
      } catch (error) { setStatus(error.message, false); }
      return;
    }
    if (event.target.closest("[data-approve-all-pending]")) return approveAllPendingActions();
    if (event.target.closest("[data-review-pending]")) showPendingActions();
    if (event.target.closest("[data-approve-first-pending]")) await approveFirstPendingAction();
    if (event.target.closest("[data-cancel-first-pending]")) await cancelFirstPendingAction();
  });

  $("filePreview").addEventListener("click", async (event) => {
    const refresh = event.target.closest("[data-refresh-index]");
    const summaryFile = event.target.closest(".summary-file[data-path]");
    const backSummary = event.target.closest("[data-back-summary]");
    if (refresh) await refreshWorkspaceIndex(true);
    if (summaryFile) await previewFile(summaryFile.dataset.path);
    if (backSummary && state.lastSummary) renderWorkspaceSummary(state.lastSummary.summary, state.lastSummary.title);
  });

  $("messages").addEventListener("click", async (event) => {
    const copyCode = event.target.closest("[data-copy-code]");
    if (copyCode) {
      const code = copyCode.closest("pre")?.querySelector("code")?.textContent || "";
      await navigator.clipboard.writeText(code);
      copyCode.textContent = "Copied";
      setTimeout(() => {
        copyCode.textContent = "Copy";
      }, 1200);
      return;
    }
    const changedFile = event.target.closest("[data-changed-file]");
    if (changedFile) {
      activateTab("preview");
      await previewFile(changedFile.dataset.changedFile);
      return;
    }
    const article = event.target.closest("[data-message-id]");
    if (!article) return;
    const id = article.dataset.messageId;
    const index = Number(article.dataset.index);
    const action = event.target.closest("[data-message-action]")?.dataset.messageAction;
    if (action === "rerun") await rerunMessage(index);
    if (action === "continue") await sendMessage({ continueMessage: state.messages[index] });
    if (action === "branch") await branchMessage(index);
    if (action === "copy") await copyMessage(index);
    if (action === "cancel-pending") await cancelPendingMessage(index);
    if (action === "delete") await deleteMessage(id);
    if (action === "edit") {
      state.editingMessageId = id;
      renderMessages(state.messages);
    }
    if (event.target.closest("[data-edit-cancel]")) {
      state.editingMessageId = null;
      renderMessages(state.messages);
    }
    if (event.target.closest("[data-edit-save]")) {
      await savePrompt(id);
    }
    if (event.target.closest("[data-edit-rerun]")) {
      const input = document.querySelector(`[data-edit-input="${CSS.escape(id)}"]`);
      const editedContent = input?.value.trim() || "";
      const prompt = state.messages.find((item) => item.id === id);
      if (prompt && editedContent) await rerunPrompt(prompt, editedContent);
    }
    const reasoningToggle = event.target.closest("[data-toggle-reasoning]");
    if (reasoningToggle) {
      const body = reasoningToggle.closest(".reasoning-block")?.querySelector(".reasoning-body");
      body?.classList.toggle("hidden");
      reasoningToggle.textContent = body?.classList.contains("hidden")
        ? reasoningToggle.textContent.replace("shown", "hidden")
        : reasoningToggle.textContent.replace("hidden", "shown");
    }
    const reasoningCollapse = event.target.closest("[data-collapse-reasoning]");
    if (reasoningCollapse) {
      const block = reasoningCollapse.closest(".reasoning-block");
      const body = block?.querySelector(".reasoning-body");
      const topToggle = block?.querySelector(".reasoning-toggle");
      body?.classList.add("hidden");
      if (topToggle) topToggle.textContent = topToggle.textContent.replace("shown", "hidden");
      block?.scrollIntoView({ block: "nearest" });
    }
  });

  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      activateTab(tab.dataset.tab);
    });
  });

  $("collapseSidebar").addEventListener("click", () => {
    $("app").classList.add("collapsed-sidebar");
    $("showSidebar").classList.remove("hidden");
    applySavedInspectorWidth();
  });
  $("showSidebar").addEventListener("click", () => {
    $("app").classList.remove("collapsed-sidebar");
    $("showSidebar").classList.add("hidden");
    applySavedInspectorWidth();
  });
  $("collapseInspector").addEventListener("click", () => {
    $("app").classList.remove("mobile-inspector-open");
    $("app").classList.add("collapsed-inspector");
    $("showInspector").classList.remove("hidden");
    stopBrowserPolling();
    stopImagePolling();
  });
  $("showInspector").addEventListener("click", () => {
    $("app").classList.add("mobile-inspector-open");
    $("app").classList.remove("collapsed-inspector");
    $("showInspector").classList.add("hidden");
    if (document.querySelector('.tab[data-tab="browser"]')?.classList.contains("active")) startBrowserPolling();
    if (document.querySelector('.tab[data-tab="images"]')?.classList.contains("active")) startImagePolling();
  });
}

function activateTab(tabId) {
  const tab = document.querySelector(`.tab[data-tab="${CSS.escape(tabId)}"]`);
  const panel = $(`${tabId}Tab`);
  if (!tab || !panel) return;
  document.querySelectorAll(".tab").forEach((item) => item.classList.remove("active"));
  document.querySelectorAll(".tab-panel").forEach((item) => item.classList.remove("active"));
  tab.classList.add("active");
  panel.classList.add("active");
  tab.scrollIntoView({ block: "nearest", inline: "nearest" });
  if (tabId === "browser") startBrowserPolling();
  else stopBrowserPolling();
  if (tabId === "images") startImagePolling();
  else stopImagePolling();
  if (tabId === "skills") window.SkillUI?.refresh();
  if (tabId === "video") window.VideoUI?.refresh(true);
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function escapeAttr(value) {
  return escapeHtml(value).replaceAll("`", "&#096;");
}

function renderMarkdown(value) {
  const source = String(value || "").replace(/\r\n/g, "\n");
  const blocks = [];
  const pattern = /(^|\n)(`{2,})([A-Za-z0-9_-]*)[^\n]*\n([\s\S]*?)(?:\n\2[ \t]*(?=\n|$)|$)/g;
  let cursor = 0;
  let match;
  while ((match = pattern.exec(source))) {
    const start = match.index + match[1].length;
    if (start > cursor) blocks.push({ type: "text", text: source.slice(cursor, start) });
    blocks.push({ type: "code", lang: match[3] || "", text: match[4] || "" });
    cursor = pattern.lastIndex;
  }
  if (cursor < source.length) blocks.push({ type: "text", text: source.slice(cursor) });
  if (!blocks.length) blocks.push({ type: "text", text: source });

  return blocks
    .map((block) => {
      if (block.type === "code") {
        const lang = block.lang ? ` data-lang="${escapeAttr(block.lang)}"` : "";
        return `<pre class="md-code"${lang}><button class="code-copy-button code-copy-top" data-copy-code="1" type="button">Copy</button><code>${escapeHtml(block.text)}</code><button class="code-copy-button code-copy-bottom" data-copy-code="1" type="button">Copy</button></pre>`;
      }
      return renderMarkdownText(block.text);
    })
    .join("");
}

function renderMarkdownText(value) {
  const lines = String(value || "").split("\n");
  const html = [];
  let listType = "";
  const closeList = () => {
    if (listType) {
      html.push(`</${listType}>`);
      listType = "";
    }
  };
  for (const line of lines) {
    const heading = line.match(/^(#{1,3})\s+(.+)$/);
    const unordered = line.match(/^\s*[-*]\s+(.+)$/);
    const ordered = line.match(/^\s*\d+[.)]\s+(.+)$/);
    const quote = line.match(/^>\s?(.+)$/);
    if (heading) {
      closeList();
      const level = heading[1].length;
      html.push(`<h${level}>${renderInlineMarkdown(heading[2])}</h${level}>`);
    } else if (unordered) {
      if (listType !== "ul") {
        closeList();
        html.push("<ul>");
        listType = "ul";
      }
      html.push(`<li>${renderInlineMarkdown(unordered[1])}</li>`);
    } else if (ordered) {
      if (listType !== "ol") {
        closeList();
        html.push("<ol>");
        listType = "ol";
      }
      html.push(`<li>${renderInlineMarkdown(ordered[1])}</li>`);
    } else if (quote) {
      closeList();
      html.push(`<blockquote>${renderInlineMarkdown(quote[1])}</blockquote>`);
    } else if (!line.trim()) {
      closeList();
      html.push("");
    } else {
      closeList();
      html.push(renderInlineMarkdown(line));
    }
  }
  closeList();
  return html.join("<br>").replace(/<br><\/(ul|ol)>/g, "</$1>").replace(/<(ul|ol)><br>/g, "<$1>");
}

function renderInlineMarkdown(value) {
  const codeParts = [];
  let html = escapeHtml(value).replace(/`([^`\n]+?)`/g, (_, code) => {
    const token = `@@CODE${codeParts.length}@@`;
    codeParts.push(`<code>${code}</code>`);
    return token;
  });
  html = html
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/__(.+?)__/g, "<strong>$1</strong>")
    .replace(/(^|[\s(])\*(?!\s)(.+?)(?<!\s)\*/g, "$1<em>$2</em>")
    .replace(/(^|[\s(])_(?!\s)(.+?)(?<!\s)_/g, "$1<em>$2</em>");
  codeParts.forEach((code, index) => {
    html = html.replace(`@@CODE${index}@@`, code);
  });
  return html;
}

function renderAgentTrace(trace) {
  if (!Array.isArray(trace) || !trace.length) return "";
  const text = trace
    .map((round) => {
      const lines = [round.kind === "context_rollover"
        ? `Context rollover ${round.rollover_count || String(round.round || "").replace(/^context\s+/, "")}`.trim()
        : `Round ${round.round || "?"}`];
      if (round.skill_events?.length) lines.push(`Skills:\n${round.skill_events.join("\n")}`);
      if (round.reasoning) lines.push(`Thinking:\n${round.reasoning}`);
      if (round.response_warning) lines.push(`Response warning: ${round.response_warning}`);
      if (round.content) lines.push(`Model text:\n${round.content}`);
      if (round.checkpoint) lines.push(`Checkpoint:\n${JSON.stringify(round.checkpoint, null, 2)}`);
      if (round.token_usage) {
        const usage = round.token_usage;
        const tokens = [
          `input ${tokenNumber(usage.prompt_tokens)}`,
          usage.estimated_prompt_tokens ? `estimated ${tokenNumber(usage.estimated_prompt_tokens)}` : "",
          `output ${tokenNumber(usage.completion_tokens)}`,
          usage.reasoning_tokens ? `thinking ${tokenNumber(usage.reasoning_tokens)}` : "",
          `total ${tokenNumber(usage.total_tokens)}${usage.context_limit ? ` / ${tokenNumber(usage.context_limit)} (${Number(usage.context_percent || 0).toFixed(1)}%)` : ""}`,
        ].filter(Boolean);
        if (usage.total_draft_tokens_count) {
          tokens.push(
            `draft ${tokenNumber(usage.accepted_draft_tokens_count)} accepted / ${tokenNumber(usage.total_draft_tokens_count)}`
          );
        }
        lines.push(`Tokens: ${tokens.join(" | ")}`);
      }
      if (Array.isArray(round.tool_calls) && round.tool_calls.length) {
        lines.push(
          "Tool calls:\n" +
            round.tool_calls
              .map((call) => `- ${call.tool || "tool"} ${JSON.stringify(call.arguments || {})}`)
              .join("\n")
        );
      }
      if (Array.isArray(round.tool_results) && round.tool_results.length) {
        lines.push(
          "Tool results:\n" +
            round.tool_results
              .map((item) => `- ${item.tool || "tool"} ${JSON.stringify(item.result || {})}`)
              .join("\n")
        );
      }
      return lines.join("\n\n");
    })
    .join("\n\n---\n\n");
  return `<div class="reasoning-block agent-trace"><button class="reasoning-toggle" data-toggle-reasoning="1">Agent trace hidden</button><div class="reasoning-body hidden"><pre class="trace-pre">${escapeHtml(text)}</pre><button class="reasoning-collapse-bottom" data-collapse-reasoning="1" type="button" title="Collapse agent trace"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 15l6-6 6 6"/></svg><span>Collapse trace</span></button></div></div>`;
}

function renderAssistantContent(value, reasoning = "", agentTrace = null) {
  const parts = String(reasoning || "").trim()
    ? [{ type: "answer", text: String(value || "") }]
    : splitReasoningBlocks(String(value || ""));
  if (String(reasoning || "").trim()) {
    parts.unshift({ type: "reasoning", label: "Thinking", text: String(reasoning).trim() });
  }
  const traceHtml = renderAgentTrace(agentTrace);
  return traceHtml + parts
    .map((part) => {
      if (part.type === "reasoning") {
        return `<div class="reasoning-block"><button class="reasoning-toggle" data-toggle-reasoning="1">${escapeHtml(part.label)} hidden</button><div class="reasoning-body hidden">${renderMarkdown(part.text)}</div></div>`;
      }
      return renderMarkdown(part.text);
    })
    .join("");
}

function splitReasoningBlocks(raw) {
  // Mirrors app/reasoning.py for older saved messages with inline envelopes.
  // Never rescan the final answer or treat quoted examples as channel markers.
  const markers = [];
  const marker = /^(?:<\/?think(?:ing)?\s*>|<\|?channel\|?>\s*(?:analysis|thought|final))/i;
  let i = 0;
  while (i < raw.length) {
    const char = raw[i];
    if (char === "`" || (raw.startsWith("~~~", i) && (i === 0 || raw[i - 1] === "\n"))) {
      let end = i + 1;
      while (raw[end] === char) end++;
      const delimiter = raw.slice(i, end);
      const close = raw.indexOf(delimiter, end);
      i = close < 0 ? raw.length : close + delimiter.length;
      continue;
    }
    if ((char === '"' || char === "'") && (i === 0 || !/[\p{L}\p{N}]/u.test(raw[i - 1]))) {
      let close = i + 1;
      while (close < raw.length && raw[close] !== "\n") {
        if (raw[close] === "\\") { close += 2; continue; }
        if (raw[close] === char) break;
        close++;
      }
      i = raw[close] === char ? close + 1 : i + 1;
      continue;
    }
    if (char === "\\") { i += 2; continue; }
    const match = char === "<" ? raw.slice(i).match(marker) : null;
    if (match) {
      markers.push({ start: i, end: i + match[0].length, token: match[0].toLowerCase() });
      i += match[0].length;
    } else i++;
  }
  const answer = (text) => ({ type: "answer", text });
  const thinking = (text) => ({ type: "reasoning", label: "Thinking", text });
  const first = markers[0];
  const closes = (m) => m.token.startsWith("</") || m.token.endsWith("final");
  if (first && !raw.slice(0, first.start).trim()) {
    if (closes(first)) return [answer(raw.slice(first.end).trim())];
    const end = markers.slice(1).find(closes);
    return [thinking(raw.slice(first.end, end?.start).trim()), ...(end ? [answer(raw.slice(end.end).trim())] : [])]
      .filter((part) => part.text.trim());
  }
  for (const end of markers) {
    if (!end.token.startsWith("</")) continue;
    const lineStart = raw.lastIndexOf("\n", end.start - 1) + 1;
    const newline = raw.indexOf("\n", end.end);
    const lineEnd = newline < 0 ? raw.length : newline;
    if (!raw.slice(lineStart, end.start).trim() && !raw.slice(end.end, lineEnd).trim()) {
      return [thinking(raw.slice(0, end.start).trim()), answer(raw.slice(end.end).trim())].filter((part) => part.text.trim());
    }
  }
  return [answer(raw)];
}

function bindDropUpload() {
  const drop = $("dropUpload");
  ["dragenter", "dragover"].forEach((eventName) => {
    drop.addEventListener(eventName, (event) => {
      event.preventDefault();
      drop.classList.add("drag-over");
    });
  });
  ["dragleave", "drop"].forEach((eventName) => {
    drop.addEventListener(eventName, (event) => {
      event.preventDefault();
      drop.classList.remove("drag-over");
    });
  });
  drop.addEventListener("drop", async (event) => {
    await uploadFiles(event.dataTransfer.files);
  });
  drop.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") $("uploadInput").click();
  });
}

function bindComposerAttachments() {
  const composer = document.querySelector(".composer");
  const input = $("messageInput");
  const hasDraggedFiles = (event) => [...(event.dataTransfer?.types || [])].includes("Files");
  ["dragenter", "dragover"].forEach((eventName) => {
    composer.addEventListener(eventName, (event) => {
      if (!hasDraggedFiles(event)) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
      composer.classList.add("drag-over");
    });
  });
  ["dragleave", "drop"].forEach((eventName) => {
    composer.addEventListener(eventName, (event) => {
      if (eventName === "drop" && hasDraggedFiles(event)) event.preventDefault();
      if (eventName === "dragleave" && composer.contains(event.relatedTarget)) return;
      composer.classList.remove("drag-over");
    });
  });
  composer.addEventListener("drop", async (event) => {
    if (!event.dataTransfer?.files?.length) return;
    await uploadContextFiles(event.dataTransfer.files);
  });
  input.addEventListener("paste", async (event) => {
    const files = clipboardFiles(event);
    if (!files.length) return;
    event.preventDefault();
    await uploadContextFiles(await normalizeClipboardFiles(files));
  });
}

function bindPaneResizers() {
  bindPaneResizer($("leftResizer"), "sidebar");
  bindPaneResizer($("rightResizer"), "inspector");
}

function bindComposerResizer() {
  const handle = $("composerResizer");
  const composer = $("composer");
  const toggle = $("composerToggle");
  const main = composer.closest(".main");
  const topbar = main.querySelector(".topbar");
  const key = "localAgent.composerHeight";
  const collapsedKey = "localAgent.composerCollapsed";
  const saved = Number(localStorage.getItem(key));
  let preferredHeight = Number.isFinite(saved) && saved > 0 ? saved : null;
  let collapsed = localStorage.getItem(collapsedKey) === "1";
  let minHeight = 132;
  let maxHeight = 132;
  toggle.innerHTML = svgIcon("chevron");

  const applyHeight = () => {
    // Leave part of the conversation visible, including on shorter windows.
    const available = main.clientHeight - topbar.offsetHeight - handle.offsetHeight;
    maxHeight = Math.max(72, available - Math.min(120, available * .25));
    minHeight = Math.min(collapsed ? 100 : 132, maxHeight);
    composer.classList.toggle("collapsed", collapsed);
    composer.style.maxHeight = `${collapsed ? Math.min(220, maxHeight) : maxHeight}px`;
    composer.style.height = collapsed || preferredHeight === null ? "" : `${clamp(preferredHeight, minHeight, maxHeight)}px`;
    toggle.setAttribute("aria-expanded", String(!collapsed));
    toggle.setAttribute("aria-label", collapsed ? "Expand prompt area" : "Collapse prompt area");
    toggle.title = collapsed ? "Expand prompt area to previous height" : "Collapse prompt area";
    handle.setAttribute("aria-valuemin", String(Math.round(minHeight)));
    handle.setAttribute("aria-valuemax", String(Math.round(maxHeight)));
    handle.setAttribute("aria-valuenow", String(Math.round(composer.getBoundingClientRect().height)));
  };
  const setHeight = (height) => {
    collapsed = false;
    localStorage.removeItem(collapsedKey);
    preferredHeight = clamp(height, Math.min(132, maxHeight), maxHeight);
    localStorage.setItem(key, String(Math.round(preferredHeight)));
    applyHeight();
  };
  const reset = () => {
    preferredHeight = null;
    collapsed = false;
    localStorage.removeItem(key);
    localStorage.removeItem(collapsedKey);
    applyHeight();
  };
  toggle.addEventListener("click", () => {
    collapsed = !collapsed;
    localStorage.setItem(collapsedKey, collapsed ? "1" : "0");
    applyHeight();
  });
  handle.addEventListener("dblclick", reset);
  handle.addEventListener("keydown", (event) => {
    if (!["ArrowUp", "ArrowDown", "Home", "End", "Enter"].includes(event.key)) return;
    event.preventDefault();
    if (event.key === "Enter") return reset();
    const height = composer.getBoundingClientRect().height;
    setHeight(event.key === "Home" ? minHeight : event.key === "End" ? maxHeight
      : height + (event.key === "ArrowUp" ? 1 : -1) * (event.shiftKey ? 64 : 16));
  });
  handle.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    handle.focus();
    handle.setPointerCapture(event.pointerId);
    const startY = event.clientY;
    const startHeight = composer.getBoundingClientRect().height;
    document.body.classList.add("resizing-composer");
    const move = (next) => {
      if (next.pointerId === event.pointerId) setHeight(startHeight + startY - next.clientY);
    };
    const stop = (next) => {
      if (next.pointerId !== event.pointerId) return;
      document.body.classList.remove("resizing-composer");
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", stop);
      handle.removeEventListener("pointercancel", stop);
      handle.removeEventListener("lostpointercapture", stop);
      if (handle.hasPointerCapture(event.pointerId)) handle.releasePointerCapture(event.pointerId);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", stop);
    handle.addEventListener("pointercancel", stop);
    handle.addEventListener("lostpointercapture", stop);
  });
  new ResizeObserver(applyHeight).observe(main);
  new ResizeObserver(applyHeight).observe(topbar);
  applyHeight();
}

function setImageDetailsCollapsed(collapsed) {
  const workspace = document.querySelector(".image-preview-workspace");
  const toggle = $("imageDetailsToggle");
  if (!workspace || !toggle) return;
  workspace.classList.toggle("details-collapsed", collapsed);
  toggle.setAttribute("aria-expanded", String(!collapsed));
  toggle.setAttribute("aria-label", collapsed ? "Expand details" : "Collapse details");
  toggle.title = collapsed ? "Expand details" : "Collapse details";
  localStorage.setItem("localAgent.imageDetailsCollapsed", collapsed ? "1" : "0");
}

function setImageDetailsHeight(desiredHeight) {
  const workspace = document.querySelector(".image-preview-workspace");
  const navigation = workspace?.querySelector(".image-navigation");
  if (!workspace || !navigation) return 0;
  const maxHeight = Math.max(24, workspace.getBoundingClientRect().height - navigation.getBoundingClientRect().height - 138);
  const height = clamp(desiredHeight, 0, maxHeight);
  document.documentElement.style.setProperty("--image-details-height", `${height}px`);
  if (height >= 24) localStorage.setItem("localAgent.imageDetailsHeight", String(Math.round(height)));
  return height;
}

function bindImageDetailsPane() {
  const handle = $("imageDetailsResizer");
  const toggle = $("imageDetailsToggle");
  const workspace = document.querySelector(".image-preview-workspace");
  if (!handle || !toggle || !workspace) return;

  toggle.addEventListener("click", () => {
    const collapsed = workspace.classList.contains("details-collapsed");
    if (collapsed) {
      const saved = Number(localStorage.getItem("localAgent.imageDetailsHeight"));
      setImageDetailsHeight(Number.isFinite(saved) && saved >= 24 ? saved : 150);
    }
    setImageDetailsCollapsed(!collapsed);
  });

  handle.addEventListener("pointerdown", (event) => {
    if (event.target.closest("button")) return;
    event.preventDefault();
    setImageDetailsCollapsed(false);
    handle.setPointerCapture(event.pointerId);
    document.body.classList.add("resizing-image-details");
    let latestHeight = $("imageDetailsPane").getBoundingClientRect().height;
    const onMove = (moveEvent) => {
      const bounds = workspace.getBoundingClientRect();
      latestHeight = setImageDetailsHeight(bounds.bottom - moveEvent.clientY);
    };
    const onUp = () => {
      document.body.classList.remove("resizing-image-details");
      if (latestHeight < 24) setImageDetailsCollapsed(true);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp, { once: true });
  });

  handle.addEventListener("keydown", (event) => {
    if (!['ArrowUp', 'ArrowDown'].includes(event.key)) return;
    event.preventDefault();
    setImageDetailsCollapsed(false);
    const pane = $("imageDetailsPane");
    const direction = event.key === "ArrowUp" ? 1 : -1;
    const height = setImageDetailsHeight(pane.getBoundingClientRect().height + direction * 16);
    if (height < 24) setImageDetailsCollapsed(true);
  });
}

function bindPaneResizer(handle, pane) {
  handle.addEventListener("pointerdown", (event) => {
    if (window.matchMedia("(max-width: 1080px)").matches) return;
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    document.body.classList.add("resizing-pane");
    const onMove = (moveEvent) => {
      if (pane === "sidebar") {
        const width = clamp(moveEvent.clientX, 220, 560);
        document.documentElement.style.setProperty("--sidebar-width", `${width}px`);
        localStorage.setItem("localAgent.sidebarWidth", String(width));
      } else {
        const maxWidth = inspectorWidthLimit();
        const width = clamp(window.innerWidth - moveEvent.clientX, 280, maxWidth);
        document.documentElement.style.setProperty("--inspector-width", `${width}px`);
        localStorage.setItem("localAgent.inspectorWidth", String(width));
      }
    };
    const onUp = () => {
      document.body.classList.remove("resizing-pane");
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp, { once: true });
  });
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function bindWorkspaceControls() {
  $("toggleFileList").addEventListener("click", () => {
    const workspace = document.querySelector(".workspace-section");
    workspace.classList.toggle("files-collapsed");
    $("toggleFileList").classList.toggle("active", workspace.classList.contains("files-collapsed"));
  });

  const handle = $("workspaceHeightResizer");
  handle.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    document.body.classList.add("resizing-pane");
    const sidebar = $("sidebar");
    const onMove = (moveEvent) => {
      const bounds = sidebar.getBoundingClientRect();
      const height = clamp(bounds.bottom - moveEvent.clientY, 150, Math.max(190, bounds.height - 170));
      document.documentElement.style.setProperty("--workspace-height", `${height}px`);
      localStorage.setItem("localAgent.workspaceHeight", String(Math.round(height)));
    };
    const onUp = () => {
      document.body.classList.remove("resizing-pane");
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp, { once: true });
  });
}

function debounce(fn, delay) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), delay);
  };
}

function formatBytes(value) {
  let amount = Number(value || 0);
  for (const unit of ["B", "KB", "MB", "GB"]) {
    if (amount < 1024 || unit === "GB") {
      return unit === "B" ? `${Math.round(amount)} B` : `${amount.toFixed(1)} ${unit}`;
    }
    amount /= 1024;
  }
  return `${value} B`;
}

async function init() {
  applySavedLayout();
  loadFileSortPreference();
  bindEvents();
  window.SkillUI?.init({ getChat: () => state.currentChat, getGenerating: () => state.isGenerating, api, activateTab, svgIcon });
  window.VideoUI?.init({ getChat: () => state.currentChat, api, activateTab, svgIcon, changed: async () => { await loadTree(); if (!state.isGenerating) await loadCurrentChat(); } });
  window.addEventListener("resize", debounce(applySavedInspectorWidth, 100));
  pollAppStatus();
  document.addEventListener("visibilitychange", () => pollAppStatus());
  const params = new URLSearchParams(window.location.search);
  if (params.get("collapsed") === "1" || window.matchMedia("(max-width: 760px)").matches) {
    $("app").classList.add("collapsed-sidebar");
    $("showSidebar").classList.remove("hidden");
  }
  applySavedInspectorWidth();
  if (params.get("hideRight") === "1") {
    $("app").classList.add("collapsed-inspector");
    $("showInspector").classList.remove("hidden");
  }
  if (params.get("tab")) activateTab(params.get("tab"));
  await loadHealth();
  await loadBrowserBookmarks();
  await loadExtraPrompts();
  await loadModes();
  await loadChats();
  await loadTree();
  if (state.settings.model_provider === "openai") await refreshModels(true);
  if (params.get("preview")) {
    activateTab("preview");
    await previewFile(params.get("preview"));
    if (params.get("openSource") === "1") {
      $("filePreview").querySelectorAll("details").forEach((item) => {
        item.open = true;
      });
    }
  }
}

init().catch((error) => {
  setStatus("App error", false);
  $("messages").innerHTML = `<article class="message assistant error">${escapeHtml(error.message)}</article>`;
});
