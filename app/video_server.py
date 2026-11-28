"""Read-only, tokenized video previews on an origin with no agent API."""
from __future__ import annotations

import mimetypes
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .execution import no_links


class VideoServer:
    def __init__(self):
        self.roots = {}
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                self.serve(False)

            def do_HEAD(self):
                self.serve(True)

            def serve(self, head):
                try:
                    parts = unquote(urlsplit(self.path).path).strip('/').split('/')
                    root = owner.roots.get(parts[0])
                    relative = '/'.join(parts[1:]) or 'index.html'
                    if not root or any(p in {'..', '.'} or '\\' in p or ':' in p or '\0' in p for p in parts):
                        raise ValueError('Unknown preview')
                    target = root / relative
                    no_links(root, target)
                    if not target.is_file():
                        raise ValueError('Not a file')
                    size = target.stat().st_size
                    start, end = 0, size - 1
                    range_header = self.headers.get('Range')
                    if range_header:
                        import re
                        match = re.fullmatch(r'bytes=(\d+)-(\d*)', range_header)
                        if not match:
                            self.send_error(416); return
                        start = int(match[1])
                        end = min(int(match[2]) if match[2] else end, end)
                        if start > end:
                            self.send_error(416); return
                    self.send_response(206 if range_header else 200)
                    self.send_header('Content-Type', mimetypes.guess_type(str(target))[0] or 'application/octet-stream')
                    self.send_header('Content-Length', str(max(0, end - start + 1)))
                    self.send_header('Accept-Ranges', 'bytes')
                    if range_header:
                        self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('X-Content-Type-Options', 'nosniff')
                    self.send_header('Referrer-Policy', 'no-referrer')
                    self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), clipboard-read=()')
                    self.send_header('Content-Security-Policy', "default-src 'self' data: blob:; script-src 'self' 'unsafe-inline' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; connect-src 'self'; worker-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors http://127.0.0.1:* http://localhost:*")
                    self.end_headers()
                    if not head:
                        with target.open('rb') as source:
                            source.seek(start)
                            remaining = end - start + 1
                            while remaining > 0:
                                data = source.read(min(65536, remaining))
                                if not data:
                                    break
                                self.wfile.write(data)
                                remaining -= len(data)
                except (ValueError, OSError, RuntimeError):
                    self.send_error(404)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.origin = f'http://127.0.0.1:{self.server.server_port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def reserve(self, root: Path):
        token = secrets.token_urlsafe(24)
        self.roots[token] = root
        return token, f'{self.origin}/{token}/'

    def remove(self, token):
        self.roots.pop(token, None)

    def close(self):
        self.roots.clear()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
