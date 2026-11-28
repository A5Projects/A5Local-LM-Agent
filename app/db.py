from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DATA_DIR, DEFAULT_WORKSPACE, ensure_app_dirs, load_settings, save_settings


DB_PATH = DATA_DIR / "agent.db"


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        try:
            return bool(super().__exit__(exc_type, exc_value, traceback))
        finally:
            self.close()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect() -> sqlite3.Connection:
    ensure_app_dirs()
    conn = sqlite3.connect(DB_PATH, factory=ClosingConnection)
    conn.row_factory = sqlite3.Row
    return conn


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    for key in ("metadata", "payload"):
        if key in data and isinstance(data[key], str) and data[key]:
            try:
                data[key] = json.loads(data[key])
            except json.JSONDecodeError:
                pass
    return data


def column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"pragma table_info({table})").fetchall()}


def init_db() -> None:
    ensure_app_dirs()
    with connect() as conn:
        conn.executescript(
            """
            create table if not exists app_state (
                key text primary key,
                value text not null
            );

            create table if not exists workspaces (
                id text primary key,
                name text not null,
                root_path text not null unique,
                created_at text not null,
                updated_at text not null,
                last_opened_at text not null
            );

            create table if not exists chats (
                id text primary key,
                workspace_id text,
                title text not null,
                created_at text not null,
                updated_at text not null,
                foreign key(workspace_id) references workspaces(id) on delete cascade
            );

            create table if not exists messages (
                id text primary key,
                chat_id text not null,
                role text not null,
                content text not null,
                metadata text not null default '{}',
                created_at text not null,
                foreign key(chat_id) references chats(id) on delete cascade
            );

            create table if not exists agent_file_provenance (
                workspace_root text not null,
                path text not null,
                fingerprint text not null,
                created_at text not null,
                updated_at text not null,
                primary key (workspace_root, path)
            );

            create table if not exists chat_context (
                chat_id text primary key,
                summary text not null default '',
                checkpoint text not null default '{}',
                rollover_count integer not null default 0,
                updated_at text not null,
                foreign key(chat_id) references chats(id) on delete cascade
            );

            create table if not exists pending_actions (
                id text primary key,
                workspace_id text,
                chat_id text not null,
                action_type text not null,
                payload text not null,
                status text not null,
                created_at text not null,
                resolved_at text,
                foreign key(workspace_id) references workspaces(id) on delete cascade,
                foreign key(chat_id) references chats(id) on delete cascade
            );

            create table if not exists workspace_files (
                workspace_id text not null,
                path text not null,
                name text not null,
                extension text not null,
                kind text not null,
                size integer not null,
                mtime real not null,
                indexed_at text not null,
                summary text not null default '',
                text_excerpt text not null default '',
                primary key(workspace_id, path),
                foreign key(workspace_id) references workspaces(id) on delete cascade
            );

            create table if not exists workspace_index_meta (
                workspace_id text not null,
                key text not null,
                value text not null,
                primary key(workspace_id, key),
                foreign key(workspace_id) references workspaces(id) on delete cascade
            );

            create table if not exists operation_logs (
                id text primary key,
                workspace_id text,
                chat_id text,
                level text not null,
                event text not null,
                detail text not null default '{}',
                created_at text not null,
                foreign key(workspace_id) references workspaces(id) on delete cascade,
                foreign key(chat_id) references chats(id) on delete set null
            );

            create table if not exists extra_system_prompts (
                id text primary key,
                name text not null,
                content text not null,
                behavior text not null,
                created_at text not null,
                updated_at text not null
            );

            create table if not exists browser_bookmarks (
                id text primary key,
                name text not null,
                url text not null,
                created_at text not null,
                updated_at text not null
            );

            create table if not exists file_backups (
                id text primary key,
                workspace_id text not null,
                chat_id text,
                action_id text,
                operation text not null,
                original_path text not null,
                backup_path text not null,
                original_kind text not null default 'file',
                created_at text not null,
                restored_at text,
                foreign key(workspace_id) references workspaces(id) on delete cascade
            );

            create table if not exists image_sessions (
                id text primary key,
                workspace_id text not null,
                chat_id text not null,
                folder_path text not null,
                handling text not null,
                completion_rule text not null,
                sidecar_extension text not null default '',
                process_all integer not null default 1,
                status text not null,
                active integer not null default 1,
                batch_size integer not null,
                contact_sheet_size integer not null,
                model_image_edge integer not null,
                high_detail_edge integer not null,
                total_count integer not null default 0,
                created_at text not null,
                updated_at text not null,
                completed_at text,
                foreign key(workspace_id) references workspaces(id) on delete cascade,
                foreign key(chat_id) references chats(id) on delete cascade
            );

            create table if not exists image_session_items (
                id text primary key,
                session_id text not null,
                ordinal integer not null,
                path text not null,
                name text not null,
                extension text not null,
                size integer not null,
                mtime real not null,
                width integer not null default 0,
                height integer not null default 0,
                image_mode text not null default '',
                frames integer not null default 1,
                has_alpha integer not null default 0,
                status text not null,
                output_path text not null default '',
                summary text not null default '',
                error text not null default '',
                created_at text not null,
                updated_at text not null,
                unique(session_id, path),
                foreign key(session_id) references image_sessions(id) on delete cascade
            );

            create table if not exists image_batches (
                id text primary key,
                session_id text not null,
                batch_number integer not null,
                status text not null,
                detail text not null,
                item_paths text not null,
                summary text not null default '',
                created_at text not null,
                completed_at text,
                foreign key(session_id) references image_sessions(id) on delete cascade
            );

            create index if not exists image_sessions_chat_idx on image_sessions(chat_id, active, updated_at);
            create index if not exists image_items_session_idx on image_session_items(session_id, ordinal);
            create index if not exists image_items_status_idx on image_session_items(session_id, status, ordinal);
            create index if not exists image_batches_session_idx on image_batches(session_id, batch_number);
            """
        )

        migrate_index_tables(conn)
        if "workspace_id" not in column_names(conn, "chats"):
            conn.execute("alter table chats add column workspace_id text")
        if "favorite" not in column_names(conn, "chats"):
            conn.execute("alter table chats add column favorite integer not null default 0")
        if "workspace_id" not in column_names(conn, "pending_actions"):
            conn.execute("alter table pending_actions add column workspace_id text")

        migrate_default_workspace(conn)


def migrate_index_tables(conn: sqlite3.Connection) -> None:
    file_cols = column_names(conn, "workspace_files")
    meta_cols = column_names(conn, "workspace_index_meta")
    file_pk = [row["name"] for row in sorted(conn.execute("pragma table_info(workspace_files)").fetchall(), key=lambda row: row["pk"]) if row["pk"]]
    meta_pk = [row["name"] for row in sorted(conn.execute("pragma table_info(workspace_index_meta)").fetchall(), key=lambda row: row["pk"]) if row["pk"]]
    if "workspace_id" not in file_cols or file_pk != ["workspace_id", "path"]:
        conn.execute("drop table if exists workspace_files")
        conn.execute(
            """
            create table workspace_files (
                workspace_id text not null,
                path text not null,
                name text not null,
                extension text not null,
                kind text not null,
                size integer not null,
                mtime real not null,
                indexed_at text not null,
                summary text not null default '',
                text_excerpt text not null default '',
                primary key(workspace_id, path),
                foreign key(workspace_id) references workspaces(id) on delete cascade
            )
            """
        )
    if "workspace_id" not in meta_cols or meta_pk != ["workspace_id", "key"]:
        conn.execute("drop table if exists workspace_index_meta")
        conn.execute(
            """
            create table workspace_index_meta (
                workspace_id text not null,
                key text not null,
                value text not null,
                primary key(workspace_id, key),
                foreign key(workspace_id) references workspaces(id) on delete cascade
            )
            """
        )


def migrate_default_workspace(conn: sqlite3.Connection) -> None:
    settings = load_settings()
    root = str(Path(settings.workspace_root or DEFAULT_WORKSPACE).expanduser().resolve(strict=False))
    existing = conn.execute("select * from workspaces where root_path = ?", (root,)).fetchone()
    if existing:
        workspace_id = existing["id"]
    else:
        workspace_id = str(uuid.uuid4())
        stamp = now_iso()
        conn.execute(
            """
            insert into workspaces (id, name, root_path, created_at, updated_at, last_opened_at)
            values (?, ?, ?, ?, ?, ?)
            """,
            (workspace_id, Path(root).name or "Workspace", root, stamp, stamp, stamp),
        )
    active_id = get_state_raw(conn, "active_workspace_id")
    active_row = conn.execute("select * from workspaces where id = ?", (active_id,)).fetchone() if active_id else None
    if not active_row or active_row["root_path"] != root:
        set_state_raw(conn, "active_workspace_id", workspace_id)
    conn.execute("update chats set workspace_id = ? where workspace_id is null", (workspace_id,))
    conn.execute("update pending_actions set workspace_id = ? where workspace_id is null", (workspace_id,))
    conn.execute("update workspace_files set workspace_id = ? where workspace_id is null", (workspace_id,))
    conn.execute("update workspace_index_meta set workspace_id = ? where workspace_id is null", (workspace_id,))


def get_state_raw(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("select value from app_state where key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_state_raw(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "insert into app_state (key, value) values (?, ?) on conflict(key) do update set value = excluded.value",
        (key, value),
    )


def list_workspaces() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("select * from workspaces order by last_opened_at desc").fetchall()
        active = get_state_raw(conn, "active_workspace_id")
    items = [dict(row) for row in rows]
    for item in items:
        item["active"] = item["id"] == active
    return items


def get_workspace(workspace_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        return row_to_dict(conn.execute("select * from workspaces where id = ?", (workspace_id,)).fetchone())


def active_workspace() -> dict[str, Any]:
    with connect() as conn:
        active_id = get_state_raw(conn, "active_workspace_id")
        row = conn.execute("select * from workspaces where id = ?", (active_id,)).fetchone() if active_id else None
        if row is None:
            migrate_default_workspace(conn)
            active_id = get_state_raw(conn, "active_workspace_id")
            row = conn.execute("select * from workspaces where id = ?", (active_id,)).fetchone()
    if row is None:
        raise RuntimeError("No active workspace is configured.")
    return dict(row)


def create_workspace(root_path: str, name: str | None = None) -> dict[str, Any]:
    root = Path(root_path).expanduser().resolve(strict=False)
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve(strict=True)
    stamp = now_iso()
    workspace_id = str(uuid.uuid4())
    label = (name or root.name or "Workspace").strip()
    with connect() as conn:
        existing = conn.execute("select * from workspaces where root_path = ?", (str(root),)).fetchone()
        if existing:
            set_state_raw(conn, "active_workspace_id", existing["id"])
            conn.execute("update workspaces set last_opened_at = ?, updated_at = ? where id = ?", (stamp, stamp, existing["id"]))
            return dict(conn.execute("select * from workspaces where id = ?", (existing["id"],)).fetchone())
        conn.execute(
            """
            insert into workspaces (id, name, root_path, created_at, updated_at, last_opened_at)
            values (?, ?, ?, ?, ?, ?)
            """,
            (workspace_id, label[:80], str(root), stamp, stamp, stamp),
        )
        set_state_raw(conn, "active_workspace_id", workspace_id)
    return get_workspace(workspace_id) or {}


def update_workspace(workspace_id: str, name: str | None = None, root_path: str | None = None) -> dict[str, Any] | None:
    workspace = get_workspace(workspace_id)
    if not workspace:
        return None
    root = Path(root_path).expanduser().resolve(strict=False) if root_path else Path(workspace["root_path"])
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve(strict=True)
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            "update workspaces set name = ?, root_path = ?, updated_at = ? where id = ?",
            ((name or workspace["name"]).strip()[:80], str(root), stamp, workspace_id),
        )
    return get_workspace(workspace_id)


def activate_workspace(workspace_id: str) -> dict[str, Any] | None:
    workspace = get_workspace(workspace_id)
    if not workspace:
        return None
    stamp = now_iso()
    with connect() as conn:
        set_state_raw(conn, "active_workspace_id", workspace_id)
        conn.execute("update workspaces set last_opened_at = ?, updated_at = ? where id = ?", (stamp, stamp, workspace_id))
    settings = load_settings()
    settings.workspace_root = workspace["root_path"]
    save_settings(settings)
    return get_workspace(workspace_id)


def delete_workspace(workspace_id: str) -> bool:
    with connect() as conn:
        count = conn.execute("select count(*) as count from workspaces").fetchone()["count"]
        if count <= 1:
            return False
        active = get_state_raw(conn, "active_workspace_id")
        conn.execute("delete from workspaces where id = ?", (workspace_id,))
        if active == workspace_id:
            row = conn.execute("select id from workspaces order by last_opened_at desc limit 1").fetchone()
            if row:
                set_state_raw(conn, "active_workspace_id", row["id"])
                next_workspace = conn.execute("select * from workspaces where id = ?", (row["id"],)).fetchone()
                if next_workspace:
                    settings = load_settings()
                    settings.workspace_root = next_workspace["root_path"]
                    save_settings(settings)
    return True


def workspace_settings():
    from .config import AppSettings

    settings = load_settings()
    workspace = active_workspace()
    settings.workspace_root = workspace["root_path"]
    return settings


def workspace_settings_for_chat(chat_id: str):
    settings = load_settings()
    chat = get_chat(chat_id)
    workspace = get_workspace(chat["workspace_id"]) if chat else active_workspace()
    if workspace:
        settings.workspace_root = workspace["root_path"]
    return settings


def create_chat(title: str = "New chat", workspace_id: str | None = None) -> dict[str, Any]:
    workspace_id = workspace_id or active_workspace()["id"]
    chat_id = str(uuid.uuid4())
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            "insert into chats (id, workspace_id, title, created_at, updated_at) values (?, ?, ?, ?, ?)",
            (chat_id, workspace_id, title, stamp, stamp),
        )
    return {"id": chat_id, "workspace_id": workspace_id, "title": title, "created_at": stamp, "updated_at": stamp}


def list_chats(workspace_id: str | None = None) -> list[dict[str, Any]]:
    workspace_id = workspace_id or active_workspace()["id"]
    with connect() as conn:
        rows = conn.execute(
            "select * from chats where workspace_id = ? order by favorite desc, updated_at desc, id",
            (workspace_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_chat(chat_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        return row_to_dict(conn.execute("select * from chats where id = ?", (chat_id,)).fetchone())


def rename_chat(chat_id: str, title: str) -> None:
    with connect() as conn:
        conn.execute(
            "update chats set title = ?, updated_at = ? where id = ?",
            (title[:80] or "New chat", now_iso(), chat_id),
        )


def favorite_chat(chat_id: str, favorite: bool) -> None:
    with connect() as conn:
        conn.execute("update chats set favorite = ? where id = ?", (int(favorite), chat_id))


def delete_chat(chat_id: str) -> None:
    with connect() as conn:
        if conn.execute("select 1 from sqlite_master where name='skill_events'").fetchone():
            conn.execute("delete from skill_events where chat_id=?", (chat_id,))
        session_rows = conn.execute("select id from image_sessions where chat_id = ?", (chat_id,)).fetchall()
        session_ids = [row["id"] for row in session_rows]
        for session_id in session_ids:
            conn.execute("delete from image_batches where session_id = ?", (session_id,))
            conn.execute("delete from image_session_items where session_id = ?", (session_id,))
        conn.execute("delete from image_sessions where chat_id = ?", (chat_id,))
        conn.execute("delete from pending_actions where chat_id = ?", (chat_id,))
        conn.execute("delete from chat_context where chat_id = ?", (chat_id,))
        conn.execute("delete from messages where chat_id = ?", (chat_id,))
        conn.execute("delete from chats where id = ?", (chat_id,))


def get_chat_context(chat_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("select * from chat_context where chat_id = ?", (chat_id,)).fetchone()
    if row is None:
        return None
    item = dict(row)
    try:
        item["checkpoint"] = json.loads(item.get("checkpoint") or "{}")
    except json.JSONDecodeError:
        item["checkpoint"] = {}
    return item


def save_chat_context(
    chat_id: str,
    summary: str,
    checkpoint: dict[str, Any],
    rollover_count: int,
) -> dict[str, Any]:
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            """
            insert into chat_context (chat_id, summary, checkpoint, rollover_count, updated_at)
            values (?, ?, ?, ?, ?)
            on conflict(chat_id) do update set
                summary = excluded.summary,
                checkpoint = excluded.checkpoint,
                rollover_count = excluded.rollover_count,
                updated_at = excluded.updated_at
            """,
            (
                chat_id,
                str(summary or "")[-24_000:],
                json.dumps(checkpoint or {}, ensure_ascii=False),
                max(0, int(rollover_count)),
                stamp,
            ),
        )
    return get_chat_context(chat_id) or {}


def clear_chat_context(chat_id: str) -> None:
    with connect() as conn:
        conn.execute("delete from chat_context where chat_id = ?", (chat_id,))


def add_message(chat_id: str, role: str, content: str, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    message_id = str(uuid.uuid4())
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            """
            insert into messages (id, chat_id, role, content, metadata, created_at)
            values (?, ?, ?, ?, ?, ?)
            """,
            (message_id, chat_id, role, content, json.dumps(metadata or {}), stamp),
        )
        conn.execute("update chats set updated_at = ? where id = ?", (stamp, chat_id))
    return {"id": message_id, "chat_id": chat_id, "role": role, "content": content, "metadata": metadata or {}, "created_at": stamp}


def list_messages(chat_id: str, limit: int = 80) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            select * from messages
            where chat_id = ?
            order by created_at desc
            limit ?
            """,
            (chat_id, limit),
        ).fetchall()
    return [row_to_dict(row) for row in reversed(rows)]


def list_context_messages(chat_id: str) -> list[dict[str, Any]]:
    """Dialogue without bulky trace metadata; context budget, not a turn cap,
    decides how much to retain. rowid breaks timestamp ties deterministically."""
    with connect() as conn:
        rows = conn.execute(
            "select id, role, content, json_extract(metadata, '$.context_files') as context_files "
            "from messages where chat_id = ? order by created_at, rowid",
            (chat_id,),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["context_files"] = json.loads(item["context_files"] or "[]")
        result.append(item)
    return result


def get_message(message_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        return row_to_dict(conn.execute("select * from messages where id = ?", (message_id,)).fetchone())


def update_message(message_id: str, content: str) -> dict[str, Any] | None:
    stamp = now_iso()
    with connect() as conn:
        row = conn.execute("select chat_id from messages where id = ?", (message_id,)).fetchone()
        if row is None:
            return None
        conn.execute("update messages set content = ? where id = ?", (content, message_id))
        conn.execute("delete from chat_context where chat_id = ?", (row["chat_id"],))
        conn.execute("update chats set updated_at = ? where id = ?", (stamp, row["chat_id"]))
    return get_message(message_id)


def delete_message(message_id: str) -> bool:
    stamp = now_iso()
    with connect() as conn:
        row = conn.execute("select chat_id from messages where id = ?", (message_id,)).fetchone()
        if row is None:
            return False
        if conn.execute("select 1 from sqlite_master where name='skill_events'").fetchone():
            conn.execute("delete from skill_events where chat_id=? and message_id=?", (row["chat_id"], message_id))
        conn.execute("delete from messages where id = ?", (message_id,))
        conn.execute("delete from chat_context where chat_id = ?", (row["chat_id"],))
        conn.execute("update chats set updated_at = ? where id = ?", (stamp, row["chat_id"]))
    return True


def delete_messages_after(chat_id: str, message_id: str) -> dict[str, Any]:
    messages = list_messages(chat_id, limit=1_000_000)
    marker_index = next((index for index, item in enumerate(messages) if item["id"] == message_id), -1)
    if marker_index < 0:
        raise ValueError("Rerun prompt was not found.")
    removed = messages[marker_index + 1 :]
    removed_ids = [item["id"] for item in removed]
    pending_ids = {
        str(action_id)
        for item in removed
        for action_id in (item.get("metadata") or {}).get("pending_action_ids", [])
        if action_id
    }
    stamp = now_iso()
    with connect() as conn:
        if removed_ids:
            conn.executemany("delete from messages where id = ?", ((item_id,) for item_id in removed_ids))
        from .skills import rollback_attempt
        rollback_attempt(chat_id, message_id, conn)
        if conn.execute("select 1 from sqlite_master where name='skill_events'").fetchone():
            conn.executemany("delete from skill_events where chat_id=? and message_id=?", ((chat_id, item_id) for item_id in removed_ids))
        if pending_ids:
            conn.executemany(
                "update pending_actions set status = 'rejected', resolved_at = ? where id = ? and status = 'pending'",
                ((stamp, action_id) for action_id in pending_ids),
            )
        conn.execute("delete from chat_context where chat_id = ?", (chat_id,))
        conn.execute("update chats set updated_at = ? where id = ?", (stamp, chat_id))
    return {"removed_message_ids": removed_ids, "cancelled_pending_action_ids": sorted(pending_ids)}


def branch_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    copied = dict(metadata or {})
    copied.pop("pending_action_ids", None)
    copied.pop("run_checkpoint", None)
    copied.pop("continuation_of", None)
    return copied


def branch_chat(chat_id: str, message_id: str, edited_content: str | None = None) -> dict[str, Any]:
    source = get_chat(chat_id)
    marker = get_message(message_id)
    if not source or not marker or marker["chat_id"] != chat_id:
        raise ValueError("Branch source was not found.")
    messages = list_messages(chat_id, limit=1_000_000)
    marker_index = next((idx for idx, item in enumerate(messages) if item["id"] == message_id), -1)
    if marker_index < 0:
        raise ValueError("Branch message was not found.")
    new_chat = create_chat(f"{source['title']} branch", workspace_id=source["workspace_id"])
    branch_marker = None
    skill_message_map = {}
    for item in messages[: marker_index + 1]:
        content = edited_content if item["id"] == message_id and item["role"] == "user" and edited_content is not None else item["content"]
        copied = add_message(new_chat["id"], item["role"], content, branch_metadata(item.get("metadata")))
        skill_message_map[item["id"]] = copied["id"]
        if item["id"] == message_id:
            branch_marker = copied
    from .skills import copy_events
    copy_events(chat_id, new_chat["id"], skill_message_map, message_id)
    return {"chat": new_chat, "messages": list_messages(new_chat["id"]), "marker_message": branch_marker}


def prepare_rerun(chat_id: str, message_id: str, edited_content: str | None = None) -> dict[str, Any]:
    source = get_chat(chat_id)
    prompt = get_message(message_id)
    if not source or not prompt or prompt["chat_id"] != chat_id or prompt["role"] != "user":
        raise ValueError("Rerun prompt was not found.")
    messages = list_messages(chat_id, limit=1_000_000)
    latest_prompt = next((item for item in reversed(messages) if item["role"] == "user"), None)
    if latest_prompt and latest_prompt["id"] == message_id:
        if edited_content is not None:
            prompt = update_message(message_id, edited_content)
        removed = delete_messages_after(chat_id, message_id)
        return {
            "chat": get_chat(chat_id),
            "prompt": prompt or get_message(message_id),
            "branched": False,
            **removed,
        }

    branch = branch_chat(chat_id, message_id, edited_content=edited_content)
    return {
        "chat": branch["chat"],
        "prompt": branch["marker_message"],
        "messages": branch["messages"],
        "branched": True,
        "removed_message_ids": [],
        "cancelled_pending_action_ids": [],
    }


def clone_chat(chat_id: str) -> dict[str, Any]:
    source = get_chat(chat_id)
    if not source:
        raise ValueError("Clone source was not found.")
    messages = list_messages(chat_id, limit=1_000_000)
    new_chat = create_chat(f"{source['title']} copy"[:80], workspace_id=source["workspace_id"])
    skill_message_map = {}
    for item in messages:
        metadata = dict(item.get("metadata") or {})
        metadata.pop("run_checkpoint", None)
        metadata.pop("continuation_of", None)
        copied = add_message(new_chat["id"], item["role"], item["content"], metadata)
        skill_message_map[item["id"]] = copied["id"]
    from .skills import copy_events
    copy_events(chat_id, new_chat["id"], skill_message_map)
    context = get_chat_context(chat_id)
    if context:
        save_chat_context(
            new_chat["id"],
            str(context.get("summary") or ""),
            context.get("checkpoint") or {},
            int(context.get("rollover_count") or 0),
        )
    return {"chat": new_chat, "messages": list_messages(new_chat["id"], limit=1_000_000)}


def create_pending_action(chat_id: str, action_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    chat = get_chat(chat_id)
    workspace_id = chat["workspace_id"] if chat else active_workspace()["id"]
    action_id = str(uuid.uuid4())
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            """
            insert into pending_actions
            (id, workspace_id, chat_id, action_type, payload, status, created_at)
            values (?, ?, ?, ?, ?, 'pending', ?)
            """,
            (action_id, workspace_id, chat_id, action_type, json.dumps(payload), stamp),
        )
    return {"id": action_id, "workspace_id": workspace_id, "chat_id": chat_id, "action_type": action_type, "payload": payload, "status": "pending", "created_at": stamp, "resolved_at": None}


def list_pending_actions(chat_id: str | None = None, workspace_id: str | None = None) -> list[dict[str, Any]]:
    params: list[Any] = []
    query = "select * from pending_actions where status = 'pending'"
    if chat_id:
        query += " and chat_id = ?"
        params.append(chat_id)
    if workspace_id:
        query += " and workspace_id = ?"
        params.append(workspace_id)
    query += " order by created_at asc"
    with connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [row_to_dict(row) for row in rows]


def get_pending_action(action_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        return row_to_dict(conn.execute("select * from pending_actions where id = ?", (action_id,)).fetchone())


def resolve_pending_action(action_id: str, status: str) -> None:
    with connect() as conn:
        conn.execute("update pending_actions set status = ?, resolved_at = ? where id = ?", (status, now_iso(), action_id))


def replace_workspace_index(rows: list[dict[str, Any]], metadata: dict[str, Any], workspace_id: str | None = None) -> None:
    workspace_id = workspace_id or active_workspace()["id"]
    stamp = metadata.get("indexed_at") or now_iso()
    with connect() as conn:
        conn.execute("delete from workspace_files where workspace_id = ?", (workspace_id,))
        conn.execute("delete from workspace_index_meta where workspace_id = ?", (workspace_id,))
        conn.executemany(
            """
            insert into workspace_files
            (workspace_id, path, name, extension, kind, size, mtime, indexed_at, summary, text_excerpt)
            values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    workspace_id,
                    row["path"],
                    row["name"],
                    row["extension"],
                    row["kind"],
                    int(row["size"]),
                    float(row["mtime"]),
                    stamp,
                    row.get("summary", ""),
                    row.get("text_excerpt", ""),
                )
                for row in rows
            ],
        )
        for key, value in metadata.items():
            conn.execute(
                "insert into workspace_index_meta (workspace_id, key, value) values (?, ?, ?)",
                (workspace_id, key, json.dumps(value)),
            )


def list_workspace_index(limit: int = 5000, workspace_id: str | None = None) -> list[dict[str, Any]]:
    workspace_id = workspace_id or active_workspace()["id"]
    with connect() as conn:
        rows = conn.execute(
            "select * from workspace_files where workspace_id = ? order by path asc limit ?",
            (workspace_id, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def workspace_index_meta(workspace_id: str | None = None) -> dict[str, Any]:
    workspace_id = workspace_id or active_workspace()["id"]
    with connect() as conn:
        rows = conn.execute("select key, value from workspace_index_meta where workspace_id = ?", (workspace_id,)).fetchall()
    meta: dict[str, Any] = {}
    for row in rows:
        try:
            meta[row["key"]] = json.loads(row["value"])
        except json.JSONDecodeError:
            meta[row["key"]] = row["value"]
    return meta


def add_log(workspace_id: str | None, chat_id: str | None, level: str, event: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
    log_id = str(uuid.uuid4())
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            """
            insert into operation_logs (id, workspace_id, chat_id, level, event, detail, created_at)
            values (?, ?, ?, ?, ?, ?, ?)
            """,
            (log_id, workspace_id, chat_id, level, event, json.dumps(detail or {}), stamp),
        )
    return {"id": log_id, "workspace_id": workspace_id, "chat_id": chat_id, "level": level, "event": event, "detail": detail or {}, "created_at": stamp}


def list_browser_bookmarks() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("select * from browser_bookmarks order by name collate nocase, created_at").fetchall()
    return [dict(row) for row in rows]


def get_browser_bookmark(bookmark_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        return row_to_dict(conn.execute("select * from browser_bookmarks where id = ?", (bookmark_id,)).fetchone())


def create_browser_bookmark(name: str, url: str) -> dict[str, Any]:
    bookmark_id = str(uuid.uuid4())
    stamp = now_iso()
    label = name.strip()[:120] or url.strip()[:120] or "Bookmark"
    with connect() as conn:
        conn.execute(
            "insert into browser_bookmarks (id, name, url, created_at, updated_at) values (?, ?, ?, ?, ?)",
            (bookmark_id, label, url.strip(), stamp, stamp),
        )
    return get_browser_bookmark(bookmark_id) or {}


def delete_browser_bookmark(bookmark_id: str) -> bool:
    with connect() as conn:
        cursor = conn.execute("delete from browser_bookmarks where id = ?", (bookmark_id,))
    return cursor.rowcount > 0


def list_logs(workspace_id: str | None = None, chat_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    params: list[Any] = []
    query = "select * from operation_logs where 1=1"
    if workspace_id:
        query += " and workspace_id = ?"
        params.append(workspace_id)
    if chat_id:
        query += " and chat_id = ?"
        params.append(chat_id)
    query += " order by created_at desc limit ?"
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [row_to_dict(row) for row in rows]


def create_backup(workspace_id: str, chat_id: str | None, action_id: str | None, operation: str, original_path: str, backup_path: str, original_kind: str) -> dict[str, Any]:
    backup_id = str(uuid.uuid4())
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            """
            insert into file_backups
            (id, workspace_id, chat_id, action_id, operation, original_path, backup_path, original_kind, created_at)
            values (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (backup_id, workspace_id, chat_id, action_id, operation, original_path, backup_path, original_kind, stamp),
        )
    return {"id": backup_id, "workspace_id": workspace_id, "chat_id": chat_id, "action_id": action_id, "operation": operation, "original_path": original_path, "backup_path": backup_path, "original_kind": original_kind, "created_at": stamp, "restored_at": None}


def list_backups(workspace_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    workspace_id = workspace_id or active_workspace()["id"]
    with connect() as conn:
        rows = conn.execute(
            "select * from file_backups where workspace_id = ? order by created_at desc limit ?",
            (workspace_id, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def get_backup(backup_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        return row_to_dict(conn.execute("select * from file_backups where id = ?", (backup_id,)).fetchone())


def mark_backup_restored(backup_id: str) -> None:
    with connect() as conn:
        conn.execute("update file_backups set restored_at = ? where id = ?", (now_iso(), backup_id))
