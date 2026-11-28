// Display-only feedback. The agent's final response and validated tool calls
// still come from the completed round.
window.LiveProgress = (() => {
  const number = value => Math.max(0, Math.round(Number(value) || 0)).toLocaleString();
  const nearBottom = node => node.scrollHeight - node.scrollTop - node.clientHeight < 40;
  const percent = (used, limit) => Math.min(100, Math.max(0, 100 * used / limit));

  function contextReading(snapshot, usage) {
    const used = usage?.total_tokens || snapshot?.prompt_tokens || snapshot?.estimated_prompt_tokens;
    const limit = usage?.context_limit || snapshot?.context_limit;
    if (!(used > 0 && limit > 0)) return null;
    const reported = Boolean(usage?.total_tokens);
    const label = reported ? "Context" : snapshot?.prompt_tokens ? "Context · prompt input" : "Context · estimated input";
    const value = `${number(used)} / ${number(limit)} tokens`;
    const details = [reported ? `Server usage: ${number(usage.prompt_tokens)} input + ${number(usage.completion_tokens)} output`
      : snapshot?.prompt_tokens ? "Prompt size reported by the server" : "Estimated input for this request"];
    if (usage?.reasoning_tokens) details.push(`${number(usage.reasoning_tokens)} reasoning tokens`);
    if (usage?.total_draft_tokens_count) details.push(`${number(usage.accepted_draft_tokens_count)} of ${number(usage.total_draft_tokens_count)} draft tokens accepted`);
    details.push(snapshot?.context_source || usage?.context_source);
    return { used, limit, text: `${label} · ${value} (${(used * 100 / limit).toFixed(1)}%)`, title: details.filter(Boolean).join(" · ") };
  }

  function rolloverLabel(event) {
    if (event.estimated_tokens_before == null || event.estimated_tokens_after == null) {
      return event.content || event.text || "Context rolled over";
    }
    return `Rollover ${number(event.rollover_count)} · ~${number(event.estimated_tokens_before)} → ~${number(event.estimated_tokens_after)} tokens`;
  }

  function savedSummary(activity, trace) {
    const rounds = Array.isArray(trace) ? trace : [];
    const usage = activity?.usage || rounds.findLast(row => row.token_usage)?.token_usage;
    const reading = contextReading(activity?.context_snapshot, usage);
    const rollovers = activity?.rollovers || rounds.filter(row => row.kind === "context_rollover");
    const lines = [activity?.status && `Last activity · ${activity.status}`, reading?.title,
      ...rollovers.map(rolloverLabel)].filter(Boolean);
    if (!lines.length) return "";
    return `<details class="run-usage"><summary>${escapeHtml(reading?.text || lines[0])}${rollovers.length && reading ? ` · ${rollovers.length} rollover${rollovers.length === 1 ? "" : "s"}` : ""}</summary><div>${lines.map(escapeHtml).join("<br>")}</div></details>`;
  }

  function mount(host, chatScroller, settings) {
    host.innerHTML = `<div class="live-progress">
      <div class="live-phase"><span class="live-status" role="status"></span><span class="live-time"></span></div>
      <div class="live-context"><span class="live-context-value"></span>
        <div class="live-meter" aria-hidden="true"><i></i><b hidden></b></div></div>
      <details class="live-rollovers" hidden><summary></summary><ol></ol></details>
      <details class="reasoning-block live-reasoning" hidden><summary>Thinking</summary><div class="reasoning-body" tabindex="0"></div><div class="thinking-grip" role="separator" aria-orientation="horizontal" aria-label="Resize thinking panel" title="Resize thinking panel" tabindex="0"></div></details>
    </div>`;
    const find = selector => host.querySelector(selector);
    const status = find(".live-status"), elapsed = find(".live-time"), context = find(".live-context");
    const value = find(".live-context-value"), bar = find(".live-meter i"), marker = find(".live-meter b");
    const history = find(".live-rollovers"), list = history.querySelector("ol");
    const thinking = find(".live-reasoning"), body = thinking.querySelector(".reasoning-body");
    const grip = find(".thinking-grip");
    thinking.open = localStorage.getItem("liveThinkingOpen") === "1";
    function resize(height) {
      const px = Math.max(70, Math.min(window.innerHeight * .85, height));
      body.style.height = px + "px";
      localStorage.setItem("liveThinkingHeight", String(px));
      grip.setAttribute("aria-valuenow", String(Math.round(px)));
    }
    const savedHeight = Number(localStorage.getItem("liveThinkingHeight"));
    if (savedHeight > 0) resize(savedHeight);
    let drag;
    grip.onpointerdown = e => {
      if (e.button !== 0) return;
      e.preventDefault();
      grip.setPointerCapture(e.pointerId);
      drag = [e.clientY, body.offsetHeight];
    };
    grip.onpointermove = e => { if (drag) resize(drag[1] + e.clientY - drag[0]); };
    grip.onlostpointercapture = () => { drag = null; };
    grip.onkeydown = e => {
      if (!["ArrowDown", "ArrowUp"].includes(e.key)) return;
      e.preventDefault();
      resize(body.offsetHeight + (e.key === "ArrowDown" ? 32 : -32));
    };
    let snapshot = null, usage = null, thinkingTail = "", boundary = true, round = 0, phase = "", path = "";
    let clipped = 0, paintedClip = 0;
    let statusKey = "", since = performance.now(), timer = 0, compacting = false, finished = false;

    function setStatus(text, key = text) {
      if (key !== statusKey) since = performance.now();
      statusKey = key;
      if (status.textContent !== text) status.textContent = text;
    }

    function paint() {
      timer = 0;
      if (finished || !host.isConnected) return;
      const followChat = nearBottom(chatScroller);
      const seconds = Math.floor((performance.now() - since) / 1000);
      const duration = seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
      elapsed.textContent = [round && `Round ${round}`, duration].filter(Boolean).join(" · ");
      const reading = contextReading(snapshot, usage);
      context.hidden = !reading;
      if (reading) {
        const trigger = snapshot?.threshold_tokens;
        const threshold = settings?.context_rollover_enabled !== false && trigger > 0 && trigger <= reading.limit;
        const hint = threshold ? `Automatic rollover near ${number(trigger)} input tokens` : "";
        value.textContent = reading.text;
        context.title = [reading.title, hint].filter(Boolean).join(" · ");
        bar.style.width = percent(reading.used, reading.limit) + "%";
        marker.hidden = !threshold;
        if (threshold) marker.style.left = percent(trigger, reading.limit) + "%";
      }
      thinking.hidden = !thinkingTail;
      if (thinking.open && body.textContent !== thinkingTail) {
        const followText = nearBottom(body);
        // Once the live buffer rolls over, keep the visible passage still for a reader.
        // Returning to the bottom resumes the live tail.
        if (followText || paintedClip === clipped) {
          body.textContent = thinkingTail;
          paintedClip = clipped;
        }
        if (followText) body.scrollTop = body.scrollHeight;
      }
      if (followChat) chatScroller.scrollTop = chatScroller.scrollHeight;
    }

    function schedule() {
      if (!finished && !timer) timer = window.setTimeout(paint, 75);
    }

    function update(event) {
      switch (event.type) {
        case "round_start":
          round = event.round;
          phase = event.phase;
          path = event.path || "";
          boundary = true;
          usage = snapshot = null;
          setStatus("Waiting for model");
          break;
        case "context_snapshot":
          if (!compacting) { snapshot = event; usage = null; }
          break;
        case "rollover_start":
          compacting = true;
          snapshot = { ...event, estimated_prompt_tokens: event.estimated_tokens_before };
          usage = null;
          setStatus(`Compacting context · rollover ${number(event.rollover_count)}`);
          break;
        case "context":
          if (event.rollover) {
            compacting = false;
            const item = document.createElement("li");
            item.textContent = rolloverLabel(event);
            if (event.reason) item.title = event.reason;
            list.append(item);
            history.querySelector("summary").textContent = item.textContent;
            history.hidden = false;
            snapshot = { ...event, estimated_prompt_tokens: event.estimated_tokens_after };
            usage = null;
            setStatus("Resuming after rollover");
          } else {
            setStatus(event.text || "Compacting context");
          }
          break;
        case "model_phase":
          if (compacting) break;
          if (event.reset) {
            boundary = true;
            if (snapshot?.prompt_tokens) snapshot = { ...snapshot, prompt_tokens: null };
          }
          if (event.phase === "reasoning") setStatus("Thinking");
          if (event.phase === "answer") setStatus(phase === "staged" ? `Writing staged content${path ? " · " + path : ""}` : "Generating response");
          if (event.phase === "tool_call") setStatus(event.tool ? `Preparing ${event.tool}` : "Preparing tool call");
          if (event.phase === "waiting") setStatus("Waiting for model");
          break;
        case "prompt_progress":
          if (!compacting && event.total > 0) {
            if (snapshot) snapshot = { ...snapshot, prompt_tokens: event.total };
            setStatus(`Reading prompt · ${number(event.processed)} / ${number(event.total)}${event.cache ? ` · ${number(event.cache)} cached` : ""}`, "prefill");
          }
          break;
        case "reasoning":
          if (!compacting && event.text) {
            if (boundary && thinkingTail) thinkingTail += "\n\n" + (round ? "Round " + round + "\n" : "");
            thinkingTail += event.text;
            if (thinkingTail.length > 96000) {
              clipped += thinkingTail.length - 96000;
              thinkingTail = thinkingTail.slice(-96000);
            }
            boundary = false;
          }
          break;
        case "tool":
          setStatus(event.text?.startsWith(event.tool + ":") ? `Running ${event.text}` : event.text || `Running ${event.tool}`);
          break;
        case "tool_end":
          setStatus(event.text || `${event.tool} · ${event.pending ? "awaiting approval" : event.ok ? "finished" : "failed"}`);
          break;
        case "usage":
          usage = event;
          break;
        case "status": case "model_lifecycle": case "execution_approval": case "run_budget": case "skill":
          if (event.text) setStatus(event.text);
          break;
        default:
          return;
      }
      schedule();
    }
    setStatus("Preparing request");
    function onToggle() {
      localStorage.setItem("liveThinkingOpen", thinking.open ? "1" : "0");
      schedule();
    }
    thinking.addEventListener("toggle", onToggle);
    body.addEventListener("scroll", schedule);
    const clock = window.setInterval(schedule, 1000);
    paint();
    return { update, stop() {
      finished = true;
      window.clearTimeout(timer);
      window.clearInterval(clock);
      thinking.removeEventListener("toggle", onToggle);
      body.removeEventListener("scroll", schedule);
    } };
  }
  return { mount, savedSummary };
})();
