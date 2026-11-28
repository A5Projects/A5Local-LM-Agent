"""Conservative ownership for files created through the agent's mutation tools."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from . import db
from .workspace.sandbox import WorkspaceError, WorkspaceSandbox


def fingerprint(path: Path) -> dict | None:
    if not path.is_file():
        return None
    stat = path.stat()
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"sha256": digest, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "inode": str(stat.st_ino)}


def key(sandbox: WorkspaceSandbox, path: Path) -> tuple[str, str]:
    return os.path.normcase(str(sandbox.root)), os.path.normcase(sandbox.relative(path))


def owned(sandbox: WorkspaceSandbox, path: Path, current: dict | None = None) -> bool:
    current = current if current is not None else fingerprint(path)
    with db.connect() as conn:
        row = conn.execute("select fingerprint from agent_file_provenance where workspace_root=? and path=?",
                           key(sandbox, path)).fetchone()
        if row and current and json.loads(row["fingerprint"]) == current:
            return True
        # Once an outside edit is observed, an agent rewrite must not reclaim it.
        if row:
            conn.execute("delete from agent_file_provenance where workspace_root=? and path=?", key(sandbox, path))
    return False


def record(sandbox: WorkspaceSandbox, path: Path, before: dict | None, was_owned: bool) -> dict | None:
    after = fingerprint(path)
    with db.connect() as conn:
        if after and (before is None or was_owned):
            stamp = db.now_iso()
            conn.execute("""insert into agent_file_provenance values (?, ?, ?, ?, ?)
                on conflict(workspace_root, path) do update set fingerprint=excluded.fingerprint,
                updated_at=excluded.updated_at""", (*key(sandbox, path), json.dumps(after), stamp, stamp))
        else:
            conn.execute("delete from agent_file_provenance where workspace_root=? and path=?", key(sandbox, path))
    return after


def deletion_policy(settings, sandbox: WorkspaceSandbox, raw_path: str) -> dict:
    raw = Path(raw_path)
    lexical = raw if raw.is_absolute() else sandbox.root / raw
    for part in (lexical, *lexical.parents):
        if part == sandbox.root:
            break
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise WorkspaceError("Refusing deletion through links or junctions.")
    target = sandbox.resolve(raw_path, must_exist=True)
    if target == sandbox.root:
        raise WorkspaceError("Refusing to delete the workspace root.")
    candidates = [target]
    empty_directory = False
    if target.is_dir():
        candidates = []
        def unreadable(error):
            raise WorkspaceError(f"Cannot verify every file before folder deletion: {error}")
        for parent, dirs, files in os.walk(target, followlinks=False, onerror=unreadable):
            empty_directory |= not dirs and not files
            for name in dirs + files:
                child = Path(parent) / name
                if child.is_symlink() or (hasattr(child, "is_junction") and child.is_junction()):
                    raise WorkspaceError("Refusing recursive deletion through links or junctions. Inspect them separately.")
                sandbox.resolve(child, must_exist=True)
            candidates.extend(Path(parent) / name for name in files)
    # Empty/unknown directories are protected too; mixed folders cannot bypass protection.
    agent_created = bool(candidates) and not empty_directory and all([owned(sandbox, path) for path in candidates])
    allowed = settings.allow_delete_agent_created if agent_created else settings.allow_delete
    if not allowed:
        category = "agent-created" if agent_created else "existing, unknown, or externally modified"
        raise WorkspaceError(f"Deleting {category} files is disabled in settings.")
    return {"agent_created": agent_created, "needs_confirmation": bool(not agent_created and settings.confirm_deletes),
            "files": candidates}


def forget(sandbox: WorkspaceSandbox, paths: list[Path]) -> None:
    with db.connect() as conn:
        conn.executemany("delete from agent_file_provenance where workspace_root=? and path=?",
                         [key(sandbox, path) for path in paths])
