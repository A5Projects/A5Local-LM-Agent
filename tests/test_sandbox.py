from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.workspace.sandbox import WorkspaceError, WorkspaceSandbox


class LocalTemp:
    def __enter__(self) -> Path:
        self.context = tempfile.TemporaryDirectory()
        self.path = Path(self.context.name)
        return self.path

    def __exit__(self, *_args) -> None:
        self.context.cleanup()


class WorkspaceSandboxTests(unittest.TestCase):
    def test_rejects_parent_escape(self) -> None:
        with LocalTemp() as tmp:
            root = tmp / "root"
            root.mkdir()
            sandbox = WorkspaceSandbox(root)
            with self.assertRaises(WorkspaceError):
                sandbox.resolve("../outside.txt")

    def test_rejects_absolute_escape(self) -> None:
        with LocalTemp() as tmp:
            root = tmp / "root"
            root.mkdir()
            outside = tmp / "outside.txt"
            outside.write_text("x", encoding="utf-8")
            sandbox = WorkspaceSandbox(root)
            with self.assertRaises(WorkspaceError):
                sandbox.resolve(outside, must_exist=True)

    def test_write_target_must_resolve_inside_existing_parent(self) -> None:
        with LocalTemp() as tmp:
            root = tmp / "root"
            root.mkdir()
            sandbox = WorkspaceSandbox(root)
            target = sandbox.resolve("nested/file.txt", for_write=True)
            self.assertTrue(str(target).startswith(str(root)))

    @unittest.skipIf(not hasattr(Path, "symlink_to"), "symlink unsupported")
    def test_rejects_symlink_escape_when_reading(self) -> None:
        with LocalTemp() as tmp:
            root = tmp / "root"
            root.mkdir()
            outside = tmp / "outside.txt"
            outside.write_text("x", encoding="utf-8")
            link = root / "link.txt"
            try:
                link.symlink_to(outside)
            except OSError:
                self.skipTest("symlink creation not permitted")
            sandbox = WorkspaceSandbox(root)
            with self.assertRaises(WorkspaceError):
                sandbox.resolve("link.txt", must_exist=True)


if __name__ == "__main__":
    unittest.main()
