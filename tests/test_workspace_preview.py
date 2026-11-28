from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
import socket
import httpx
from unittest.mock import patch
from urllib.parse import urljoin

from fastapi.testclient import TestClient

from app.config import AppSettings
from app.main import app
from app.preview_server import preview_server
from app.workspace_preview import PREVIEW_GRANTS, effective_preview_policy, isolated_preview_url, workspace_preview_url


class WorkspacePreviewTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.directory = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.root = self.directory / "workspace"
        (self.root / "demo" / "js").mkdir(parents=True)
        (self.root / "demo" / "index.html").write_text('<script src="js/main.js"></script>', encoding="utf-8")
        (self.root / "demo" / "js" / "main.js").write_text('window.loaded = true;', encoding="utf-8")
        (self.root / "demo" / "js" / "module.mjs").write_text('export const answer = 42;', encoding="utf-8")
        (self.root / "demo" / "style.css").write_text('body { color: red; }', encoding="utf-8")
        (self.root / "demo" / "odd # & %.js").write_text('/* special */', encoding="utf-8")
        self.workspace = {"id": "workspace-a", "root_path": str(self.root)}
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.settings = AppSettings(workspace_root=str(self.root), browser_network_policy="local-assets", preview_network_policy="local-assets", preview_port=port)
        self.addCleanup(preview_server.close)
        self.stack.enter_context(patch("app.main.db.get_workspace", side_effect=lambda key: self.workspace if key == "workspace-a" else None))
        self.stack.enter_context(patch("app.main.db.active_workspace", return_value=self.workspace))
        self.stack.enter_context(patch("app.main.db.workspace_settings", return_value=self.settings))
        self.stack.enter_context(patch("app.workspace_preview.db.list_workspaces", return_value=[self.workspace]))
        # No context manager: do not run real-app startup/database initialization.
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(PREVIEW_GRANTS.clear)

    def test_relative_assets_and_special_names(self):
        url = workspace_preview_url(self.root, "demo/index.html")
        self.assertIn("/preview/workspace-a/demo/index.html", url)
        self.assertEqual(self.client.get(url).status_code, 200)
        js = self.client.get(urljoin(url, "js/main.js"))
        self.assertEqual(js.status_code, 200)
        self.assertTrue(js.headers["content-type"].startswith("text/javascript"))
        self.assertIn("loaded", js.text)
        self.assertEqual(self.client.get(urljoin(url, "js/module.mjs")).headers["content-type"], "text/javascript; charset=utf-8")
        self.assertEqual(self.client.get(urljoin(url, "style.css")).status_code, 200)
        special = workspace_preview_url(self.root, "demo/odd # & %.js")
        self.assertEqual(self.client.get(special).text, '/* special */')
        self.assertEqual(self.client.head(url).content, b"")
        self.assertEqual(self.client.get(url).headers["cache-control"], "no-store")

    def test_directory_index_and_workspace_identity(self):
        result = self.client.get("/preview/workspace-a/demo", follow_redirects=False)
        self.assertEqual(result.status_code, 307)
        self.assertTrue(result.headers["location"].endswith("/demo/"))
        self.assertEqual(self.client.get("/preview/workspace-a/demo/").status_code, 200)
        # URL stays pinned even if another workspace becomes active.
        with patch("app.main.db.active_workspace", return_value={"id": "other"}):
            self.assertEqual(self.client.get("/preview/workspace-a/demo/index.html").status_code, 200)
        self.assertEqual(self.client.get("/preview/missing/demo/index.html").status_code, 404)

    def test_no_traversal_or_write_methods(self):
        (self.directory / "outside.txt").write_text("outside-secret", encoding="utf-8")
        for path in ("%2e%2e/outside.txt", "..%5coutside.txt", "C%3a/Windows/win.ini", "demo/index.html%3asecret", "missing.js"):
            with self.subTest(path=path):
                result = self.client.get("/preview/workspace-a/" + path)
                self.assertIn(result.status_code, (400, 404))
                self.assertNotIn("outside-secret", result.text)
        self.assertEqual(self.client.post("/preview/workspace-a/demo/index.html", content="changed").status_code, 405)

    def test_symlink_escape(self):
        outside = self.directory / "outside.js"
        outside.write_text("secret", encoding="utf-8")
        try:
            (self.root / "escape.js").symlink_to(outside)
        except OSError:
            self.skipTest("Symlink creation not permitted")
        self.assertEqual(self.client.get("/preview/workspace-a/escape.js").status_code, 404)

    def test_isolated_preview_cors_and_network_policy(self):
        url = isolated_preview_url("workspace-a", "demo/index.html", self.settings)
        result = self.client.get(url)
        csp = result.headers["content-security-policy"]
        self.assertIn("https://cdnjs.cloudflare.com", csp)
        self.assertIn("sandbox allow-scripts", csp)
        self.assertNotIn("allow-same-origin", csp)
        self.assertNotIn("'self'", csp)
        self.assertNotIn("https:;", csp)
        self.assertEqual(result.headers["access-control-allow-origin"], "*")
        self.assertEqual(self.client.get(urljoin(url, "js/main.js")).status_code, 200)
        self.assertNotIn("access-control-allow-origin", self.client.get("/preview/workspace-a/demo/js/main.js").headers)
        self.assertEqual(self.client.get("/preview-sandbox/unknown/demo/index.html").status_code, 404)
        self.settings.preview_network_policy = "local-only"
        local_url = isolated_preview_url("workspace-a", "demo/index.html", self.settings)
        self.assertNotEqual(local_url, url)
        self.assertNotIn("cdnjs", self.client.get(local_url).headers["content-security-policy"])

    def test_file_metadata_contains_preview_and_effective_policy(self):
        result = self.client.get("/api/workspace/file", params={"path": "demo/index.html"}).json()
        self.assertEqual(result.get("preview_network_policy"), "local-assets", result)
        self.assertTrue(result["preview_url"].endswith("/demo/index.html"))
        self.assertEqual(httpx.get(result["preview_url"]).status_code, 200)
        self.assertIn("allow-same-origin", httpx.get(result["preview_url"]).headers["content-security-policy"])

    def test_follow_policy_does_not_broaden_to_unrestricted(self):
        self.settings.preview_network_policy = "follow-browser"
        for browser, expected in (("local-only", "local-only"), ("local-assets", "local-assets"), ("public-web", "local-assets"), ("unrestricted", "local-assets")):
            self.settings.browser_network_policy = browser
            self.assertEqual(effective_preview_policy(self.settings), expected)

    def test_independent_preview_server_boundary(self):
        url = preview_server.url("workspace-a", "demo/index.html", self.settings)
        origin = url.split("/preview-sandbox/")[0]
        self.assertEqual(httpx.get(origin + "/api/settings").status_code, 404)
        self.assertEqual(httpx.post(url, content="overwrite").status_code, 501)
        self.assertEqual(httpx.get(url, headers={"Host": "untrusted.example"}).status_code, 403)
        self.assertEqual(httpx.get(urljoin(url, "js/main.js")).status_code, 200)
        for suffix in ["%2e%2e%5csecret", "C%3a/Windows/win.ini", "unknown.txt"]:
            self.assertEqual(httpx.get(origin + "/preview-sandbox/" + url.split("/preview-sandbox/")[1].split("/")[0] + "/" + suffix).status_code, 404)
        csp = httpx.get(url).headers["content-security-policy"]
        self.assertIn("http://127.0.0.1:1234", csp)
        self.assertIn("allow-same-origin", csp)
        self.assertIn("worker-src 'none'", csp)

    def test_cross_origin_api_access_denied(self):
        for headers in [{"Origin": "null"}, {"Origin": "http://127.0.0.1:8766"}, {"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "cross-site"}]:
            self.assertEqual(self.client.get("/api/ping", headers=headers).status_code, 403)
            self.assertEqual(self.client.post("/api/app/shutdown", headers=headers).status_code, 403)
        self.assertEqual(self.client.get("/api/ping", headers={"Origin": "http://testserver"}).status_code, 200)

    def test_local_preview_origins_validated(self):
        for origin in ["http://example.com", "http://localhost/path", "http://localhost:1234;evil", "http://user:pass@localhost"]:
            with self.assertRaises(ValueError):
                AppSettings(preview_allowed_local_origins=[origin])
        self.assertEqual(AppSettings(preview_allowed_local_origins=["http://localhost:1234/"]).preview_allowed_local_origins, ["http://localhost:1234"])


if __name__ == "__main__":
    unittest.main()
