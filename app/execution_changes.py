"""Review and publish contained execution output using normal mutation permissions."""
from __future__ import annotations

import json
import difflib
import os
import shutil
from pathlib import Path

from . import db, file_provenance
from .execution import digest, excluded, no_links, root_dir, scan
from .workspace.sandbox import WorkspaceError, WorkspaceSandbox


def job_dir(identifier):
    if not isinstance(identifier, str) or len(identifier) != 32 or any(c not in "0123456789abcdef" for c in identifier):
        raise WorkspaceError("Invalid execution identifier.")
    target = root_dir() / "jobs" / identifier
    no_links(root_dir(), target)
    return target


def load_manifest(settings, identifier, chat_id):
    path = job_dir(identifier) / "manifest.json"
    no_links(root_dir(), path)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if (os.path.normcase(manifest["workspace"]) != os.path.normcase(str(Path(settings.workspace_root).resolve()))
            or manifest["chat_id"] != chat_id):
        raise WorkspaceError("Execution output belongs to another workspace or chat.")
    return manifest


def collect_changes(settings, source, work, baseline, job, state, operation):
    current, _ = scan(work)
    workspace = Path(settings.workspace_root).resolve()
    prefix = source.relative_to(workspace)
    entries = []
    for rel in sorted(set(baseline) | set(current)):
        original, produced = baseline.get(rel), current.get(rel)
        before = original["sha256"] if original else None
        after = digest(work / rel) if produced else None
        if before == after:
            continue
        destination = workspace / prefix / rel
        if excluded(destination, workspace):
            continue
        change_type = "deleted" if produced is None else "modified" if original else "created"
        item = {"path": destination.relative_to(workspace).as_posix(), "change_type": change_type,
                "before_sha256": before, "sha256": after, "size": produced["size"] if produced else 0,
                "state": "unapplied"}
        if produced:
            artifact = job / "outputs" / str(len(entries))
            artifact.parent.mkdir(exist_ok=True)
            shutil.copyfile(work / rel, artifact)
            item["artifact"] = artifact.relative_to(job).as_posix()
        entries.append(item)
    manifest = {"workspace": str(workspace), "chat_id": state.chat_id, "run_id": state.id,
                "operation": operation, "files": entries}
    (job / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def state_for(settings, item):
    sandbox = WorkspaceSandbox(settings.workspace_root)
    target = sandbox.resolve(item["path"], for_write=True)
    no_links(sandbox.root, sandbox.root / item["path"])
    if excluded(target, sandbox.root):
        raise WorkspaceError("Agent-private and excluded paths cannot be published.")
    if target.exists() and not target.is_file():
        raise WorkspaceError("Destination is no longer a regular file.")
    current = digest(target) if target.exists() else None
    if current != item["before_sha256"]:
        return "conflicting", "Destination changed since the script started."
    if item["change_type"] == "deleted":
        try:
            policy = file_provenance.deletion_policy(settings, sandbox, item["path"])
            return ("pending" if policy["needs_confirmation"] else "ready"), ""
        except WorkspaceError as exc:
            return "blocked", str(exc)
    return ("pending" if settings.confirm_writes else "ready"), ""


def summarize(manifest, pending=None, results=()):
    counts = {key: 0 for key in ("created", "modified", "deleted", "applied", "pending", "blocked", "conflicting")}
    for item in manifest["files"]:
        counts[item["change_type"]] += 1
        state = item["state"]
        if state in counts:
            counts[state] += 1
    return {"changes": counts, "changed_files": [{"path": item["path"], "change_type": item["change_type"]}
                for item in manifest["files"] if item["state"] == "applied"],
            "change_results": list(results), "pending": bool(pending),
            **({"pending_action": pending} if pending else {}),
            "file_versions": [version for result in results for version in result.get("file_versions", [])],
            "unapplied_files": [{key: item[key] for key in ("path", "state", "reason") if key in item}
                                for item in manifest["files"] if item["state"] != "applied"]}


def save_manifest(identifier, manifest):
    path = job_dir(identifier) / "manifest.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def queue_changes(settings, identifier, chat_id, *, partial=False):
    manifest = load_manifest(settings, identifier, chat_id)
    for item in manifest["files"]:
        if item["state"] == "applied":
            continue
        try:
            status, reason = state_for(settings, item)
            item.update(state="pending" if status in {"ready", "pending"} else status, reason=reason)
        except WorkspaceError as exc:
            item.update(state="blocked", reason=str(exc))
    pending = None
    if chat_id and any(item["state"] == "pending" for item in manifest["files"]):
        pending = db.create_pending_action(chat_id, "execution_changes", {"execution_id": identifier, "partial": partial})
    save_manifest(identifier, manifest)
    return summarize(manifest, pending)


def apply_changes(settings, identifier, chat_id, *, approved=False, action_id=None):
    from .tools.workspace_tools import execute_mutation
    manifest = load_manifest(settings, identifier, chat_id)
    results = []
    for item in manifest["files"]:
        if item["state"] == "applied":
            continue
        try:
            status, reason = state_for(settings, item)
            item.update(state=status, reason=reason)
            if status in {"conflicting", "blocked"} or (status == "pending" and not approved):
                continue
            if item["change_type"] == "deleted":
                result = execute_mutation(settings, "delete_file", {"path": item["path"]}, chat_id=chat_id, action_id=action_id)
            else:
                result = execute_mutation(settings, "execution_file", {"path": item["path"], "execution_id": identifier}, chat_id=chat_id, action_id=action_id)
            if result.get("ok"):
                item["state"] = "applied"
                results.append(result)
            else:
                item.update(state="blocked", reason=result.get("error", "Mutation failed."))
        except Exception as exc:
            item.update(state="blocked", reason=str(exc))
        # Keep publication resumable if a later file fails.
        save_manifest(identifier, manifest)
    pending = None
    if not approved and chat_id and any(item["state"] == "pending" for item in manifest["files"]):
        pending = db.create_pending_action(chat_id, "execution_changes", {"execution_id": identifier, "partial": False})
    save_manifest(identifier, manifest)
    return {"ok": True, "operation": "execution_changes", **summarize(manifest, pending, results)}


def publish_file(settings, payload, chat_id, action_id):
    from .tools.workspace_tools import backup_target
    manifest = load_manifest(settings, payload["execution_id"], chat_id)
    item = next((item for item in manifest["files"] if item["path"] == payload["path"]), None)
    if not item or not item.get("artifact") or item["state"] == "applied":
        raise WorkspaceError("No unpublished output exists for that file.")
    status, reason = state_for(settings, item)
    if status in {"conflicting", "blocked"} or (status == "pending" and not action_id):
        raise WorkspaceError(reason or "Write confirmation is required.")
    sandbox = WorkspaceSandbox(settings.workspace_root)
    target = sandbox.resolve(item["path"], for_write=True)
    artifact = job_dir(payload["execution_id"]) / item["artifact"]
    no_links(root_dir(), artifact)
    if digest(artifact) != item["sha256"]:
        raise WorkspaceError("Retained execution output changed; refusing to publish it.")
    chat = db.get_chat(chat_id) if chat_id else None
    workspace_id = chat["workspace_id"] if chat else db.active_workspace()["id"]
    backup = backup_target(settings, workspace_id, chat_id, action_id, "execution_file", target) if target.exists() else None
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".agent-publish-" + payload["execution_id"])
    no_links(sandbox.root, temporary)
    try:
        with artifact.open("rb") as source, temporary.open("xb") as output:
            shutil.copyfileobj(source, output)
        status, reason = state_for(settings, item)
        if status in {"conflicting", "blocked"}:
            raise WorkspaceError(reason)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()
    return {"ok": True, "operation": "execution_file", "path": item["path"], "change_type": item["change_type"], "backup": backup}


def preview_changes(settings, payload, chat_id):
    manifest = load_manifest(settings, payload["execution_id"], chat_id)
    diffs = []
    budget = 20000
    for item in manifest["files"]:
        if budget <= 0 or item["state"] == "applied":
            continue
        target = Path(settings.workspace_root) / item["path"]
        no_links(Path(settings.workspace_root), target)
        artifact = job_dir(payload["execution_id"]) / item["artifact"] if item.get("artifact") else None
        if artifact:
            no_links(root_dir(), artifact)
        if (target.exists() and target.stat().st_size > 100000) or item["size"] > 100000:
            continue
        before = target.read_bytes() if target.is_file() else b""
        after = artifact.read_bytes() if artifact else b""
        try:
            if b"\0" in before or b"\0" in after:
                continue
            diff = "".join(difflib.unified_diff(before.decode("utf-8").splitlines(True), after.decode("utf-8").splitlines(True),
                                               fromfile=item["path"], tofile=item["path"]))
        except UnicodeDecodeError:
            continue
        diffs.append(diff[:budget])
        budget -= len(diff)
    return {"ok": True, "operation": "execution_changes", "partial": payload.get("partial", False),
            "summary": "Partial script output: review before applying." if payload.get("partial") else "Script workspace changes",
            "diff": "\n".join(diffs), "diff_truncated": budget <= 0,
            "files": [{key: item[key] for key in ("path", "change_type", "size", "state", "reason") if key in item} for item in manifest["files"]]}
