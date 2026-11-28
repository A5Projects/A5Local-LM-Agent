"""Loopback, file-only preview origin. No app API or mutation handlers."""
from __future__ import annotations

import mimetypes
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlsplit

from . import db
from .config import load_settings, update_settings
from .workspace.sandbox import WorkspaceSandbox
from .workspace_preview import PREVIEW_GRANTS, isolated_preview_url, preview_csp


class PreviewHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            host = self.headers.get("Host", "")
            if host != f"127.0.0.1:{self.server.server_port}":
                self.send_error(403)
                return
            parts = unquote(urlsplit(self.path).path).split("/", 3)
            if len(parts) != 4 or parts[1] != "preview-sandbox":
                self.send_error(404)
                return
            token, path = parts[2:]
            grant = PREVIEW_GRANTS.get(token)
            if not grant or not path or "\\" in path or ":" in path or any(p in {".", ".."} for p in path.split("/")):
                self.send_error(404)
                return
            workspace = db.get_workspace(grant.workspace_id)
            if not workspace:
                self.send_error(404)
                return
            sandbox = WorkspaceSandbox(workspace["root_path"])
            target = sandbox.resolve(path, must_exist=True)
            if target.is_dir():
                if not urlsplit(self.path).path.endswith("/"):
                    self.send_response(301)
                    self.send_header("Location", quote(urlsplit(self.path).path, safe="/%") + "/")
                    self.end_headers()
                    return
                target = sandbox.resolve(target / "index.html", must_exist=True)
            if not target.is_file():
                self.send_error(404)
                return
            mime = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css"}.get(target.suffix.lower())
            mime = mime or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            base = f"http://127.0.0.1:{self.server.server_port}"
            with target.open("rb") as stream:
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(target.stat().st_size))
                self.send_header("Content-Security-Policy", preview_csp(base, token, grant, independent=True))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    while chunk := stream.read(65536):
                        self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.send_error(404, "Preview file unavailable")


class PreviewServer:
    def __init__(self):
        self.server = None
        self.thread = None
        self.lock = threading.Lock()

    def url(self, workspace_id, path, settings):
        with self.lock:
            if self.server is None:
                try:
                    self.server = ThreadingHTTPServer(("127.0.0.1", settings.preview_port), PreviewHandler)
                except OSError:
                    # Keep the fallback port across restarts so preview storage keeps its origin.
                    self.server = ThreadingHTTPServer(("127.0.0.1", 0), PreviewHandler)
                    if load_settings().preview_port == settings.preview_port:
                        try:
                            update_settings({"preview_port": self.server.server_port})
                        except Exception:
                            self.server.server_close()
                            self.server = None
                            raise
                self.server.daemon_threads = True
                self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
                self.thread.start()
        return f"http://127.0.0.1:{self.server.server_port}" + isolated_preview_url(workspace_id, path, settings)

    def close(self):
        with self.lock:
            if self.server:
                self.server.shutdown()
                self.server.server_close()
                self.thread.join(timeout=2)
                self.server = self.thread = None


preview_server = PreviewServer()
