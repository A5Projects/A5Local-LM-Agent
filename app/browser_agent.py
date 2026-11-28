from __future__ import annotations

import asyncio
import ipaddress
import json
import mimetypes
import os
import re
import socket
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zipfile import is_zipfile

from PIL import Image

from . import db
from .config import AppSettings
from .workspace.sandbox import WorkspaceError, WorkspaceSandbox


INTERACTIVE_SELECTOR = ",".join(
    [
        "a[href]",
        "button",
        "input",
        "textarea",
        "select",
        "summary",
        "[role=button]",
        "[role=link]",
        "[role=menuitem]",
        "[role=tab]",
        "[contenteditable=true]",
    ]
)
RISKY_PUBLIC_ACTION_RE = re.compile(
    r"\b(login|log in|sign in|sign up|register|account|checkout|purchase|buy now|payment|pay now|"
    r"delete|remove account|publish|subscribe|upload|place order|confirm order|reset password|logout|log out)\b",
    re.I,
)
SEARCH_HINT_RE = re.compile(r"\b(search|find|query|lookup)\b|^(q|s)$", re.I)
LOCAL_DOWNLOAD_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".bmp",
    ".tif",
    ".tiff",
    ".pdf",
    ".zip",
    ".txt",
    ".md",
    ".json",
    ".csv",
}
PUBLIC_DOWNLOAD_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".bmp",
    ".tif",
    ".tiff",
    ".pdf",
}
BLOCKED_DOWNLOAD_EXTENSIONS = {
    ".exe",
    ".msi",
    ".com",
    ".scr",
    ".dll",
    ".bat",
    ".cmd",
    ".ps1",
    ".vbs",
    ".js",
    ".mjs",
    ".jar",
    ".reg",
}


def normalized_origin(value: str) -> str:
    parsed = urlparse(value.strip())
    if parsed.scheme not in {"http", "https", "ws", "wss"} or not parsed.hostname:
        return ""
    default_port = 443 if parsed.scheme in {"https", "wss"} else 80
    port = parsed.port or default_port
    scheme = "https" if parsed.scheme == "wss" else "http" if parsed.scheme == "ws" else parsed.scheme
    return f"{scheme}://{parsed.hostname.lower()}:{port}"


def allowed_local_origins(settings: AppSettings) -> set[str]:
    port = int(os.environ.get("PORT", "8765"))
    values = list(settings.browser_allowed_local_origins or [])
    values.extend([f"http://127.0.0.1:{port}", f"http://localhost:{port}"])
    return {origin for value in values if (origin := normalized_origin(value))}


def normalized_public_host(value: str) -> str:
    raw = str(value or "").strip().lower()
    if not raw:
        return ""
    parsed = urlparse(raw if "://" in raw else f"//{raw}")
    host = (parsed.hostname or "").rstrip(".")
    if not host or host == "localhost" or host.endswith(".local") or is_local_or_private_ip(host):
        return ""
    return host


def allowed_asset_hosts(settings: AppSettings) -> set[str]:
    return {host for value in settings.browser_allowed_asset_hosts or [] if (host := normalized_public_host(value))}


def url_origin(url: str) -> str:
    return normalized_origin(url)


def is_local_or_private_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return bool(
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def safe_filename(value: str, fallback: str = "download") -> str:
    name = Path(value or fallback).name
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).stem).strip("._") or fallback
    suffix = re.sub(r"[^A-Za-z0-9.]", "", Path(name).suffix.lower())
    return f"{stem[:100]}{suffix[:12]}"


def validate_download_payload(path: Path, suffix: str) -> bool:
    try:
        if suffix in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}:
            with Image.open(path) as image:
                image.verify()
            return True
        if suffix == ".pdf":
            return path.read_bytes()[:5] == b"%PDF-"
        if suffix == ".zip":
            return is_zipfile(path)
        if suffix in {".txt", ".md", ".csv", ".json"}:
            raw = path.read_bytes()
            if b"\x00" in raw:
                return False
            text = raw.decode("utf-8")
            if suffix == ".json":
                json.loads(text)
            return True
    except Exception:
        return False
    return False


async def evaluate_url_policy(
    settings: AppSettings,
    url: str,
    dns_cache: dict[str, bool] | None = None,
) -> tuple[bool, str]:
    parsed = urlparse(url)
    if parsed.scheme in {"data", "blob", "about"}:
        return True, "embedded"
    if parsed.scheme == "file":
        return False, "file URLs are never allowed"
    if parsed.scheme not in {"http", "https", "ws", "wss"} or not parsed.hostname:
        return False, "unsupported URL scheme"
    if url_origin(url) in allowed_local_origins(settings):
        return True, "approved local origin"
    policy = settings.browser_network_policy
    if policy == "local-only":
        return False, "external network blocked by local-only policy"
    host = parsed.hostname.lower().rstrip(".")
    if policy == "local-assets":
        if parsed.scheme != "https":
            return False, "approved asset hosts require HTTPS"
        if host not in allowed_asset_hosts(settings):
            return False, f"host {host} is not in the approved asset list"
        return True, "approved HTTPS asset host"
    if policy == "unrestricted":
        return True, "unrestricted policy"
    if host == "localhost" or host.endswith(".local") or is_local_or_private_ip(host):
        return False, "private or local destination blocked"
    cache = dns_cache if dns_cache is not None else {}
    cached = cache.get(host)
    if cached is not None:
        return cached, "public destination" if cached else "destination resolves to a private address"
    try:
        records = await asyncio.to_thread(socket.getaddrinfo, host, parsed.port or 443, type=socket.SOCK_STREAM)
        public = bool(records) and all(not is_local_or_private_ip(item[4][0]) for item in records)
    except OSError:
        public = False
    cache[host] = public
    return public, "public destination" if public else "destination resolves to a private address"


@dataclass
class BrowserSession:
    chat_id: str
    workspace_id: str
    workspace_root: str
    session_id: str
    context: Any
    active_page: Any | None = None
    keep_open: bool = False
    created_at: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)
    status: str = "ready"
    latest_observation: dict[str, Any] = field(default_factory=dict)
    action_log: list[dict[str, Any]] = field(default_factory=list)
    console: list[dict[str, str]] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    failed_requests: list[dict[str, str]] = field(default_factory=list)
    downloads: list[dict[str, Any]] = field(default_factory=list)
    refs: dict[str, Any] = field(default_factory=dict)
    page_ids: dict[int, str] = field(default_factory=dict)
    bound_pages: set[int] = field(default_factory=set)
    dns_cache: dict[str, bool] = field(default_factory=dict)
    response_mimes: dict[str, str] = field(default_factory=dict)
    screenshot_counter: int = 0
    manual_control: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class BrowserManager:
    def __init__(self) -> None:
        self.playwright: Any | None = None
        self.browser: Any | None = None
        self.sessions: dict[str, BrowserSession] = {}
        self._start_lock = asyncio.Lock()
        self._cleanup_task: asyncio.Task | None = None

    async def start(self) -> None:
        if not self._cleanup_task or self._cleanup_task.done():
            self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def shutdown(self) -> None:
        if self._cleanup_task:
            self._cleanup_task.cancel()
            self._cleanup_task = None
        await self.release_runtime()

    def runtime_state(self) -> dict[str, Any]:
        return {
            "engine_running": bool(self.browser and self.browser.is_connected()),
            "active_sessions": len(self.sessions),
        }

    async def release_engine(self) -> bool:
        async with self._start_lock:
            if self.sessions:
                return False
            released = bool(self.browser or self.playwright)
            if self.browser:
                await self.browser.close()
                self.browser = None
            if self.playwright:
                await self.playwright.stop()
                self.playwright = None
            return released

    async def release_runtime(self) -> dict[str, Any]:
        closed_sessions = len(self.sessions)
        await self.close_all()
        released_engine = await self.release_engine()
        return {
            "ok": True,
            "closed_sessions": closed_sessions,
            "released_engine": released_engine,
            **self.runtime_state(),
        }

    async def ensure_browser(self) -> None:
        if self.browser and self.browser.is_connected():
            return
        async with self._start_lock:
            if self.browser and self.browser.is_connected():
                return
            try:
                from playwright.async_api import async_playwright
            except Exception as exc:
                raise RuntimeError(f"Playwright is unavailable: {exc}") from exc
            self.playwright = await async_playwright().start()
            try:
                self.browser = await self.playwright.chromium.launch(channel="msedge", headless=True)
            except Exception:
                await self.playwright.stop()
                self.playwright = None
                raise

    async def get_session(self, chat_id: str, settings: AppSettings, create: bool = True, manual: bool = False) -> BrowserSession | None:
        existing = self.sessions.get(chat_id)
        chat = db.get_chat(chat_id)
        if not chat:
            raise WorkspaceError("Chat not found for browser session.")
        workspace = db.get_workspace(chat["workspace_id"])
        if not workspace:
            raise WorkspaceError("Workspace not found for browser session.")
        if existing and existing.workspace_id != workspace["id"]:
            await self.close(chat_id)
            existing = None
        if existing and existing.manual_control and not manual:
            raise WorkspaceError("The user has manual browser control. Wait until they return control before using browser tools.")
        if existing or not create:
            return existing
        if not settings.allow_browser_tools:
            raise WorkspaceError("Browser-agent tools are disabled in settings.")
        await self.ensure_browser()
        context = await self.browser.new_context(
            viewport={"width": 1440, "height": 900},
            accept_downloads=True,
            service_workers="block",
        )
        await context.clear_permissions()
        session = BrowserSession(
            chat_id=chat_id,
            workspace_id=workspace["id"],
            workspace_root=workspace["root_path"],
            session_id=uuid.uuid4().hex,
            context=context,
        )
        self.sessions[chat_id] = session
        await self._install_network_policy(session, settings)
        context.on("page", lambda page: asyncio.create_task(self._bind_page(session, page)))
        return session

    async def _install_network_policy(self, session: BrowserSession, settings: AppSettings) -> None:
        async def route_request(route: Any) -> None:
            allowed, reason = await self.url_allowed(session, settings, route.request.url)
            if allowed and settings.browser_network_policy == "local-assets" and not self.is_approved_local_url(route.request.url, settings) and route.request.method.upper() not in {"GET", "HEAD"}:
                allowed, reason = False, "approved asset hosts allow GET and HEAD requests only"
            if allowed:
                await route.continue_()
            else:
                self._record(session, "network_block", {"url": route.request.url, "reason": reason})
                session.failed_requests.append({"url": route.request.url, "failure": reason, "policy_blocked": True})
                session.failed_requests[:] = session.failed_requests[-80:]
                await route.abort("blockedbyclient")

        async def route_websocket(route: Any) -> None:
            allowed, reason = await self.url_allowed(session, settings, route.url)
            if allowed:
                await route.connect_to_server()
            else:
                self._record(session, "websocket_block", {"url": route.url, "reason": reason})
                await route.close(code=1008, reason="Blocked by browser network policy")

        await session.context.route("**/*", route_request)
        await session.context.route_web_socket("**/*", route_websocket)

    async def url_allowed(self, session: BrowserSession, settings: AppSettings, url: str) -> tuple[bool, str]:
        return await evaluate_url_policy(settings, url, session.dns_cache)

    async def _bind_page(self, session: BrowserSession, page: Any) -> None:
        if id(page) in session.bound_pages:
            session.active_page = page
            return
        session.bound_pages.add(id(page))
        session.active_page = page
        session.page_ids.setdefault(id(page), uuid.uuid4().hex[:8])
        page.on("console", lambda msg: session.console.append({"type": msg.type, "text": msg.text[:1000]}))
        page.on("pageerror", lambda exc: session.page_errors.append(str(exc)[:2000]))
        def record_failed_request(req: Any) -> None:
            if session.failed_requests and session.failed_requests[-1].get("url") == req.url and session.failed_requests[-1].get("policy_blocked"):
                return
            session.failed_requests.append({"url": req.url, "failure": str(req.failure)[:500]})
            session.failed_requests[:] = session.failed_requests[-80:]

        page.on("requestfailed", record_failed_request)
        page.on(
            "response",
            lambda response: session.response_mimes.__setitem__(
                response.url, (response.headers.get("content-type") or "").split(";", 1)[0].lower()
            ),
        )
        page.on("download", lambda download: asyncio.create_task(self._handle_download(session, download)))

    def _record(self, session: BrowserSession, action: str, detail: dict[str, Any]) -> None:
        entry = {"time": time.time(), "action": action, **detail}
        session.action_log.append(entry)
        session.action_log[:] = session.action_log[-80:]
        session.last_activity = time.time()
        db.add_log(session.workspace_id, session.chat_id, "info", f"browser_{action}", detail)

    async def _active_page(self, session: BrowserSession) -> Any:
        pages = [page for page in session.context.pages if not page.is_closed()]
        if session.active_page and not session.active_page.is_closed():
            return session.active_page
        if pages:
            session.active_page = pages[-1]
            return session.active_page
        page = await session.context.new_page()
        await self._bind_page(session, page)
        return page

    async def open(self, chat_id: str, settings: AppSettings, url: str) -> dict[str, Any]:
        session = await self.get_session(chat_id, settings)
        assert session
        allowed, reason = await self.url_allowed(session, settings, url)
        if not allowed:
            return self._blocked(session, "open", url, reason)
        async with session.lock:
            page = await self._active_page(session)
            session.status = "opening"
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=self._timeout(settings))
                await page.wait_for_timeout(500)
                session.active_page = page
                self._record(session, "open", {"url": page.url})
                return await self.observe(chat_id, settings, _locked=True)
            except Exception as exc:
                return self._error(session, "open", exc)

    async def observe(
        self,
        chat_id: str,
        settings: AppSettings,
        full_page: bool = False,
        _locked: bool = False,
        _manual: bool = False,
    ) -> dict[str, Any]:
        session = await self.get_session(chat_id, settings, manual=_manual)
        assert session

        async def capture() -> dict[str, Any]:
            page = await self._active_page(session)
            session.status = "observing"
            session.refs = {}
            elements: list[dict[str, Any]] = []
            ref_index = 0
            for frame_index, frame in enumerate(page.frames):
                locator = frame.locator(INTERACTIVE_SELECTOR)
                try:
                    count = min(await locator.count(), 120 - len(elements))
                except Exception:
                    continue
                for index in range(count):
                    item = locator.nth(index)
                    try:
                        if not await item.is_visible(timeout=300):
                            continue
                        ref_index += 1
                        ref = f"e{ref_index}"
                        await item.evaluate("(el, ref) => el.setAttribute('data-agent-ref', ref)", ref)
                        stable = frame.locator(f'[data-agent-ref="{ref}"]')
                        session.refs[ref] = stable
                        elements.append(await self._element_info(stable, ref, frame_index))
                    except Exception:
                        continue
                if len(elements) >= 120:
                    break
            try:
                visible_text = (await page.locator("body").inner_text(timeout=3000))[:12000]
            except Exception:
                visible_text = ""
            try:
                accessibility = (await page.locator("body").aria_snapshot(timeout=3000))[:12000]
            except Exception:
                accessibility = ""
            screenshot_path = await self._screenshot(session, page, settings, full_page)
            pages = self._page_list(session)
            observation = {
                "ok": True,
                "kind": "browser_observation",
                "session_id": session.session_id,
                "url": page.url,
                "title": await page.title(),
                "visible_text": visible_text,
                "accessibility": accessibility,
                "elements": elements,
                "screenshot_path": screenshot_path,
                "screenshot_url": f"/api/workspace/raw?path={screenshot_path}" if screenshot_path else "",
                "full_page": full_page,
                "tabs": pages,
                "console": session.console[-30:],
                "page_errors": session.page_errors[-20:],
                "failed_requests": session.failed_requests[-20:],
                "downloads": session.downloads[-20:],
                "network_policy": settings.browser_network_policy,
            }
            session.latest_observation = observation
            session.status = "ready"
            session.last_activity = time.time()
            return observation

        if _locked:
            return await capture()
        async with session.lock:
            return await capture()

    async def manual_action(self, chat_id: str, settings: AppSettings, action: str, data: dict[str, Any]) -> dict[str, Any]:
        session = await self.get_session(chat_id, settings, manual=True)
        assert session
        async with session.lock:
            if action == "takeover":
                session.manual_control = True
            elif not session.manual_control:
                raise WorkspaceError("Enable manual control first.")
            page = await self._active_page(session)
            if action == "release":
                session.manual_control = False
            elif action == "click":
                x, y = float(data.get("x", -1)), float(data.get("y", -1))
                if not (0 <= x < 1440 and 0 <= y < 900):
                    raise WorkspaceError("Click is outside the browser viewport.")
                await page.mouse.click(x, y)
            elif action == "text":
                await page.keyboard.insert_text(str(data.get("text", ""))[:10000])
            elif action == "key":
                key = data.get("key")
                if key not in {"Enter", "Tab", "Shift+Tab", "Escape", "Backspace", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Control+A", "Home", "End", "PageUp", "PageDown", "Space"}:
                    raise WorkspaceError("Unsupported manual key.")
                await page.keyboard.press(key)
            elif action == "scroll":
                await page.mouse.wheel(0, max(-2000, min(2000, float(data.get("amount", 650)))))
            elif action == "open":
                url = str(data.get("url", ""))
                allowed, reason = await self.url_allowed(session, settings, url)
                if not allowed or not url.startswith(("http://", "https://")):
                    raise WorkspaceError(reason or "Only HTTP(S) navigation is supported.")
                await page.goto(url, wait_until="domcontentloaded", timeout=self._timeout(settings))
            elif action in {"back", "forward", "reload"}:
                method = {"back": page.go_back, "forward": page.go_forward, "reload": page.reload}[action]
                await method(wait_until="domcontentloaded", timeout=self._timeout(settings))
            elif action in {"switch_tab", "close_tab"}:
                target = next((p for p in session.context.pages if self._page_id(session, p) == data.get("tab_id")), None)
                if not target:
                    raise WorkspaceError("Tab not found.")
                if action == "close_tab":
                    await target.close()
                else:
                    session.active_page = target
            elif action not in {"takeover", "release", "refresh"}:
                raise WorkspaceError("Unsupported manual action.")
            if action != "refresh":
                self._record(session, "manual_" + action, {"url": page.url})
            if action == "release":
                return await self.observe(chat_id, settings, _locked=True, _manual=True)
            # Manual refresh captures pixels only; it doesn't enumerate elements or add model context.
            page = await self._active_page(session)
            shot = await self._screenshot(session, page, settings.model_copy(update={"browser_capture_screenshots": True}), False)
            session.latest_observation.update({"url": page.url, "title": await page.title(), "screenshot_path": shot,
                                               "screenshot_url": f"/api/workspace/raw?path={shot}", "full_page": False})
            session.last_activity = time.time()
            session.status = "manual control"
            return self.state(chat_id, settings)

    async def click(self, chat_id: str, settings: AppSettings, element_ref: str) -> dict[str, Any]:
        session = await self.get_session(chat_id, settings)
        assert session
        async with session.lock:
            locator = session.refs.get(element_ref)
            if not locator:
                return {"ok": False, "error": "Unknown or stale element reference. Call browser_observe again."}
            page = await self._active_page(session)
            allowed, reason = await self._element_action_allowed(locator, page.url, settings, action="click")
            if not allowed:
                return self._blocked(session, "click", page.url, reason, {"element_ref": element_ref})
            try:
                await locator.click(timeout=self._timeout(settings))
                await page.wait_for_timeout(600)
                self._record(session, "click", {"url": page.url, "element_ref": element_ref})
                return await self.observe(chat_id, settings, _locked=True)
            except Exception as exc:
                return self._error(session, "click", exc)

    async def type_text(
        self,
        chat_id: str,
        settings: AppSettings,
        element_ref: str,
        text: str,
        submit: bool = False,
    ) -> dict[str, Any]:
        session = await self.get_session(chat_id, settings)
        assert session
        async with session.lock:
            locator = session.refs.get(element_ref)
            if not locator:
                return {"ok": False, "error": "Unknown or stale element reference. Call browser_observe again."}
            page = await self._active_page(session)
            allowed, reason = await self._element_action_allowed(locator, page.url, settings, action="type", submit=submit)
            if not allowed:
                return self._blocked(session, "type", page.url, reason, {"element_ref": element_ref})
            try:
                await locator.fill(text, timeout=self._timeout(settings))
                if submit:
                    await locator.press("Enter", timeout=self._timeout(settings))
                    await page.wait_for_timeout(600)
                self._record(session, "type", {"url": page.url, "element_ref": element_ref, "chars": len(text), "submit": submit})
                return await self.observe(chat_id, settings, _locked=True)
            except Exception as exc:
                return self._error(session, "type", exc)

    async def select(self, chat_id: str, settings: AppSettings, element_ref: str, value: str) -> dict[str, Any]:
        session = await self.get_session(chat_id, settings)
        assert session
        async with session.lock:
            locator = session.refs.get(element_ref)
            if not locator:
                return {"ok": False, "error": "Unknown or stale element reference. Call browser_observe again."}
            page = await self._active_page(session)
            allowed, reason = await self._element_action_allowed(locator, page.url, settings, action="select")
            if not allowed:
                return self._blocked(session, "select", page.url, reason, {"element_ref": element_ref})
            try:
                try:
                    await locator.select_option(label=value, timeout=self._timeout(settings))
                except Exception:
                    await locator.select_option(value=value, timeout=self._timeout(settings))
                self._record(session, "select", {"url": page.url, "element_ref": element_ref, "value": value[:200]})
                return await self.observe(chat_id, settings, _locked=True)
            except Exception as exc:
                return self._error(session, "select", exc)

    async def scroll(self, chat_id: str, settings: AppSettings, direction: str, amount: int = 650) -> dict[str, Any]:
        session = await self.get_session(chat_id, settings)
        assert session
        async with session.lock:
            page = await self._active_page(session)
            distance = max(100, min(abs(int(amount or 650)), 3000))
            if direction.lower() in {"up", "left"}:
                distance *= -1
            x = distance if direction.lower() in {"left", "right"} else 0
            y = distance if direction.lower() not in {"left", "right"} else 0
            await page.mouse.wheel(x, y)
            await page.wait_for_timeout(350)
            self._record(session, "scroll", {"url": page.url, "direction": direction, "amount": amount})
            return await self.observe(chat_id, settings, _locked=True)

    async def navigate(self, chat_id: str, settings: AppSettings, action: str) -> dict[str, Any]:
        session = await self.get_session(chat_id, settings)
        assert session
        async with session.lock:
            page = await self._active_page(session)
            try:
                if action == "back":
                    await page.go_back(wait_until="domcontentloaded", timeout=self._timeout(settings))
                elif action == "forward":
                    await page.go_forward(wait_until="domcontentloaded", timeout=self._timeout(settings))
                elif action == "reload":
                    await page.reload(wait_until="domcontentloaded", timeout=self._timeout(settings))
                else:
                    return {"ok": False, "error": "action must be back, forward, or reload."}
                self._record(session, "navigate", {"url": page.url, "navigation": action})
                return await self.observe(chat_id, settings, _locked=True)
            except Exception as exc:
                return self._error(session, "navigate", exc)

    async def tabs(self, chat_id: str, settings: AppSettings, action: str, tab_id: str = "") -> dict[str, Any]:
        session = await self.get_session(chat_id, settings)
        assert session
        async with session.lock:
            pages = [page for page in session.context.pages if not page.is_closed()]
            if action == "list":
                return {"ok": True, "tabs": self._page_list(session)}
            page = next((item for item in pages if self._page_id(session, item) == tab_id), None)
            if not page:
                return {"ok": False, "error": "Browser tab not found."}
            if action == "switch":
                session.active_page = page
                await page.bring_to_front()
                self._record(session, "tab_switch", {"tab_id": tab_id, "url": page.url})
                return await self.observe(chat_id, settings, _locked=True)
            if action == "close":
                await page.close()
                session.active_page = None
                self._record(session, "tab_close", {"tab_id": tab_id})
                if session.context.pages:
                    session.active_page = session.context.pages[-1]
                    return await self.observe(chat_id, settings, _locked=True)
                return {"ok": True, "tabs": []}
            return {"ok": False, "error": "action must be list, switch, or close."}

    async def upload(
        self,
        chat_id: str,
        settings: AppSettings,
        element_ref: str,
        workspace_paths: list[str],
    ) -> dict[str, Any]:
        session = await self.get_session(chat_id, settings)
        assert session
        if not settings.browser_allow_local_uploads:
            return {"ok": False, "error": "Browser uploads are disabled in settings."}
        async with session.lock:
            locator = session.refs.get(element_ref)
            if not locator:
                return {"ok": False, "error": "Unknown or stale element reference. Call browser_observe again."}
            page = await self._active_page(session)
            if not self.is_approved_local_url(page.url, settings):
                return self._blocked(session, "upload", page.url, "workspace uploads are allowed only on approved localhost origins")
            sandbox = WorkspaceSandbox(session.workspace_root)
            files = []
            for path in workspace_paths:
                target = sandbox.resolve(path, must_exist=True)
                if not target.is_file():
                    raise WorkspaceError(f"Upload path is not a file: {path}")
                files.append(str(target))
            try:
                await locator.set_input_files(files, timeout=self._timeout(settings))
                self._record(session, "upload", {"url": page.url, "element_ref": element_ref, "paths": workspace_paths})
                return await self.observe(chat_id, settings, _locked=True)
            except Exception as exc:
                return self._error(session, "upload", exc)

    async def close(self, chat_id: str) -> bool:
        session = self.sessions.pop(chat_id, None)
        if not session:
            return False
        try:
            await session.context.close()
        finally:
            db.add_log(session.workspace_id, chat_id, "info", "browser_closed", {"session_id": session.session_id})
        return True

    async def close_workspace(self, workspace_id: str) -> None:
        for chat_id, session in list(self.sessions.items()):
            if session.workspace_id == workspace_id:
                await self.close(chat_id)

    async def close_all(self) -> None:
        for chat_id in list(self.sessions):
            await self.close(chat_id)

    async def set_keep_open(self, chat_id: str, value: bool) -> dict[str, Any]:
        session = self.sessions.get(chat_id)
        if not session:
            return {"ok": False, "error": "No active browser session."}
        session.keep_open = bool(value)
        session.last_activity = time.time()
        self._record(session, "keep_open", {"value": session.keep_open})
        return {"ok": True, "keep_open": session.keep_open}

    def state(self, chat_id: str, settings: AppSettings) -> dict[str, Any]:
        session = self.sessions.get(chat_id)
        if not session:
            return {
                "active": False,
                "status": "closed",
                "network_policy": settings.browser_network_policy,
                "idle_timeout_minutes": settings.browser_idle_timeout_minutes,
            }
        page = session.active_page
        return {
            "active": True,
            "session_id": session.session_id,
            "status": session.status,
            "url": page.url if page and not page.is_closed() else "",
            "title": session.latest_observation.get("title", ""),
            "screenshot_url": session.latest_observation.get("screenshot_url", ""),
            "screenshot_path": session.latest_observation.get("screenshot_path", ""),
            "manual_control": session.manual_control,
            "updated_at": session.last_activity,
            "keep_open": session.keep_open,
            "expires_at": None if session.keep_open else session.last_activity + settings.browser_idle_timeout_minutes * 60,
            "network_policy": settings.browser_network_policy,
            "tabs": self._page_list(session),
            "downloads": session.downloads[-20:],
            "action_log": session.action_log[-60:],
            "console": session.console[-30:],
            "page_errors": session.page_errors[-20:],
            "failed_requests": session.failed_requests[-20:],
        }

    async def _element_info(self, locator: Any, ref: str, frame_index: int) -> dict[str, Any]:
        tag = (await locator.evaluate("el => el.tagName.toLowerCase()")) or ""
        role = (await locator.get_attribute("role")) or self._role_for_tag(tag, await locator.get_attribute("type"))
        name = (
            (await locator.get_attribute("aria-label"))
            or (await locator.get_attribute("title"))
            or (await locator.get_attribute("placeholder"))
            or ((await locator.inner_text(timeout=500)) if tag not in {"input", "textarea", "select"} else "")
            or (await locator.get_attribute("name"))
            or ""
        )
        value = ""
        if tag in {"input", "textarea", "select"}:
            try:
                value = await locator.input_value(timeout=500)
            except Exception:
                value = ""
        return {
            "ref": ref,
            "role": role,
            "name": str(name).strip()[:300],
            "value": str(value)[:300],
            "disabled": await locator.is_disabled(timeout=300),
            "frame": frame_index,
        }

    async def _element_action_allowed(
        self,
        locator: Any,
        page_url: str,
        settings: AppSettings,
        action: str,
        submit: bool = False,
    ) -> tuple[bool, str]:
        if self.is_approved_local_url(page_url, settings):
            return True, "approved local app"
        tag = (await locator.evaluate("el => el.tagName.toLowerCase()")) or ""
        input_type = ((await locator.get_attribute("type")) or "").lower()
        name = " ".join(
            filter(
                None,
                [
                    await locator.get_attribute("aria-label"),
                    await locator.get_attribute("title"),
                    await locator.get_attribute("name"),
                    await locator.get_attribute("href"),
                    await locator.get_attribute("formaction"),
                    (await locator.inner_text(timeout=500)) if tag not in {"input", "textarea"} else "",
                ],
            )
        )
        if input_type in {"password", "file"}:
            return False, f"public {input_type} controls are blocked"
        if RISKY_PUBLIC_ACTION_RE.search(name):
            return False, "public account, destructive, publishing, purchase, or upload action blocked"
        if submit:
            if not await self._is_safe_search(locator):
                return False, "only safe public search/navigation submission is allowed"
        is_submit_control = input_type == "submit" or (tag == "button" and input_type in {"", "submit"})
        if action == "click" and is_submit_control and not await self._is_safe_search(locator):
            return False, "general public form submission is blocked"
        return True, "safe public interaction"

    async def _is_safe_search(self, locator: Any) -> bool:
        try:
            return bool(
                await locator.evaluate(
                    """
                    el => {
                      const form = el.form || el.closest('form');
                      const method = (form?.method || 'get').toLowerCase();
                      const fields = form ? [...form.elements] : [el];
                      const hint = fields.map(x => `${x.name || ''} ${x.placeholder || ''} ${x.getAttribute?.('aria-label') || ''}`).join(' ');
                      return method === 'get' && /search|find|query|lookup|(^|\\s)[qs](\\s|$)/i.test(hint);
                    }
                    """
                )
            )
        except Exception:
            return False

    async def _screenshot(self, session: BrowserSession, page: Any, settings: AppSettings, full_page: bool) -> str:
        if not settings.browser_capture_screenshots:
            return ""
        session.screenshot_counter += 1
        rel = f".agent_runs/browser/{session.session_id}/shot-{session.screenshot_counter:04d}.jpg"
        if session.manual_control:
            rel = f".agent_runs/browser/{session.session_id}/manual.jpg"
        sandbox = WorkspaceSandbox(session.workspace_root)
        target = sandbox.resolve(rel, for_write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(target), type="jpeg", quality=82, full_page=full_page)
        return rel

    async def _handle_download(self, session: BrowserSession, download: Any) -> None:
        settings = db.workspace_settings_for_chat(session.chat_id)
        if not settings.browser_allow_downloads:
            await download.cancel()
            self._record(session, "download_block", {"url": download.url, "reason": "downloads disabled"})
            return
        filename = safe_filename(download.suggested_filename)
        suffix = Path(filename).suffix.lower()
        source_url = session.active_page.url if session.active_page else download.url
        local = self.is_approved_local_url(source_url, settings)
        allowed_extensions = LOCAL_DOWNLOAD_EXTENSIONS if local else PUBLIC_DOWNLOAD_EXTENSIONS
        reported_mime = session.response_mimes.get(download.url, "")
        guessed_mime = mimetypes.guess_type(filename)[0] or ""
        allowed = suffix in allowed_extensions and suffix not in BLOCKED_DOWNLOAD_EXTENSIONS
        if reported_mime and guessed_mime and reported_mime != "application/octet-stream":
            allowed = allowed and (
                reported_mime == guessed_mime
                or (reported_mime.startswith("image/") and guessed_mime.startswith("image/"))
                or (suffix == ".zip" and reported_mime in {"application/zip", "application/x-zip-compressed"})
                or (suffix in {".txt", ".md", ".csv", ".json"} and reported_mime.startswith(("text/", "application/json")))
            )
        if not allowed:
            await download.cancel()
            self._record(
                session,
                "download_block",
                {"url": download.url, "filename": filename, "mime": reported_mime, "reason": "file type not allowed"},
            )
            return
        sandbox = WorkspaceSandbox(session.workspace_root)
        rel = f".agent_downloads/{session.session_id}/{uuid.uuid4().hex[:8]}-{filename}"
        target = sandbox.resolve(rel, for_write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        await download.save_as(str(target))
        if not validate_download_payload(target, suffix):
            target.unlink(missing_ok=True)
            self._record(
                session,
                "download_block",
                {"url": download.url, "filename": filename, "mime": reported_mime, "reason": "download content did not match the approved file type"},
            )
            return
        item = {
            "path": rel,
            "name": filename,
            "url": download.url,
            "mime_type": reported_mime or guessed_mime,
            "source": "local" if local else "public",
            "saved_at": time.time(),
            "preview_url": f"/api/workspace/raw?path={rel}",
        }
        session.downloads.append(item)
        self._record(session, "download", item)

    def is_approved_local_url(self, url: str, settings: AppSettings) -> bool:
        return url_origin(url) in allowed_local_origins(settings)

    def _page_id(self, session: BrowserSession, page: Any) -> str:
        return session.page_ids.setdefault(id(page), uuid.uuid4().hex[:8])

    def _page_list(self, session: BrowserSession) -> list[dict[str, Any]]:
        return [
            {
                "id": self._page_id(session, page),
                "url": page.url,
                "active": page is session.active_page,
            }
            for page in session.context.pages
            if not page.is_closed()
        ]

    def _blocked(
        self,
        session: BrowserSession,
        action: str,
        url: str,
        reason: str,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        detail = {"url": url, "reason": reason, **(extra or {})}
        self._record(session, f"{action}_blocked", detail)
        return {"ok": False, "blocked": True, "error": reason, **detail}

    def _error(self, session: BrowserSession, action: str, exc: Exception) -> dict[str, Any]:
        session.status = "error"
        detail = {"error": str(exc)}
        self._record(session, f"{action}_error", detail)
        return {"ok": False, "error": str(exc), "action": action}

    def _timeout(self, settings: AppSettings) -> int:
        seconds = max(5, min(int(settings.browser_action_timeout_seconds or 30), 120))
        return seconds * 1000

    @staticmethod
    def _role_for_tag(tag: str, input_type: str | None) -> str:
        if tag == "a":
            return "link"
        if tag == "button" or input_type in {"button", "submit", "reset"}:
            return "button"
        if tag == "select":
            return "combobox"
        if tag in {"input", "textarea"}:
            return "textbox"
        return tag

    async def _cleanup_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            now = time.time()
            closed_any = False
            for chat_id, session in list(self.sessions.items()):
                if session.keep_open:
                    continue
                settings = db.workspace_settings_for_chat(chat_id)
                timeout = max(1, min(int(settings.browser_idle_timeout_minutes or 30), 240)) * 60
                if now - session.last_activity >= timeout:
                    await self.close(chat_id)
                    closed_any = True
            if closed_any and not self.sessions:
                await self.release_engine()


browser_manager = BrowserManager()
