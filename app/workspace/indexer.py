from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile
from typing import Any

import fitz
from PIL import Image, UnidentifiedImageError
from rapidfuzz import fuzz

from .. import db
from .sandbox import WorkspaceSandbox, WorkspaceError


TEXT_EXTENSIONS = {
    "", ".txt", ".md", ".markdown", ".py", ".js", ".ts", ".tsx", ".jsx", ".json",
    ".yaml", ".yml", ".css", ".scss", ".csv", ".xml", ".toml", ".ini",
    ".bat", ".ps1", ".sh", ".sql", ".log", ".srt", ".vtt",
}
HTML_EXTENSIONS = {".html", ".htm"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff"}
PDF_EXTENSIONS = {".pdf"}
DOCUMENT_EXTENSIONS = {".doc", ".docx", ".odt", ".rtf"}
SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".agent_backups",
    ".agent_context_uploads",
    ".agent_write_sessions",
    ".agent_runs",
    ".agent_downloads",
    ".test-tmp",
}
MAX_INDEX_EXCERPT_CHARS = 12_000


@dataclass
class FileInfo:
    path: str
    name: str
    extension: str
    size: int
    kind: str


def classify(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return "image"
    if suffix in PDF_EXTENSIONS:
        return "pdf"
    if suffix in DOCUMENT_EXTENSIONS:
        return "document"
    if suffix in HTML_EXTENSIONS:
        return "html"
    if suffix in TEXT_EXTENSIONS:
        return "text"
    return "binary"


def iter_workspace_files(sandbox: WorkspaceSandbox, limit: int = 5000) -> list[Path]:
    files: list[Path] = []
    for item in sandbox.root.rglob("*"):
        if len(files) >= limit:
            break
        if any(part in SKIP_DIRS for part in item.relative_to(sandbox.root).parts):
            continue
        if item.is_file():
            files.append(item)
    return files


def file_info(sandbox: WorkspaceSandbox, path: Path) -> FileInfo:
    stat = path.stat()
    rel = str(path.relative_to(sandbox.root)).replace("\\", "/")
    return FileInfo(
        path=rel,
        name=path.name,
        extension=path.suffix.lower(),
        size=stat.st_size,
        kind=classify(path),
    )


def build_tree(sandbox: WorkspaceSandbox, path: str = "", max_depth: int = 5) -> list[dict[str, Any]]:
    root = sandbox.resolve(path or ".", must_exist=True)
    if not root.is_dir():
        raise WorkspaceError("Tree path is not a directory.")

    def node(item: Path, depth: int) -> dict[str, Any]:
        rel = str(item.relative_to(sandbox.root)).replace("\\", "/")
        stat = item.stat()
        data: dict[str, Any] = {
            "name": item.name,
            "path": rel,
            "type": "directory" if item.is_dir() else "file",
            "modified_at": stat.st_mtime,
        }
        if item.is_file():
            data["size"] = stat.st_size
            data["kind"] = classify(item)
            return data
        if depth >= max_depth:
            data["children"] = []
            data["truncated"] = True
            return data
        children = []
        for child in sorted(item.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if child.name in SKIP_DIRS:
                continue
            children.append(node(child, depth + 1))
        data["children"] = children
        return data

    return [node(child, 0) for child in sorted(root.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())) if child.name not in SKIP_DIRS]


def read_text_file(path: Path, max_bytes: int = 300_000) -> tuple[str, bool]:
    raw = path.read_bytes()
    truncated = len(raw) > max_bytes
    raw = raw[:max_bytes]
    if b"\x00" in raw:
        raise WorkspaceError("File appears to be binary.")
    for encoding in ("utf-8", "utf-16", "cp1252"):
        try:
            return raw.decode(encoding), truncated
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), truncated


def read_pdf_text(path: Path, max_pages: int = 25, max_chars: int = 200_000) -> tuple[str, bool]:
    chunks: list[str] = []
    truncated = False
    with fitz.open(path) as doc:
        for page_index, page in enumerate(doc):
            if page_index >= max_pages:
                truncated = True
                break
            chunks.append(f"\n\n--- Page {page_index + 1} ---\n")
            chunks.append(page.get_text("text"))
            if sum(len(chunk) for chunk in chunks) >= max_chars:
                truncated = True
                break
    if not truncated:
        table_text = extract_pdf_tables(path, max_pages=max_pages, max_chars=max_chars - sum(len(chunk) for chunk in chunks))
        if table_text:
            chunks.append("\n\n--- Tables ---\n")
            chunks.append(table_text)
    text = "".join(chunks)[:max_chars]
    return text, truncated


def extract_pdf_tables(path: Path, max_pages: int, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    try:
        import pdfplumber
    except ImportError:
        return ""
    chunks: list[str] = []
    used = 0
    try:
        with pdfplumber.open(path) as pdf:
            for page_index, page in enumerate(pdf.pages[:max_pages]):
                tables = page.extract_tables() or []
                for table_index, table in enumerate(tables, start=1):
                    markdown = markdown_table(table)
                    if not markdown:
                        continue
                    chunk = f"\nPage {page_index + 1}, table {table_index}:\n{markdown}\n"
                    if used + len(chunk) > max_chars:
                        return "".join(chunks)
                    chunks.append(chunk)
                    used += len(chunk)
    except Exception:
        return ""
    return "".join(chunks).strip()


def markdown_table(rows: list[list[Any]] | None) -> str:
    cleaned = [
        [compact_cell(cell) for cell in row]
        for row in (rows or [])
        if row and any(compact_cell(cell) for cell in row)
    ]
    if not cleaned:
        return ""
    width = max(len(row) for row in cleaned)
    normalized = [row + [""] * (width - len(row)) for row in cleaned]
    header = normalized[0]
    body = normalized[1:]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in range(width)) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in body)
    return "\n".join(lines)


def compact_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return " ".join(text.replace("|", "\\|").split())


def read_document_text(path: Path, max_chars: int = 200_000) -> tuple[str, bool]:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return read_docx_text(path, max_chars=max_chars)
    if suffix == ".odt":
        return read_odt_text(path, max_chars=max_chars)
    if suffix == ".rtf":
        return read_rtf_text(path, max_chars=max_chars)
    if suffix == ".doc":
        message = (
            "Legacy .doc file detected. This app supports direct text extraction from .docx, .odt, "
            "and .rtf. For old binary .doc files, convert to .docx or PDF locally for best results."
        )
        return message, False
    raise WorkspaceError(f"Unsupported document extension: {suffix}")


def limit_text(text: str, max_chars: int) -> tuple[str, bool]:
    truncated = len(text) > max_chars
    return text[:max_chars], truncated


def read_docx_text(path: Path, max_chars: int) -> tuple[str, bool]:
    try:
        from docx import Document
    except ImportError as exc:
        raise WorkspaceError("DOCX support needs python-docx installed.") from exc
    try:
        document = Document(path)
    except (BadZipFile, Exception) as exc:
        raise WorkspaceError(f"DOCX extraction failed: {exc}") from exc
    chunks: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style = (paragraph.style.name or "").lower() if paragraph.style else ""
        if style.startswith("heading"):
            chunks.append(f"\n## {text}\n")
        else:
            chunks.append(text)
    for table_index, table in enumerate(document.tables, start=1):
        rows = [[cell.text for cell in row.cells] for row in table.rows]
        markdown = markdown_table(rows)
        if markdown:
            chunks.append(f"\n\nTable {table_index}:\n{markdown}")
    return limit_text("\n".join(chunks).strip(), max_chars)


def read_odt_text(path: Path, max_chars: int) -> tuple[str, bool]:
    try:
        from odf.opendocument import load
        from odf import table as odf_table
        from odf import text as odf_text
        from odf.teletype import extractText
    except ImportError as exc:
        raise WorkspaceError("ODT support needs odfpy installed.") from exc
    try:
        document = load(str(path))
    except Exception as exc:
        raise WorkspaceError(f"ODT extraction failed: {exc}") from exc
    chunks: list[str] = []
    for paragraph in document.getElementsByType(odf_text.P):
        text = extractText(paragraph).strip()
        if text:
            chunks.append(text)
    for table_index, table in enumerate(document.getElementsByType(odf_table.Table), start=1):
        rows: list[list[str]] = []
        for row in table.getElementsByType(odf_table.TableRow):
            cells = [extractText(cell).strip() for cell in row.getElementsByType(odf_table.TableCell)]
            if any(cells):
                rows.append(cells)
        markdown = markdown_table(rows)
        if markdown:
            chunks.append(f"\n\nTable {table_index}:\n{markdown}")
    return limit_text("\n".join(chunks).strip(), max_chars)


def read_rtf_text(path: Path, max_chars: int) -> tuple[str, bool]:
    try:
        from striprtf.striprtf import rtf_to_text
    except ImportError as exc:
        raise WorkspaceError("RTF support needs striprtf installed.") from exc
    raw = path.read_text(encoding="utf-8", errors="replace")
    return limit_text(rtf_to_text(raw).strip(), max_chars)


def rebuild_workspace_index(sandbox: WorkspaceSandbox, max_files: int = 5000) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    skipped = 0
    indexed_at = datetime.now(timezone.utc).isoformat()
    for path in iter_workspace_files(sandbox, limit=max_files):
        try:
            info = file_info(sandbox, path)
            stat = path.stat()
            summary, excerpt = summarize_file(path, info)
            rows.append(
                {
                    "path": info.path,
                    "name": info.name,
                    "extension": info.extension,
                    "kind": info.kind,
                    "size": info.size,
                    "mtime": stat.st_mtime,
                    "indexed_at": indexed_at,
                    "summary": summary,
                    "text_excerpt": excerpt,
                }
            )
        except Exception:
            skipped += 1
    meta = {
        "root": str(sandbox.root),
        "indexed_at": indexed_at,
        "file_count": len(rows),
        "skipped": skipped,
    }
    db.replace_workspace_index(rows, meta)
    return workspace_summary_from_rows(str(sandbox.root), rows, meta)


def summarize_file(path: Path, info: FileInfo) -> tuple[str, str]:
    if info.kind in {"text", "html"}:
        try:
            text, truncated = read_text_file(path, max_bytes=160_000)
            excerpt = text[:MAX_INDEX_EXCERPT_CHARS]
            lead = first_useful_text(excerpt)
            suffix = " Truncated for index." if truncated else ""
            label = "HTML file" if info.kind == "html" else "Text file"
            return f"{label}, {info.size} bytes. {lead}{suffix}".strip(), excerpt
        except Exception as exc:
            label = "HTML file" if info.kind == "html" else "Text file"
            return f"{label}, {info.size} bytes. Index read failed: {exc}", ""
    if info.kind == "pdf":
        try:
            text, truncated = read_pdf_text(path, max_pages=5, max_chars=MAX_INDEX_EXCERPT_CHARS)
            lead = first_useful_text(text)
            suffix = " PDF text truncated for index." if truncated else ""
            return f"PDF document, {info.size} bytes. {lead}{suffix}".strip(), text
        except Exception as exc:
            return f"PDF document, {info.size} bytes. Text extraction failed: {exc}", ""
    if info.kind == "document":
        try:
            text, truncated = read_document_text(path, max_chars=MAX_INDEX_EXCERPT_CHARS)
            lead = first_useful_text(text)
            suffix = " Document text truncated for index." if truncated else ""
            return f"Document file, {info.size} bytes. {lead}{suffix}".strip(), text
        except Exception as exc:
            return f"Document file, {info.size} bytes. Text extraction failed: {exc}", ""
    if info.kind == "image":
        try:
            with Image.open(path) as image:
                width, height = image.size
            return f"Image file, {width}x{height}px, {info.size} bytes.", ""
        except (OSError, UnidentifiedImageError):
            return f"Image file, {info.size} bytes.", ""
    return f"Binary file, {info.size} bytes.", ""


def first_useful_text(text: str, limit: int = 420) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    compact = " ".join(lines)
    if not compact:
        return ""
    if len(compact) > limit:
        compact = compact[:limit].rsplit(" ", 1)[0] + "..."
    return f"Starts with: {compact}"


def workspace_index_rows_for(sandbox: WorkspaceSandbox) -> list[dict[str, Any]]:
    meta = db.workspace_index_meta()
    if meta.get("root") != str(sandbox.root):
        return []
    return db.list_workspace_index()


def workspace_index_stats(sandbox: WorkspaceSandbox) -> dict[str, Any]:
    rows = workspace_index_rows_for(sandbox)
    meta = db.workspace_index_meta()
    if meta.get("root") != str(sandbox.root):
        meta = {}
    return {
        "root": str(sandbox.root),
        "indexed": bool(rows),
        "indexed_at": meta.get("indexed_at"),
        "file_count": len(rows),
        "skipped": meta.get("skipped", 0),
    }


def workspace_summary(sandbox: WorkspaceSandbox) -> dict[str, Any]:
    rows = workspace_index_rows_for(sandbox)
    meta = db.workspace_index_meta()
    if not rows:
        return rebuild_workspace_index(sandbox)
    return workspace_summary_from_rows(str(sandbox.root), rows, meta)


def workspace_summary_from_rows(
    root: str,
    rows: list[dict[str, Any]],
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    meta = meta or {}
    by_kind = Counter(str(row["kind"]) for row in rows)
    by_extension = Counter(str(row["extension"] or "[none]") for row in rows)
    total_bytes = sum(int(row["size"]) for row in rows)
    recent = sorted(rows, key=lambda row: float(row.get("mtime") or 0), reverse=True)[:8]
    largest = sorted(rows, key=lambda row: int(row.get("size") or 0), reverse=True)[:8]
    summary_lines = [
        f"Workspace root: {root}",
        f"Indexed files: {len(rows)} ({format_bytes(total_bytes)} total)",
        "File kinds: " + ", ".join(f"{key}: {count}" for key, count in sorted(by_kind.items())) if rows else "File kinds: none",
    ]
    if by_extension:
        top_ext = ", ".join(f"{ext}: {count}" for ext, count in by_extension.most_common(8))
        summary_lines.append(f"Common extensions: {top_ext}")
    if recent:
        summary_lines.append("Recent files: " + ", ".join(row["path"] for row in recent[:5]))
    return {
        "root": root,
        "indexed": bool(rows),
        "indexed_at": meta.get("indexed_at"),
        "file_count": len(rows),
        "skipped": meta.get("skipped", 0),
        "total_bytes": total_bytes,
        "by_kind": dict(sorted(by_kind.items())),
        "by_extension": dict(by_extension.most_common(20)),
        "recent_files": compact_file_rows(recent),
        "largest_files": compact_file_rows(largest),
        "summary_text": "\n".join(summary_lines),
    }


def compact_file_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "path": row["path"],
            "kind": row["kind"],
            "size": int(row["size"]),
            "summary": row.get("summary", ""),
        }
        for row in rows
    ]


def format_bytes(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB"):
        if amount < 1024 or unit == "GB":
            return f"{amount:.1f} {unit}" if unit != "B" else f"{int(amount)} B"
        amount /= 1024
    return f"{int(value)} B"


def search_index_rows(rows: list[dict[str, Any]], query: str, max_results: int = 30) -> list[dict[str, Any]]:
    query_norm = query.strip().lower()
    if not query_norm:
        return []
    results: list[dict[str, Any]] = []
    for row in rows:
        path = str(row["path"])
        name = str(row["name"])
        summary = str(row.get("summary") or "")
        excerpt_text = str(row.get("text_excerpt") or "")
        haystack = f"{path} {name} {summary}".lower()
        score = max(
            fuzz.partial_ratio(query_norm, haystack),
            fuzz.token_set_ratio(query_norm, haystack),
        )
        excerpt = ""
        excerpt_lower = excerpt_text.lower()
        if query_norm in excerpt_lower:
            score = max(score, 98)
            index = excerpt_lower.find(query_norm)
            excerpt = excerpt_text[max(0, index - 120): index + len(query_norm) + 220]
        elif excerpt_text:
            score = max(score, fuzz.partial_ratio(query_norm, excerpt_lower[:MAX_INDEX_EXCERPT_CHARS]) * 0.82)
        if score >= 45:
            results.append(
                {
                    "path": path,
                    "name": name,
                    "kind": row["kind"],
                    "size": int(row["size"]),
                    "score": round(float(score), 1),
                    "excerpt": excerpt.strip() or summary,
                }
            )
    return sorted(results, key=lambda item: item["score"], reverse=True)[:max_results]


def search_workspace(
    sandbox: WorkspaceSandbox,
    query: str,
    max_results: int = 30,
    max_file_bytes: int = 160_000,
) -> list[dict[str, Any]]:
    query_norm = query.strip().lower()
    if not query_norm:
        return []
    indexed_rows = workspace_index_rows_for(sandbox)
    if indexed_rows:
        return search_index_rows(indexed_rows, query_norm, max_results=max_results)
    results: list[dict[str, Any]] = []
    for path in iter_workspace_files(sandbox):
        info = file_info(sandbox, path)
        haystack = f"{info.path} {info.name}".lower()
        score = max(
            fuzz.partial_ratio(query_norm, haystack),
            fuzz.token_set_ratio(query_norm, haystack),
        )
        excerpt = ""
        if info.kind in {"text", "html"} and score < 95:
            try:
                text, _ = read_text_file(path, max_file_bytes)
                text_lower = text.lower()
                if query_norm in text_lower:
                    score = max(score, 98)
                    index = text_lower.find(query_norm)
                    excerpt = text[max(0, index - 120): index + len(query_norm) + 220]
                else:
                    score = max(score, fuzz.partial_ratio(query_norm, text_lower[:12000]) * 0.85)
            except Exception:
                pass
        if info.kind == "pdf" and score < 92:
            try:
                text, _ = read_pdf_text(path, max_pages=5, max_chars=20000)
                text_lower = text.lower()
                if query_norm in text_lower:
                    score = max(score, 96)
                    index = text_lower.find(query_norm)
                    excerpt = text[max(0, index - 120): index + len(query_norm) + 220]
            except Exception:
                pass
        if info.kind == "document" and score < 92:
            try:
                text, _ = read_document_text(path, max_chars=20000)
                text_lower = text.lower()
                if query_norm in text_lower:
                    score = max(score, 96)
                    index = text_lower.find(query_norm)
                    excerpt = text[max(0, index - 120): index + len(query_norm) + 220]
                else:
                    score = max(score, fuzz.partial_ratio(query_norm, text_lower[:12000]) * 0.85)
            except Exception:
                pass
        if score >= 45:
            results.append(
                {
                    "path": info.path,
                    "name": info.name,
                    "kind": info.kind,
                    "size": info.size,
                    "score": round(float(score), 1),
                    "excerpt": excerpt.strip(),
                }
            )
    return sorted(results, key=lambda item: item["score"], reverse=True)[:max_results]
