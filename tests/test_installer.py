import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'installer'))
import manage
from manage import components,release


class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.src,self.feed,self.dst = [self.base/key for key in ('src','feed','installed')]
        for path in (self.src/'app',self.src/'data',self.src/'app/coding',self.src/'runtime/blender/library',self.dst/'.install'):
            path.mkdir(parents=True)
        (self.src/'app/main.py').write_text('first')
        (self.src/'data/settings.json').write_text('secret')
        (self.src/'app/coding/private.py').write_text('secret')
        (self.src/'runtime/blender/library/tree.glb').write_bytes(b'art')

    def sync(self,state=None):
        doc = release.manifest(str(self.feed))
        changes,records = manage.plan(self.dst,doc,['core'],state or {},{})
        manage.apply(self.dst,str(self.feed),changes)
        return records

    def test_update_uses_only_changed_objects(self):
        release.build(self.src,self.feed,'one',libraries=['starters'])
        with ZipFile(self.feed/'local-agent.zip') as z:
            self.assertEqual(z.namelist(),['app/main.py'])
        records = self.sync()
        state = {'files':records}
        data = self.dst/'data'
        data.mkdir()
        (data/'settings.json').write_text('{"my_setting":true}')
        con = sqlite3.connect(data/'agent.db')
        con.execute('create table chats(body text)')
        con.execute("insert into chats values('my chat')")
        con.commit()
        con.close()
        game = self.dst/'workspace/my edited game'
        game.parent.mkdir()
        game.write_text('user work')
        (self.src/'app/new.py').write_text('new file')
        release.build(self.src,self.feed,'two',libraries=['starters'])
        with patch.object(release,'object_file',wraps=release.object_file) as fetch:
            records = self.sync(state)
            self.assertEqual(fetch.call_count,1)
            self.sync({'files':records})
            self.assertEqual(fetch.call_count,1,'unchanged install requested a payload')
        self.assertFalse((self.dst/'runtime').exists())
        self.assertEqual(game.read_text(),'user work')
        self.assertEqual((data/'settings.json').read_text(),'{"my_setting":true}')
        backup, = (self.dst/'.install/backups').glob('*/agent.db')
        for db in (data/'agent.db',backup):
            con = sqlite3.connect(db)
            self.assertEqual(con.execute('select body from chats').fetchone(),('my chat',))
            con.close()

    def test_rejects_tampered_object_before_publish(self):
        doc = release.build(self.src,self.feed,'one')
        d = doc['components']['core']['app/main.py']['sha256']
        (self.feed/'objects'/d).write_bytes(b'wrong')
        with self.assertRaisesRegex(ValueError,'checksum mismatch'):
            self.sync()
        self.assertFalse((self.dst/'app/main.py').exists())

    def test_legacy_adoption_and_external_library(self):
        release.build(self.src,self.feed,'one')
        (self.dst/'app').mkdir()
        (self.dst/'app/main.py').write_text('pre-installer code')
        (self.dst/'app/local.py').write_text('user file')
        changes,records = manage.plan(self.dst,release.manifest(str(self.feed)),['core','storepacks'],{},
                                      {'godot_storepacks_dir':str(self.base/'elsewhere')})
        manage.apply(self.dst,str(self.feed),changes)
        self.assertNotIn('storepacks',records)
        saved, = (self.dst/'.install/backups').glob('*/files/app/main.py')
        self.assertEqual(saved.read_text(),'pre-installer code')
        self.assertEqual((self.dst/'app/local.py').read_text(),'user file')

    def test_busy_installation(self):
        with manage.exclusive(self.dst), self.assertRaisesRegex(RuntimeError,'using this installation'):
            with manage.exclusive(self.dst):
                self.fail('double lock')

    def test_registered_workspace_inside_program(self):
        (self.dst/'data').mkdir()
        con = sqlite3.connect(self.dst/'data/agent.db')
        con.execute('create table workspaces(root_path text)')
        con.execute('insert into workspaces values(?)',(str(self.dst/'app'),))
        con.commit()
        con.close()
        with self.assertRaisesRegex(ValueError,'registered workspace'):
            manage.protect_workspaces(self.dst,{},[('app/main.py',None,{})],['core'])
        manage.protect_workspaces(self.dst,{},[('static/index.html',None,{})],['core'])

    def test_retired_files_and_user_changes(self):
        release.build(self.src,self.feed,'one')
        state = {'files':self.sync()}
        (self.src/'app/main.py').rename(self.src/'app/renamed.py')
        release.build(self.src,self.feed,'two')
        (self.dst/'app/main.py').write_text('my edit')
        with self.assertRaisesRegex(ValueError,'Locally modified'):
            self.sync(state)
        (self.dst/'app/main.py').write_text('first')
        self.sync(state)
        self.assertFalse((self.dst/'app/main.py').exists())
        self.assertEqual((self.dst/'app/renamed.py').read_text(),'first')

    def test_paths_and_modes(self):
        for path in ('app/../private.py','data/agent.db','APP/main.py','app/aux.py','app/main.py:bad','app/x.py.','app/coding/x.py','workspace/x.py'):
            self.assertFalse(release.allowed('core',path),path)
        self.assertEqual(manage.choose('core',None),['core'])
        self.assertEqual(manage.choose(None,'whisper'),['core','execution','video','whisper'])
        self.assertEqual(set(manage.choose('full',None)),set(components.DEPS))

    @unittest.skipUnless(os.getenv('TEST_EXISTING_COMPONENTS')=='1','Requires existing complete installation')
    def test_existing_install_no_downloads(self):
        with patch.object(components,'call',side_effect=AssertionError('unexpected install command')), patch.object(
            components,'fetch',side_effect=AssertionError('unexpected network')), patch('subprocess.run',wraps=subprocess.run) as runs:
            for name in components.closure(components.DEPS):
                components.provision(ROOT,name,{})
            self.assertTrue(all('-c' in call.args[0] for call in runs.call_args_list))

    @unittest.skipUnless(os.getenv('TEST_FRESH_INSTALLER')=='1','Creates a disposable real venv; may contact PyPI')
    def test_real_windows_bootstrap_and_update(self):
        release.build(ROOT,self.feed,'smoke',libraries=['starters','storepacks'])
        def run(script,*args,env=None):
            cmd = [os.environ['COMSPEC'],'/d','/c',str(script),*map(str,args)]
            result = subprocess.run(cmd,cwd=self.base,env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            self.assertEqual(result.returncode,0,result.stdout[-8000:])
            return result.stdout
        run(ROOT/'install.bat','--target',self.dst,'--source',self.feed,'--mode','core','--yes')
        env = {**os.environ,'PIP_NO_INDEX':'1'}
        result = run(self.dst/'update.bat','--mode','core','--yes',env=env)
        self.assertIn('Release files to change: 0',result)
        self.assertIn('already installed',result)
        self.assertFalse((self.dst/'runtime/godot/bin').exists())
        subprocess.run([self.dst/'.venv/Scripts/python.exe','-B','-c','from app.main import app; assert app'],cwd=self.dst,check=True)
        if os.getenv('TEST_FULL_INSTALLER')=='1':
            subprocess.run([os.environ['COMSPEC'],'/d','/c',str(self.dst/'update.bat'),'--mode','full','--yes'],cwd=self.dst,check=True)
            self.assertTrue((self.dst/'runtime/video/bin/remotion.exe').is_file())
            self.assertTrue((self.dst/'runtime/narration/scylla/packages/scyllasband/cli.py').is_file())


if __name__=='__main__':
    unittest.main()
