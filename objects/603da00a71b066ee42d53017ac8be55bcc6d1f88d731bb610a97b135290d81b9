const query = new URLSearchParams(window.location.search);
const chatId = query.get("chat_id") || "";

const state = {
  sessions: [],
  session: null,
  items: [],
  page: 1,
  pages: 1,
  filter: "",
  selectedId: null,
  sheetMode: false,
  pollTimer: null,
};

const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: options.body ? { "Content-Type": "application/json" } : {},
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

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function escapeAttr(value) {
  return escapeHtml(value).replaceAll("`", "&#096;");
}

function formatBytes(value) {
  let amount = Number(value || 0);
  for (const unit of ["B", "KB", "MB", "GB"]) {
    if (amount < 1024 || unit === "GB") return unit === "B" ? `${Math.round(amount)} B` : `${amount.toFixed(1)} ${unit}`;
    amount /= 1024;
  }
  return `${value} B`;
}

function statusLabel(status) {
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

function sessionName(session) {
  const folder = String(session.folder_path || ".").split(/[\\/]/).filter(Boolean).pop() || "Workspace";
  return `${folder} (${session.counts?.complete || 0}/${session.counts?.total || 0})`;
}

function selectedItem() {
  return state.items.find((item) => item.id === state.selectedId) || null;
}

async function loadSessions() {
  if (!chatId) throw new Error("The image viewer URL requires a chat_id.");
  const result = await api(`/api/image-sessions/chats/${encodeURIComponent(chatId)}`);
  state.sessions = result.items || [];
  const selected = state.sessions.find((item) => item.id === state.session?.id) || result.active || state.sessions[0] || null;
  if (!selected) {
    state.session = null;
    state.items = [];
    render();
    return;
  }
  await loadDetail(selected.id);
}

async function pollSessions() {
  if (!chatId || document.activeElement === $("viewerCaption")) return;
  const result = await api(`/api/image-sessions/chats/${encodeURIComponent(chatId)}`);
  const sessions = result.items || [];
  const selected = sessions.find((item) => item.id === state.session?.id) || result.active || sessions[0] || null;
  state.sessions = sessions;
  if (!selected) {
    if (state.session) {
      state.session = null;
      state.items = [];
      render();
    }
    return;
  }
  if (!state.session || selected.id !== state.session.id || selected.updated_at !== state.session.updated_at) {
    await loadDetail(selected.id);
  }
}

async function loadDetail(sessionId, page = state.page) {
  const result = await api(`/api/image-sessions/${encodeURIComponent(sessionId)}?chat_id=${encodeURIComponent(chatId)}&status=${encodeURIComponent(state.filter)}&page=${page}&page_size=80`);
  state.session = result.session;
  state.items = result.items || [];
  state.page = result.page || 1;
  state.pages = result.pages || 1;
  if (!state.items.some((item) => item.id === state.selectedId)) {
    state.selectedId = state.items[0]?.id || null;
    state.sheetMode = false;
  }
  const index = state.sessions.findIndex((item) => item.id === state.session.id);
  if (index >= 0) state.sessions[index] = state.session;
  render();
}

function render() {
  $("viewerBackToApp").href = chatId ? `/?tab=images` : "/";
  $("viewerSessionSelect").innerHTML = state.sessions.length
    ? state.sessions.map((session) => `<option value="${escapeAttr(session.id)}">${escapeHtml(sessionName(session))}</option>`).join("")
    : '<option value="">No sessions</option>';
  $("viewerSessionSelect").disabled = !state.sessions.length;
  if (state.session) $("viewerSessionSelect").value = state.session.id;
  $("viewerEmpty").classList.toggle("hidden", Boolean(state.session));
  $("viewerContent").classList.toggle("hidden", !state.session);
  $("viewerRescan").disabled = !state.session;
  if (!state.session) return;

  const session = state.session;
  const counts = session.counts || {};
  const folderPath = session.folder_path || ".";
  const folderName = String(folderPath).split(/[\\/]/).filter(Boolean).pop() || "Images";
  $("viewerTitle").textContent = folderName;
  $("viewerPath").textContent = folderPath === folderName ? "" : folderPath;
  $("viewerPath").classList.toggle("hidden", folderPath === folderName);
  document.querySelector(".image-dashboard-identity").title = folderPath;
  $("viewerCounts").innerHTML = [
    ["Total", counts.total || 0, "total"], ["Pending", counts.pending || 0, "pending"],
    ["Complete", counts.complete || 0, "complete"], ["Missing", counts.missing || 0, "missing"],
    ["Skipped", counts.skipped || 0, "skipped"], ["Conflicts", counts.conflict || 0, "conflict"],
    ["Errors", counts.error || 0, "error"],
  ].map(([label, value, status]) => `<div class="image-count image-status-${status}"><strong>${value}</strong><span>${label}</span></div>`).join("");
  $("viewerManifestJson").href = session.manifest_json_url || "#";
  $("viewerManifestCsv").href = session.manifest_csv_url || "#";
  $("viewerFilter").value = state.filter;
  $("viewerPageLabel").textContent = `${state.page} / ${state.pages}`;
  $("viewerPagePrevious").disabled = state.page <= 1;
  $("viewerPageNext").disabled = state.page >= state.pages;

  $("viewerGallery").innerHTML = state.items.length
    ? state.items.map((item) => `
      <button class="image-thumb ${item.id === state.selectedId && !state.sheetMode ? "selected" : ""} image-status-${escapeAttr(item.status)}" type="button" data-image-item="${escapeAttr(item.id)}" title="${escapeAttr(item.error || item.path)}">
        <img src="${escapeAttr(item.thumbnail_url)}" loading="lazy" alt="" />
        <span class="image-thumb-name"><b>${item.ordinal}</b>${escapeHtml(item.name)}</span>
        <span class="image-thumb-status">${escapeHtml(statusLabel(item.status))}</span>
      </button>`).join("")
    : '<div class="empty-state image-gallery-empty">No images match this filter.</div>';

  const item = selectedItem();
  const image = $("viewerImage");
  if (state.sheetMode) {
    const size = Math.max(1, Number(session.contact_sheet_size || 20));
    const page = item ? Math.ceil(Number(item.ordinal || 1) / size) : 1;
    image.src = `/api/image-sessions/${encodeURIComponent(session.id)}/contact-sheets/${page}?chat_id=${encodeURIComponent(chatId)}&t=${encodeURIComponent(session.updated_at || Date.now())}`;
    image.alt = `Contact sheet ${page}`;
    image.classList.remove("hidden");
    $("viewerPlaceholder").classList.add("hidden");
    $("viewerMetadata").textContent = `Contact sheet ${page} of ${Math.max(1, Math.ceil((counts.total || 0) / size))}`;
  } else if (item) {
    const joiner = item.raw_url.includes("?") ? "&" : "?";
    image.src = `${item.raw_url}${joiner}t=${encodeURIComponent(item.mtime || session.updated_at || Date.now())}`;
    image.alt = item.name;
    image.classList.remove("hidden");
    $("viewerPlaceholder").classList.add("hidden");
    $("viewerMetadata").innerHTML = `<strong>${escapeHtml(item.name)}</strong><span>${item.width || "?"} x ${item.height || "?"} · ${escapeHtml(item.image_mode || item.extension || "image")} · ${formatBytes(item.size)}</span>${item.frames > 1 ? `<span>${item.frames} frames</span>` : ""}${item.error ? `<span class="error-text">${escapeHtml(item.error)}</span>` : ""}`;
  } else {
    image.removeAttribute("src");
    image.classList.add("hidden");
    $("viewerPlaceholder").classList.remove("hidden");
    $("viewerMetadata").textContent = "";
  }

  const index = state.items.indexOf(item);
  $("viewerPrevious").disabled = index <= 0;
  $("viewerNext").disabled = index < 0 || index >= state.items.length - 1;
  $("viewerSheet").classList.toggle("active", state.sheetMode);
  const sidecarMode = session.completion_rule === "matching_sidecar" && item && !state.sheetMode;
  $("viewerCaptionLabel").classList.toggle("hidden", !sidecarMode);
  $("viewerSaveCaption").classList.toggle("hidden", !sidecarMode);
  if (sidecarMode && document.activeElement !== $("viewerCaption")) $("viewerCaption").value = item.summary || "";
  $("viewerStatus").innerHTML = item && !state.sheetMode
    ? `<strong>${escapeHtml(statusLabel(item.status))}</strong><span>${escapeHtml(item.output_path || "Status-only session")}</span>`
    : "";
}

async function activateSession(sessionId) {
  await api(`/api/image-sessions/${encodeURIComponent(sessionId)}/activate?chat_id=${encodeURIComponent(chatId)}`, { method: "POST", body: "{}" });
  state.session = state.sessions.find((item) => item.id === sessionId) || null;
  state.page = 1;
  state.selectedId = null;
  state.sheetMode = false;
  await loadSessions();
}

function navigate(delta) {
  const index = state.items.indexOf(selectedItem());
  const item = state.items[index + delta];
  if (!item) return;
  state.selectedId = item.id;
  state.sheetMode = false;
  render();
}

async function saveCaption() {
  const item = selectedItem();
  const content = $("viewerCaption").value.trim();
  if (!state.session || !item || !content) return;
  await api(`/api/image-sessions/${encodeURIComponent(state.session.id)}/items/${encodeURIComponent(item.id)}/sidecar?chat_id=${encodeURIComponent(chatId)}`, {
    method: "PUT",
    body: JSON.stringify({ content }),
  });
  await loadDetail(state.session.id);
}

function applySavedPaneWidths() {
  const manifestWidth = Number(localStorage.getItem("localAgent.imageManifestWidth"));
  const captionWidth = Number(localStorage.getItem("localAgent.imageCaptionWidth"));
  if (Number.isFinite(manifestWidth) && manifestWidth > 0) {
    document.documentElement.style.setProperty("--image-manifest-width", `${manifestWidth}px`);
  }
  if (Number.isFinite(captionWidth) && captionWidth > 0) {
    document.documentElement.style.setProperty("--image-caption-width", `${captionWidth}px`);
  }
}

function resizeDashboardPane(pane, desiredWidth) {
  const grid = document.querySelector(".image-dashboard-grid");
  const manifest = document.querySelector(".image-manifest-pane");
  const caption = document.querySelector(".image-caption-pane");
  const bounds = grid.getBoundingClientRect();
  const otherWidth = (pane === "manifest" ? caption : manifest).getBoundingClientRect().width;
  const minWidth = pane === "manifest" ? 150 : 200;
  const maxWidth = Math.max(minWidth, bounds.width - otherWidth - 272);
  const width = Math.min(maxWidth, Math.max(minWidth, desiredWidth));
  const cssName = pane === "manifest" ? "--image-manifest-width" : "--image-caption-width";
  const storageName = pane === "manifest" ? "localAgent.imageManifestWidth" : "localAgent.imageCaptionWidth";
  document.documentElement.style.setProperty(cssName, `${width}px`);
  localStorage.setItem(storageName, String(Math.round(width)));
}

function bindPaneResizer(handle, pane) {
  handle.addEventListener("pointerdown", (event) => {
    if (window.matchMedia("(max-width: 680px)").matches) return;
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    document.body.classList.add("resizing-image-dashboard");
    const grid = document.querySelector(".image-dashboard-grid");
    const onMove = (moveEvent) => {
      const bounds = grid.getBoundingClientRect();
      const desired = pane === "manifest" ? moveEvent.clientX - bounds.left : bounds.right - moveEvent.clientX;
      resizeDashboardPane(pane, desired);
    };
    const onUp = () => {
      document.body.classList.remove("resizing-image-dashboard");
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp, { once: true });
  });
  handle.addEventListener("keydown", (event) => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key) || window.matchMedia("(max-width: 680px)").matches) return;
    event.preventDefault();
    const current = (pane === "manifest" ? document.querySelector(".image-manifest-pane") : document.querySelector(".image-caption-pane")).getBoundingClientRect().width;
    const direction = event.key === "ArrowRight" ? 1 : -1;
    resizeDashboardPane(pane, current + (pane === "manifest" ? direction : -direction) * 16);
  });
}

function bindEvents() {
  bindPaneResizer($("viewerManifestResizer"), "manifest");
  bindPaneResizer($("viewerCaptionResizer"), "caption");
  $("viewerSessionSelect").addEventListener("change", (event) => activateSession(event.target.value));
  $("viewerFilter").addEventListener("change", async (event) => {
    state.filter = event.target.value;
    state.page = 1;
    state.selectedId = null;
    await loadDetail(state.session.id);
  });
  $("viewerGallery").addEventListener("click", (event) => {
    const button = event.target.closest("[data-image-item]");
    if (!button) return;
    state.selectedId = button.dataset.imageItem;
    state.sheetMode = false;
    render();
  });
  $("viewerPagePrevious").addEventListener("click", () => state.page > 1 && loadDetail(state.session.id, state.page - 1));
  $("viewerPageNext").addEventListener("click", () => state.page < state.pages && loadDetail(state.session.id, state.page + 1));
  $("viewerPrevious").addEventListener("click", () => navigate(-1));
  $("viewerNext").addEventListener("click", () => navigate(1));
  $("viewerFit").addEventListener("click", () => {
    $("viewerImage").classList.remove("actual-size");
    $("viewerFit").classList.add("active");
    $("viewerActual").classList.remove("active");
  });
  $("viewerActual").addEventListener("click", () => {
    $("viewerImage").classList.add("actual-size");
    $("viewerActual").classList.add("active");
    $("viewerFit").classList.remove("active");
  });
  $("viewerSheet").addEventListener("click", () => {
    state.sheetMode = !state.sheetMode;
    render();
  });
  $("viewerSaveCaption").addEventListener("click", saveCaption);
  $("viewerRescan").addEventListener("click", async () => {
    if (!state.session) return;
    await api(`/api/image-sessions/${encodeURIComponent(state.session.id)}/rescan?chat_id=${encodeURIComponent(chatId)}`, { method: "POST", body: "{}" });
    await loadSessions();
  });
  $("viewerCloseSession").addEventListener("click", async () => {
    if (!state.session || !window.confirm("Close this session? Source images and sidecars will remain untouched.")) return;
    await api(`/api/image-sessions/${encodeURIComponent(state.session.id)}?chat_id=${encodeURIComponent(chatId)}`, { method: "DELETE" });
    state.session = null;
    state.selectedId = null;
    await loadSessions();
  });
}

async function init() {
  applySavedPaneWidths();
  bindEvents();
  await loadSessions();
  state.pollTimer = window.setInterval(() => pollSessions().catch(() => {}), 3000);
}

init().catch((error) => {
  $("viewerEmpty").textContent = error.message;
  $("viewerEmpty").classList.remove("hidden");
  $("viewerContent").classList.add("hidden");
});
