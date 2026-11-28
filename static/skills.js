/* Library management stays separate from chat invocation and ordinary attachments. */
(() => {
  let bridge, catalog = { items: [], sources: [], errors: [] }, active = [], selected = "", preview = null;
  let refreshId = 0, detailId = 0, pickerIndex = 0, pickerItems = [];
  let importBusy = false;
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const query = () => bridge.getChat() ? `chat_id=${encodeURIComponent(bridge.getChat())}` : "";
  const scoped = (path) => path + (path.includes("?") ? "&" : "?") + query();
  const request = (path, options = {}) => bridge.api(path, { ...options, headers: {
    ...(options.body instanceof FormData ? {} : { "Content-Type": "application/json" }), "X-Local-App-Control": "1",
  } });
  const json = (method, body) => ({ method, body: JSON.stringify(body) });
  const usable = (i) => i.enabled && i.trusted && !i.shadowed_by && !i.blocked.length;
  const invocationLabel = (i) => i.auto_invocable ? (i.user_invocable ? "Automatic + explicit" : "Automatic only") : (i.user_invocable ? "Explicit only" : "Invocation disabled");
  const status = (text, error = false, id = "skillStatus") => { el(id).textContent = text; el(id).classList.toggle("skill-error", error); };
  const action = (fn, id = "skillStatus") => async (event) => {
    try { await fn(event); } catch (error) { status(error.message, true, id); }
  };

  async function refresh() {
    if (!bridge) return;
    const generation = ++refreshId;
    try {
      const data = await request(scoped("/api/skills"));
      if (generation !== refreshId) return;
      catalog = data;
      render();
      await refreshActive();
      if (selected) await detail(selected);
    } catch (error) { status(error.message, true); }
  }

  async function refreshActive() {
    if (!bridge) return;
    const chat = bridge.getChat();
    try {
      const data = chat ? await request(`/api/chats/${encodeURIComponent(chat)}/skills`) : { items: [] };
      if (chat !== bridge.getChat()) return;
      active = data.items;
      el("activeSkillsBar").innerHTML = active.map(i => `<span class="active-skill ${i.error ? "skill-error" : ""}" title="${esc(i.error || `${i.root} | ${i.version.slice(0, 10)}`)}"><button data-skill-show="${esc(i.id)}" type="button">/${esc(i.name)}</button><button type="button" data-skill-remove="${esc(i.id)}" aria-label="Remove ${esc(i.name)} from chat" title="Remove from this chat">&times;</button></span>`).join("");
      el("skillsTabButton").classList.toggle("skills-active", active.length > 0);
      el("skillsTabButton").title = active.length ? `${active.length} active chat skill(s)` : "Skill library";
    } catch (error) { status(error.message, true); }
  }

  function render() {
    const filter = el("skillSearch").value.toLowerCase();
    el("skillSources").innerHTML = catalog.sources.map(source => `<div class="skill-source-row"><label title="Approve this source for automatic skill discovery and use"><input type="checkbox" data-source="${esc(source.id)}" ${source.approved ? "checked" : ""} /><span>${esc(source.scope)}${source.exists ? "" : " (not present)"}</span></label><code title="${esc(source.path)}">${esc(source.path)}</code>${source.custom ? `<button class="icon-button small" data-source-remove="${esc(source.id)}" title="Remove library source, not its files" aria-label="Remove library source">${bridge.svgIcon("trash")}</button>` : ""}</div>`).join("");
    const items = catalog.items.filter(i => `${i.name} ${i.description}`.toLowerCase().includes(filter));
    el("skillList").innerHTML = items.map(i => `<div class="skill-row ${i.id === selected ? "selected" : ""}"><input type="checkbox" data-skill-enabled="${esc(i.id)}" aria-label="Enable ${esc(i.name)}" title="Enable or disable this skill without deleting files" ${i.enabled ? "checked" : ""} /><button class="skill-select" type="button" data-skill-detail="${esc(i.id)}"><strong>${esc(i.name)}</strong><span>${esc(i.description)}</span><small>${esc(i.scope)} &middot; ${i.blocked.length ? "Unsupported features" : i.shadowed_by ? "Shadowed" : !i.trusted ? "Needs approval" : !i.enabled ? "Disabled" : invocationLabel(i)}</small></button></div>`).join("");
    if (!items.length) el("skillList").innerHTML = '<p class="muted">No matching skills</p>';
    status(catalog.errors.length ? catalog.errors.map(e => `${e.path}: ${e.error}`).join("\n") : `${catalog.items.filter(usable).length} available / ${catalog.items.length} discovered`, !!catalog.errors.length);
    if (selected && !catalog.items.some(i => i.id === selected)) { selected = ""; el("skillDetail").classList.add("hidden"); }
  }

  async function detail(id) {
    const generation = ++detailId, chat = bridge.getChat();
    selected = id;
    el("skillDetail").classList.add("hidden");
    const i = await request(scoped(`/api/skills/${encodeURIComponent(id)}`));
    if (generation !== detailId || chat !== bridge.getChat()) return;
    render();
    el("skillDetail").classList.remove("hidden");
    el("skillDetail").innerHTML = `<div class="skills-toolbar"><h3>${esc(i.name)}</h3>${i.managed ? `<button class="icon-button small" data-skill-uninstall="${esc(i.id)}" title="Uninstall unchanged app-installed skill" aria-label="Uninstall ${esc(i.name)}">${bridge.svgIcon("trash")}</button>` : ""}</div>
      <code class="skill-path">${esc(i.root)}</code><small class="muted">Version ${esc(i.version.slice(0, 12))}</small>
      ${i.provenance ? `<p class="skill-status muted">Imported from ${esc(i.provenance.url || i.provenance.path || i.provenance.type)}${i.provenance.revision ? `<br />Revision ${esc(i.provenance.revision)}` : ""}</p>` : ""}
      ${[...i.blocked, ...i.warnings].map(w => `<p class="skill-warning">${esc(w)}</p>`).join("")}
      ${i.metadata.compatibility ? `<p class="skill-warning">${esc(i.metadata.compatibility)}</p>` : ""}
      ${!i.trusted ? `<button type="button" class="secondary-button compact-button" data-skill-approve="${esc(i.id)}">Approve this skill</button>` : ""}
      <div class="skills-toolbar"><input id="skillArguments" placeholder="${esc(i.argument_hint || "Arguments (optional)")}" aria-label="Skill arguments" /><button id="skillUse" class="primary-button compact-button" type="button" ${!usable(i) || !i.user_invocable ? "disabled" : ""}>Use in chat</button></div>
      <details><summary>Instructions</summary><pre>${esc(i.body)}</pre></details>`;
    el("skillUse").addEventListener("click", action(async () => {
      if (!bridge.getChat()) throw new Error("Open a chat first.");
      await request(`/api/chats/${bridge.getChat()}/skills`, json("POST", { id, arguments: el("skillArguments").value }));
      await refreshActive();
    }));
  }

  function showPicker(all = false) {
    const input = el("messageInput");
    const match = /^\/([\w-]*)$/.exec(input.value.slice(0, input.selectionStart));
    if (!match && !all) { hidePicker(); return; }
    pickerItems = catalog.items.filter(i => usable(i) && i.user_invocable && (all || i.name.startsWith(match[1]))).slice(0, 30);
    if (!all && "compact".startsWith(match[1])) {
      pickerItems = [{ id: "__compact__", name: "compact", description: "Compact context before the next model round" }, ...pickerItems.filter(i => i.name !== "compact")];
    }
    pickerIndex = 0;
    el("skillsPicker").innerHTML = pickerItems.map((i, idx) => `<button type="button" role="option" id="skill-option-${idx}" data-pick-skill="${esc(i.id)}" aria-selected="${idx === 0}"><strong>/${esc(i.name)}</strong><span>${esc(i.description)}</span></button>`).join("") + '<button type="button" data-manage-skills="1">Manage skills</button>';
    el("skillsPicker").classList.remove("hidden");
    input.setAttribute("aria-expanded", "true");
    input.setAttribute("aria-controls", "skillsPicker");
    if (pickerItems.length) input.setAttribute("aria-activedescendant", "skill-option-0");
  }

  function hidePicker() {
    el("skillsPicker").classList.add("hidden");
    el("messageInput").setAttribute("aria-expanded", "false");
    el("messageInput").removeAttribute("aria-activedescendant");
  }

  function choose(id) {
    if (id === "__compact__") {
      el("messageInput").value = "/compact";
      hidePicker(); el("messageInput").focus();
      return;
    }
    const skill = catalog.items.find(i => i.id === id);
    if (!skill) return;
    const input = el("messageInput");
    input.value = /^\/[\w-]*$/.test(input.value) ? `/${skill.name} ` : `/${skill.name}\n${input.value}`;
    hidePicker(); input.focus(); input.setSelectionRange(input.value.length, input.value.length);
  }

  function openLibrary() {
    el("showInspector").click();
    bridge.activateTab("skills"); hidePicker();
  }

  async function browse(inputId) {
    const selected = await bridge.api("/api/workspaces/pick-folder");
    if (selected.ok) el(inputId).value = selected.path;
    else if (selected.error) throw new Error(selected.error);
  }

  async function discardPreview() {
    if (!preview) return;
    const token = preview.token;
    preview = null;
    await request(scoped(`/api/skills/imports/${token}`), { method: "DELETE" });
  }

  function importType() {
    const type = el("skillImportType").value;
    el("skillImportArchive").classList.toggle("hidden", type !== "archive");
    el("skillImportLocation").parentElement.classList.toggle("hidden", type === "archive");
    el("skillImportBrowse").classList.toggle("hidden", type !== "folder");
    el("skillImportLocation").placeholder = type === "github" ? "https://github.com/owner/repo/tree/ref/skills" : "Local skill folder";
    el("skillImportInstall").disabled = true;
  }

  async function previewImport() {
    importBusy = true;
    el("skillImportClose").disabled = true;
    el("skillImportPreview").disabled = true;
    el("skillImportInstall").disabled = true;
    try {
      await discardPreview();
      const form = new FormData();
      if (bridge.getChat()) form.append("chat_id", bridge.getChat());
      const type = el("skillImportType").value;
      if (type === "archive") {
        const file = el("skillImportArchive").files[0];
        if (!file) throw new Error("Select an archive first.");
        form.append("archive", file);
      } else form.append(type === "github" ? "url" : "local_path", el("skillImportLocation").value.trim());
      status("Validating import...", false, "skillImportStatus");
      preview = await request("/api/skills/imports/preview", { method: "POST", body: form });
      el("skillImportCandidates").innerHTML = preview.items.map(i => `<label class="skill-import-item"><input type="checkbox" data-import-key="${esc(i.key)}" checked /><span><strong>${esc(i.name)}</strong><small>${esc(i.description)}</small>${[...i.warnings, ...i.blocked].map(w => `<small class="skill-warning">${esc(w)}</small>`).join("")}${i.conflicts.user || i.conflicts.workspace ? '<small class="skill-warning">Existing destination in one or more scopes</small>' : ""}</span></label>`).join("");
      el("skillImportInstall").disabled = false;
      status(preview.errors.map(e => `${e.path}: ${e.error}`).join("\n") || `${preview.items.length} skill(s) ready for selection`, !!preview.errors.length, "skillImportStatus");
    } finally { importBusy = false; el("skillImportClose").disabled = false; el("skillImportPreview").disabled = false; }
  }

  async function installImport() {
    if (!preview) return;
    const keys = [...el("skillImportCandidates").querySelectorAll("input:checked")].map(n => n.dataset.importKey);
    if (!keys.length) throw new Error("Select at least one skill.");
    const scope = el("skillImportScope").value;
    const conflicts = preview.items.filter(i => keys.includes(i.key) && i.conflicts[scope]);
    if (conflicts.length && !confirm(`Replace existing skill folder(s): ${conflicts.map(i => i.directory).join(", ")}? Previous content will be retained in the app's import recovery cache.`)) return;
    el("skillImportInstall").disabled = true;
    importBusy = true;
    el("skillImportPreview").disabled = true;
    el("skillImportClose").disabled = true;
    try {
      await request(scoped("/api/skills/imports/install"), json("POST", { token: preview.token, keys, scope, replace: conflicts.length > 0, approve: el("skillImportApprove").checked }));
      await discardPreview();
      el("skillImportDialog").close();
      await refresh();
    } finally { importBusy = false; el("skillImportClose").disabled = false; el("skillImportPreview").disabled = false; el("skillImportInstall").disabled = !preview; }
  }

  function init(options) {
    bridge = options;
    for (const id of ["skillPickerButton", "skillSourceBrowse", "skillImportBrowse"]) el(id).innerHTML = bridge.svgIcon(id === "skillPickerButton" ? "box" : "folder");
    el("skillRefresh").innerHTML = el("refreshModels").innerHTML;
    el("skillSearch").addEventListener("input", render);
    el("skillRefresh").addEventListener("click", action(refresh));
    el("skillSources").addEventListener("change", action(async event => {
      const id = event.target.dataset.source;
      if (!id) return;
      if (event.target.checked && !confirm("Approve this library? Its enabled skills may be selected automatically. Bundled helpers can run only when execution is enabled.")) { event.target.checked = false; return; }
      await request(scoped(`/api/skills/sources/${id}`), json("PATCH", { approved: event.target.checked })); await refresh();
    }));
    el("skillSources").addEventListener("click", action(async event => {
      const id = event.target.closest("[data-source-remove]")?.dataset.sourceRemove;
      if (id) { await request(`/api/skills/sources/${id}`, { method: "DELETE" }); await refresh(); }
    }));
    el("skillSourceAdd").addEventListener("click", action(async () => {
      await request("/api/skills/sources", json("POST", { path: el("skillSourcePath").value.trim(), approved: false }));
      el("skillSourcePath").value = ""; await refresh();
    }));
    el("skillSourceBrowse").addEventListener("click", action(() => browse("skillSourcePath")));
    el("skillList").addEventListener("change", action(async event => {
      const id = event.target.dataset.skillEnabled;
      if (id) { await request(scoped(`/api/skills/${id}`), json("PATCH", { enabled: event.target.checked })); await refresh(); if (selected === id) await detail(id); }
    }));
    el("skillList").addEventListener("click", action(event => { const id = event.target.closest("[data-skill-detail]")?.dataset.skillDetail; if (id) return detail(id); }));
    el("skillDetail").addEventListener("click", action(async event => {
      const approve = event.target.closest("[data-skill-approve]")?.dataset.skillApprove;
      if (approve && confirm("Approve this skill's instructions and resources? Execution remains controlled by the global toggle.")) {
        await request(scoped(`/api/skills/${approve}`), json("PATCH", { enabled: true, approved: true })); await refresh(); await detail(approve);
      }
      const uninstall = event.target.closest("[data-skill-uninstall]")?.dataset.skillUninstall;
      if (uninstall && confirm("Uninstall this skill from its shared folder? Other tools using the same folder will also lose access. Edited files will not be deleted.")) {
        await request(scoped(`/api/skills/${uninstall}?confirmed=true`), { method: "DELETE" }); await refresh();
      }
    }));
    el("activeSkillsBar").addEventListener("click", action(async event => {
      const remove = event.target.closest("[data-skill-remove]")?.dataset.skillRemove;
      const show = event.target.closest("[data-skill-show]")?.dataset.skillShow;
      if (remove) { await request(`/api/chats/${bridge.getChat()}/skills/${remove}`, { method: "DELETE" }); await refreshActive(); }
      if (show) { openLibrary(); await detail(show); }
    }));
    el("skillPickerButton").addEventListener("click", action(async () => { await refresh(); showPicker(true); }));
    el("messageInput").addEventListener("input", () => showPicker());
    el("messageInput").addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.shiftKey && el("messageInput").value.trim() === "/compact") {
        hidePicker(); return;
      }
      if (el("skillsPicker").classList.contains("hidden")) return;
      if (event.key === "Escape") { event.stopImmediatePropagation(); hidePicker(); return; }
      if (["ArrowDown", "ArrowUp"].includes(event.key) && pickerItems.length) {
        event.preventDefault(); event.stopImmediatePropagation();
        pickerIndex = (pickerIndex + (event.key === "ArrowDown" ? 1 : -1) + pickerItems.length) % pickerItems.length;
        el("skillsPicker").querySelectorAll("[role=option]").forEach((n, i) => n.setAttribute("aria-selected", String(i === pickerIndex)));
        el("messageInput").setAttribute("aria-activedescendant", `skill-option-${pickerIndex}`);
        el(`skill-option-${pickerIndex}`).scrollIntoView({ block: "nearest" });
      }
      if (["Enter", "Tab"].includes(event.key) && !event.shiftKey && pickerItems.length) {
        event.preventDefault(); event.stopImmediatePropagation(); choose(pickerItems[pickerIndex].id);
      }
    }, true);
    el("skillsPicker").addEventListener("click", event => {
      const id = event.target.closest("[data-pick-skill]")?.dataset.pickSkill;
      if (id) choose(id);
      if (event.target.closest("[data-manage-skills]")) openLibrary();
    });
    document.addEventListener("pointerdown", event => { if (!event.target.closest("#skillsPicker, #skillPickerButton, #messageInput")) hidePicker(); });
    el("skillImport").addEventListener("click", () => { importType(); el("skillImportDialog").showModal(); });
    el("skillImportClose").addEventListener("click", () => el("skillImportDialog").close());
    el("skillImportDialog").addEventListener("cancel", event => { if (importBusy) event.preventDefault(); });
    el("skillImportDialog").addEventListener("close", action(async () => { await discardPreview(); el("skillImportCandidates").innerHTML = ""; status("", false, "skillImportStatus"); }, "skillImportStatus"));
    el("skillImportType").addEventListener("change", importType);
    el("skillImportBrowse").addEventListener("click", action(() => browse("skillImportLocation"), "skillImportStatus"));
    el("skillImportPreview").addEventListener("click", action(previewImport, "skillImportStatus"));
    el("skillImportInstall").addEventListener("click", action(installImport, "skillImportStatus"));
  }
  window.SkillUI = { init, refresh, refreshActive };
})();
