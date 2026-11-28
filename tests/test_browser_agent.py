from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

from PIL import Image

from app import db
from app.browser_agent import evaluate_url_policy, validate_download_payload
from app.config import AppSettings
from app.tools.workspace_tools import WorkspaceToolkit, tool_schemas


class BrowserAgentTests(unittest.TestCase):
    def test_browser_and_execution_tools_are_omitted_when_disabled(self) -> None:
        names = {item["function"]["name"] for item in tool_schemas(AppSettings())}
        self.assertNotIn("browser_open", names)
        self.assertNotIn("check_html_file", names)
        self.assertIn("prepare_image_folder", names)
        self.assertIn("read_file", names)

        no_managed_images = AppSettings(allow_image_tools=False)
        names = {item["function"]["name"] for item in tool_schemas(no_managed_images)}
        self.assertNotIn("prepare_image_folder", names)
        self.assertNotIn("inspect_image_contact_sheet", names)
        self.assertNotIn("open_next_image_batch", names)
        self.assertNotIn("complete_image_batch", names)
        self.assertNotIn("image_folder_status", names)
        self.assertNotIn("finish_image_folder", names)
        self.assertIn("read_file", names)

        enabled = AppSettings(allow_browser_tools=True, allow_execution_tools=True)
        names = {item["function"]["name"] for item in tool_schemas(enabled)}
        self.assertIn("browser_open", names)
        self.assertIn("browser_open_workspace_file", names)
        self.assertIn("browser_upload", names)
        self.assertIn("check_html_file", names)

    def test_workspace_html_opens_through_approved_local_route(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "demo.htm").write_text("<title>Demo</title>", encoding="utf-8")
            settings = AppSettings(workspace_root=str(root), allow_browser_tools=True)
            toolkit = WorkspaceToolkit(settings)
            observed = {"ok": True, "kind": "browser_observation", "url": "test"}
            with patch("app.tools.workspace_tools.browser_manager.open", new=AsyncMock(return_value=observed)) as open_mock, patch(
                "app.workspace_preview.db.list_workspaces", return_value=[{"id": "workspace-a", "root_path": str(root)}]
            ):
                result = asyncio.run(
                    toolkit.execute("browser_open_workspace_file", {"path": "demo.htm"}, chat_id="chat-id")
                )
            self.assertTrue(result["ok"])
            self.assertEqual(result["workspace_path"], "demo.htm")
            opened_url = open_mock.await_args.args[2]
            self.assertEqual(opened_url, "http://127.0.0.1:8765/preview/workspace-a/demo.htm")
            self.assertNotIn("file://", opened_url)

    def test_network_policies_keep_file_and_private_targets_blocked(self) -> None:
        async def check() -> None:
            local = AppSettings(browser_network_policy="local-only")
            self.assertTrue((await evaluate_url_policy(local, "http://127.0.0.1:8765/", {}))[0])
            self.assertFalse((await evaluate_url_policy(local, "https://example.com/", {}))[0])
            self.assertFalse((await evaluate_url_policy(local, "file:///C:/secret.txt", {}))[0])

            assets = AppSettings(browser_network_policy="local-assets")
            allowed, reason = await evaluate_url_policy(
                assets,
                "https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js",
                {},
            )
            self.assertTrue(allowed)
            self.assertEqual(reason, "approved HTTPS asset host")
            self.assertTrue((await evaluate_url_policy(assets, "https://unpkg.com/three@0.128.0/build/three.min.js", {}))[0])
            self.assertTrue((await evaluate_url_policy(assets, "https://cdn.jsdelivr.net/npm/three@0.128.0/build/three.min.js", {}))[0])
            self.assertFalse((await evaluate_url_policy(assets, "https://example.com/library.js", {}))[0])
            self.assertFalse((await evaluate_url_policy(assets, "http://cdn.jsdelivr.net/library.js", {}))[0])
            self.assertFalse((await evaluate_url_policy(assets, "file:///C:/secret.txt", {}))[0])

            public = AppSettings(browser_network_policy="public-web")
            self.assertFalse((await evaluate_url_policy(public, "http://192.168.1.20/", {}))[0])
            self.assertFalse((await evaluate_url_policy(public, "http://127.0.0.1:3000/", {}))[0])
            public.browser_allowed_local_origins.append("http://127.0.0.1:3000")
            self.assertTrue((await evaluate_url_policy(public, "http://127.0.0.1:3000/", {}))[0])

            unrestricted = AppSettings(browser_network_policy="unrestricted")
            self.assertTrue((await evaluate_url_policy(unrestricted, "http://192.168.1.20/", {}))[0])
            self.assertFalse((await evaluate_url_policy(unrestricted, "file:///C:/secret.txt", {}))[0])

        asyncio.run(check())

    def test_download_content_validation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            image_path = tmp_path / "image.png"
            Image.new("RGB", (8, 8), "red").save(image_path)
            self.assertTrue(validate_download_payload(image_path, ".png"))

            fake_image = tmp_path / "fake.png"
            fake_image.write_text("not an image", encoding="utf-8")
            self.assertFalse(validate_download_payload(fake_image, ".png"))

            pdf = tmp_path / "document.pdf"
            pdf.write_bytes(b"%PDF-1.7\n")
            self.assertTrue(validate_download_payload(pdf, ".pdf"))

            archive = tmp_path / "result.zip"
            with ZipFile(archive, "w") as handle:
                handle.writestr("result.txt", "ok")
            self.assertTrue(validate_download_payload(archive, ".zip"))

            data = tmp_path / "result.json"
            data.write_text(json.dumps({"ok": True}), encoding="utf-8")
            self.assertTrue(validate_download_payload(data, ".json"))

    def test_browser_bookmarks_use_global_sqlite_store(self) -> None:
        original_path = db.DB_PATH
        try:
            with tempfile.TemporaryDirectory() as directory:
                db.DB_PATH = Path(directory) / "agent.db"
                db.init_db()
                bookmark = db.create_browser_bookmark("Example", "https://example.com")
                self.assertEqual(db.get_browser_bookmark(bookmark["id"])["url"], "https://example.com")
                self.assertEqual(db.list_browser_bookmarks()[0]["name"], "Example")
                self.assertTrue(db.delete_browser_bookmark(bookmark["id"]))
                self.assertEqual(db.list_browser_bookmarks(), [])
        finally:
            db.DB_PATH = original_path


if __name__ == "__main__":
    unittest.main()
