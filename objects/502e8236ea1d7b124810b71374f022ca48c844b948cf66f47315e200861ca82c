from __future__ import annotations

import csv
import io
import json
import math
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from . import db
from .config import AppSettings
from .workspace.indexer import IMAGE_EXTENSIONS
from .workspace.sandbox import WorkspaceError, WorkspaceSandbox


MAX_IMAGE_ITEMS = 5_000
ITEM_STATUSES = {"pending", "missing", "active", "complete", "skipped", "conflict", "error"}
UNRESOLVED_STATUSES = {"pending", "missing", "active", "conflict", "error"}


def _natural_key(value: str) -> list[Any]:
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", value)]


def _normalize_handling(value: Any, settings: AppSettings) -> str:
    handling = str(value or settings.image_folder_handling or "auto").strip().lower()
    return handling if handling in {"auto", "direct", "managed"} else "auto"


def _normalize_completion_rule(value: Any) -> str:
    rule = str(value or "explicit_status").strip().lower().replace("-", "_")
    return "matching_sidecar" if rule in {"matching_sidecar", "sidecar", "caption", "captions"} else "explicit_status"


def _normalize_sidecar_extension(value: Any, required: bool = False) -> str:
    extension = str(value or (".txt" if required else "")).strip().lower()
    if not extension:
        return ""
    if not extension.startswith("."):
        extension = "." + extension
    if not re.fullmatch(r"\.[a-z0-9]{1,12}", extension):
        raise WorkspaceError("Sidecar extension must contain only a dot and 1-12 letters or digits.")
    return extension


def _bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off"}
    return bool(value)


def _contact_label_lines(
    draw: ImageDraw.ImageDraw,
    font: ImageFont.ImageFont,
    label: str,
    max_width: int,
    max_lines: int = 2,
) -> list[str]:
    remaining = label.encode("ascii", errors="replace").decode("ascii")
    lines: list[str] = []
    for line_index in range(max_lines):
        if draw.textlength(remaining, font=font) <= max_width:
            lines.append(remaining)
            break
        final_line = line_index == max_lines - 1
        suffix = "..." if final_line else ""
        available = max(1, max_width - draw.textlength(suffix, font=font))
        split_at = 1
        while split_at < len(remaining) and draw.textlength(remaining[: split_at + 1], font=font) <= available:
            split_at += 1
        lines.append(remaining[:split_at] + suffix)
        remaining = remaining[split_at:]
    return lines


def _chat_workspace(chat_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    chat = db.get_chat(chat_id)
    if not chat:
        raise WorkspaceError("Image-folder tools require an active chat.")
    workspace = db.get_workspace(str(chat.get("workspace_id") or ""))
    if not workspace:
        raise WorkspaceError("The chat workspace no longer exists.")
    return chat, workspace


def _session_row(session_id: str) -> dict[str, Any]:
    with db.connect() as conn:
        row = conn.execute("select * from image_sessions where id = ?", (session_id,)).fetchone()
    if row is None:
        raise WorkspaceError("Image session not found.")
    result = dict(row)
    result["active"] = bool(result.get("active"))
    result["process_all"] = bool(result.get("process_all"))
    return result


def _session_for_chat(session_id: str, chat_id: str | None = None) -> dict[str, Any]:
    session = _session_row(session_id)
    if chat_id and session["chat_id"] != chat_id:
        raise WorkspaceError("Image session does not belong to this chat.")
    return session


def _settings_for_session(session: dict[str, Any]) -> AppSettings:
    return db.workspace_settings_for_chat(session["chat_id"])


def _artifact_root(settings: AppSettings, session_id: str, create: bool = True) -> Path:
    sandbox = WorkspaceSandbox(settings.workspace_root)
    root = sandbox.resolve(f".agent_runs/image_sessions/{session_id}", for_write=True)
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def _relative_artifact(settings: AppSettings, path: Path) -> str:
    return WorkspaceSandbox(settings.workspace_root).relative(path)


def _image_metadata(sandbox: WorkspaceSandbox, path: Path) -> dict[str, Any]:
    resolved = sandbox.resolve(path, must_exist=True)
    stat = resolved.stat()
    metadata: dict[str, Any] = {
        "path": sandbox.relative(resolved),
        "name": resolved.name,
        "extension": resolved.suffix.lower(),
        "size": stat.st_size,
        "mtime": stat.st_mtime,
        "width": 0,
        "height": 0,
        "image_mode": "",
        "frames": 1,
        "has_alpha": False,
        "error": "",
    }
    try:
        with Image.open(resolved) as image:
            metadata["frames"] = int(getattr(image, "n_frames", 1) or 1)
            image.verify()
        with Image.open(resolved) as image:
            oriented = ImageOps.exif_transpose(image)
            oriented.load()
            metadata["width"], metadata["height"] = oriented.size
            metadata["image_mode"] = oriented.mode or ""
            metadata["has_alpha"] = oriented.mode in {"RGBA", "LA"} or "transparency" in image.info
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        metadata["error"] = f"Image decode failed: {exc}"
    return metadata


def sample_images(settings: AppSettings, path: str, count: int) -> dict:
    """Sample filenames without decoding pixels, creating a session, or entering subfolders."""
    from secrets import SystemRandom
    from .execution import excluded, no_links
    sandbox = WorkspaceSandbox(settings.workspace_root)
    if type(count) is not int or not 1 <= count <= 100:
        raise WorkspaceError("count must be an integer from 1 to 100.")
    no_links(sandbox.root, sandbox.root / path)
    folder = sandbox.resolve(path, must_exist=True)
    if not folder.is_dir() or excluded(folder, sandbox.root):
        raise WorkspaceError("Select an ordinary workspace directory.")
    candidates = [p for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXTENSIONS
                  and not p.is_symlink() and not (hasattr(p, "is_junction") and p.is_junction()) and p.is_file()
                  and not excluded(p, sandbox.root)]
    if count > len(candidates):
        return {"ok": False, "candidate_count": len(candidates),
                "error": f"Requested {count} distinct images; only {len(candidates)} direct-child images match."}
    return {"ok": True, "candidate_count": len(candidates),
            "paths": [sandbox.relative(p) for p in SystemRandom().sample(candidates, count)]}


def enumerate_flat_images(settings: AppSettings, folder_path: str) -> tuple[str, list[dict[str, Any]], list[str]]:
    sandbox = WorkspaceSandbox(settings.workspace_root)
    folder = sandbox.resolve(folder_path or ".", must_exist=True)
    if not folder.is_dir():
        raise WorkspaceError("Image session path must be a workspace directory.")
    items: list[dict[str, Any]] = []
    rejected: list[str] = []
    for child in sorted(folder.iterdir(), key=lambda item: _natural_key(item.name)):
        if len(items) >= MAX_IMAGE_ITEMS:
            raise WorkspaceError(f"Image folders are limited to {MAX_IMAGE_ITEMS:,} direct image files.")
        if child.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        try:
            resolved = sandbox.resolve(child, must_exist=True)
            if not resolved.is_file():
                continue
            items.append(_image_metadata(sandbox, resolved))
        except (OSError, WorkspaceError) as exc:
            rejected.append(f"{child.name}: {exc}")
    return sandbox.relative(folder), items, rejected


def _sidecar_path(image_path: str, extension: str) -> str:
    return str(Path(image_path).with_suffix(extension)).replace("\\", "/")


def _read_sidecar(sandbox: WorkspaceSandbox, output_path: str) -> tuple[bool, str]:
    target = sandbox.resolve(output_path, for_write=True)
    if not target.exists() or not target.is_file():
        return False, ""
    text = target.read_text(encoding="utf-8", errors="replace").strip()
    return bool(text), text


def _initial_item_rows(
    settings: AppSettings,
    metadata: list[dict[str, Any]],
    completion_rule: str,
    sidecar_extension: str,
) -> list[dict[str, Any]]:
    sandbox = WorkspaceSandbox(settings.workspace_root)
    stem_counts: dict[str, int] = {}
    if completion_rule == "matching_sidecar":
        for item in metadata:
            key = str(Path(item["path"]).with_suffix("")).casefold()
            stem_counts[key] = stem_counts.get(key, 0) + 1
    stamp = db.now_iso()
    rows: list[dict[str, Any]] = []
    for ordinal, item in enumerate(metadata, start=1):
        status = "pending"
        output_path = ""
        summary = ""
        error = item.get("error") or ""
        if error:
            status = "error"
        elif completion_rule == "matching_sidecar":
            stem_key = str(Path(item["path"]).with_suffix("")).casefold()
            output_path = _sidecar_path(item["path"], sidecar_extension)
            if stem_counts.get(stem_key, 0) > 1:
                status = "conflict"
                error = f"Multiple images map to {output_path}."
            else:
                exists, content = _read_sidecar(sandbox, output_path)
                status = "complete" if exists else "missing"
                summary = content[:2_000] if exists else ""
        rows.append(
            {
                **item,
                "id": uuid.uuid4().hex,
                "ordinal": ordinal,
                "status": status,
                "output_path": output_path,
                "summary": summary,
                "error": error,
                "created_at": stamp,
                "updated_at": stamp,
            }
        )
    return rows


def _insert_items(session_id: str, rows: list[dict[str, Any]]) -> None:
    with db.connect() as conn:
        conn.executemany(
            """
            insert into image_session_items
            (id, session_id, ordinal, path, name, extension, size, mtime, width, height,
             image_mode, frames, has_alpha, status, output_path, summary, error, created_at, updated_at)
            values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    row["id"], session_id, row["ordinal"], row["path"], row["name"], row["extension"],
                    row["size"], row["mtime"], row["width"], row["height"], row["image_mode"], row["frames"],
                    int(bool(row["has_alpha"])), row["status"], row["output_path"], row["summary"], row["error"],
                    row["created_at"], row["updated_at"],
                )
                for row in rows
            ],
        )


def _raw_items(session_id: str, status: str = "") -> list[dict[str, Any]]:
    query = "select * from image_session_items where session_id = ?"
    params: list[Any] = [session_id]
    if status and status in ITEM_STATUSES:
        query += " and status = ?"
        params.append(status)
    query += " order by ordinal"
    with db.connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    items = [dict(row) for row in rows]
    for item in items:
        item["has_alpha"] = bool(item.get("has_alpha"))
    return items


def session_counts(session_id: str) -> dict[str, int]:
    counts = {status: 0 for status in ITEM_STATUSES}
    with db.connect() as conn:
        rows = conn.execute(
            "select status, count(*) as count from image_session_items where session_id = ? group by status",
            (session_id,),
        ).fetchall()
    for row in rows:
        counts[str(row["status"])] = int(row["count"])
    counts["total"] = sum(counts.values())
    counts["unresolved"] = sum(counts.get(status, 0) for status in UNRESOLVED_STATUSES)
    return counts


def _active_batch(session_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute(
            "select * from image_batches where session_id = ? and status = 'active' order by batch_number desc limit 1",
            (session_id,),
        ).fetchone()
    if row is None:
        return None
    batch = dict(row)
    try:
        batch["item_paths"] = json.loads(batch.get("item_paths") or "[]")
    except json.JSONDecodeError:
        batch["item_paths"] = []
    return batch


def _session_summary(session: dict[str, Any]) -> dict[str, Any]:
    counts = session_counts(session["id"])
    return {
        **session,
        "counts": counts,
        "progress": (counts["complete"] + counts["skipped"]) / counts["total"] if counts["total"] else 0.0,
        "active_batch": _active_batch(session["id"]),
        "manifest_json_url": f"/api/workspace/raw?path=.agent_runs/image_sessions/{session['id']}/manifest.json",
        "manifest_csv_url": f"/api/workspace/raw?path=.agent_runs/image_sessions/{session['id']}/manifest.csv",
    }


def list_sessions(chat_id: str) -> list[dict[str, Any]]:
    _chat_workspace(chat_id)
    with db.connect() as conn:
        rows = conn.execute(
            "select * from image_sessions where chat_id = ? order by active desc, updated_at desc",
            (chat_id,),
        ).fetchall()
    return [_session_summary({**dict(row), "active": bool(row["active"]), "process_all": bool(row["process_all"])}) for row in rows]


def active_session(chat_id: str) -> dict[str, Any] | None:
    sessions = list_sessions(chat_id)
    return next((item for item in sessions if item["active"]), None)


def activate_session(session_id: str, chat_id: str) -> dict[str, Any]:
    session = _session_for_chat(session_id, chat_id)
    stamp = db.now_iso()
    with db.connect() as conn:
        conn.execute("update image_sessions set active = 0 where chat_id = ?", (chat_id,))
        conn.execute("update image_sessions set active = 1, updated_at = ? where id = ?", (stamp, session_id))
    return _session_summary(_session_row(session_id))


def prepare_image_folder(settings: AppSettings, chat_id: str, args: dict[str, Any]) -> dict[str, Any]:
    chat, workspace = _chat_workspace(chat_id)
    if str(Path(settings.workspace_root).resolve()) != str(Path(workspace["root_path"]).resolve()):
        settings.workspace_root = workspace["root_path"]
    folder_path, metadata, rejected = enumerate_flat_images(settings, str(args.get("path") or ""))
    handling = _normalize_handling(args.get("handling"), settings)
    threshold = max(1, min(200, int(settings.image_managed_threshold or 20)))
    if handling == "direct" or (handling == "auto" and len(metadata) <= threshold):
        return {
            "ok": True,
            "kind": "image_folder_direct",
            "managed": False,
            "handling": "direct",
            "path": folder_path,
            "count": len(metadata),
            "threshold": threshold,
            "files": [item["path"] for item in metadata],
            "rejected": rejected,
            "message": "This folder is using the ordinary direct image-read path. Read only the images needed, or call prepare_image_folder with handling='managed' to force managed batching.",
        }

    completion_rule = _normalize_completion_rule(args.get("completion_rule"))
    sidecar_extension = _normalize_sidecar_extension(
        args.get("sidecar_extension"), required=completion_rule == "matching_sidecar"
    )
    process_all = _bool(args.get("process_all"), True)
    batch_size = max(1, min(20, int(args.get("batch_size") or settings.image_batch_size or 8)))
    sheet_size = max(4, min(40, int(settings.image_contact_sheet_size or 20)))
    model_edge = max(512, min(3072, int(settings.image_model_max_edge or 1280)))
    high_edge = max(model_edge, min(4096, int(settings.image_model_high_edge or 2048)))

    with db.connect() as conn:
        reusable = conn.execute(
            """
            select * from image_sessions
            where chat_id = ? and folder_path = ? and completion_rule = ? and sidecar_extension = ?
              and process_all = ? and status in ('active', 'partial')
            order by updated_at desc limit 1
            """,
            (chat_id, folder_path, completion_rule, sidecar_extension, int(process_all)),
        ).fetchone()
    if reusable:
        activate_session(str(reusable["id"]), chat_id)
        result = rescan_session(str(reusable["id"]), chat_id)
        result["reused"] = True
        return result

    session_id = uuid.uuid4().hex
    stamp = db.now_iso()
    rows = _initial_item_rows(settings, metadata, completion_rule, sidecar_extension)
    with db.connect() as conn:
        conn.execute("update image_sessions set active = 0 where chat_id = ?", (chat_id,))
        conn.execute(
            """
            insert into image_sessions
            (id, workspace_id, chat_id, folder_path, handling, completion_rule, sidecar_extension,
             process_all, status, active, batch_size, contact_sheet_size, model_image_edge,
             high_detail_edge, total_count, created_at, updated_at)
            values (?, ?, ?, ?, 'managed', ?, ?, ?, 'active', 1, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id, chat["workspace_id"], chat_id, folder_path, completion_rule, sidecar_extension,
                int(process_all), batch_size, sheet_size, model_edge, high_edge, len(rows), stamp, stamp,
            ),
        )
    _insert_items(session_id, rows)
    write_manifests(session_id)
    db.add_log(
        chat["workspace_id"], chat_id, "info", "image_session_created",
        {"session_id": session_id, "path": folder_path, "count": len(rows), "completion_rule": completion_rule, "rejected": rejected},
    )
    result = _session_summary(_session_row(session_id))
    result.update(
        {
            "ok": True,
            "kind": "image_folder_session",
            "managed": True,
            "rejected": rejected,
            "overview_pages": math.ceil(len(rows) / sheet_size) if rows else 0,
            "next_action": {"tool": "inspect_image_contact_sheet", "arguments": {"session_id": session_id, "page": 1}},
        }
    )
    return result


def rescan_session(session_id: str, chat_id: str | None = None) -> dict[str, Any]:
    session = _session_for_chat(session_id, chat_id)
    settings = _settings_for_session(session)
    _, metadata, rejected = enumerate_flat_images(settings, session["folder_path"])
    fresh_rows = _initial_item_rows(settings, metadata, session["completion_rule"], session["sidecar_extension"])
    existing = {item["path"]: item for item in _raw_items(session_id)}
    stamp = db.now_iso()
    with db.connect() as conn:
        conn.execute("delete from image_session_items where session_id = ?", (session_id,))
    for row in fresh_rows:
        old = existing.get(row["path"])
        unchanged = old and float(old["mtime"]) == float(row["mtime"]) and int(old["size"]) == int(row["size"])
        if unchanged and old and old["status"] == "active":
            row["status"] = "active"
            row["summary"] = old["summary"]
        elif unchanged and session["completion_rule"] == "explicit_status" and old["status"] in {"complete", "skipped"}:
            row["status"] = old["status"]
            row["summary"] = old["summary"]
        row["created_at"] = old["created_at"] if old else stamp
        row["updated_at"] = stamp
    _insert_items(session_id, fresh_rows)
    with db.connect() as conn:
        conn.execute(
            "update image_sessions set total_count = ?, updated_at = ? where id = ?",
            (len(fresh_rows), stamp, session_id),
        )
    write_manifests(session_id)
    db.add_log(session["workspace_id"], session["chat_id"], "info", "image_session_rescanned", {"session_id": session_id, "count": len(fresh_rows), "rejected": rejected})
    result = _session_summary(_session_row(session_id))
    result.update({"ok": True, "kind": "image_folder_session", "managed": True, "rejected": rejected})
    return result


def session_detail(
    session_id: str,
    chat_id: str | None = None,
    status: str = "",
    page: int = 1,
    page_size: int = 60,
) -> dict[str, Any]:
    session = _session_for_chat(session_id, chat_id)
    page = max(1, int(page))
    page_size = max(1, min(200, int(page_size)))
    items = _raw_items(session_id, status)
    start = (page - 1) * page_size
    page_items = items[start : start + page_size]
    for item in page_items:
        item["raw_url"] = f"/api/workspace/raw?path={item['path']}"
        item["thumbnail_url"] = f"/api/image-sessions/{session_id}/items/{item['id']}/thumbnail?chat_id={session['chat_id']}"
    return {
        "ok": True,
        "session": _session_summary(session),
        "items": page_items,
        "page": page,
        "page_size": page_size,
        "filtered_count": len(items),
        "pages": max(1, math.ceil(len(items) / page_size)),
    }


def write_manifests(session_id: str) -> None:
    session = _session_row(session_id)
    settings = _settings_for_session(session)
    root = _artifact_root(settings, session_id)
    items = _raw_items(session_id)
    payload = {
        "session": {
            "id": session_id,
            "folder_path": session["folder_path"],
            "completion_rule": session["completion_rule"],
            "sidecar_extension": session["sidecar_extension"],
            "process_all": session["process_all"],
            "status": session["status"],
        },
        "counts": session_counts(session_id),
        "items": items,
    }
    (root / "manifest.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    with (root / "manifest.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["ordinal", "path", "name", "extension", "size", "width", "height", "frames", "status", "output_path", "summary", "error"],
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(items)


def _load_oriented_image(path: Path) -> Image.Image:
    with Image.open(path) as source:
        try:
            source.seek(0)
        except EOFError:
            pass
        return ImageOps.exif_transpose(source.copy())


def _checkerboard(size: tuple[int, int], tile: int = 16) -> Image.Image:
    image = Image.new("RGB", size, "#d7dbe0")
    draw = ImageDraw.Draw(image)
    for y in range(0, size[1], tile):
        for x in range(0, size[0], tile):
            if (x // tile + y // tile) % 2:
                draw.rectangle((x, y, min(x + tile - 1, size[0]), min(y + tile - 1, size[1])), fill="#b9c0c8")
    return image


def _fit_on_canvas(image: Image.Image, size: tuple[int, int], background: str = "#161b20") -> Image.Image:
    image.thumbnail(size, Image.Resampling.LANCZOS)
    if image.mode in {"RGBA", "LA"} or "transparency" in image.info:
        canvas = _checkerboard(size)
        rgba = image.convert("RGBA")
        x = (size[0] - rgba.width) // 2
        y = (size[1] - rgba.height) // 2
        canvas.paste(rgba, (x, y), rgba)
        return canvas
    canvas = Image.new("RGB", size, background)
    rgb = image.convert("RGB")
    canvas.paste(rgb, ((size[0] - rgb.width) // 2, (size[1] - rgb.height) // 2))
    return canvas


def ensure_thumbnail(session_id: str, item_id: str) -> Path:
    session = _session_row(session_id)
    settings = _settings_for_session(session)
    sandbox = WorkspaceSandbox(settings.workspace_root)
    with db.connect() as conn:
        row = conn.execute("select * from image_session_items where id = ? and session_id = ?", (item_id, session_id)).fetchone()
    if row is None:
        raise WorkspaceError("Image item not found.")
    item = dict(row)
    source = sandbox.resolve(item["path"], must_exist=True)
    target = _artifact_root(settings, session_id) / f"thumb-{item_id}.jpg"
    if target.exists() and target.stat().st_mtime >= source.stat().st_mtime:
        return target
    image = _load_oriented_image(source)
    thumb = _fit_on_canvas(image, (256, 256))
    thumb.save(target, format="JPEG", quality=82, optimize=True)
    return target


def ensure_model_image(session_id: str, item: dict[str, Any], edge: int) -> Path:
    session = _session_row(session_id)
    settings = _settings_for_session(session)
    sandbox = WorkspaceSandbox(settings.workspace_root)
    source = sandbox.resolve(item["path"], must_exist=True)
    extension = ".png" if item.get("has_alpha") else ".jpg"
    target = _artifact_root(settings, session_id) / f"model-{item['id']}-{edge}{extension}"
    if target.exists() and target.stat().st_mtime >= source.stat().st_mtime:
        return target
    image = _load_oriented_image(source)
    image.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    if item.get("has_alpha"):
        image.convert("RGBA").save(target, format="PNG", optimize=True)
    else:
        image.convert("RGB").save(target, format="JPEG", quality=85, optimize=True)
    return target


def contact_sheet(session_id: str, page: int = 1, chat_id: str | None = None) -> dict[str, Any]:
    session = _session_for_chat(session_id, chat_id)
    settings = _settings_for_session(session)
    items = _raw_items(session_id)
    page_size = int(session["contact_sheet_size"])
    page_count = max(1, math.ceil(len(items) / page_size))
    page = max(1, min(page_count, int(page or 1)))
    page_items = items[(page - 1) * page_size : page * page_size]
    columns = 5
    cell_width, cell_height = 240, 220
    rows = max(1, math.ceil(len(page_items) / columns))
    sheet = Image.new("RGB", (columns * cell_width, rows * cell_height), "#0f1418")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()
    sandbox = WorkspaceSandbox(settings.workspace_root)
    mapping: list[dict[str, Any]] = []
    for index, item in enumerate(page_items):
        x = (index % columns) * cell_width
        y = (index // columns) * cell_height
        draw.rectangle((x, y, x + cell_width - 1, y + cell_height - 1), outline="#31404d")
        try:
            image = _load_oriented_image(sandbox.resolve(item["path"], must_exist=True))
            fitted = _fit_on_canvas(image, (cell_width - 16, 170))
            sheet.paste(fitted, (x + 8, y + 8))
        except Exception:
            draw.rectangle((x + 8, y + 8, x + cell_width - 8, y + 178), fill="#371d24")
            draw.text((x + 18, y + 82), "IMAGE ERROR", fill="#ff9aab", font=font)
        label = f"{item['ordinal']:04d} {item['name']}"
        label_lines = _contact_label_lines(draw, font, label, cell_width - 16)
        for line_index, line in enumerate(label_lines):
            draw.text((x + 8, y + 184 + line_index * 14), line, fill="#dce8f2", font=font)
        mapping.append({"ordinal": item["ordinal"], "path": item["path"], "name": item["name"], "status": item["status"]})
    artifact = _artifact_root(settings, session_id) / f"contact-{page:04d}.jpg"
    sheet.save(artifact, format="JPEG", quality=82, optimize=True)
    db.add_log(session["workspace_id"], session["chat_id"], "info", "image_contact_sheet_opened", {"session_id": session_id, "page": page, "items": len(mapping)})
    return {
        "ok": True,
        "kind": "image_contact_sheet",
        "session_id": session_id,
        "page": page,
        "pages": page_count,
        "artifact_path": _relative_artifact(settings, artifact),
        "mapping": mapping,
        "message": "The labelled contact sheet is attached visually. Exact filenames are provided in mapping; do not OCR filenames from the raster labels.",
    }


def open_next_batch(
    session_id: str,
    detail: str = "standard",
    paths: list[str] | None = None,
    chat_id: str | None = None,
) -> dict[str, Any]:
    session = _session_for_chat(session_id, chat_id)
    active = _active_batch(session_id)
    all_items = _raw_items(session_id)
    by_path = {item["path"]: item for item in all_items}
    if active:
        selected = [by_path[path] for path in active["item_paths"] if path in by_path]
        batch = active
    else:
        eligible = [item for item in all_items if item["status"] in {"pending", "missing"}]
        if paths:
            requested = [str(path) for path in paths]
            unknown = [path for path in requested if path not in by_path]
            if unknown:
                raise WorkspaceError(f"Paths are not in this image manifest: {', '.join(unknown[:5])}")
            selected = [by_path[path] for path in requested if by_path[path]["status"] in {"pending", "missing"}]
        else:
            selected = eligible[: int(session["batch_size"])]
        if len(selected) > int(session["batch_size"]):
            raise WorkspaceError(f"A batch may contain at most {session['batch_size']} images.")
        if not selected:
            return {
                "ok": True,
                "kind": "image_batch",
                "session_id": session_id,
                "done": True,
                "counts": session_counts(session_id),
                "message": "No pending images remain. Call finish_image_folder to verify and close the session.",
            }
        batch_id = uuid.uuid4().hex
        with db.connect() as conn:
            number = int(conn.execute("select coalesce(max(batch_number), 0) + 1 as value from image_batches where session_id = ?", (session_id,)).fetchone()["value"])
            conn.execute(
                "insert into image_batches (id, session_id, batch_number, status, detail, item_paths, created_at) values (?, ?, ?, 'active', ?, ?, ?)",
                (batch_id, session_id, number, detail, json.dumps([item["path"] for item in selected]), db.now_iso()),
            )
            conn.executemany(
                "update image_session_items set status = 'active', updated_at = ? where session_id = ? and path = ?",
                [(db.now_iso(), session_id, item["path"]) for item in selected],
            )
        batch = _active_batch(session_id) or {"id": batch_id, "batch_number": number, "item_paths": [item["path"] for item in selected]}
    edge = int(session["high_detail_edge"] if str(detail).lower() == "high" else session["model_image_edge"])
    visual_items = []
    for item in selected:
        artifact = ensure_model_image(session_id, item, edge)
        visual_items.append(
            {
                "id": item["id"],
                "ordinal": item["ordinal"],
                "path": item["path"],
                "name": item["name"],
                "width": item["width"],
                "height": item["height"],
                "frames": item["frames"],
                "model_path": _relative_artifact(_settings_for_session(session), artifact),
            }
        )
    db.add_log(session["workspace_id"], session["chat_id"], "info", "image_batch_opened", {"session_id": session_id, "batch_id": batch["id"], "paths": [item["path"] for item in selected], "detail": detail})
    return {
        "ok": True,
        "kind": "image_batch",
        "session_id": session_id,
        "batch_id": batch["id"],
        "batch_number": batch["batch_number"],
        "detail": "high" if str(detail).lower() == "high" else "standard",
        "edge": edge,
        "items": visual_items,
        "counts": session_counts(session_id),
        "message": "This is the only active image batch. Account for every item with complete_image_batch before opening another batch.",
    }


def _completion_entries(active: dict[str, Any], supplied: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(supplied, list):
        raise WorkspaceError("complete_image_batch requires an items array.")
    entries: dict[str, dict[str, Any]] = {}
    for raw in supplied:
        if not isinstance(raw, dict):
            continue
        path = str(raw.get("path") or "").strip().replace("\\", "/")
        if path:
            entries[path] = raw
    missing = [path for path in active["item_paths"] if path not in entries]
    extra = [path for path in entries if path not in set(active["item_paths"])]
    if missing or extra:
        detail = []
        if missing:
            detail.append("missing: " + ", ".join(missing[:8]))
        if extra:
            detail.append("not active: " + ", ".join(extra[:8]))
        raise WorkspaceError("Every active batch image must be accounted for (" + "; ".join(detail) + ").")
    return entries


def prepare_batch_completion(session_id: str, args: dict[str, Any], chat_id: str) -> dict[str, Any]:
    session = _session_for_chat(session_id, chat_id)
    active = _active_batch(session_id)
    if not active:
        raise WorkspaceError("No active image batch exists. Open a batch first.")
    entries = _completion_entries(active, args.get("items"))
    summary = str(args.get("batch_summary") or "").strip()[:4_000]
    if session["completion_rule"] == "matching_sidecar":
        files: list[dict[str, Any]] = []
        statuses: list[dict[str, Any]] = []
        sandbox = WorkspaceSandbox(_settings_for_session(session).workspace_root)
        by_path = {item["path"]: item for item in _raw_items(session_id)}
        for path in active["item_paths"]:
            raw = entries[path]
            status = str(raw.get("status") or "complete").strip().lower()
            if status in {"skipped", "error"}:
                statuses.append({"path": path, "status": status, "summary": str(raw.get("summary") or raw.get("error") or "")[:2_000]})
                continue
            content = raw.get("content")
            if not (isinstance(content, str) and content.strip()):
                # Some otherwise capable local models put the final caption in the
                # status-oriented summary field. In a matching-sidecar session the
                # per-image text is unambiguously intended for the sidecar.
                content = raw.get("summary")
            output_path = by_path[path]["output_path"]
            if isinstance(content, str) and content.strip():
                files.append({"image_path": path, "path": output_path, "content": content.strip()})
            else:
                exists, existing = _read_sidecar(sandbox, output_path)
                if not exists:
                    raise WorkspaceError(f"No caption content or non-empty sidecar was provided for {path}.")
                statuses.append({"path": path, "status": "complete", "summary": existing[:2_000]})
        if files:
            return {
                "action_type": "image_sidecars",
                "payload": {
                    "session_id": session_id,
                    "batch_id": active["id"],
                    "files": files,
                    "statuses": statuses,
                    "batch_summary": summary,
                },
            }
        return finalize_batch(session_id, active["id"], statuses, summary)

    statuses = []
    for path in active["item_paths"]:
        raw = entries[path]
        status = str(raw.get("status") or "complete").strip().lower()
        if status not in {"complete", "skipped", "error"}:
            raise WorkspaceError("Explicit image status must be complete, skipped, or error.")
        statuses.append({"path": path, "status": status, "summary": str(raw.get("summary") or raw.get("error") or "")[:2_000]})
    return finalize_batch(session_id, active["id"], statuses, summary)


def finalize_batch(
    session_id: str,
    batch_id: str,
    statuses: list[dict[str, Any]],
    batch_summary: str = "",
) -> dict[str, Any]:
    session = _session_row(session_id)
    batch = _active_batch(session_id)
    if not batch or batch["id"] != batch_id:
        raise WorkspaceError("The image batch is no longer active.")
    by_path = {item["path"]: item for item in _raw_items(session_id)}
    status_map = {item["path"]: item for item in statuses}
    missing = [path for path in batch["item_paths"] if path not in status_map]
    if missing:
        raise WorkspaceError("Batch completion did not account for: " + ", ".join(missing[:8]))
    stamp = db.now_iso()
    with db.connect() as conn:
        for path in batch["item_paths"]:
            entry = status_map[path]
            status = entry["status"] if entry["status"] in {"complete", "skipped", "error"} else "error"
            conn.execute(
                "update image_session_items set status = ?, summary = ?, error = ?, updated_at = ? where session_id = ? and path = ?",
                (
                    status,
                    entry.get("summary") or "",
                    (entry.get("summary") or "") if status == "error" else "",
                    stamp,
                    session_id,
                    path,
                ),
            )
        conn.execute(
            "update image_batches set status = 'complete', summary = ?, completed_at = ? where id = ?",
            (batch_summary[:4_000], stamp, batch_id),
        )
        conn.execute("update image_sessions set updated_at = ? where id = ?", (stamp, session_id))
    write_manifests(session_id)
    counts = session_counts(session_id)
    db.add_log(session["workspace_id"], session["chat_id"], "info", "image_batch_completed", {"session_id": session_id, "batch_id": batch_id, "paths": batch["item_paths"], "counts": counts})
    recent = [
        {"path": path, "status": status_map[path]["status"], "summary": str(status_map[path].get("summary") or "")[:300], "output_path": by_path[path].get("output_path") or ""}
        for path in batch["item_paths"]
    ]
    return {
        "ok": True,
        "kind": "image_batch_completed",
        "session_id": session_id,
        "batch_id": batch_id,
        "batch_number": batch["batch_number"],
        "completed_paths": batch["item_paths"],
        "checkpoint": recent,
        "batch_summary": batch_summary,
        "counts": counts,
        "next_action": {"tool": "open_next_image_batch", "arguments": {"session_id": session_id}} if counts["unresolved"] else {"tool": "finish_image_folder", "arguments": {"session_id": session_id}},
    }


def finalize_sidecar_action(payload: dict[str, Any]) -> dict[str, Any]:
    session_id = str(payload.get("session_id") or "")
    session = _session_row(session_id)
    sandbox = WorkspaceSandbox(_settings_for_session(session).workspace_root)
    statuses = list(payload.get("statuses") or [])
    for file in payload.get("files") or []:
        image_path = str(file.get("image_path") or "")
        output_path = str(file.get("path") or "")
        expected = _sidecar_path(image_path, session["sidecar_extension"])
        if output_path != expected:
            raise WorkspaceError(f"Unexpected sidecar target for {image_path}.")
        exists, content = _read_sidecar(sandbox, output_path)
        if not exists:
            raise WorkspaceError(f"Sidecar write did not produce non-empty content: {output_path}")
        statuses.append({"path": image_path, "status": "complete", "summary": content[:2_000]})
    return finalize_batch(session_id, str(payload.get("batch_id") or ""), statuses, str(payload.get("batch_summary") or ""))


def validate_sidecar_action(payload: dict[str, Any], chat_id: str | None = None) -> dict[str, Any]:
    session_id = str(payload.get("session_id") or "")
    session = _session_for_chat(session_id, chat_id)
    active = _active_batch(session_id)
    if not active or active["id"] != str(payload.get("batch_id") or ""):
        raise WorkspaceError("The referenced image batch is no longer active.")
    active_paths = set(active["item_paths"])
    files = payload.get("files") or []
    if not isinstance(files, list) or not files:
        raise WorkspaceError("Image sidecar action has no files.")
    seen: set[str] = set()
    normalized: list[dict[str, str]] = []
    for raw in files:
        if not isinstance(raw, dict):
            raise WorkspaceError("Image sidecar entries must be objects.")
        image_path = str(raw.get("image_path") or "").replace("\\", "/")
        output_path = str(raw.get("path") or "").replace("\\", "/")
        content = str(raw.get("content") or "").strip()
        if image_path not in active_paths:
            raise WorkspaceError(f"Image is not in the active batch: {image_path}")
        if output_path != _sidecar_path(image_path, session["sidecar_extension"]):
            raise WorkspaceError(f"Unexpected sidecar target for {image_path}.")
        if not content:
            raise WorkspaceError(f"Caption content is empty for {image_path}.")
        if output_path.casefold() in seen:
            raise WorkspaceError(f"Duplicate sidecar target: {output_path}")
        seen.add(output_path.casefold())
        normalized.append({"image_path": image_path, "path": output_path, "content": content})
    return {"session": session, "batch": active, "files": normalized}


def finish_session(session_id: str, chat_id: str, allow_partial: bool = False) -> dict[str, Any]:
    session = _session_for_chat(session_id, chat_id)
    if session["completion_rule"] == "matching_sidecar":
        rescan_session(session_id, chat_id)
        session = _session_row(session_id)
    counts = session_counts(session_id)
    if counts["unresolved"] and not allow_partial:
        unresolved = [item["path"] for item in _raw_items(session_id) if item["status"] in UNRESOLVED_STATUSES]
        db.add_log(session["workspace_id"], chat_id, "warning", "image_session_verification_failed", {"session_id": session_id, "counts": counts, "unresolved": unresolved[:200]})
        return {
            "ok": False,
            "kind": "image_session_verification",
            "session_id": session_id,
            "counts": counts,
            "unresolved": unresolved[:200],
            "truncated": len(unresolved) > 200,
            "error": f"Image folder is incomplete: {counts['unresolved']} unresolved of {counts['total']} total.",
        }
    status = "partial" if counts["unresolved"] else "completed"
    stamp = db.now_iso()
    with db.connect() as conn:
        conn.execute(
            "update image_sessions set status = ?, active = 0, completed_at = ?, updated_at = ? where id = ?",
            (status, stamp, stamp, session_id),
        )
    write_manifests(session_id)
    db.add_log(session["workspace_id"], chat_id, "info", "image_session_finished", {"session_id": session_id, "status": status, "counts": counts})
    return {"ok": True, "kind": "image_session_finished", "session_id": session_id, "status": status, "counts": counts}


def unresolved_process_all(chat_id: str) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "select * from image_sessions where chat_id = ? and active = 1 and process_all = 1 and status in ('active', 'partial')",
            (chat_id,),
        ).fetchall()
    result = []
    for row in rows:
        session = {**dict(row), "active": bool(row["active"]), "process_all": bool(row["process_all"])}
        counts = session_counts(session["id"])
        if counts["unresolved"]:
            result.append({"id": session["id"], "folder_path": session["folder_path"], "counts": counts})
    return result


def expected_sidecar_path(session_id: str, item_id: str, chat_id: str | None = None) -> tuple[dict[str, Any], str]:
    session = _session_for_chat(session_id, chat_id)
    if session["completion_rule"] != "matching_sidecar":
        raise WorkspaceError("This image session does not use matching sidecars.")
    with db.connect() as conn:
        row = conn.execute("select * from image_session_items where id = ? and session_id = ?", (item_id, session_id)).fetchone()
    if row is None:
        raise WorkspaceError("Image item not found.")
    item = dict(row)
    return item, _sidecar_path(item["path"], session["sidecar_extension"])


def update_manual_status(session_id: str, item_id: str, status: str, summary: str, chat_id: str) -> dict[str, Any]:
    session = _session_for_chat(session_id, chat_id)
    normalized = status.strip().lower()
    if normalized not in {"pending", "complete", "skipped", "error"}:
        raise WorkspaceError("Manual status must be pending, complete, skipped, or error.")
    with db.connect() as conn:
        row = conn.execute("select id from image_session_items where id = ? and session_id = ?", (item_id, session_id)).fetchone()
        if row is None:
            raise WorkspaceError("Image item not found.")
        conn.execute(
            "update image_session_items set status = ?, summary = ?, error = ?, updated_at = ? where id = ?",
            (normalized, summary[:2_000], summary[:2_000] if normalized == "error" else "", db.now_iso(), item_id),
        )
        conn.execute("update image_sessions set updated_at = ? where id = ?", (db.now_iso(), session_id))
    write_manifests(session_id)
    return session_detail(session_id, chat_id, page_size=1)


def delete_session(session_id: str, chat_id: str) -> dict[str, Any]:
    session = _session_for_chat(session_id, chat_id)
    settings = _settings_for_session(session)
    artifact = _artifact_root(settings, session_id, create=False)
    with db.connect() as conn:
        conn.execute("delete from image_batches where session_id = ?", (session_id,))
        conn.execute("delete from image_session_items where session_id = ?", (session_id,))
        conn.execute("delete from image_sessions where id = ?", (session_id,))
    if artifact.exists():
        shutil.rmtree(artifact)
    db.add_log(session["workspace_id"], chat_id, "info", "image_session_deleted", {"session_id": session_id, "folder_path": session["folder_path"]})
    return {"ok": True, "deleted": session_id}


def cleanup_chat_artifacts(chat_id: str) -> None:
    try:
        sessions = list_sessions(chat_id)
    except WorkspaceError:
        return
    for session in sessions:
        settings = _settings_for_session(session)
        artifact = _artifact_root(settings, session["id"], create=False)
        if artifact.exists():
            shutil.rmtree(artifact)
