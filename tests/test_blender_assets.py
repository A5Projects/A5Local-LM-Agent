import asyncio
import json
import os
import struct
import subprocess
import unittest

from app import blender_assets as blender, config, db, video, video_tools
from app.tools.workspace_tools import tool_schemas
from tests import test_skills as fixtures


class BlenderTests(unittest.TestCase):
    def setUp(self):
        fixtures.SkillsCase.setUp(self)
        self.settings.allow_blender_tools = True

    def test_gates_and_schema(self):
        def advertised():
            return 'blender_asset' in {s['function']['name'] for s in tool_schemas(self.settings)}
        self.settings.allow_video_tools = False
        self.assertTrue(advertised())
        self.settings.allow_blender_tools = False
        self.assertFalse(advertised())
        self.settings.allow_video_tools = True
        with self.assertRaisesRegex(ValueError, 'Enable Blender'):
            video.start(self.settings, self.chat, video.VideoRequest(action='blender_preview', scene_path='x.json'))
        self.settings.allow_blender_tools = True
        self.settings.allow_execution_tools = False
        self.assertFalse(advertised())

    def test_data_only(self):
        self.assertEqual(len(blender.Scene.model_validate(blender.EXAMPLE).objects), 1)
        for part in ({'kind': 'script', 'code': 'hello'}, {'kind': 'box', 'texture': '../outside.png'},
                     {'kind': 'mesh', 'vertices': [[0,0,0]]*3, 'faces': [[0,1,3]]},
                     {'kind': 'box', 'position': [1,0,float('nan')]}, {'kind': 'tube', 'points': []},
                     {'kind': 'sphere', 'material': 'missing'}):
            with self.subTest(part=part), self.assertRaises(ValueError):
                blender.Scene.model_validate({'objects': [{'name': 'Part', **part}]})

    @unittest.skipUnless(os.getenv('RUN_NATIVE_BLENDER') == '1', 'Optional portable Blender rendering test')
    def test_native_preview_and_export(self):
        if os.environ.get('TEST_BLENDER_EXE'):
            self.settings.blender_executable = os.environ['TEST_BLENDER_EXE']
        source = config.APP_ROOT / 'docs/examples/table-radio.json'
        (self.workspace / 'radio.json').write_bytes(source.read_bytes())
        async def run(**args):
            return await video_tools.execute(self.settings, self.chat, 'blender_asset', args)
        result = asyncio.run(run(action='preview', scene_path='radio.json'))
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['kind'], 'video_visual')
        key = result['preview_id']
        self.assertTrue(video.visual_payload(key, self.chat, self.settings).startswith('data:image/jpeg;base64,'))
        from PIL import Image, ImageStat
        with Image.open(video.job_path(key) / 'artifacts/views.jpg') as image:
            self.assertEqual(image.size, (1200, 426))
            for i in range(3):
                self.assertGreater(max(ImageStat.Stat(image.crop((400*i,0,400*i+400,400))).stddev), 6)
        for view in ('front','rear','top'):
            name = f'{view}.png'
            shot = asyncio.run(run(action='export', preview_id=key, view=view, output='renders/'+name))
            self.assertTrue(shot['ok'], shot)
            path = self.workspace/'renders'/name
            self.assertEqual(path.read_bytes(), (video.job_path(key)/'artifacts'/name).read_bytes())
            with Image.open(path) as im:
                self.assertEqual((im.format, im.size), ('PNG',(400,400)))
                self.assertGreater(max(ImageStat.Stat(im).stddev), 6)
        for ext in ('blend','glb'):
            export = asyncio.run(run(action='export', preview_id=key, output=f'assets/radio.{ext}'))
            self.assertTrue(export['ok'], export)
            self.assertEqual(export['changes']['applied'], 1)
            self.assertEqual((self.workspace / f'assets/radio.{ext}').read_bytes(),
                             (video.job_path(key) / f'asset/asset.{ext}').read_bytes())
        glb = (self.workspace / 'assets/radio.glb').read_bytes()
        self.assertEqual(glb[:4], b'glTF')
        data = json.loads(glb[20:20+struct.unpack_from('<I', glb, 12)[0]])
        self.assertEqual(len(data['nodes']), len(json.loads(source.read_bytes())['objects']))
        self.assertNotIn('cameras', data)
        self.assertNotIn('uri', data['buffers'][0])
        self.assertIn('Carry handle', [node['name'] for node in data['nodes']])
        inspect = subprocess.run([str(blender.executable(self.settings)), '--background', '--factory-startup', '--disable-autoexec',
            '--offline-mode', str(self.workspace / 'assets/radio.blend'), '--python-exit-code', '1',
            '--python-expr', "import bpy; assert bpy.data.objects['Carry handle'].type == 'CURVE'; "
            "assert bpy.data.objects['Cabinet'].modifiers['Edge bevel'].type == 'BEVEL'; assert not bpy.context.scene.camera"],
            capture_output=True, timeout=60)
        self.assertEqual(inspect.returncode, 0, inspect.stdout + inspect.stderr)
        self.settings.confirm_writes = True
        pending = asyncio.run(run(action='export', preview_id=key, output='other.glb'))
        self.assertEqual(pending['changes']['pending'], 1)
        self.assertFalse((self.workspace / 'other.glb').exists())
        with self.assertRaises(ValueError):
            asyncio.run(run(action='export', preview_id=key, output='../bad.glb'))
        other = db.create_chat('Different chat', self.ws['id'])['id']
        denied = asyncio.run(video_tools.execute(self.settings, other, 'blender_asset', {'action':'export','preview_id':key,'output':'other.glb'}))
        self.assertFalse(denied['ok'])
        self.assertIn('another chat', denied['error'])
