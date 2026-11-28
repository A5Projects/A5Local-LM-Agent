import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {spawn} from 'node:child_process';
import {bundle} from '@remotion/bundler';
import {getCompositions, renderMedia, renderStill} from '@remotion/renderer';
import ffmpeg from 'ffmpeg-static';
import ffprobe from 'ffprobe-static';
import {connectBrowser} from './connect-browser.mjs';

const runtime = path.dirname(fileURLToPath(import.meta.url));
const request = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
fs.mkdirSync(os.tmpdir(), {recursive: true});
const progress = (phase, value = 0) => fs.writeFileSync('progress.json', JSON.stringify({phase, progress: value}));
const result = value => fs.writeFileSync('result.json', JSON.stringify(value));

async function command(executable, args, onStderr) {
  return new Promise((resolve, reject) => {
    const child = spawn(executable, args, {stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true});
    let stdout = '', stderr = '';
    child.stdout.on('data', data => { stdout = (stdout + data).slice(-200000); });
    child.stderr.on('data', data => { stderr = (stderr + data).slice(-12000); onStderr?.(data.toString()); });
    child.once('error', reject);
    child.once('close', code => code === 0 ? resolve(stdout) : reject(new Error(stderr || `Media tool exited ${code}`)));
  });
}

try {
  if (request.action === 'bundle') {
    progress('Compiling');
    await bundle({
      entryPoint: path.resolve(request.entry), outDir: path.resolve('bundle'), rootDir: process.cwd(),
      publicDir: fs.existsSync('project/public') ? path.resolve('project/public') : null,
      publicPath: request.publicPath, enableCaching: false, askAIEnabled: false,
      webpackOverride: config => ({...config, resolve: {...config.resolve,
        modules: [path.join(runtime, 'node_modules'), 'node_modules']}}),
      onProgress: value => progress('Compiling', value / 100),
    });
    result({ok: true});
  } else if (request.action === 'probe') {
    progress('Inspecting media');
    const info = JSON.parse(await command(ffprobe.path, ['-v', 'error', '-show_format', '-show_streams', '-of', 'json', request.input]));
    result({ok: true, media: info});
  } else if (request.action === 'edit') {
    progress('Encoding');
    await command(ffmpeg, ['-hide_banner', '-nostdin', '-loglevel', 'error', '-y', ...request.args]);
    result({ok: true});
  } else if (request.action === 'transcribe') {
    progress('Extracting speech audio');
    const info = JSON.parse(await command(ffprobe.path, ['-v', 'error', '-protocol_whitelist', 'file,pipe', '-select_streams', 'a:0',
      '-show_entries', 'stream=start_time:format=start_time', '-of', 'json', request.input]));
    if (!info.streams?.length) throw new Error('No audio track found. Choose media containing speech.');
    const origin = Number(info.format?.start_time) || 0;
    const audioStart = Number(info.streams[0].start_time);
    const offsetMs = Number.isFinite(audioStart) ? Math.round((audioStart - origin) * 1000) : 0;
    // Whisper estimates the first cue even across leading silence. Decode on
    // the audio track's own clock and add the measured offset to the cues, so
    // track delays don't depend on the recognizer's timestamp accuracy.
    await command(ffmpeg, ['-hide_banner', '-nostdin', '-loglevel', 'error', '-y', '-protocol_whitelist', 'file,pipe',
      '-i', request.input, '-map', '0:a:0', '-vn', '-af', 'asetpts=PTS-STARTPTS,aresample=16000:async=1:first_pts=0',
      '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', '-t', '7201', 'speech.wav']);
    if (fs.statSync('speech.wav').size > 7200 * 32000 + 4096) throw new Error('Audio exceeds two hours; split the clip before transcription.');
    const dir = path.join(runtime, 'whisper');
    progress('Transcribing speech');
    await command(path.join(dir, 'whisper-cli.exe'), ['-ng', '-m', path.join(dir, 'ggml-base.bin'),
      '-l', request.language, '-ml', request.timing === 'word' ? '1' : '80', '-sow',
      '-pp', '-ovtt', '-of', 'speech', '-f', 'speech.wav'], chunk => {
      const matches = [...chunk.matchAll(/progress =\s*(\d+)%/g)];
      if (matches.length) progress('Transcribing speech', Number(matches.at(-1)[1]) / 100);
    });
    if (!fs.existsSync('speech.vtt')) throw new Error('Whisper did not produce a transcript. Check the spoken language code and audio input.');
    result({ok: true, offset_ms: offsetMs});
  } else {
    progress('Reading compositions');
    const browser = await connectBrowser(request.browser);
    try {
      const common = {puppeteerInstance: browser, inputProps: request.input_props || {},
        timeoutInMilliseconds: 60000, logLevel: 'error', binariesDirectory: path.join(runtime, 'bin')};
      const compositions = await getCompositions(request.url, common);
      const summaries = compositions.map(({id, width, height, fps, durationInFrames}) => ({id, width, height, fps, durationInFrames}));
      if (request.action === 'inspect' || request.action === 'preview') {
        result({ok: true, compositions: summaries});
      } else {
        const composition = compositions.find(c => c.id === request.composition) || (!request.composition && compositions.length === 1 ? compositions[0] : null);
        if (!composition) throw new Error(`Choose a composition: ${summaries.map(c => c.id).join(', ')}`);
        if (composition.width > 7680 || composition.height > 7680 || composition.durationInFrames / composition.fps > 7200) {
          throw new Error('Composition exceeds the supported 7680px / two-hour export limit. Split the project.');
        }
        if (request.action === 'frame') {
          const frame = request.frame ?? 0;
          if (!Number.isInteger(frame) || frame < 0 || frame >= composition.durationInFrames) throw new Error('Frame is outside the composition.');
          progress('Rendering frame');
          await renderStill({...common, serveUrl: request.url, composition, frame, output: 'output.jpg', imageFormat: 'jpeg', jpegQuality: 88});
        } else {
          await renderMedia({...common, serveUrl: request.url, composition, outputLocation: 'picture.mp4', codec: 'h264',
            disableSharedMemoryCapture: true, audioCodec: 'pcm-16', separateAudioTo: path.resolve('sound.wav'),
            concurrency: request.concurrency || 2, imageFormat: 'jpeg', jpegQuality: 90,
            onProgress: p => progress(p.stitchStage === 'encoding' ? 'Encoding' : 'Rendering', p.progress)});
          // Remotion defaults to libfdk_aac, which the static build does not ship.
          // Mix losslessly, then encode with FFmpeg's native AAC without re-encoding video.
          progress('Muxing audio', .99);
          await command(ffmpeg, ['-hide_banner', '-nostdin', '-loglevel', 'error', '-y', '-i', 'picture.mp4', '-i', 'sound.wav',
            '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', 'output.mp4']);
        }
        result({ok: true, compositions: summaries, composition: composition.id});
      }
    } finally { await browser.close({silent: true}); }
  }
  progress('Finished', 1);
} catch (error) {
  result({ok: false, error: String(error?.stack || error).slice(0, 12000)});
  process.exitCode = 1;
}
