"""Loopback-only HTTP/CONNECT broker; MXC blocks all direct worker sockets."""
from __future__ import annotations

import ipaddress
import select
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, urlunsplit


CONTROL_PORTS = {8765}


def register_control_port(port: int) -> None:
    CONTROL_PORTS.add(port)


def local_endpoints(origins: list[str]) -> set[tuple[str, int]]:
    result = set()
    for origin in origins:
        parsed = urlsplit(origin)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if port in CONTROL_PORTS:
            continue
        if parsed.hostname == "localhost":
            result.update({("127.0.0.1", port), ("::1", port)})
        elif parsed.hostname in {"127.0.0.1", "::1"}:
            result.add((parsed.hostname, port))
    return result


class ExecutionProxy:
    def __init__(self, origins: list[str], public_allowed=lambda: False):
        self.allowed = local_endpoints(origins)
        self.public_allowed = public_allowed
        self.blocked: list[dict] = []
        self.connections: set[socket.socket] = set()
        self.lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def do_CONNECT(self):
                self.forward(True)

            def do_GET(self):
                self.forward(False)

            do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = do_GET

            def forward(self, tunnel):
                upstream = None
                try:
                    target = urlsplit("//" + self.path) if tunnel else urlsplit(self.path)
                    if not target.hostname or target.username or target.password or (not tunnel and target.scheme != "http"):
                        raise ValueError("Expected an HTTP URL or CONNECT host:port.")
                    port = target.port or (443 if tunnel else 80)
                    if not tunnel and self.headers.get("Transfer-Encoding"):
                        raise ValueError("Chunked proxy uploads are unsupported; use Content-Length.")
                    remaining = int(self.headers.get("Content-Length", "0"))
                    if remaining < 0:
                        raise ValueError("Invalid content length.")
                    addresses = owner.resolve(target.hostname, port)
                    # Connect to a validated numeric address, never re-resolve after policy checks.
                    last_error = None
                    for family, address in addresses:
                        upstream = socket.socket(family, socket.SOCK_STREAM)
                        upstream.settimeout(10)
                        try:
                            upstream.connect(address)
                            break
                        except OSError as exc:
                            upstream.close()
                            upstream = None
                            last_error = exc
                    if upstream is None:
                        raise OSError(str(last_error))
                    with owner.lock:
                        if owner.closed.is_set() or (target.hostname.lower() not in {"localhost", "127.0.0.1", "::1"} and not owner.public_allowed()):
                            raise PermissionError("Script internet approval ended before the connection was established.")
                        owner.connections.update({upstream, self.connection})
                    if tunnel:
                        self.send_response(200, "Connection established")
                        self.end_headers()
                    else:
                        path = urlunsplit(("", "", target.path or "/", target.query, ""))
                        headers = [f"{self.command} {path} HTTP/1.1"]
                        for key, value in self.headers.items():
                            if key.lower() not in {"proxy-authorization", "proxy-connection", "connection", "host"}:
                                headers.append(f"{key}: {value}")
                        host = f"[{target.hostname}]" if ":" in target.hostname else target.hostname
                        headers.extend([f"Host: {host}:{port}", "Connection: close", "", ""])
                        upstream.sendall("\r\n".join(headers).encode("latin-1"))
                        # The buffered reader can already contain POST data; stream it explicitly.
                        while remaining:
                            data = self.rfile.read(min(65536, remaining))
                            if not data:
                                break
                            upstream.sendall(data)
                            remaining -= len(data)
                    upstream.settimeout(None)
                    sockets = [upstream, self.connection] if tunnel else [upstream]
                    while not owner.closed.is_set():
                        ready, _, _ = select.select(sockets, [], [], 0.25)
                        for source in ready:
                            data = source.recv(65536)
                            if not data:
                                return
                            destination = self.connection if source is upstream else upstream
                            destination.sendall(data)
                except PermissionError as exc:
                    with owner.lock:
                        if len(owner.blocked) < 50:
                            owner.blocked.append({"destination": self.path.split("?", 1)[0][:400], "reason": str(exc)})
                    self.send_error(403, str(exc))
                except (OSError, ValueError) as exc:
                    try:
                        self.send_error(502, str(exc)[:200])
                    except OSError:
                        pass
                finally:
                    self.close_connection = True
                    with owner.lock:
                        owner.connections.discard(upstream)
                        owner.connections.discard(self.connection)
                    if upstream:
                        upstream.close()

        self.closed = threading.Event()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def resolve(self, host: str, port: int):
        if not 1 <= port <= 65535:
            raise PermissionError("Invalid destination port.")
        literal = host.lower() in {"localhost", "127.0.0.1", "::1"}
        if literal:
            candidates = [(socket.AF_INET, ("127.0.0.1", port)), (socket.AF_INET6, ("::1", port, 0, 0))] if host.lower() == "localhost" else [
                (socket.AF_INET6, (host, port, 0, 0)) if ":" in host else (socket.AF_INET, (host, port))]
            allowed = [item for item in candidates if (item[1][0], port) in self.allowed and port not in CONTROL_PORTS]
            if not allowed:
                raise PermissionError("Local destination is not approved for scripts.")
            return allowed
        if not self.public_allowed():
            raise PermissionError("Public internet access needs approval for this run.")
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        result = []
        for family, _, _, _, address in addresses:
            ip = ipaddress.ip_address(address[0])
            if not ip.is_global or ip.is_multicast or getattr(ip, "ipv4_mapped", None):
                raise PermissionError("Private, reserved and local-network destinations are blocked.")
            result.append((family, address))
        return result

    def __enter__(self):
        self.thread.start()
        return self

    def disconnect(self):
        with self.lock:
            for connection in list(self.connections):
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                    connection.close()
                except OSError:
                    pass

    def __exit__(self, *_):
        self.closed.set()
        self.disconnect()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
