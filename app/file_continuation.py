"""Disk-backed source state for long writes and context rollovers.

Manifests are recovery hints, never instructions or authority to overwrite a file.
The existing mutation/approval path still commits the finished artifact.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any

from .workspace.sandbox import WorkspaceError, WorkspaceSandbox


SESSION_ID = re.compile(r"^[a-f0-9]{32}$")
STAGED_OPEN_RE = re.compile(r'<<<AGENT_FILE_CONTENT\b([^\r\n>]*?)>{1,3}\r?\n?', re.I)


def staged_response_header(content: str) -> dict[str, Any]:
    matches = list(STAGED_OPEN_RE.finditer(content))
    if len(matches) != 1:
        return {}
    match = matches[0]
    attrs = dict(re.findall(r"""(\w+)\s*=\s*["']?([A-Za-z0-9_-]+)["']?""", match.group(1)))
    return {**attrs, "content_start_char": match.end()}


def text_for_read_offsets(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def source_range_at_read_offsets(text: str, start: int, end: int) -> str:
    """Map read_file's universal-newline character offsets to exact original bytes/text."""
    raw_index = logical_index = 0
    raw_start = 0
    while logical_index < end:
        if logical_index == start:
            raw_start = raw_index
        raw_index += 2 if text.startswith("\r\n", raw_index) else 1
        logical_index += 1
    return text[raw_start:raw_index]

DECLARATION = re.compile(
    r"^\s*(?:(?:export\s+)?(?:async\s+)?(?:function|class|def)\s+[\w$]+"
    r"|(?:export\s+)?(?:const|let|var)\s+[\w$]+\s*="
    r"|(?:regApp|defApp)\s*\(|APPS\.[\w$]+\s*=|<script\b|</script>)"
)


def source_outline(text: str, limit: int = 100) -> list[dict[str, Any]]:
    """Navigational hints only; not a parser or a substitute for reading source."""
    entries = []
    offset = 0
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        if DECLARATION.match(line):
            entries.append({"line": number, "start_char": offset, "text": line.strip()[:180]})
        offset += len(line)
    if len(entries) > limit:
        half = max(1, limit // 2)
        entries = entries[:half] + [{"omitted_declarations": len(entries) - 2 * half}] + entries[-half:]
    return entries


def source_snapshot(path: Path, max_chars: int = 16_000) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    result: dict[str, Any] = {
        "total_chars": len(text),
        "total_bytes": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    if len(text) <= max_chars:
        result.update(content=text, complete=True)
    else:
        side = max(256, max_chars // 2)
        result.update(
            complete=False,
            outline=source_outline(text),
            head=text[:side],
            tail=text[-side:],
            tail_start_char=len(text) - side,
            note="Middle source omitted. Read exact ranges before relying on names or interfaces.",
        )
    return result


class FileWriteStore:
    def __init__(self, sandbox: WorkspaceSandbox, chat_id: str | None = None):
        self.sandbox = sandbox
        self.chat_id = chat_id

    def paths(self, session_id: str) -> tuple[Path, Path]:
        if not SESSION_ID.fullmatch(session_id):
            raise WorkspaceError("Invalid staged write session id.")
        paths = []
        for suffix in (".json", ".tmp"):
            rel = f".agent_write_sessions/{session_id}{suffix}"
            target = self.sandbox.resolve(rel, for_write=True)
            if target.exists():
                target = self.sandbox.resolve(rel, must_exist=True)
            paths.append(target)
        return paths[0], paths[1]

    def save(self, session_id: str, session: dict[str, Any]) -> None:
        manifest, _ = self.paths(session_id)
        manifest.parent.mkdir(parents=True, exist_ok=True)
        temp = self.sandbox.resolve(str(manifest) + ".new", for_write=True)
        if temp.exists():
            temp = self.sandbox.resolve(temp, must_exist=True)
        temp.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(manifest)

    def load(self, session_id: str) -> dict[str, Any]:
        manifest, staged = self.paths(session_id)
        if not manifest.exists() or not staged.is_file():
            raise WorkspaceError("Staged write is no longer available.")
        session = json.loads(manifest.read_text(encoding="utf-8"))
        if session.get("chat_id") != self.chat_id:
            raise WorkspaceError("This staged write belongs to a different chat.")
        if session.get("status") != "active":
            raise WorkspaceError("This staged write is finalized or waiting for approval.")
        self.sandbox.resolve(session["path"], for_write=True)
        # Never trust a stored staging path to select a different file.
        session["staged_path"] = self.sandbox.relative(staged)
        return session

    def available(self) -> list[dict[str, Any]]:
        if not self.chat_id:
            return []
        directory = self.sandbox.resolve(".agent_write_sessions")
        if not directory.is_dir():
            return []
        sessions = []
        for manifest in sorted(directory.glob("*.json")):
            try:
                session = self.load(manifest.stem)
                _, staged = self.paths(manifest.stem)
                sessions.append({
                    "session_id": manifest.stem, "path": session["path"],
                    "total_bytes": staged.stat().st_size,
                    "plan": session.get("plan", ""),
                    "rejected_responses": session.get("rejected_responses", [])[-3:],
                })
            except (OSError, ValueError, KeyError):
                continue
        return sessions

    def artifact_path(self, session_id: str, name: str) -> Path:
        # Both components are generated internally; resolving still guards symlinks.
        self.paths(session_id)
        target = self.sandbox.resolve(f".agent_write_sessions/{session_id}.recovery/{name}", for_write=True)
        if target.exists():
            target = self.sandbox.resolve(target, must_exist=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def replace_draft(self, session_id: str, session: dict[str, Any], raw: bytes, operation: str) -> dict[str, Any]:
        """Keep a recoverable revision before changing an unfinished draft."""
        _, staged = self.paths(session_id)
        previous = staged.read_bytes()
        if raw == previous:
            raise WorkspaceError("Draft edit is a no-op; staged content was not changed.")
        revision = uuid.uuid4().hex
        backup = self.artifact_path(session_id, f"{revision}.before.txt")
        backup.write_bytes(previous)
        temp = self.artifact_path(session_id, f"{revision}.new")
        temp.write_bytes(raw)
        temp.replace(staged)
        digest = hashlib.sha256(raw).hexdigest()
        # Old append boundaries are no longer authoritative after an edit.
        session["chunks"] = [{"start_byte": 0, "end_byte": len(raw), "sha256": digest}]
        session.setdefault("revisions", []).append({
            "operation": operation, "backup_path": self.sandbox.relative(backup),
            "previous_bytes": len(previous), "total_bytes": len(raw), "sha256": digest,
        })
        self.save(session_id, session)
        return {"ok": True, "session_id": session_id, "path": session["path"],
                "operation": operation, "draft_changed": True, "total_bytes": len(raw),
                "sha256": digest, "backup_path": self.sandbox.relative(backup)}

    def retain_response(
        self, session_id: str, session: dict[str, Any], content: str, reasoning: str,
        diagnostic: dict[str, Any],
    ) -> dict[str, Any]:
        response_id = uuid.uuid4().hex
        _, staged = self.paths(session_id)
        raw = staged.read_bytes()
        visible = self.artifact_path(session_id, f"{response_id}.response.txt")
        record = self.artifact_path(session_id, f"{response_id}.response.json")
        # Preserve the full response, especially the ending omitted by old traces.
        visible.write_bytes(content.encode("utf-8"))
        metadata = {
            "session_id": session_id, "response_id": response_id,
            "content": content, "reasoning": reasoning, "diagnostic": diagnostic,
            "header": staged_response_header(text_for_read_offsets(content)),
            "staged_sha256": hashlib.sha256(raw).hexdigest(), "offset_bytes": len(raw),
        }
        record.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        summary = {
            "response_id": response_id, "response_path": self.sandbox.relative(visible),
            "record_path": self.sandbox.relative(record), "total_chars": len(text_for_read_offsets(content)),
            "content_start_char": metadata["header"].get("content_start_char"),
            "offset_bytes": len(raw), "diagnostic": diagnostic,
        }
        session.setdefault("rejected_responses", []).append(summary)
        self.save(session_id, session)
        return summary

    def load_response(self, session_id: str, response_id: str) -> dict[str, Any]:
        if not SESSION_ID.fullmatch(response_id):
            raise WorkspaceError("Invalid retained response id.")
        target = self.sandbox.resolve(
            f".agent_write_sessions/{session_id}.recovery/{response_id}.response.json", must_exist=True,
        )
        return json.loads(target.read_text(encoding="utf-8"))


def read_text_range(
    path: Path, start: int, limit: int, tail: bool = False, encoding: str = "utf-8",
) -> tuple[str, dict[str, Any]]:
    """Range over the entire UTF-8 source, not just the configured read prefix.

    Scan in bounded chunks so large source files do not require loading the whole
    file into memory. Character offsets use universal-newline decoded text.
    """
    start = max(0, start)
    limit = max(1, limit)
    total = 0
    pieces: list[str] = []
    ending = ""
    try:
        with path.open("r", encoding=encoding, errors="strict" if encoding == "utf-8" else "replace") as handle:
            while chunk := handle.read(64 * 1024):
                if "\x00" in chunk:
                    raise WorkspaceError("File appears to be binary.")
                if tail:
                    ending = (ending + chunk)[-limit:]
                else:
                    left, right = max(0, start - total), min(len(chunk), start + limit - total)
                    if right > left:
                        pieces.append(chunk[left:right])
                total += len(chunk)
    except UnicodeDecodeError:
        return read_text_range(path, start, limit, tail, encoding="cp1252")
    content = ending if tail else "".join(pieces)
    actual_start = max(0, total - len(content)) if tail else min(start, total)
    return content, {
        "start_char": actual_start, "end_char": actual_start + len(content),
        "total_chars_returned_by_reader": total, "tail": tail,
        "partial": len(content) < total,
    }
