from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

from app.main import SystemBrowserPayload, open_system_browser


class SystemBrowserTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        settings = patch("app.main.db.workspace_settings", return_value=SimpleNamespace(workspace_root=str(self.workspace)))
        settings.start()
        self.addCleanup(settings.stop)

    def request(self, host="127.0.0.1"):
        return Request({"type": "http", "client": (host, 1234), "headers": []})

    def test_opens_http_and_preview_urls_with_default_browser(self):
        with patch("app.main.os.startfile", create=True) as launch, patch("app.main.os.name", "nt"):
            for url in ["https://example.com/page?a=1&b=2", "http://127.0.0.1:8765/preview-sandbox/token/demo.html"]:
                self.assertEqual(open_system_browser(SystemBrowserPayload(url=url), self.request(), "1"), {"ok": True})
                launch.assert_called_with(url)

    def test_rejects_unsafe_addresses(self):
        with patch("app.main.os.startfile", create=True) as launch:
            for url in ["file:///C:/test.html", "javascript:alert(1)", "data:text/html,test", "ms-settings:",
                        "https://user:secret@example.com", "https://example.com\\other", "https://example.com/\npath",
                        "http://", "https://example.com:bad", "//example.com"]:
                with self.subTest(url=url), self.assertRaises(HTTPException) as error:
                    open_system_browser(SystemBrowserPayload(url=url), self.request(), "1")
                self.assertEqual(error.exception.status_code, 400)
            launch.assert_not_called()

    def test_opens_original_workspace_html_as_encoded_file_uri(self):
        folder = self.workspace / "nested folder"
        folder.mkdir()
        with patch("app.main.os.startfile", create=True) as launch, patch("app.main.os.name", "nt"):
            for name in ["demo.html", "odd # & %.HTM", "caf\u00e9.html"]:
                target = folder / name
                target.write_text("<!doctype html><h1>Original file</h1>", encoding="utf-8")
                result = open_system_browser(SystemBrowserPayload(path=target.relative_to(self.workspace).as_posix()), self.request(), "1")
                self.assertEqual(result, {"ok": True})
                launch.assert_called_with(target.resolve().as_uri())
                self.assertTrue(launch.call_args.args[0].startswith("file:///"))
                self.assertNotIn("preview-sandbox", launch.call_args.args[0])
                self.assertNotIn("preview_t", launch.call_args.args[0])

    def test_rejects_missing_ambiguous_or_non_html_file_targets(self):
        (self.workspace / "run.cmd").write_text("echo unsafe", encoding="utf-8")
        (self.workspace / "directory.html").mkdir()
        (self.root / "outside.html").write_text("outside", encoding="utf-8")
        invalid_paths = ["", " ", "missing.html", "run.cmd", "directory.html", "../outside.html",
                         "..\\outside.html", str(self.root / "outside.html"), "//host/share/page.html",
                         "file:///C:/test.html", "demo.html:secret", "demo\n.html"]
        with patch("app.main.os.startfile", create=True) as launch:
            payloads = [SystemBrowserPayload(), SystemBrowserPayload(url="https://example.com", path="demo.html")]
            payloads.extend(SystemBrowserPayload(path=path) for path in invalid_paths)
            for payload in payloads:
                with self.subTest(payload=payload), self.assertRaises(HTTPException) as error:
                    open_system_browser(payload, self.request(), "1")
                self.assertEqual(error.exception.status_code, 400)
            launch.assert_not_called()

    def test_rejects_symlink_escape(self):
        outside = self.root / "outside.html"
        outside.write_text("outside", encoding="utf-8")
        try:
            (self.workspace / "linked.html").symlink_to(outside)
        except OSError:
            self.skipTest("Symlink creation not permitted")
        with patch("app.main.os.startfile", create=True) as launch, self.assertRaises(HTTPException) as error:
            open_system_browser(SystemBrowserPayload(path="linked.html"), self.request(), "1")
        self.assertEqual(error.exception.status_code, 400)
        launch.assert_not_called()

    def test_requires_local_ui_control(self):
        for host, header in [("127.0.0.1", ""), ("192.168.1.5", "1")]:
            for payload in [SystemBrowserPayload(url="https://example.com"), SystemBrowserPayload(path="demo.html")]:
                with self.assertRaises(HTTPException) as error:
                    open_system_browser(payload, self.request(host), header)
                self.assertEqual(error.exception.status_code, 403)

    def test_launch_failure_is_reported(self):
        with patch("app.main.os.name", "nt"), patch("app.main.os.startfile", create=True, side_effect=OSError("No association")):
            with self.assertRaises(HTTPException) as error:
                open_system_browser(SystemBrowserPayload(url="https://example.com"), self.request(), "1")
            self.assertEqual(error.exception.status_code, 500)
            self.assertIn("No association", error.exception.detail)
