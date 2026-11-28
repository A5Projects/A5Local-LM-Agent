import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {createRequire} from 'node:module';
import {ensureBrowser} from '@remotion/renderer';
import ffmpeg from 'ffmpeg-static';
import ffprobe from 'ffprobe-static';

const root = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const compositor = require('@remotion/compositor-win32-x64-msvc').dir;
const bin = path.join(root, 'bin');
fs.mkdirSync(bin, {recursive: true});
for (const name of fs.readdirSync(compositor)) {
  if (name.endsWith('.dll') || name === 'remotion.exe') fs.copyFileSync(path.join(compositor, name), path.join(bin, name));
}
// The dynamically linked bundled FFmpeg crashes in MXC on this Windows build.
// Use the separately pinned static build; no unrestricted execution fallback.
fs.copyFileSync(ffmpeg, path.join(bin, 'ffmpeg.exe'));
fs.copyFileSync(ffprobe.path, path.join(bin, 'ffprobe.exe'));
fs.writeFileSync(path.join(bin, 'version.json'), JSON.stringify({remotion: '4.0.543', ffmpegStatic: '5.3.0'}));
console.log(await ensureBrowser());
console.log('Local video runtime ready.');
