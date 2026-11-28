const params = new URLSearchParams(window.location.search);
const chatId = params.get("chat_id") || "";
let browserState = null;
let bookmarks = [];
let timer = null;
let manualController = null;
const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#039;");
}

async function api(path, options = {}) {
  const response = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  if (!response.ok) {
    let detail = response.statusText;
    try { detail = (await response.json()).detail || detail; } catch (_) {}
    throw new Error(detail);
  }
  return response.json();
}

async function refresh() {
  if (!chatId) {
    showError("Missing chat_id in dashboard URL.");
    return;
  }
  try {
    [browserState, { items: bookmarks }] = await Promise.all([
      api(`/api/browser/chats/${encodeURIComponent(chatId)}`),
      api("/api/browser/bookmarks"),
    ]);
    showError("");
    render();
  } catch (error) {
    showError(error.message);
  }
}

function render() {
  const state = browserState || { active: false };
  const active = Boolean(state.active);
  manualController?.render(state);
  $("dashboardTitle").textContent = active ? state.title || "Untitled page" : "Browser closed";
  $("dashboardUrl").textContent = active ? state.url || "about:blank" : "No active page";
  $("dashboardPolicy").textContent = String(state.network_policy || "local-only").replaceAll("-", " ");
  $("dashboardKeepOpen").checked = Boolean(state.keep_open);
  $("dashboardKeepOpen").disabled = !active;
  $("dashboardSystemOpen").disabled = !active || !/^https?:\/\//i.test(state.url || "");
  $("dashboardAddress").value = active && document.activeElement !== $("dashboardAddress") ? state.url || "" : $("dashboardAddress").value;
  const shot = $("dashboardScreenshot");
  shot.classList.toggle("hidden", !active || !state.screenshot_url);
  $("dashboardEmpty").classList.toggle("hidden", active && state.screenshot_url);
  if (active && state.screenshot_url) shot.src = `${state.screenshot_url}${state.screenshot_url.includes("?") ? "&" : "?"}t=${encodeURIComponent(state.updated_at || Date.now())}`;
  for (const id of ["dashboardBack", "dashboardReload", "dashboardObserve", "dashboardFullPage", "dashboardClose"]) $(id).disabled = !active;
  $("dashboardAddBookmark").disabled = !active || !String(state.url || "").startsWith("http");
  $("dashboardTabs").innerHTML = (state.tabs || []).length ? state.tabs.map((tab) => `<div class="browser-list-row ${tab.active ? "active" : ""}"><button data-switch="${esc(tab.id)}" title="${esc(tab.url)}">${esc(tab.url || "about:blank")}</button><button class="icon-button small" data-close-tab="${esc(tab.id)}" title="Close tab">x</button></div>`).join("") : '<div class="muted">No tabs</div>';
  $("dashboardBookmarks").innerHTML = bookmarks.length ? bookmarks.map((item) => `<div class="browser-list-row"><button data-open-bookmark="${esc(item.url)}"><strong>${esc(item.name)}</strong><span>${esc(item.url)}</span></button><button class="icon-button small" data-delete-bookmark="${esc(item.id)}" title="Delete bookmark">x</button></div>`).join("") : '<div class="muted">No bookmarks</div>';
  $("dashboardDownloads").innerHTML = (state.downloads || []).length ? state.downloads.map((item) => `<a class="browser-download" href="${esc(item.preview_url)}" target="_blank" rel="noopener"><strong>${esc(item.name)}</strong><span>${esc(item.mime_type || item.source)}</span></a>`).join("") : '<div class="muted">No downloads</div>';
  $("dashboardLog").textContent = JSON.stringify({ status: state.status, action_log: state.action_log || [], console: state.console || [], page_errors: state.page_errors || [], failed_requests: state.failed_requests || [] }, null, 2);
}

function showError(message) {
  $("dashboardError").textContent = message;
  $("dashboardError").classList.toggle("hidden", !message);
}

async function control(action, extra = {}) {
  try {
    const result = await api(`/api/browser/chats/${encodeURIComponent(chatId)}/control`, { method: "POST", body: JSON.stringify({ action, ...extra }) });
    if (result.ok === false) throw new Error(result.error || result.reason || "Browser action blocked");
    await refresh();
  } catch (error) { showError(error.message); }
}

$("dashboardOpen").addEventListener("click", () => control("open", { url: $("dashboardAddress").value.trim() }));
$("dashboardAddress").addEventListener("keydown", (event) => { if (event.key === "Enter") control("open", { url: event.currentTarget.value.trim() }); });
$("dashboardBack").addEventListener("click", () => control("back"));
$("dashboardReload").addEventListener("click", () => control("reload"));
$("dashboardObserve").addEventListener("click", () => control("observe"));
$("dashboardFullPage").addEventListener("click", () => control("observe", { full_page: true }));
$("dashboardSystemOpen").addEventListener("click", async () => {
  try {
    await api("/api/system-browser/open", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Local-Agent-Control": "1" },
      body: JSON.stringify({ url: browserState?.url }),
    });
    showError("");
  } catch (error) { showError(error.message); }
});
$("dashboardKeepOpen").addEventListener("change", async (event) => { await api(`/api/browser/chats/${encodeURIComponent(chatId)}/keep-open`, { method: "POST", body: JSON.stringify({ keep_open: event.target.checked }) }); await refresh(); });
$("dashboardClose").addEventListener("click", async () => { if (!confirm("Close this isolated browser session?")) return; await api(`/api/browser/chats/${encodeURIComponent(chatId)}/close`, { method: "POST", body: "{}" }); await refresh(); });
$("dashboardAddBookmark").addEventListener("click", async () => { const name = prompt("Bookmark name", browserState?.title || browserState?.url || ""); if (!name) return; await api("/api/browser/bookmarks", { method: "POST", body: JSON.stringify({ name, url: browserState.url }) }); await refresh(); });
$("dashboardTabs").addEventListener("click", (event) => { const close = event.target.closest("[data-close-tab]"); const change = event.target.closest("[data-switch]"); if (close) control("close_tab", { tab_id: close.dataset.closeTab }); else if (change) control("switch_tab", { tab_id: change.dataset.switch }); });
$("dashboardBookmarks").addEventListener("click", async (event) => { const open = event.target.closest("[data-open-bookmark]"); const remove = event.target.closest("[data-delete-bookmark]"); if (remove) { if (!confirm("Delete this bookmark?")) return; await api(`/api/browser/bookmarks/${encodeURIComponent(remove.dataset.deleteBookmark)}`, { method: "DELETE" }); await refresh(); } else if (open) control("open", { url: open.dataset.openBookmark }); });

manualController = bindManualBrowser({ root: $("dashboardManual"), screenshot: $("dashboardScreenshot"), chatId: () => chatId, refresh, visible: () => true });
refresh();
timer = window.setInterval(refresh, 1200);
window.addEventListener("beforeunload", () => window.clearInterval(timer));
