# Local Video and Remotion

## Getting Started

The installed runtime is pinned to Remotion 4.0.543, React 19.2.0, ffmpeg-static 5.3.0 and ffprobe-static 3.1.0. On a new copy of the app, run `setup-video.bat` once after execution-sandbox setup. It uses npm and downloads the managed rendering browser. Model runs never install packages or browsers.

Enable **Execution tools** and **Video tools** in Settings. Open the **Video** inspector. The document icon approves the bundled `local-video` skill source; activate it from Skills or `/local-video`. This skill describes the actual app tools rather than assuming unrestricted npx/shell access. Standard third-party Remotion skills can still be imported through Skills, but cannot grant missing shell tools or permissions.

Create a project, edit its `src/Main.tsx` and composition registration in `src/index.tsx`, and build the preview. The preview is a read-only Studio snapshot with composition selection, playback and seeking. **Open Studio** opens it in a separate tab. Rebuild after source edits; this is not a hot-reloading Node development server. Use frame inspection before exporting to an explicit `.mp4` path. The preview's internal render/edit-source controls are not the app's export path; use the Video tab export button.

The Edit view supports trim/transcode, resize/letterbox, compatible-clip concatenation, removing/replacing audio, audio extraction, local-image slideshows and burned SRT/VTT subtitles. Paths are workspace-relative, one input per line. Video exports are H.264/AAC MP4; audio extraction supports MP3/WAV. More involved overlays, transitions and timing belong in a Remotion composition.

## Model Tools

- `create_video_project`: create a starter through grouped file approvals.
- `remotion_project`: inspect compositions, preview, inspect a frame or export.
- `inspect_media`: metadata without pixels.
- `inspect_video_frames`: up to 12 labelled timestamp frames; replaces older video-inspection pixels, never ordinary attachments.
- `transcribe_media` (optional): local speech recognition with reusable, timestamped WebVTT output.
- `generate_narration` (optional): synthesize a scene's voice-over to a workspace WAV, with exact duration in seconds. Needs Video and Execution tools. Both narrators run offline on CPU (four threads), one job at a time, and exit after synthesis. No speech service is kept running.

### Narration

English defaults to Phonon 31M with its bundled voice. Pass `language="de"` for German, or choose a named Scylla voice for a character in either language. Settings > Narration voices sets the Scylla voice, pace and quality; it does not change English narration to Scylla. Detailed (eight Heun steps) may sound sharper than Standard (four Euler steps), at higher CPU cost. Neither setting changes the output codec: both produce 24 kHz mono PCM WAV. Per-scene voice, quality, pace, intensity and pitch overrides are optional; omit them for default English.

Example: `generate_narration(text="The last train arrived early.", output="my-project/public/arrival.wav")`. Once the WAV is applied, use `<Html5Audio src={staticFile("arrival.wav")}/>` and set the scene length to at least `Math.ceil(duration_seconds * fps)`. Generate separate files for editable lines/scenes. For subtitles, transcribe the clean published WAV before mixing. Preview the audio in the Video job list.

Run `setup-narration.bat --source "D:\path\to\voice-audition"` with your prepared audition folder to import Phonon and Scylla into `runtime/narration`. No sibling folder lookup, network access, package install, or model download occurs. Use `--engine phonon` or `--engine scylla` to import only one. Scylla's audition Python version must match the app's. Existing imports are not overwritten and don't need the source folder to run. Setup is independent of Whisper and Remotion.
- `edit_video`: bounded operations, not arbitrary FFmpeg command strings.
- `video_job`: inspect/cancel a job in the same chat.

Long operations report progress and wait for completion, rather than consuming dozens of polling tool calls. The UI can start asynchronous jobs and cancel them. Turning to another tab stops UI polling. Jobs are serialized per chat, with at most two active across the app. Logs and job metadata persist. An interrupted job never resumes automatically after restart.

## Editing by speech (optional)

On Windows x64, run `setup-whisper.bat` once after app/video setup. It downloads the checksum-verified [whisper.cpp v1.8.3 CPU runtime](https://github.com/ggml-org/whisper.cpp/releases/tag/v1.8.3) and [multilingual base model](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-base.bin) (about 152 MB total) to `runtime/video/whisper`. Nothing is added to the app's Python requirements. The remaining video tools work without Whisper. Transcription runs offline inside the same containment as FFmpeg and does not use the LLM's GPU. The video timeout applies; for long recordings raise it or split the media (up to two hours of audio per job).

Use **Video → Edit → Transcribe speech** with one workspace input, or ask the model: “Find the two takes in interview.mp4, keep the clearer one, and export a new cut.” The tool uses the first audio track and auto-detects language; the model can also specify e.g. `language="de"`. The default output is `interview.mp4.transcript.vtt`. It contains approximate phrase start/end times on the original playback timeline. For finer timing the model can request `timing="word"` (separate `.words.vtt`). Whisper is not sample-accurate and may miss fillers or mishear words. Preview cuts near speech boundaries.

The model receives timestamped cues directly (up to 32,000 characters); the complete file is readable/searchable, usable as subtitles, and remains in the workspace across chats. Calling the tool again with matching source bytes, language and timing reuses the saved file, including corrections to cue text, as long as its WebVTT cache note is intact. New/changed outputs use normal write approvals. The job's download remains available while publication is pending.

## Containment and Compatibility

Project compilation and media processing use MXC private working copies, even if general script execution is set to trusted mode. The native containment self-test must pass. There is no unrestricted fallback. Only pinned runtime resources are read-only mounted. Node config hooks, project package scripts and dependency installation are not run. Ordinary project assets are copied, links and private files are rejected, and large projects must fit the configured execution copy limit.

This Windows build cannot reliably host a render browser inside ProcessContainer. Rendering therefore uses a dedicated app-managed Chromium process with a fresh private profile, Chromium's own sandbox, no granted permissions, no service workers and a local-only request route. It is separate from the browser agent and the user's normal browser. Node reaches only this job's browser debugging endpoint and tokenized static-file origin through the OS-filtered execution proxy. The project never receives agent API credentials. The preview origin has no agent control API and restricts network access with CSP.

Use local assets/fonts under `public/`, `staticFile()`, `Html5Video` and `Html5Audio`. Render-side localhost services such as `OffthreadVideo` and some advanced media components are not supported by this split browser arrangement. Those components need a different render-service bridge; do not enable unrestricted browser networking to work around them. The baseline supports deterministic React animation, local images, ordinary browser video, audio mixing and the bundled transitions/shapes/paths/noise/fonts packages.

The native tests found that Remotion's dynamically linked FFmpeg crashes inside MXC. Setup constructs a compatible binary directory using the pinned static FFmpeg build. Audio is mixed losslessly to WAV, then muxed with native AAC without re-encoding the video. This preserves containment. The small browser-connection adapter is version checked because Remotion does not expose a public connect-to-existing-browser API.

## Outputs and Storage

Successful exports go through existing fingerprints, confirmations, backups and ownership tracking. Pending or conflicting files are not saved to the workspace. The job status shows applied/pending/conflicting/blocked counts. Source files are never deleted by video tools. Failed or cancelled jobs do not publish partial output.

Private source copies, temp files and browser profiles are removed after each job. Compiled previews and artifacts remain under app data `video/<job-id>`. Use a job's trash button to clear those caches; published workspace files and retained approval backups are kept. Exports can also be previewed in the ordinary file Preview tab.

No cloud service is used. Remotion's own license terms still apply: <https://www.remotion.dev/license>. Third-party assets, fonts and codec distributions retain their own licenses.

## Verification

`python -m unittest tests.test_video` covers schema gating, approvals, conflicts, paths, preview routes, cancellation, API controls and pixel eviction. Set `RUN_NATIVE_VIDEO=1` to include a real local image/video/audio render, media probe, trim and contact sheet through MXC. `tests/check_video_ui.py` exercises real project/preview/frame controls and screenshots at desktop/narrow sizes using isolated app data.

With Whisper installed, set `RUN_NATIVE_WHISPER=1` to include a speech-to-cut integration test. It uses a local Windows English speech voice to generate a delayed audio track, checks its transcript timestamps, exports a cut, checks its duration and reuses the transcript. No LLM or user recording is needed.
