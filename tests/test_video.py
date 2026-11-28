import asyncio
import json
import os
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app import config, db, execution, video, video_narration, video_tools, video_transcript
from app.tools.workspace_tools import tool_schemas, execute_mutation
from app.workspace.sandbox import WorkspaceError
from tests import test_skills as skills_tests


class VideoTests(unittest.TestCase):
    def setUp(self):
        skills_tests.SkillsCase.setUp(self)
        self.settings.allow_video_tools = True
        config.save_settings(self.settings)
        video.JOBS.clear(); video.TASKS.clear(); video.LOCKS.clear()
        video.SLOTS = asyncio.Semaphore(2)

    def tearDown(self):
        asyncio.run(video.close())

    async def job(self, **kwargs):
        job = video.start(self.settings, self.chat, video.VideoRequest(**kwargs))
        await video.TASKS[job['id']]
        return job

    def test_schemas_and_validation(self):
        names = lambda s: {t['function']['name'] for t in tool_schemas(s)}
        with patch.object(video_transcript, 'ready', return_value=True), patch.object(video_narration, 'available', return_value={'phonon': True}):
            self.assertTrue(video_tools.NAMES <= names(self.settings))
        with patch.object(video_narration, 'available', return_value={'phonon': False, 'scylla': False}):
            self.assertNotIn('generate_narration', names(self.settings))
        with patch.object(video_transcript, 'ready', return_value=False):
            self.assertNotIn('transcribe_media', names(self.settings))
            self.assertIn('edit_video', names(self.settings))
        self.settings.allow_video_tools = False
        self.assertFalse(video_tools.NAMES & names(self.settings))
        self.settings.allow_video_tools = True
        self.settings.allow_execution_tools = False
        self.assertFalse(video_tools.NAMES & names(self.settings))
        for values in ({'action': 'shell'}, {'action': 'edit', 'width': 3}, {'action': 'edit', 'command': 'bad'}):
            with self.assertRaises(ValueError): video.VideoRequest(**values)

    def test_narration_routing_and_validation(self):
        def options(**args):
            request = video.VideoRequest(**({'action': 'narrate', 'text': 'Hello!', 'output': 'clip.wav'} | args))
            return video_narration.options(request, self.settings)
        self.assertEqual(options()['engine'], 'phonon')
        self.assertEqual(options(language='de')['voice'], 'felix')
        self.assertEqual(options(voice='gwen')['engine'], 'scylla')
        self.settings.scylla_quality = 'standard'
        self.assertEqual(options(engine='scylla', pace=0)['quality'], 'standard')
        self.assertEqual(options(quality='detailed', pace=0)['pace'], 0)
        for invalid in ({'text': '  '}, {'engine': 'phonon', 'language': 'de'},
                        {'engine': 'phonon', 'voice': 'felix'}, {'quality': 'ultra'},
                        {'language': 'fr'}, {'pace': -3}, {'voice': '../v'}, {'output': 'clip.mp3'}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError): options(**invalid)

    def test_narration_approvals_and_failures(self):
        self.settings.confirm_writes = True
        async def render(request, settings, work):
            (work / 'narration.wav').write_bytes(b'generated')
            return {'duration_seconds': 1.5, 'narration_path': request.output}
        args = {'text': 'test', 'output': 'video/public/cue.wav'}
        def run():
            return asyncio.run(video_tools.execute(self.settings, self.chat, 'generate_narration', args))
        with patch.object(execution, 'self_test', AsyncMock(return_value={'ok': True})), patch.object(video_narration, 'generate', render):
            result = run()
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['changes']['pending'], 1)
        self.assertEqual(result['duration_seconds'], 1.5)
        self.assertFalse((self.workspace / args['output']).exists())
        action = result['pending_action']
        execute_mutation(self.settings, action['action_type'], action['payload'], self.chat, action['id'])
        self.assertEqual((self.workspace / args['output']).read_bytes(), b'generated')
        with patch.object(execution, 'self_test', AsyncMock(return_value={'ok': True})), patch.object(video_narration, 'available', return_value={'phonon': False}):
            result = run()
        self.assertFalse(result['ok'])
        self.assertIn('setup-narration', result['error'])
        self.assertEqual((self.workspace / args['output']).read_bytes(), b'generated')

    @unittest.skipUnless(os.getenv('RUN_NATIVE_NARRATION') == '1', 'Optional CPU narration integration test')
    def test_native_narration(self):
        import wave
        for language, text, engine in [('en', 'Time to board the train.', 'phonon'),
                                       ('de', 'Der Zug steht am Bahnsteig.', 'scylla')]:
            args = {'language': language, 'text': text, 'output': f'video/public/{language}.wav'}
            result = asyncio.run(video_tools.execute(self.settings, self.chat, 'generate_narration', args))
            self.assertTrue(result['ok'], result)
            self.assertEqual(result['engine'], engine)
            self.assertEqual(result['changes']['applied'], 1)
            with wave.open(str(self.workspace / args['output'])) as wav:
                self.assertEqual(wav.getframerate(), 24000)
                self.assertEqual(wav.getnchannels(), 1)
                self.assertGreater(result['duration_seconds'], 0.3)
                self.assertEqual(wav.getnframes() / wav.getframerate(), result['duration_seconds'])
        async def export():
            job = await self.job(action='create', project='video')
            self.assertEqual(job['status'], 'completed', job)
            src = self.workspace / 'video/src'
            entry = src / 'index.tsx'
            entry.write_text(entry.read_text().replace('{150}', '{30}').replace('1280', '320').replace('720', '180'))
            (src / 'Main.tsx').write_text(
                "import React from 'react';import {AbsoluteFill,Html5Audio,staticFile} from 'remotion';"
                "export const Main=()=> <AbsoluteFill><Html5Audio src={staticFile('en.wav')}/></AbsoluteFill>;")
            job = await self.job(action='render', project='video', output='narrated.mp4')
            self.assertEqual(job['status'], 'completed', job)
            job = await self.job(action='edit', operation='audio', inputs=['narrated.mp4'], output='check.wav')
            self.assertEqual(job['status'], 'completed', job)
            from array import array
            with wave.open(str(self.workspace / 'check.wav')) as audio:
                self.assertGreater(max(array('h', audio.readframes(audio.getnframes()))), 150)
        asyncio.run(export())

    def test_create_and_grouped_approval(self):
        self.settings.confirm_writes = True
        job = asyncio.run(self.job(action='create', project='My project'))
        self.assertEqual(job['status'], 'completed', job)
        self.assertEqual(len(db.list_pending_actions(self.chat)), 1)
        self.assertFalse((self.workspace / 'My project/src/Main.tsx').exists())
        action = job['result']['pending_action']
        result = execute_mutation(self.settings, action['action_type'], action['payload'], self.chat, action['id'])
        self.assertGreaterEqual(result['changes']['applied'], 3)
        self.assertTrue((self.workspace / 'My project/src/Main.tsx').exists())
        second = asyncio.run(self.job(action='create', project='My project'))
        self.assertEqual(second['status'], 'failed')
        self.assertIn('already exist', second['error'])

    def test_paths_and_isolation(self):
        (self.workspace / 'a.mp4').write_bytes(b'video')
        for rel in ('../secret.txt', 'C:/Windows/win.ini', '.agent_backups/a'):
            with self.assertRaises((ValueError, OSError)): video.source_path(self.settings, rel)
        with self.assertRaises(ValueError): video.job_path('../bad')
        job = asyncio.run(self.job(action='create'))
        with self.assertRaises(ValueError): video.get(job['id'], 'other-chat', self.settings)
        self.assertFalse((video.job_path(job['id']) / 'home').exists())
        self.assertFalse((video.job_path(job['id']) / 'work/src').exists())

    def test_sample_then_import_only_named_assets(self):
        from app.tools.workspace_tools import WorkspaceToolkit
        folder = self.workspace / 'picks'
        folder.mkdir()
        (folder/'cache').mkdir()
        (folder/'cache'/'nested.jpg').write_bytes(b'nested')
        (folder/'caption.txt').write_text('caption')
        for name in ('one.JPG', 'two.webp', 'three.png'):
            (folder/name).write_bytes(name.encode())
        toolkit = WorkspaceToolkit(self.settings, self.chat)
        def sample(n):
            return asyncio.run(toolkit.execute('sample_images', {'path':'picks','count':n}, self.chat))
        self.settings.allow_image_tools = True
        picks = sample(2)
        self.assertEqual(picks['candidate_count'], 3)
        self.assertEqual(len(set(picks['paths'])), 2)
        self.assertFalse(sample(4)['ok'])
        project = self.workspace/'slides'; project.mkdir()
        (project/'package.json').write_text('{}')
        self.settings.confirm_writes = True
        def stage(paths):
            return asyncio.run(video_tools.execute(self.settings, self.chat, 'import_remotion_assets',
                                                  {'project':'slides','inputs':paths}))
        result = stage(picks['paths'])
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['changes']['pending'], 2)
        self.assertFalse((project/'public').exists())
        action = result['pending_action']
        execute_mutation(self.settings, action['action_type'], action['payload'], self.chat, action['id'])
        self.assertEqual({p.name for p in (project/'public').iterdir()}, {Path(p).name for p in picks['paths']})
        for asset in result['assets']:
            self.assertEqual((project/'public'/asset['static_file']).read_bytes(), (self.workspace/asset['source']).read_bytes())
        self.assertFalse(stage(['picks/one.JPG', 'picks/one.JPG'])['ok'])
        self.assertFalse(stage(['../escape.jpg'])['ok'])
        self.assertFalse(stage(['picks/cache'])['ok'])
        self.settings.allow_image_tools = False
        self.assertFalse(sample(2)['ok'])

    def test_transition_sampling_and_evidence(self):
        from PIL import Image
        from app.video_transition import compare_frames, sample_times
        media = {'streams':[{'codec_type':'video','avg_frame_rate':'30/1','duration':'2'}]}
        times = sample_times(media, .3, .35)
        self.assertLess(times[0], .3)
        self.assertGreater(times[-1], .65)
        with self.assertRaises(WorkspaceError): sample_times(media, .3, .01)
        with self.assertRaises(WorkspaceError): sample_times(media, 1.9, .4)
        for levels, expected in [([40]*5, 'no_visible_change'), ([0,90,90,90,90], 'single_step'),
                                 ([0,10,100,180,200], 'change_across_multiple_intervals')]:
            for i, color in enumerate(levels):
                Image.new('RGB',(40,40),(color,)*3).save(self.root/f'frame{i}.jpg')
            self.assertEqual(compare_frames(self.root,times)['observation'], expected)

    def test_existing_edit_conflict_and_failure(self):
        target = self.workspace / 'old.mp4'; target.write_bytes(b'old')
        async def worker(job, settings, payload, proxy=None):
            work = video.job_path(job['id']) / 'work'
            (work / 'output.mp4').write_bytes(b'new')
            target.write_bytes(b'user edit')
            return {'ok': True}
        async def run():
            with patch.object(video, 'worker', worker), patch.object(execution, 'self_test', AsyncMock(return_value={'ok': True})):
                return await self.job(action='edit', inputs=['old.mp4'], output='old.mp4')
        job = asyncio.run(run())
        self.assertEqual(job['status'], 'completed', job)
        self.assertEqual(job['result']['changes']['conflicting'], 1)
        self.assertEqual(target.read_bytes(), b'user edit')
        with patch.object(video, 'worker', AsyncMock(side_effect=WorkspaceError('encoding failed'))), patch.object(execution, 'self_test', AsyncMock(return_value={'ok': True})):
            job = asyncio.run(self.job(action='edit', inputs=['old.mp4'], output='failed.mp4'))
        self.assertEqual(job['status'], 'failed')
        self.assertFalse((self.workspace / 'failed.mp4').exists())

    def test_edit_arguments_no_shell(self):
        root = self.root / 'args'; root.mkdir()
        request = video.VideoRequest(action='edit', operation='trim', inputs=['x.mp4'], output='trim.mp4', start=1, duration=2)
        args, output = video.edit_arguments(request, ['input0.mp4'], root)
        self.assertEqual(output, 'output.mp4')
        self.assertIn('file,pipe', args)
        self.assertIn('-ss', args)
        request.operation = 'add_audio'
        with self.assertRaises(ValueError): video.edit_arguments(request, ['input0.mp4'], root)
        request.operation = 'subtitles'
        with self.assertRaises(ValueError): video.edit_arguments(request, ['input0.mp4', 'input1.mp4'], root)

    def test_transcript_reuse_invalidation_and_tool_reply(self):
        source = self.workspace / 'take one.mp4'
        source.write_bytes(b'first')
        async def worker(job, settings, payload):
            (video.job_path(job['id']) / 'work/speech.vtt').write_text(
                'WEBVTT\n\n00:00:02.000 --> 00:00:04.500\nChoose this take.\n\n', encoding='utf-8')
            return {'ok': True}
        args = {'inputs': [source.name]}
        def run(**changes):
            return asyncio.run(video_tools.execute(self.settings, self.chat, 'transcribe_media', {**args, **changes}))
        with patch.object(video, 'worker', AsyncMock(side_effect=worker)) as native, \
             patch.object(video_transcript, 'ready', return_value=True), \
             patch.object(execution, 'self_test', AsyncMock(return_value={'ok': True})):
            first = run()
            self.assertTrue(first['ok'], first)
            self.assertEqual(first['changes']['applied'], 1)
            self.assertEqual(first['cue_count'], 1)
            self.assertIn('00:00:04.500', first['content'])
            self.assertFalse(first['truncated'])
            path = self.workspace / first['transcript_path']
            self.assertEqual(path.name, source.name + '.transcript.vtt')
            path.write_text(path.read_text().replace('Choose', 'Keep'), encoding='utf-8')
            other_chat = db.create_chat('New chat', self.ws['id'])['id']
            with patch.object(video, 'copy_inputs', side_effect=AssertionError('Cache hit copied the source')):
                cached = asyncio.run(video_tools.execute(self.settings, other_chat, 'transcribe_media', args))
            self.assertTrue(cached['reused'])
            self.assertIn('Keep this take', cached['content'])
            self.assertNotIn('execution_id', cached)
            native.assert_awaited_once()
            source.write_bytes(b'second')
            self.assertFalse(run()['reused'])
            self.assertFalse(run(language='de')['reused'])
            words = run(timing='word')
            self.assertTrue(words['transcript_path'].endswith('.words.vtt'))
            self.assertEqual(native.await_count, 4)
            self.assertEqual(source.read_bytes(), b'second')

    def test_transcript_permissions_and_failure(self):
        source = self.workspace / 'clip.wav'
        source.write_bytes(b'original')
        self.settings.confirm_writes = True
        async def worker(job, settings, payload):
            (video.job_path(job['id']) / 'work/speech.vtt').write_text('WEBVTT\n\n', encoding='utf-8')
            return {'ok': True}
        with patch.object(execution, 'self_test', AsyncMock(return_value={'ok': True})):
            with patch.object(video_transcript, 'ready', return_value=False):
                job = asyncio.run(self.job(action='transcribe', inputs=[source.name]))
                self.assertEqual(job['status'], 'failed')
                self.assertIn('setup-whisper', job['error'])
            with patch.object(video_transcript, 'ready', return_value=True), patch.object(video, 'worker', worker):
                job = asyncio.run(self.job(action='transcribe', inputs=[source.name]))
                self.assertEqual(job['result']['cue_count'], 0)
                self.assertEqual(job['result']['changes']['pending'], 1)
                self.assertFalse((self.workspace / job['result']['transcript_path']).exists())
        for args in ({'inputs': []}, {'inputs': [source.name, source.name]}, {'inputs': ['clip.png']},
                     {'inputs': ['../clip.wav']}, {'inputs': [source.name], 'output': '../x.vtt'},
                     {'inputs': [source.name], 'output': source.name}, {'inputs': [source.name], 'language': '-h'}):
            with self.assertRaises(ValueError): asyncio.run(self.job(action='transcribe', **args))

    @unittest.skipUnless(os.getenv('RUN_NATIVE_WHISPER') == '1', 'Optional native Whisper integration test')
    def test_native_speech_to_cut(self):
        import re
        import subprocess
        # Generate a known spoken fixture locally; no user recordings, downloads or model server.
        subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                        "$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Speech; $voice = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                        "$voice.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::NotSet, "
                        "[System.Speech.Synthesis.VoiceAge]::NotSet, 0, [cultureinfo]'en-US'); "
                        "$voice.SetOutputToWaveFile($env:WHISPER_TEST_WAV); "
                        "$voice.Speak('The blue bicycle is parked beside the garden.'); $voice.Dispose()"],
                       env={**os.environ, 'WHISPER_TEST_WAV': str(self.root / 'voice.wav')}, check=True)
        subprocess.run([str(video.RUNTIME / 'node_modules/ffmpeg-static/ffmpeg.exe'), '-loglevel', 'error',
                        '-f', 'lavfi', '-i', 'color=c=blue:s=96x64:r=10:d=14', '-itsoffset', '2', '-i', str(self.root / 'voice.wav'),
                        '-shortest', '-c:v', 'libx264', '-c:a', 'aac', str(self.workspace / 'speech.mp4')], check=True)
        def seconds(stamp):
            h, m, s = stamp.split(':')
            return int(h) * 3600 + int(m) * 60 + float(s)
        async def run():
            plain = await video_tools.execute(self.settings, self.chat, 'transcribe_media', {'inputs': ['speech.mp4']})
            self.assertTrue(plain['ok'], plain)
            self.assertIn('bicycle', plain['content'].lower())
            args = {'inputs': ['speech.mp4'], 'language': 'en', 'timing': 'word'}
            result = await video_tools.execute(self.settings, self.chat, 'transcribe_media', args)
            self.assertTrue(result['ok'], result)
            self.assertIn('bicycle', result['content'].lower())
            cues = re.findall(r'([\d:.]+) --> ([\d:.]+)\n([^\n]+)', result['content'])
            bike = next((seconds(a), seconds(b)) for a, b, words in cues if 'bicycle' in words.lower())
            self.assertGreater(bike[0], 1.7, cues)  # honors the delayed audio track
            start, end = max(0, bike[0] - .15), bike[1] + .15
            job = await self.job(action='edit', operation='trim', inputs=['speech.mp4'], output='bicycle.mp4',
                                 start=start, duration=end-start)
            self.assertEqual(job['status'], 'completed', job)
            probe = await self.job(action='probe', inputs=['bicycle.mp4'])
            self.assertAlmostEqual(float(probe['result']['media']['format']['duration']), end-start, delta=.2)
            again = await video_tools.execute(self.settings, self.chat, 'transcribe_media', args)
            self.assertTrue(again['reused'])
            self.assertEqual(again['content'], result['content'])
            muted = await self.job(action='edit', operation='mute', inputs=['speech.mp4'], output='silent.mp4')
            self.assertEqual(muted['status'], 'completed', muted)
            silent = await self.job(action='transcribe', inputs=['silent.mp4'])
            self.assertIn('No audio track', silent.get('error', ''))
            self.assertFalse((self.workspace / 'silent.mp4.transcript.vtt').exists())
        asyncio.run(run())

    def test_server_read_only_and_ranges(self):
        root = self.root / 'serve'; root.mkdir()
        (root / 'index.html').write_text('<p>test</p>')
        (root / 'clip.mp4').write_bytes(b'0123456789')
        token, url = video.server().reserve(root)
        with httpx.Client(trust_env=False) as client:
            response = client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertIn("connect-src 'self'", response.headers['content-security-policy'])
            response = client.get(url + 'clip.mp4', headers={'Range': 'bytes=2-5'})
            self.assertEqual(response.status_code, 206)
            self.assertEqual(response.content, b'2345')
            self.assertEqual(client.post(url).status_code, 501)
            self.assertEqual(client.get(url + '%2e%2e/secret').status_code, 404)
            self.assertEqual(client.get(video.server().origin + '/api/settings').status_code, 404)
            self.assertEqual(client.get(url + 'clip.mp4', headers={'Range': 'bytes=100-'}).status_code, 416)

    def test_cancel_stops_job_without_publication(self):
        (self.workspace / 'clip.mp4').write_bytes(b'clip')
        async def run():
            started = asyncio.Event()
            async def worker(*_):
                started.set()
                await asyncio.sleep(100)
            with patch.object(video, 'worker', worker), patch.object(execution, 'self_test', AsyncMock(return_value={'ok': True})):
                job = video.start(self.settings, self.chat, video.VideoRequest(action='edit', inputs=['clip.mp4'], output='cancel.mp4'))
                await started.wait()
                video.TASKS[job['id']].cancel()
                await asyncio.gather(video.TASKS[job['id']], return_exceptions=True)
                return job
        job = asyncio.run(run())
        self.assertEqual(job['status'], 'cancelled')
        self.assertFalse((self.workspace / 'cancel.mp4').exists())

    def test_api_local_control_and_cache_delete_preserves_outputs(self):
        from fastapi import FastAPI
        from app.video_api import router
        app = FastAPI(); app.include_router(router)
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=('127.0.0.1', 1)), base_url='http://test') as client:
                url = f'/api/video/chats/{self.chat}'
                self.assertEqual((await client.post(url, json={'action': 'create'})).status_code, 403)
                client.headers['X-Local-App-Control'] = '1'
                self.assertEqual((await client.post(url, headers={'Origin': 'http://evil.invalid'}, json={'action': 'create'})).status_code, 403)
                response = await client.post(url, json={'action': 'create'})
                self.assertEqual(response.status_code, 200, response.text)
                identifier = response.json()['id']
                await video.TASKS[identifier]
                self.assertEqual((await client.get(url)).json()['jobs'][0]['status'], 'completed')
                self.assertEqual((await client.get(f'/api/video/jobs/{identifier}/artifacts/secret.txt?chat_id={self.chat}')).status_code, 404)
                self.assertEqual((await client.delete(f'/api/video/jobs/{identifier}?chat_id={self.chat}')).status_code, 200)
                self.assertTrue((self.workspace / 'video-project/src/Main.tsx').exists())
        asyncio.run(run())

    def test_model_latest_frame_eviction_preserves_attachment(self):
        from PIL import Image
        from app.agent_loop import run_agent
        from tests.test_context_continuation import ScriptedClient, answer, call
        Image.new('RGB', (32, 32), 'red').save(self.workspace / 'attached.png')
        client = ScriptedClient([
            answer(calls=[call('inspect_video_frames', {'inputs': ['a.mp4']})]),
            answer(calls=[call('inspect_video_frames', {'inputs': ['b.mp4']})]),
            answer('Inspected both clips.'),
        ])
        async def fake(*args):
            return {'ok': True, 'kind': 'video_visual', 'video_job_id': args[-1]['inputs'][0]}
        with patch('app.agent_loop.ModelClient', return_value=client), patch.object(video_tools, 'execute', fake), \
             patch.object(video, 'visual_payload', side_effect=lambda identifier, *_: 'data:image/jpeg;base64,' + identifier):
            asyncio.run(run_agent(self.chat, 'Compare these videos', ['attached.png'], self.settings))
        messages = client.calls[-1][0]
        images = [part['image_url']['url'] for msg in messages if isinstance(msg.get('content'), list) for part in msg['content'] if part.get('type') == 'image_url']
        self.assertEqual(len(images), 2)
        self.assertIn('data:image/jpeg;base64,b.mp4', images)
        self.assertNotIn('data:image/jpeg;base64,a.mp4', images)
        self.assertTrue(any('[Earlier video frames omitted' in str(m['content']) for m in messages))

    @unittest.skipUnless(os.getenv('RUN_NATIVE_VIDEO') == '1', 'Native video smoke test is opt-in')
    def test_native_remotion_export_and_edit(self):
        async def run():
            from PIL import Image
            job = await self.job(action='create', project='native video')
            self.assertEqual(job['status'], 'completed', job)
            project = self.workspace / 'native video'
            index = project / 'src/index.tsx'
            index.write_text(index.read_text().replace('1280', '320').replace('720', '180').replace('fps={30}', 'fps={12}').replace('{150}', '{12}'))
            Image.new('RGB', (80, 80), 'red').save(self.workspace / 'asset.png')
            job = await self.job(action='import_assets', project='native video', inputs=['asset.png'])
            self.assertEqual(job['status'], 'completed', job)
            (project / 'src/Main.tsx').write_text("import React from 'react'; import {AbsoluteFill,Img,staticFile,useCurrentFrame} from 'remotion'; export const Main=()=> <AbsoluteFill style={{background:'#15292f'}}><Img src={staticFile('asset.png')} style={{width:80,height:80,marginLeft:useCurrentFrame()*8}}/></AbsoluteFill>;")
            for action in ('preview', 'frame', 'render'):
                job = await self.job(action=action, project='native video', frame=5, output='native.mp4' if action == 'render' else '')
                self.assertEqual(job['status'], 'completed', job)
                self.assertEqual(job['result']['compositions'][0]['id'], 'Main')
                if action == 'frame': self.assertTrue(video.visual_payload(job['id'], self.chat, self.settings).startswith('data:image/jpeg'))
            self.assertGreater((self.workspace / 'native.mp4').stat().st_size, 100)
            job = await self.job(action='frames', inputs=['native.mp4'], transition_start=.25, transition_duration=.5)
            self.assertEqual(job['status'], 'completed', job)
            self.assertEqual(job['result']['transition_check']['observation'], 'change_across_multiple_intervals')
            job = await self.job(action='probe', inputs=['native.mp4'])
            self.assertEqual(job['status'], 'completed', job)
            self.assertAlmostEqual(float(job['result']['media']['format']['duration']), 1, places=1)
            job = await self.job(action='edit', operation='trim', inputs=['native.mp4'], output='trim.mp4', duration=.5)
            self.assertEqual(job['status'], 'completed', job)
            job = await self.job(action='frames', inputs=['trim.mp4'])
            self.assertEqual(job['status'], 'completed', job)
            self.assertTrue(video.visual_payload(job['id'], self.chat, self.settings))
            import math, struct, wave
            import shutil
            shutil.copyfile(self.workspace / 'native.mp4', project / 'public/clip.mp4')
            with wave.open(str(project / 'public/tone.wav'), 'wb') as audio:
                audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(22050)
                audio.writeframes(b''.join(struct.pack('<h', int(2000 * math.sin(i * 2 * math.pi * 440 / 22050))) for i in range(22050)))
            (project / 'src/Main.tsx').write_text("import React from 'react'; import {AbsoluteFill,Html5Video,Html5Audio,staticFile} from 'remotion'; export const Main=()=> <AbsoluteFill><Html5Video src={staticFile('clip.mp4')} muted/><Html5Audio src={staticFile('tone.wav')}/></AbsoluteFill>;")
            job = await self.job(action='render', project='native video', output='with-audio.mp4')
            self.assertEqual(job['status'], 'completed', job)
            job = await self.job(action='probe', inputs=['with-audio.mp4'])
            self.assertTrue(any(s['codec_type'] == 'audio' for s in job['result']['media']['streams']))
            Image.new('RGB', (64, 96), 'blue').save(self.workspace / 'second.jpg')
            job = await self.job(action='edit', operation='slideshow', inputs=['native video/public/asset.png', 'second.jpg'], output='slides.mp4', width=320, height=180, seconds_per_image=.5)
            self.assertEqual(job['status'], 'completed', job)
            (self.workspace / 'captions.srt').write_text('1\n00:00:00,000 --> 00:00:00,800\nLocal subtitle\n')
            job = await self.job(action='edit', operation='subtitles', inputs=['slides.mp4', 'captions.srt'], output='subtitled.mp4')
            self.assertEqual(job['status'], 'completed', job)
            await video.close()
        asyncio.run(run())


if __name__ == '__main__':
    unittest.main()
