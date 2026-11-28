// Shared human controls for the inspector and standalone browser dashboard.
function bindManualBrowser({ root, screenshot, chatId, refresh, visible }) {
  let manual = false, busy = false;
  root.className = "manual-browser-controls";
  root.innerHTML = `<button type="button" class="secondary-button" data-takeover title="Stop active generation before taking control. Click the screenshot to focus controls; wheel scrolls the page.">Take control</button>
    <span class="muted" data-manual-status></span><div class="manual-inputs hidden">
    <input type="text" aria-label="Text for focused browser field" placeholder="Text for focused field" />
    <button type="button" class="secondary-button" data-text>Type</button>
    <select aria-label="Browser key"><option>Enter</option><option>Tab</option><option>Shift+Tab</option><option>Escape</option><option>Backspace</option><option>Control+A</option><option>ArrowDown</option><option>ArrowUp</option><option>Space</option></select>
    <button type="button" class="secondary-button" data-key>Send key</button></div><div class="settings-warning hidden" data-manual-error></div>`;
  const error = root.querySelector("[data-manual-error]");
  async function send(action, data = {}) {
    if (!chatId() || (busy && action === "refresh")) return;
    const targetChat = chatId();
    while (busy) await new Promise(resolve => setTimeout(resolve, 30));
    if (targetChat !== chatId()) return;
    busy = true;
    try {
      const response = await fetch(`/api/browser/chats/${encodeURIComponent(chatId())}/manual`, {
        method: "POST", headers: {"Content-Type": "application/json", "X-Local-Agent-Control": "1"},
        body: JSON.stringify({ action, ...data }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "Browser action failed");
      if (action !== "refresh") error.classList.add("hidden");
      await refresh();
    } catch (e) { error.textContent = e.message; error.classList.remove("hidden"); }
    finally { busy = false; }
  }
  root.querySelector("[data-takeover]").onclick = () => send(manual ? "release" : "takeover");
  root.querySelector("[data-text]").onclick = () => send("text", { text: root.querySelector("input").value });
  root.querySelector("[data-key]").onclick = () => send("key", { key: root.querySelector("select").value });
  screenshot.tabIndex = 0;
  screenshot.addEventListener("click", event => {
    if (!manual) return;
    const rect = screenshot.getBoundingClientRect();
    const scale = Math.min(rect.width / screenshot.naturalWidth, rect.height / screenshot.naturalHeight);
    const width = screenshot.naturalWidth * scale, height = screenshot.naturalHeight * scale;
    const x = (event.clientX - rect.left - (rect.width - width) / 2) / scale;
    const y = (event.clientY - rect.top - (rect.height - height) / 2) / scale;
    if (x >= 0 && y >= 0 && x < 1440 && y < 900) send("click", { x, y });
  });
  screenshot.addEventListener("wheel", event => {
    if (!manual) return;
    event.preventDefault();
    send("scroll", { amount: event.deltaY * (event.deltaMode === 1 ? 16 : 1) });
  }, { passive: false });
  screenshot.addEventListener("keydown", event => {
    if (!manual) return;
    const key = event.ctrlKey && event.key.toLowerCase() === "a" ? "Control+A" : event.shiftKey && event.key === "Tab" ? "Shift+Tab" : event.key;
    if (["Enter", "Tab", "Shift+Tab", "Escape", "Backspace", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Control+A", "Home", "End", "PageUp", "PageDown"].includes(key)) {
      event.preventDefault(); send("key", { key });
    }
  });
  const timer = setInterval(() => { if (manual && visible() && !document.hidden) send("refresh"); }, 2000);
  window.addEventListener("beforeunload", () => clearInterval(timer));
  return { render(state) {
    manual = Boolean(state.manual_control);
    root.querySelector("[data-takeover]").textContent = manual ? "Return control" : "Take control";
    root.querySelector(".manual-inputs").classList.toggle("hidden", !manual);
    root.querySelector("[data-manual-status]").textContent = manual ? "Manual control" : "";
    screenshot.classList.toggle("manual-active", manual);
  }};
}
