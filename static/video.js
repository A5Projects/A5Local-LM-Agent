(() => {
  const $ = id => document.getElementById(id);
  let app, chat, selected, previousStatus, timer, refreshing = false;
  const icons = {
    refresh: '<path d="M20 7v5h-5M4 17v-5h5"/><path d="M6 7a7 7 0 0 1 12-1l2 6M4 12l2 6a7 7 0 0 0 12-1"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    play: '<path d="m8 4 12 8-12 8z"/>',
    camera: '<path d="M14 4h-4L8 7H3v13h18V7h-5z"/><circle cx="12" cy="13" r="3"/>',
    export: '<path d="M12 3v12m-4-4 4 4 4-4M4 16v5h16v-5"/>',
    skill: '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 7h8M8 11h8M8 15h5"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7v1"/>',
  };
  function button(id, icon, handler) {
    $(id).innerHTML = `<svg viewBox="0 0 24 24">${icons[icon]}</svg>`;
    $(id).addEventListener('click', () => Promise.resolve(handler()).catch(error => { $('videoStatus').textContent = error.message; }));
  }
  function controls(action) {
    return {action, project: $('videoProject').value.trim(), entry: $('videoEntry').value.trim(), composition: $('videoComposition').value,
      frame: Number($('videoFrame').value), output: action === 'render' || action === 'edit' ? $('videoOutput').value.trim() : '',
      inputs: $('videoInputs').value.split('\n').map(v => v.trim()).filter(Boolean)};
  }
  async function start(action) {
    const id = app.getChat();
    if (!id) throw new Error('Open or create a chat first.');
    const request = controls(action);
    if (action === 'edit') Object.assign(request, {operation: $('videoEditOperation').value, start: Number($('videoStart').value),
      duration: $('videoDuration').value ? Number($('videoDuration').value) : null, width: Number($('videoWidth').value),
      height: Number($('videoHeight').value), fps: Number($('videoFps').value), seconds_per_image: Number($('videoImageSeconds').value)});
    const job = await app.api(`/api/video/chats/${id}`, {method: 'POST', body: JSON.stringify(request), headers: {'Content-Type': 'application/json', 'X-Local-App-Control': '1'}});
    selected = job.id; previousStatus = null;
    $('videoStatus').textContent = 'Queued';
    await refresh(true);
  }
  function visible() {
    return !document.hidden && $('videoTab')?.classList.contains('active') && !$('app').classList.contains('collapsed-inspector');
  }
  async function refresh(force = false) {
    if (refreshing || (!force && !visible())) return;
    refreshing = true;
    try {
      const id = app.getChat();
      if (chat !== id) {
        chat = id; selected = null; previousStatus = null;
        $('videoViewer').replaceChildren(); $('videoJobs').replaceChildren();
        $('videoStudioLink').classList.add('hidden');
      }
      const status = await app.api('/api/video/status');
      $('videoRuntimeStatus').textContent = !status.ready ? 'Video runtime missing: run setup-video.bat.' : !status.enabled || !status.execution_enabled ? 'Enable Video and Execution tools in Settings.' : `Remotion ${status.version} / FFmpeg / Local only`;
      $('videoRuntimeStatus').textContent += status.whisper_ready ? ' · Whisper installed' : ' · Optional speech: run setup-whisper.bat';
      $('videoTranscribe').disabled = !(status.ready && status.enabled && status.execution_enabled && status.whisper_ready);
      const narrators = Object.entries(status.narrators || {}).filter(([, ready]) => ready).map(([name]) => name === 'phonon' ? 'Phonon' : 'Scylla');
      if (narrators.length) $('videoRuntimeStatus').textContent += ' · CPU narration: ' + narrators.join(', ');
      if (status.blender_enabled) {
        const blender = status.blender_ready ? 'Blender assets installed' : 'Blender: run setup-blender.bat';
        if (!status.enabled && status.execution_enabled) $('videoRuntimeStatus').textContent = blender;
        else $('videoRuntimeStatus').textContent += ' · ' + blender;
      }
      if (!id) return;
      const result = await app.api(`/api/video/chats/${id}`);
      if (id !== app.getChat()) return;
      if (!selected) selected = result.jobs[0]?.id;
      $('videoJobs').replaceChildren(...result.jobs.map(job => {
        const row = document.createElement('div'); row.className = 'video-job-row';
        const open = document.createElement('button'); open.type = 'button'; open.className = 'video-job-link';
        open.textContent = `${job.request.action} / ${job.request.output || job.request.scene_path || job.request.project || job.request.inputs[0]} / ${job.status}`;
        open.title = open.textContent;
        open.onclick = () => { selected = job.id; previousStatus = null; show(job); };
        row.append(open);
        if (['running', 'queued'].includes(job.status)) {
          const cancel = document.createElement('button'); cancel.type = 'button'; cancel.textContent = 'Cancel'; cancel.className = 'compact-button danger-button';
          cancel.onclick = async () => { try { await app.api(`/api/video/jobs/${job.id}/cancel?chat_id=${id}`, {method: 'POST', headers: {'X-Local-App-Control': '1'}}); await refresh(true); } catch (e) { $('videoStatus').textContent = e.message; } };
          row.append(cancel);
        } else {
          const clear = document.createElement('button'); clear.type = 'button'; clear.className = 'icon-button small';
          clear.title = 'Clear this job and cached previews; keep workspace files'; clear.setAttribute('aria-label', 'Clear cached video job'); clear.innerHTML = app.svgIcon('trash');
          clear.onclick = async () => {
            if (!confirm('Clear this job and its cached previews? Saved workspace files and pending approvals are kept.')) return;
            try {
              await app.api(`/api/video/jobs/${job.id}?chat_id=${id}`, {method: 'DELETE', headers: {'X-Local-App-Control': '1'}});
              if (selected === job.id) { selected = null; previousStatus = null; $('videoViewer').replaceChildren(); }
              await refresh(true);
            } catch (e) { $('videoStatus').textContent = e.message; }
          };
          row.append(clear);
        }
        return row;
      }));
      const job = result.jobs.find(j => j.id === selected);
      if (job) show(job);
    } catch (error) { $('videoStatus').textContent = error.message; }
    finally { refreshing = false; }
  }
  function show(job) {
    const active = ['running', 'queued'].includes(job.status);
    const change = job.result?.changes;
    $('videoStatus').textContent = job.error || `${job.phase || job.status}${active ? ` ${Math.round((job.progress || 0) * 100)}%` : ''}${change ? ` / ${change.applied} applied, ${change.pending} pending, ${change.conflicting} conflicting, ${change.blocked} blocked` : ''}`;
    $('videoProgress').classList.toggle('hidden', !active); $('videoProgress').value = job.progress || 0;
    const signature = `${job.id}/${job.status}/${job.result?.approval_status || ''}`;
    if (signature === previousStatus) return;
    const completed = job.status === 'completed';
    if (completed && previousStatus?.startsWith(job.id)) app.changed().catch(() => {});
    previousStatus = signature;
    if (!completed) return;
    const compositions = job.result?.compositions;
    if (compositions) {
      const old = $('videoComposition').value;
      $('videoComposition').replaceChildren(...compositions.map(c => new Option(`${c.id} / ${c.width}x${c.height} / ${(c.durationInFrames / c.fps).toFixed(1)}s`, c.id)));
      if (compositions.some(c => c.id === old)) $('videoComposition').value = old;
    }
    const viewer = $('videoViewer'); viewer.replaceChildren();
    const link = $('videoStudioLink'); link.classList.toggle('hidden', !job.preview_url);
    if (job.preview_url) link.href = job.preview_url;
    const artifact = job.artifacts?.[0];
    if (artifact?.name.endsWith('.vtt')) {
      const info = document.createElement('p');
      info.textContent = `${job.result.reused ? 'Reused' : 'Transcribed'} · ${job.result.cue_count} timed cues · ${job.result.transcript_path}`;
      const download = document.createElement('a'); download.href = artifact.url; download.download = job.result.transcript_path.split('/').pop();
      download.textContent = 'Download transcript'; viewer.append(info, download);
    } else if (artifact) {
      const image = artifact.name.endsWith('.jpg');
      const media = document.createElement(image ? 'img' : /\.(mp3|wav)$/.test(artifact.name) ? 'audio' : 'video');
      media.src = artifact.url; if (image) media.alt = job.request.action === 'blender_preview' ? 'Blender asset: front, rear and top views' : 'Rendered video frame'; else { media.controls = true; media.preload = 'metadata'; }
      viewer.append(media);
      const download = document.createElement('a'); download.href = artifact.url; download.download = artifact.name; download.textContent = 'Download render'; viewer.append(download);
    } else if (job.preview_url) {
      const iframe = document.createElement('iframe'); iframe.src = job.preview_url; iframe.title = 'Remotion Studio snapshot';
      iframe.sandbox = 'allow-scripts allow-same-origin'; iframe.referrerPolicy = 'no-referrer'; viewer.append(iframe);
    } else if (job.result?.media) {
      const pre = document.createElement('pre'); pre.textContent = JSON.stringify(job.result.media, null, 2); viewer.append(pre);
    }
  }
  function mode(edit) {
    $('videoRemotionControls').classList.toggle('hidden', edit); $('videoEditControls').classList.toggle('hidden', !edit);
    $('videoModeRemotion').classList.toggle('active', !edit); $('videoModeEdit').classList.toggle('active', edit);
    $('videoModeRemotion').setAttribute('aria-pressed', String(!edit)); $('videoModeEdit').setAttribute('aria-pressed', String(edit));
  }
  window.VideoUI = {
    init(options) {
      app = options;
      button('videoRefresh', 'refresh', () => refresh(true));
      button('videoSkill', 'skill', async () => { await app.api('/api/video/skill', {method: 'POST', headers: {'X-Local-App-Control': '1'}}); $('videoStatus').textContent = 'Local-video skill approved. Available in Skills and /local-video.'; window.SkillUI?.refresh(); });
      button('videoCreate', 'plus', () => start('create')); button('videoPreview', 'play', () => start('preview'));
      button('videoStill', 'camera', () => start('frame')); button('videoRender', 'export', () => start('render'));
      button('videoProbe', 'info', () => start('probe')); button('videoFrames', 'camera', () => start('frames'));
      $('videoEdit').onclick = () => start('edit').catch(e => { $('videoStatus').textContent = e.message; });
      $('videoTranscribe').onclick = () => start('transcribe').catch(e => { $('videoStatus').textContent = e.message; });
      $('videoModeEdit').onclick = () => mode(true); $('videoModeRemotion').onclick = () => mode(false);
      $('videoComposition').onchange = () => {
        const link = $('videoStudioLink');
        if (link.classList.contains('hidden')) return;
        link.href = link.href.split('?')[0] + '?/' + encodeURIComponent($('videoComposition').value);
        const iframe = $('videoViewer').querySelector('iframe');
        if (iframe) iframe.src = link.href;
      };
      timer = setInterval(() => refresh(), 2000);
      window.addEventListener('pagehide', () => clearInterval(timer));
    },
    openMedia(path) { mode(true); $('videoInputs').value = path; app.activateTab('video'); refresh(true); },
    refresh,
  };
})();
