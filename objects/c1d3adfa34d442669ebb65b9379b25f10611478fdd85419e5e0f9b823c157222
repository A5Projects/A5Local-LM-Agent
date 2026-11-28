"""Directory-preserving workspace URLs and isolated, read-only UI previews."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import secrets
from urllib.parse import quote

from . import db
from .browser_agent import allowed_asset_hosts
from .config import AppSettings
from .workspace.sandbox import WorkspaceError


@dataclass(frozen=True)
class PreviewGrant:
    workspace_id: str
    network_policy: str
    asset_hosts: tuple[str, ...]
    local_origins: tuple[str, ...] = ()


# Capability URLs allow the opaque iframe to fetch modules/data without granting
# arbitrary websites CORS access to the workspace API. Invalidated on restart.
PREVIEW_GRANTS: dict[str, PreviewGrant] = {}


def workspace_id_for_root(root: str | Path) -> str:
    wanted = Path(root).resolve()
    for workspace in db.list_workspaces():
        if Path(workspace["root_path"]).resolve() == wanted:
            return workspace["id"]
    raise WorkspaceError("Preview requires a registered workspace.")


def workspace_preview_url(root: str | Path, path: str) -> str:
    workspace_id = workspace_id_for_root(root)
    port = os.environ.get("PORT", "8765")
    return f"http://127.0.0.1:{port}/preview/{quote(workspace_id, safe='')}/{quote(path, safe='/')}"


def effective_preview_policy(settings: AppSettings) -> str:
    if settings.preview_network_policy != "follow-browser":
        return settings.preview_network_policy
    # A normal iframe cannot reproduce Playwright's public-IP/DNS filtering.
    # Never silently turn Public web/Unrestricted into unrestricted UI traffic.
    return "local-only" if settings.browser_network_policy == "local-only" else "local-assets"


def isolated_preview_url(workspace_id: str, path: str, settings: AppSettings) -> str:
    policy = effective_preview_policy(settings)
    hosts = tuple(sorted(host for host in allowed_asset_hosts(settings)
                         if re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host))) if policy == "local-assets" else ()
    grant = PreviewGrant(workspace_id, policy, hosts, tuple(settings.preview_allowed_local_origins))
    token = next((key for key, value in PREVIEW_GRANTS.items() if value == grant), None)
    if token is None:
        token = secrets.token_urlsafe(24)
        PREVIEW_GRANTS[token] = grant
    return f"/preview-sandbox/{token}/{quote(path, safe='/')}"


def preview_csp(base_url: str, token: str, grant: PreviewGrant, independent: bool = False) -> str:
    local = f"{base_url.rstrip('/')}/preview-sandbox/{token}/"
    sources = " ".join([local, *(f"https://{host}" for host in grant.asset_hosts)])
    connections = sources
    if independent:
        sources += " " + " ".join(grant.local_origins)
        connections = sources + " " + " ".join(origin.replace("http", "ws", 1) for origin in grant.local_origins)
        if grant.network_policy == "unrestricted":
            sources = "http: https:"
            connections = "http: https: ws: wss:"
    return "; ".join([
        "default-src 'none'",
        f"script-src 'unsafe-inline' 'unsafe-eval' blob: {sources}",
        f"style-src 'unsafe-inline' {sources}",
        f"img-src data: blob: {sources}",
        f"font-src data: {sources}",
        f"media-src data: blob: {sources}",
        f"connect-src {connections}",
        "worker-src 'none'" if independent else f"worker-src blob: {sources}",
        "object-src 'none'", "frame-src 'none'", f"form-action {sources}" if independent else "form-action 'none'",
        f"base-uri {local}",
        # Keep the full-tab view isolated too. Never add allow-same-origin here.
        "sandbox allow-scripts allow-downloads allow-modals allow-pointer-lock" + (" allow-same-origin allow-forms" if independent else ""),
    ])
