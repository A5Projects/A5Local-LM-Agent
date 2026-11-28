import asyncio
import hashlib
import json
import os
import shutil
import struct
import unittest
from unittest.mock import patch

from app import blender_assets, blender_library as lib, video, video_tools
from tests import test_skills as fixtures


class BlenderLibraryTests(unittest.TestCase):
    def setUp(self):
        fixtures.SkillsCase.setUp(self)
        self.settings.allow_blender_tools = True

    def call(self, **args):
        return asyncio.run(video_tools.execute(self.settings,self.chat,'blender_asset',args))

    def test_discovery_and_permissions(self):
        for word,key in [('human','office-human'),('car','toy-car'),('tree','tree'),('prop','trophy')]:
            with self.subTest(word=word):
                result = self.call(action='library',query=word)
                self.assertIn(key,[r['asset_id'] for r in result['items']])
                self.assertEqual(self.call(action='library',query=word,page=2)['items'],[])
        self.settings.allow_blender_tools = False
        with self.assertRaisesRegex(ValueError,'Enable Blender'):
            self.call(action='library')

    def test_only_approved_self_contained_copies(self):
        root = self.root/'starters'
        root.mkdir()
        for ext in ('.glb','.json'):
            shutil.copyfile(lib.ROOT/('tree'+ext),root/('tree'+ext))
        with patch.object(lib,'ROOT',root):
            with self.assertRaises(ValueError):
                lib.stage('../tree',self.data)
            (root/'tree.glb').write_bytes(b'changed source')
            with self.assertRaisesRegex(ValueError,'fingerprint'):
                lib.stage('tree',self.data)
            doc = json.dumps({'buffers':[{'uri':'file:///unapproved.bin'}]}).encode()
            payload = struct.pack('<4sIII4s',b'glTF',2,20+len(doc),len(doc),b'JSON')+doc
            (root/'tree.glb').write_bytes(payload)
            row = json.loads((root/'tree.json').read_text())
            row['sha256'] = hashlib.sha256(payload).hexdigest()
            (root/'tree.json').write_text(json.dumps(row))
            with self.assertRaisesRegex(ValueError,'self-contained'):
                lib.stage('tree',self.data)

    def test_validation(self):
        for recipe in ({},{'library_asset':'../tree'},{'library_edits':{'Body':{}}},
                       {'library_asset':'tree','library_edits':{'tree':{'material':'Unknown'}}}):
            with self.assertRaises(ValueError):
                blender_assets.Scene.model_validate(recipe)
        with self.assertRaisesRegex(ValueError,'either'):
            video.start(self.settings,self.chat,video.VideoRequest(action='blender_preview',asset_id='tree',scene_path='tree.json'))

    @unittest.skipUnless(os.getenv('RUN_NATIVE_BLENDER')=='1','Optional installed native Blender library')
    def test_render_all_and_edit_copy(self):
        for key in ('office-human','tree','toy-car','trophy'):
            result = self.call(action='preview',asset_id=key)
            self.assertTrue(result['ok'],result)
            self.assertEqual(result['kind'],'video_visual')
            self.assertTrue(result['parts'])
            if key=='office-human':
                self.assertTrue({'Shirt','Tie','Trousers'} <= set(result['parts']))
        master = lib.ROOT/'office-human.glb'
        before = hashlib.sha256(master.read_bytes()).digest()
        scene = self.workspace/'test.json'
        scene.write_text(json.dumps({'library_asset':'office-human','library_edits':{'oops':{}}}))
        bad = self.call(action='preview',scene_path='test.json')
        self.assertFalse(bad['ok'])
        self.assertIn('Tie',bad['error'])
        scene.write_text(json.dumps({'library_asset':'office-human','materials':{'Green silk':{'color':[0,.3,0]}},
                                     'library_edits':{'Tie':{'material':'Green silk'}}}))
        job = self.call(action='preview',scene_path='test.json')
        self.assertTrue(job['ok'],job)
        publish = self.call(action='export',preview_id=job['preview_id'],output='human.glb')
        self.assertEqual(publish['changes']['applied'],1)
        with (self.workspace/'human.glb').open('rb') as f:
            length = struct.unpack_from('<I',f.read(20),12)[0]
            doc = json.loads(f.read(length))
        mesh = next(n['mesh'] for n in doc['nodes'] if n['name']=='Tie')
        mat = doc['meshes'][mesh]['primitives'][0]['material']
        self.assertEqual(doc['materials'][mat]['name'],'Green silk')
        self.assertEqual(hashlib.sha256(master.read_bytes()).digest(),before)
        self.settings.confirm_writes = True
        pending = self.call(action='export',preview_id=job['preview_id'],output='pending.blend')
        self.assertEqual(pending['changes']['pending'],1)
        self.assertFalse((self.workspace/'pending.blend').exists())
