import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from runtime.godot import install as setup


class GodotSetupTests(unittest.TestCase):
    def test_verified_offline_download_and_reuse(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root/'offline.zip'
            engine = b'fixture-engine'
            with ZipFile(archive,'w') as z:
                z.writestr(setup.NAME,engine)
                z.writestr('unneeded.exe',b'other')
            with patch.object(setup,'SHA',hashlib.sha256(engine).hexdigest()), patch.object(setup,'ZIP_SHA',setup.digest(archive)):
                dest = setup.install(archive,root)
                self.assertEqual(list(dest.parent.iterdir()),[dest])
                self.assertEqual(dest.read_bytes(),engine)
                with patch.object(setup.subprocess,'run') as downloader:
                    self.assertEqual(setup.install(None,root),dest)
                    downloader.assert_not_called()
                    dest.unlink()
                    downloader.side_effect = lambda args,check: Path(args[-2]).write_bytes(archive.read_bytes())
                    self.assertEqual(setup.install(None,root).read_bytes(),engine)
                bad = root/'bad.exe'
                bad.write_bytes(b'not the engine')
                with self.assertRaisesRegex(ValueError,'checksum mismatch'):
                    setup.install(bad,root)
                archive.write_bytes(b'corrupted')
                with self.assertRaisesRegex(ValueError,'ZIP checksum mismatch'):
                    setup.install(archive,root)
                self.assertEqual(dest.read_bytes(),engine)
