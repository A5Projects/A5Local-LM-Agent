from __future__ import annotations

import asyncio
import base64
import hashlib
import difflib
from html.parser import HTMLParser
import io
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse
from zipfile import BadZipFile, ZipFile

import fitz
import httpx
from PIL import Image

from .. import db
from .. import image_sessions
from .. import file_provenance
from ..browser_agent import browser_manager, evaluate_url_policy
from ..config import APP_ROOT, AppSettings
from ..file_continuation import FileWriteStore, read_text_range, source_range_at_read_offsets, text_for_read_offsets
from ..lmstudio_client import LMStudioClient
from ..local_web_mcp import PAGE_TOOL, SEARCH_TOOL, local_mcp_request
from ..security import redact_tool_error, validate_search_adapter_endpoint
from ..workspace.indexer import (
    IMAGE_EXTENSIONS,
    build_tree,
    classify,
    rebuild_workspace_index,
    read_document_text,
    read_pdf_text,
    read_text_file,
    search_workspace,
    workspace_summary,
)
from ..workspace.sandbox import WorkspaceError, WorkspaceSandbox
from ..workspace_preview import workspace_preview_url


MAX_DIFF_CHARS = 80_000
FENCE_UNWRAP_EXTENSIONS = {
    ".bat",
    ".cmd",
    ".css",
    ".htm",
    ".html",
    ".js",
    ".json",
    ".jsx",
    ".mjs",
    ".ps1",
    ".py",
    ".ts",
    ".tsx",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
NON_EMPTY_WRITE_EXTENSIONS = FENCE_UNWRAP_EXTENSIONS - {".txt"}
IMAGE_TOOL_NAMES = {
    "sample_images",
    "prepare_image_folder",
    "inspect_image_contact_sheet",
    "open_next_image_batch",
    "complete_image_batch",
    "image_folder_status",
    "finish_image_folder",
}


def tool_schemas(settings: AppSettings | None = None) -> list[dict[str, Any]]:
    schemas = [
        {
            "type": "function",
            "function": {
                "name": "list_workspace",
                "description": "List files and folders inside the assigned workspace.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Workspace-relative folder path."},
                        "max_depth": {"type": "integer", "minimum": 1, "maximum": 8},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_files",
                "description": "Find workspace files by filename, path, description, or extracted text from text, PDF, and document files.",
                "parameters": {
                    "type": "object",
                    "required": ["query"],
                    "properties": {
                        "query": {"type": "string"},
                        "max_results": {"type": "integer", "minimum": 1, "maximum": 50},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a workspace file. Text, PDF, and document files return extracted text with best-effort table formatting. Image files return metadata and are automatically handed to the multimodal model for visual analysis.",
                "parameters": {
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string"},
                        "tail": {
                            "type": "boolean",
                            "description": "Return the end of the extracted text instead of the beginning. Use this to inspect file endings.",
                        },
                        "start_char": {"type": "integer", "minimum": 0},
                        "max_chars": {"type": "integer", "minimum": 1, "maximum": 300000},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sample_images",
                "description": "Pick count distinct random image paths from one workspace folder. Immediate files only, by supported image extension. No scripts, copies, sessions or pixel payloads. Read only the selected files if you need to see them.",
                "parameters": {"type": "object", "required": ["path", "count"], "properties": {
                    "path": {"type": "string"}, "count": {"type": "integer", "minimum": 1, "maximum": 100}}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "prepare_image_folder",
                "description": "Prepare a flat workspace image folder for a folder-wide task. Subdirectories are always ignored. Auto mode keeps 20 or fewer images on the ordinary direct path and creates a managed session above that threshold. For captioning, use completion_rule='matching_sidecar' and sidecar_extension='.txt'; otherwise use explicit_status.",
                "parameters": {
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string", "description": "Workspace-relative directory."},
                        "handling": {"type": "string", "enum": ["auto", "direct", "managed"]},
                        "completion_rule": {"type": "string", "enum": ["matching_sidecar", "explicit_status"]},
                        "sidecar_extension": {"type": "string", "description": "Matching output extension such as .txt."},
                        "process_all": {"type": "boolean", "description": "True when every direct-child image must be accounted for."},
                        "batch_size": {"type": "integer", "minimum": 1, "maximum": 20},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "inspect_image_contact_sheet",
                "description": "Attach one low-resolution labelled contact sheet for a managed image session. Use the returned mapping for exact filenames rather than reading raster labels.",
                "parameters": {
                    "type": "object",
                    "required": ["session_id"],
                    "properties": {
                        "session_id": {"type": "string"},
                        "page": {"type": "integer", "minimum": 1},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "open_next_image_batch",
                "description": "Attach the next reduced managed image batch. Only one batch can be active. Complete every active item before opening another batch.",
                "parameters": {
                    "type": "object",
                    "required": ["session_id"],
                    "properties": {
                        "session_id": {"type": "string"},
                        "detail": {"type": "string", "enum": ["standard", "high"]},
                        "paths": {"type": "array", "items": {"type": "string"}},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "complete_image_batch",
                "description": "Complete every item in the active image batch. For matching sidecars, provide {path, content} to write captions in one verified batch; summary is accepted as a compatibility fallback when content is absent. Omit both only when the non-empty sidecar already exists. For explicit status use {path, status, summary}. Completed pixels are evicted after this succeeds.",
                "parameters": {
                    "type": "object",
                    "required": ["session_id", "items"],
                    "properties": {
                        "session_id": {"type": "string"},
                        "items": {
                            "type": "array",
                            "minItems": 1,
                            "items": {
                                "type": "object",
                                "required": ["path"],
                                "properties": {
                                    "path": {"type": "string"},
                                    "content": {"type": "string"},
                                    "status": {"type": "string", "enum": ["complete", "skipped", "error"]},
                                    "summary": {"type": "string"},
                                    "error": {"type": "string"},
                                },
                            },
                        },
                        "batch_summary": {"type": "string"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "image_folder_status",
                "description": "Rescan and return exact managed image-folder counts plus a paged manifest. Use this to check progress and missing filenames.",
                "parameters": {
                    "type": "object",
                    "required": ["session_id"],
                    "properties": {
                        "session_id": {"type": "string"},
                        "page": {"type": "integer", "minimum": 1},
                        "page_size": {"type": "integer", "minimum": 1, "maximum": 200},
                        "status": {"type": "string", "enum": ["pending", "missing", "active", "complete", "skipped", "conflict", "error"]},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "finish_image_folder",
                "description": "Verify a managed image-folder job before claiming completion. By default it fails with exact unresolved filenames; allow_partial should only be true when the user requested a partial stop.",
                "parameters": {
                    "type": "object",
                    "required": ["session_id"],
                    "properties": {
                        "session_id": {"type": "string"},
                        "allow_partial": {"type": "boolean"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "inspect_pdf_pages",
                "description": "High-effort visual PDF access. Render selected PDF pages and hand them to the multimodal model as images. Use only when the user asks for visual/layout/diagram/image details, or when extracted text is insufficient.",
                "parameters": {
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string"},
                        "pages": {
                            "type": "array",
                            "description": "Optional 1-based page numbers to inspect. Keep this selective.",
                            "items": {"type": "integer", "minimum": 1},
                        },
                        "start_page": {"type": "integer", "minimum": 1},
                        "max_pages": {"type": "integer", "minimum": 1, "maximum": 12},
                        "dpi": {"type": "integer", "minimum": 96, "maximum": 220},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "ocr_pdf_pages",
                "description": "High-effort OCR for selected PDF pages. Tries local Tesseract OCR when available; otherwise renders selected pages and hands them to the multimodal model for visual transcription.",
                "parameters": {
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string"},
                        "pages": {
                            "type": "array",
                            "description": "Optional 1-based page numbers to OCR. Keep this selective.",
                            "items": {"type": "integer", "minimum": 1},
                        },
                        "start_page": {"type": "integer", "minimum": 1},
                        "max_pages": {"type": "integer", "minimum": 1, "maximum": 12},
                        "dpi": {"type": "integer", "minimum": 120, "maximum": 260},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "inspect_document_images",
                "description": "High-effort visual document access. Extract embedded images from DOCX or ODT files and hand them to the multimodal model. Use only when the user asks about document images or text extraction is insufficient.",
                "parameters": {
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string"},
                        "max_images": {"type": "integer", "minimum": 1, "maximum": 12},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "Create or overwrite a small plain workspace file. For generated HTML, XML, JSX, SVG, large code, or content with many angle brackets/backticks, use start_file_write instead so the app can collect file content outside the server's tool-call parser. In content, encode angle brackets as {{LT}} and {{GT}} if needed.",
                "parameters": {
                    "type": "object",
                    "required": ["path", "content"],
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string", "maxLength": 12000},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "start_file_write",
                "description": "Begin a staged rewrite directly at the intended final path. The app appends contiguous blocks; separate part files are unnecessary. The destination stays unchanged until finalization/approval. Supply a short plan of sections/interfaces to preserve across continuations. To resume an interrupted write in this chat, pass its resume_session_id from list_file_writes.",
                "parameters": {
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string"},
                        "plan": {"type": "string", "description": "Sections already planned, shared names/interfaces, and work required before finishing.", "maxLength": 8000},
                        "resume_session_id": {"type": "string"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_file_writes",
                "description": "List unfinished, resumable file writes owned by this chat. No files are changed.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_staged_file",
                "description": "Read exact source already staged, including during a multipart transfer. Use this after compaction to recover names/interfaces rather than reconstructing them. Character offsets refer to the entire staged file.",
                "parameters": {
                    "type": "object", "required": ["session_id"],
                    "properties": {
                        "session_id": {"type": "string"},
                        "start_char": {"type": "integer", "minimum": 0},
                        "max_chars": {"type": "integer", "minimum": 1, "maximum": 100000},
                        "tail": {"type": "boolean"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "assemble_files",
                "description": "Join existing UTF-8 workspace text parts in the exact listed order into a destination, without regenerating their content. No separators are inserted and source files are retained. Uses write confirmation and backups.",
                "parameters": {
                    "type": "object", "required": ["path", "parts"],
                    "properties": {
                        "path": {"type": "string"},
                        "parts": {"type": "array", "minItems": 1, "maxItems": 100, "items": {"type": "string"}},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "replace_in_file",
                "description": "Replace exact text inside a workspace text file.",
                "parameters": {
                    "type": "object",
                    "required": ["path", "old_text", "new_text"],
                    "properties": {
                        "path": {"type": "string"},
                        "old_text": {"type": "string"},
                        "new_text": {"type": "string"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "apply_patch",
                "description": "Apply one or more exact text edits to a single workspace text file. Prefer this for targeted edits instead of rewriting an entire file.",
                "parameters": {
                    "type": "object",
                    "required": ["path", "edits"],
                    "properties": {
                        "path": {"type": "string"},
                        "edits": {
                            "type": "array",
                            "minItems": 1,
                            "items": {
                                "type": "object",
                                "required": ["old_text", "new_text"],
                                "properties": {
                                    "old_text": {"type": "string"},
                                    "new_text": {"type": "string"},
                                    "replace_all": {"type": "boolean"},
                                },
                            },
                        },
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "delete_file",
                "description": "Delete workspace files/folders with backups. The app separately checks permission for verified agent-created files and existing/externally changed files; the model cannot declare ownership.",
                "parameters": {
                    "type": "object",
                    "required": ["path"],
                    "properties": {"path": {"type": "string"}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "workspace_summary",
                "description": "Get a compact indexed summary of workspace files, common file types, recent files, and largest files.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "refresh_workspace_index",
                "description": "Refresh the SQLite workspace file index used for descriptive file search and workspace summaries.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": "Search the web through the selected provider. The app does not fall back to other providers.",
                "parameters": {
                    "type": "object",
                    "required": ["query"],
                    "properties": {
                        "query": {"type": "string"},
                        "max_results": {"type": "integer", "minimum": 1, "maximum": 10},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "extract_url_content",
                "description": "Extract clean page content from one or more URLs. Currently uses Valyu /contents when a Valyu API token is configured; this is a paid API call, so use it selectively after search.",
                "parameters": {
                    "type": "object",
                    "required": ["urls"],
                    "properties": {
                        "urls": {
                            "type": "array",
                            "items": {"type": "string"},
                            "minItems": 1,
                            "maxItems": 5,
                        },
                        "response_length": {
                            "type": "string",
                            "description": "short, medium, large, max, or a custom character count as text.",
                        },
                        "summary": {
                            "description": "false for raw extraction, true for a summary, or a short instruction string.",
                        },
                        "screenshot": {"type": "boolean"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "check_python_syntax",
                "description": "Run py_compile on a Python file inside the workspace. Requires execution tools to be enabled.",
                "parameters": {
                    "type": "object",
                    "required": ["path"],
                    "properties": {"path": {"type": "string"}, "scope": {"type": "string", "description": "Smallest workspace directory containing the target."}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_python_file",
                "description": "Run a Python file in the configured execution environment. Sandboxed mode uses an isolated project copy and applies outputs through workspace permissions. Use relative paths in scripts. Requires execution tools.",
                "parameters": {
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string"},
                        "args": {"type": "array", "items": {"type": "string"}},
                        "scope": {"type": "string", "description": "Optional workspace-relative project directory to copy into the script sandbox; cwd becomes this directory."},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_python_tests",
                "description": "Run Python tests inside the workspace. Uses pytest when installed, otherwise unittest discover. Requires execution tools to be enabled.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path_or_dir": {"type": "string", "description": "Optional workspace-relative test file or directory."},
                        "scope": {"type": "string", "description": "Optional workspace-relative project directory for isolated execution."},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "check_html_file",
                "description": "Run a one-shot diagnostic check of a workspace HTML/HTM file in headless Edge and capture console/page errors, failed requests, title, text, and screenshot. This does not create an interactive chat browser session. The result includes interactive_url and exact next-step arguments. To click controls or upload files afterward, call browser_open_workspace_file with the same workspace path (preferred), or pass interactive_url to browser_open. Never use file:// URLs. Requires execution tools to be enabled.",
                "parameters": {
                    "type": "object",
                    "required": ["path"],
                    "properties": {"path": {"type": "string"}},
                },
            },
        },
    ]
    schemas.extend(staged_repair_tool_schemas())
    if settings and settings.allow_execution_tools and settings.execution_mode == "sandboxed":
        schemas.append({"type": "function", "function": {
            "name": "request_execution_network_access",
            "description": "Ask the user to permit public HTTP(S) internet access for contained scripts for this run only. Waits for approval. LAN and unapproved localhost stay blocked. Ask only when the task needs it; a denial cannot be retried this run.",
            "parameters": {"type": "object", "required": ["reason"], "properties": {"reason": {"type": "string"}}},
        }})
    if settings:
        excluded_web_tools = set()
        if not settings.allow_web_search:
            excluded_web_tools.update({"web_search", "extract_url_content"})
        elif settings.effective_web_search_provider != "valyu" or not settings.valyu_api_key.strip():
            excluded_web_tools.add("extract_url_content")
        schemas = [item for item in schemas if item["function"]["name"] not in excluded_web_tools]
        if settings.allow_web_search and settings.effective_web_search_provider == "local_mcp":
            schemas.append({"type": "function", "function": {
                "name": "read_web_page",
                "description": "Read a selected web-search result through the local Web Search MCP server. Returns bounded page text; no paid API is used.",
                "parameters": {"type": "object", "required": ["url"], "properties": {"url": {"type": "string"}}},
            }})
    if settings and not settings.allow_execution_tools:
        execution_names = {"check_python_syntax", "run_python_file", "run_python_tests", "check_html_file"}
        schemas = [item for item in schemas if item["function"]["name"] not in execution_names]
    if settings and not settings.allow_image_tools:
        schemas = [item for item in schemas if item["function"]["name"] not in IMAGE_TOOL_NAMES]
    if settings and settings.allow_browser_tools:
        schemas.extend(browser_tool_schemas())
    if settings and settings.allow_video_tools and settings.allow_execution_tools:
        from ..video_tools import schemas as video_schemas
        schemas.extend(video_schemas())
    if settings and settings.allow_godot_tools and settings.allow_execution_tools:
        from ..godot_tools import schema
        from ..godot_library import schema as library_schema
        schemas.append(schema())
        schemas.append(library_schema())
    if settings and settings.allow_blender_live_tools and settings.allow_execution_tools:
        from ..blender_live import schema
        schemas.append(schema())
    if settings and settings.allow_blender_tools and settings.allow_execution_tools:
        from ..video_tools import blender_schema
        schemas.append(blender_schema())
    return schemas


def staged_repair_tool_schemas() -> list[dict[str, Any]]:
    def schema(name, description, properties, required):
        return {"type": "function", "function": {"name": name, "description": description,
                "parameters": {"type": "object", "properties": properties, "required": required}}}

    identity = {"session_id": {"type": "string"}}
    return [
        schema("patch_staged_file",
               "Repair an unfinished draft with exact text edits, without finalizing it. Changes are immediate and backed up; destination write approval is unchanged. Read the actual draft first. Use {{LT}}/{{GT}} in tool text for angle brackets if needed.",
               {**identity, "edits": {"type": "array", "minItems": 1, "items": {
                   "type": "object", "required": ["old_text", "new_text"], "properties": {
                       "old_text": {"type": "string"}, "new_text": {"type": "string"},
                       "replace_all": {"type": "boolean"}}}}}, ["session_id", "edits"]),
        schema("rewind_staged_file",
               "Remove an incorrect suffix of an unfinished draft, keeping the first offset_bytes UTF-8 bytes. A backup is retained. Use a confirmed byte boundary, not a character count. Zero restarts this draft without losing the backup.",
               {**identity, "offset_bytes": {"type": "integer", "minimum": 0}}, ["session_id", "offset_bytes"]),
        schema("recover_staged_response",
               "Append a selected source range from a retained rejected response without regenerating it. Inspect response_path using read_file first. start_char/end_char are zero-based character offsets into the full visible response (end exclusive); exclude transfer markers, prose and incomplete trailing source. Only works if the staged draft is unchanged since rejection. Does NOT finalize; patch/continue/finish separately.",
               {**identity, "response_id": {"type": "string"}, "start_char": {"type": "integer", "minimum": 0},
                "end_char": {"type": "integer", "minimum": 1}}, ["session_id", "response_id", "start_char", "end_char"]),
        schema("finish_file_write",
               "Finalize the current staged draft exactly as saved, once all intended sections and repairs are complete. Uses normal write confirmation/backups. Inspect/test the destination afterward. This is an alternative to an empty finish=true content block.",
               identity, ["session_id"]),
        schema("pause_file_write",
               "Leave the draft safely staged and return to normal project tools (other files, tests, browser, etc.). Does not create the destination or delete work. Resume later with start_file_write using the same path and resume_session_id.",
               identity, ["session_id"]),
    ]


def browser_tool_schemas() -> list[dict[str, Any]]:
    def schema(name: str, description: str, properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
        parameters: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            parameters["required"] = required
        return {"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}

    return [
        schema(
            "browser_open",
            "Open a public or approved-local HTTP/HTTPS URL, or a user-created bookmark, in the chat's isolated browser session. Never pass file:// or a Windows file path. For an HTML/HTM file in the workspace, use browser_open_workspace_file instead. Returns a visual and accessibility observation.",
            {"url": {"type": "string"}, "bookmark_id": {"type": "string"}},
        ),
        schema(
            "browser_open_workspace_file",
            "Open a workspace HTML/HTM file in the persistent interactive browser session. Pass its workspace-relative path, not an absolute path or file:// URL. Use this after check_html_file when you need to click controls, test interactions, upload workspace images, or inspect changing visual state.",
            {"path": {"type": "string", "description": "Workspace-relative .html or .htm path."}},
            ["path"],
        ),
        schema(
            "browser_observe",
            "Inspect the current browser page, interactive element references, errors, tabs, and screenshot.",
            {"full_page": {"type": "boolean", "description": "Capture the complete scrollable page instead of the viewport."}},
        ),
        schema(
            "browser_click",
            "Click an element reference returned by the latest browser observation. Risky public actions are blocked.",
            {"element_ref": {"type": "string"}},
            ["element_ref"],
        ),
        schema(
            "browser_type",
            "Type into a referenced field. On public pages, submit is limited to safe GET search/navigation forms.",
            {"element_ref": {"type": "string"}, "text": {"type": "string"}, "submit": {"type": "boolean"}},
            ["element_ref", "text"],
        ),
        schema(
            "browser_select",
            "Choose an option by label or value in a referenced select control.",
            {"element_ref": {"type": "string"}, "value_or_label": {"type": "string"}},
            ["element_ref", "value_or_label"],
        ),
        schema(
            "browser_scroll",
            "Scroll the current page and return a fresh observation.",
            {"direction": {"type": "string", "enum": ["up", "down", "left", "right"]}, "amount": {"type": "integer", "minimum": 100, "maximum": 3000}},
            ["direction"],
        ),
        schema(
            "browser_navigate",
            "Navigate the current browser tab backward, forward, or reload it.",
            {"action": {"type": "string", "enum": ["back", "forward", "reload"]}},
            ["action"],
        ),
        schema(
            "browser_tabs",
            "List, switch, or close tabs in the isolated browser session.",
            {"action": {"type": "string", "enum": ["list", "switch", "close"]}, "tab_id": {"type": "string"}},
            ["action"],
        ),
        schema(
            "browser_upload",
            "Upload validated workspace-relative files to a referenced file input on an approved localhost app only.",
            {"element_ref": {"type": "string"}, "workspace_paths": {"type": "array", "items": {"type": "string"}}},
            ["element_ref", "workspace_paths"],
        ),
        schema("browser_bookmarks", "List global user-created browser bookmarks. The model cannot add or delete bookmarks.", {}),
        schema("browser_close", "Close this chat's isolated browser session and discard its cookies/page state.", {}),
    ]


class WorkspaceToolkit:
    def __init__(self, settings: AppSettings, chat_id: str | None = None):
        self.settings = settings
        self.sandbox = WorkspaceSandbox(settings.workspace_root)
        self.valyu_calls = 0
        self.write_sessions: dict[str, dict[str, Any]] = {}
        self.write_store = FileWriteStore(self.sandbox, chat_id)
        self.skill_runtime = None
        self.chat_id = chat_id

    async def execute(self, name: str, args: dict[str, Any], chat_id: str | None = None) -> dict[str, Any]:
        try:
            from .. import video_tools
            if name == "godot_project":
                if args.get("action") == "playtest":
                    return await video_tools.execute(self.settings, chat_id or self.chat_id, name, args)
                from ..godot_tools import execute
                return await execute(self.settings, args)
            if name in video_tools.NAMES or name in {"blender_asset","blender_live","godot_asset_library"}:
                return await video_tools.execute(self.settings, chat_id, name, args)
            if name in {"activate_skill", "read_skill_resource", "copy_skill_resource", "run_skill_script"}:
                if self.skill_runtime is None:
                    raise WorkspaceError("Skill tools require an active skill-enabled chat run.")
                try:
                    return await self.skill_runtime.execute(self, name, args)
                except (Exception, asyncio.CancelledError) as exc:
                    chat = db.get_chat(chat_id) if chat_id else None
                    db.add_log((chat or {}).get("workspace_id"), chat_id, "warning", "skill_tool_failed", {
                        "run_id": self.skill_runtime.run_id, "tool": name,
                        "skill_id": args.get("skill_id"), "path": args.get("path"),
                        "error": "Cancelled" if isinstance(exc, asyncio.CancelledError) else redact_tool_error(exc, self.settings),
                    })
                    raise
            if name in IMAGE_TOOL_NAMES and not self.settings.allow_image_tools:
                return {"ok": False, "error": "Managed image-folder tools are disabled in settings."}
            if name == "list_workspace":
                return self.list_workspace(args)
            if name == "search_files":
                return self.search_files(args)
            if name == "read_file":
                return self.read_file(args)
            if name == "sample_images":
                return await asyncio.to_thread(image_sessions.sample_images, self.settings, args["path"], args["count"])
            if name == "prepare_image_folder":
                if not chat_id:
                    return {"ok": False, "error": "Managed image folders require an active chat."}
                return image_sessions.prepare_image_folder(self.settings, chat_id, args)
            if name == "inspect_image_contact_sheet":
                return image_sessions.contact_sheet(str(args.get("session_id") or ""), int(args.get("page") or 1), chat_id)
            if name == "open_next_image_batch":
                return image_sessions.open_next_batch(
                    str(args.get("session_id") or ""),
                    str(args.get("detail") or "standard"),
                    [str(path) for path in args.get("paths") or []] or None,
                    chat_id,
                )
            if name == "complete_image_batch":
                if not chat_id:
                    return {"ok": False, "error": "Managed image folders require an active chat."}
                prepared = image_sessions.prepare_batch_completion(str(args.get("session_id") or ""), args, chat_id)
                if prepared.get("action_type"):
                    return self.queue_or_run(str(prepared["action_type"]), dict(prepared["payload"]), chat_id)
                return prepared
            if name == "image_folder_status":
                session_id = str(args.get("session_id") or "")
                image_sessions.rescan_session(session_id, chat_id)
                return image_sessions.session_detail(
                    session_id,
                    chat_id,
                    str(args.get("status") or ""),
                    int(args.get("page") or 1),
                    int(args.get("page_size") or 60),
                )
            if name == "finish_image_folder":
                if not chat_id:
                    return {"ok": False, "error": "Managed image folders require an active chat."}
                return image_sessions.finish_session(
                    str(args.get("session_id") or ""),
                    chat_id,
                    bool(args.get("allow_partial", False)),
                )
            if name == "inspect_pdf_pages":
                return self.inspect_pdf_pages(args)
            if name == "ocr_pdf_pages":
                return self.ocr_pdf_pages(args)
            if name == "inspect_document_images":
                return self.inspect_document_images(args)
            if name == "write_file":
                payload = decode_payload_markers(args)
                if self.write_sessions:
                    return self.write_active_draft(payload, chat_id)
                if not payload.get("path"):
                    return self.recover_write_without_path(payload, chat_id)
                return self.queue_or_run("write_file", payload, chat_id)
            if name == "start_file_write":
                return self.start_file_write(args)
            if name == "list_file_writes":
                result = {"ok": True, "writes": self.write_store.available()}
                if self.write_sessions:
                    result.update(self.active_draft_guidance())
                return result
            if name == "read_staged_file":
                return self.read_staged_file(args)
            if name == "patch_staged_file":
                return self.patch_staged_file(decode_payload_markers(args))
            if name == "rewind_staged_file":
                return self.rewind_staged_file(args)
            if name == "recover_staged_response":
                return self.recover_staged_response(args)
            if name == "pause_file_write":
                session_id, session, _ = self.active_draft(args)
                self.write_sessions.pop(session_id)
                return {"ok": True, "operation": name, "session_id": session_id, "path": session["path"],
                        "paused": True, "message": "Draft retained. Normal project tools are available; resume explicitly when ready."}
            if name == "assemble_files":
                return self.assemble_files(args, chat_id)
            if name == "append_file_chunk":
                return self.append_file_chunk(args)
            if name == "finish_file_write":
                return self.finish_file_write(args, chat_id)
            if name == "replace_in_file":
                return self.queue_or_run("replace_in_file", decode_payload_markers(args), chat_id)
            if name == "apply_patch":
                return self.queue_or_run("apply_patch", decode_payload_markers(args), chat_id)
            if name == "delete_file":
                return self.queue_or_run("delete_file", args, chat_id)
            if name == "workspace_summary":
                return {"ok": True, "summary": workspace_summary(self.sandbox)}
            if name == "refresh_workspace_index":
                return {"ok": True, "summary": rebuild_workspace_index(self.sandbox)}
            if name == "web_search":
                return await self.web_search(args)
            if name == "extract_url_content":
                return await self.extract_url_content(args)
            if name == "read_web_page":
                return await self.read_web_page(args)
            if name == "check_python_syntax":
                return await self.check_python_syntax(args)
            if name == "run_python_file":
                return await self.run_python_file(args)
            if name == "run_python_tests":
                return await self.run_python_tests(args)
            if name == "request_execution_network_access":
                self.ensure_execution_enabled()
                from ..execution import request_permission
                return await request_permission("internet", str(args.get("reason") or "Script needs public internet access"))
            if name == "check_html_file":
                return await self.check_html_file(args)
            if name.startswith("browser_"):
                if not chat_id:
                    return {"ok": False, "error": "Browser tools require an active chat."}
                return await self.execute_browser(name, args, chat_id)
            return {"ok": False, "error": f"Unknown tool: {name}"}
        except Exception as exc:
            return {"ok": False, "error": redact_tool_error(exc, self.settings)}

    async def execute_browser(self, name: str, args: dict[str, Any], chat_id: str) -> dict[str, Any]:
        if not self.settings.allow_browser_tools:
            raise WorkspaceError("Browser-agent tools are disabled in settings.")
        if name == "browser_open":
            url = str(args.get("url") or "").strip()
            bookmark_id = str(args.get("bookmark_id") or "").strip()
            if bookmark_id:
                bookmark = db.get_browser_bookmark(bookmark_id)
                if not bookmark:
                    return {"ok": False, "error": "Browser bookmark not found."}
                url = bookmark["url"]
            if not url:
                return {"ok": False, "error": "browser_open requires url or bookmark_id."}
            return await browser_manager.open(chat_id, self.settings, url)
        if name == "browser_open_workspace_file":
            target = self.sandbox.resolve(str(args.get("path") or ""), must_exist=True)
            if target.suffix.lower() not in {".html", ".htm"}:
                return {"ok": False, "error": "browser_open_workspace_file only accepts workspace .html or .htm files."}
            rel_path = self.sandbox.relative(target)
            url = workspace_preview_url(self.sandbox.root, rel_path)
            result = await browser_manager.open(chat_id, self.settings, url)
            result.setdefault("workspace_path", rel_path)
            result.setdefault("opened_via", "browser_open_workspace_file")
            return result
        if name == "browser_observe":
            return await browser_manager.observe(chat_id, self.settings, bool(args.get("full_page")))
        if name == "browser_click":
            return await browser_manager.click(chat_id, self.settings, str(args.get("element_ref") or ""))
        if name == "browser_type":
            return await browser_manager.type_text(
                chat_id,
                self.settings,
                str(args.get("element_ref") or ""),
                str(args.get("text") or ""),
                bool(args.get("submit")),
            )
        if name == "browser_select":
            return await browser_manager.select(
                chat_id,
                self.settings,
                str(args.get("element_ref") or ""),
                str(args.get("value_or_label") or ""),
            )
        if name == "browser_scroll":
            return await browser_manager.scroll(
                chat_id,
                self.settings,
                str(args.get("direction") or "down"),
                int(args.get("amount") or 650),
            )
        if name == "browser_navigate":
            return await browser_manager.navigate(chat_id, self.settings, str(args.get("action") or ""))
        if name == "browser_tabs":
            return await browser_manager.tabs(
                chat_id,
                self.settings,
                str(args.get("action") or "list"),
                str(args.get("tab_id") or ""),
            )
        if name == "browser_upload":
            return await browser_manager.upload(
                chat_id,
                self.settings,
                str(args.get("element_ref") or ""),
                [str(path) for path in args.get("workspace_paths") or []],
            )
        if name == "browser_bookmarks":
            return {"ok": True, "bookmarks": db.list_browser_bookmarks()}
        if name == "browser_close":
            return {"ok": True, "closed": await browser_manager.close(chat_id)}
        return {"ok": False, "error": f"Unknown browser tool: {name}"}

    def list_workspace(self, args: dict[str, Any]) -> dict[str, Any]:
        tree = build_tree(
            self.sandbox,
            path=args.get("path") or "",
            max_depth=int(args.get("max_depth") or 5),
        )
        result: dict[str, Any] = {"ok": True, "tree": tree}
        try:
            folder = self.sandbox.resolve(args.get("path") or ".", must_exist=True)
            direct_images = [
                child for child in folder.iterdir()
                if child.is_file() and child.suffix.lower() in IMAGE_EXTENSIONS
            ]
            threshold = max(1, int(self.settings.image_managed_threshold or 20))
            if (
                self.settings.allow_image_tools
                and len(direct_images) > threshold
                and self.settings.image_folder_handling != "direct"
            ):
                result["image_folder_hint"] = {
                    "direct_image_count": len(direct_images),
                    "threshold": threshold,
                    "message": "For a whole-folder task use the suggested call. For a random subset use sample_images(path,count). For visual picks use managed handling with process_all=false, then inspect_image_contact_sheet. Do not bulk-read the folder.",
                    "next_action": {
                        "tool": "prepare_image_folder",
                        "arguments": {"path": self.sandbox.relative(folder), "handling": "auto"},
                    },
                }
        except (OSError, WorkspaceError):
            pass
        return result

    def search_files(self, args: dict[str, Any]) -> dict[str, Any]:
        results = search_workspace(
            self.sandbox,
            query=str(args.get("query") or ""),
            max_results=int(args.get("max_results") or 20),
            max_file_bytes=self.settings.max_file_bytes,
        )
        return {"ok": True, "results": results}

    def read_file(self, args: dict[str, Any]) -> dict[str, Any]:
        path = self.sandbox.resolve(args["path"], must_exist=True)
        kind = classify(path)
        if kind == "pdf":
            text, truncated = read_pdf_text(path, max_chars=self.settings.max_file_bytes)
            content, range_info = slice_read_content(text, args, self.settings.max_file_bytes)
            return make_read_result(self.sandbox.relative(path), kind, content, truncated, range_info)
        if kind == "document":
            text, truncated = read_document_text(path, max_chars=self.settings.max_file_bytes)
            content, range_info = slice_read_content(text, args, self.settings.max_file_bytes)
            return make_read_result(self.sandbox.relative(path), kind, content, truncated, range_info)
        if kind == "image":
            return {
                "ok": True,
                "path": self.sandbox.relative(path),
                "kind": kind,
                "content": "Image metadata returned. The visual image is attached to the next model turn for pixel-level analysis.",
            }
        if kind == "binary":
            text, truncated = read_text_file(path, max_bytes=self.settings.max_file_bytes)
            content, range_info = slice_read_content(text, args, self.settings.max_file_bytes)
            return make_read_result(self.sandbox.relative(path), kind, content, truncated, range_info)
        limit = max(1, min(int(args.get("max_chars") or self.settings.max_file_bytes), self.settings.max_file_bytes))
        content, range_info = read_text_range(path, int(args.get("start_char") or 0), limit, bool(args.get("tail")))
        return make_read_result(self.sandbox.relative(path), kind, content, False, range_info)

    def inspect_pdf_pages(self, args: dict[str, Any]) -> dict[str, Any]:
        path = self.sandbox.resolve(args["path"], must_exist=True)
        if classify(path) != "pdf":
            return {"ok": False, "error": "inspect_pdf_pages only works on PDF files."}
        pages = select_pdf_pages(path, args, hard_max_pages=clamp_int(self.settings.pdf_visual_max_pages, default=4, minimum=1, maximum=12))
        dpi = clamp_int(args.get("dpi"), default=clamp_int(self.settings.pdf_visual_dpi, default=144, minimum=96, maximum=220), minimum=96, maximum=220)
        return {
            "ok": True,
            "kind": "pdf_pages",
            "mode": "visual",
            "path": self.sandbox.relative(path),
            "pages": pages,
            "dpi": dpi,
            "content": f"Rendered PDF pages {', '.join(str(page) for page in pages)} will be attached visually on the next model turn.",
        }

    def ocr_pdf_pages(self, args: dict[str, Any]) -> dict[str, Any]:
        path = self.sandbox.resolve(args["path"], must_exist=True)
        if classify(path) != "pdf":
            return {"ok": False, "error": "ocr_pdf_pages only works on PDF files."}
        pages = select_pdf_pages(path, args, hard_max_pages=clamp_int(self.settings.pdf_ocr_max_pages, default=4, minimum=1, maximum=12))
        dpi = clamp_int(args.get("dpi"), default=clamp_int(self.settings.pdf_ocr_dpi, default=180, minimum=120, maximum=260), minimum=120, maximum=260)
        ocr = local_ocr_pdf_pages(path, pages, dpi=dpi)
        if ocr.get("ok"):
            return {
                "ok": True,
                "kind": "pdf_ocr_text",
                "path": self.sandbox.relative(path),
                "pages": pages,
                "dpi": dpi,
                "content": ocr["content"],
            }
        return {
            "ok": True,
            "kind": "pdf_pages",
            "mode": "ocr_visual_fallback",
            "path": self.sandbox.relative(path),
            "pages": pages,
            "dpi": dpi,
            "content": (
                "Local OCR is not available or failed. Rendered PDF pages "
                f"{', '.join(str(page) for page in pages)} will be attached visually; read/transcribe the visible page text from the images."
            ),
            "ocr_error": ocr.get("error"),
        }

    def inspect_document_images(self, args: dict[str, Any]) -> dict[str, Any]:
        path = self.sandbox.resolve(args["path"], must_exist=True)
        if classify(path) != "document":
            return {"ok": False, "error": "inspect_document_images only works on document files."}
        max_images = clamp_int(args.get("max_images"), default=6, minimum=1, maximum=12)
        images = list_document_images(path, max_images=max_images)
        if not images:
            return {
                "ok": False,
                "path": self.sandbox.relative(path),
                "kind": "document_images",
                "error": "No embedded images found, or this document format does not support direct image extraction.",
            }
        return {
            "ok": True,
            "kind": "document_images",
            "path": self.sandbox.relative(path),
            "images": images,
            "content": f"Extracted {len(images)} embedded document image(s). They will be attached visually on the next model turn.",
        }

    def ensure_execution_enabled(self) -> None:
        if not self.settings.allow_execution_tools:
            raise WorkspaceError("Execution tools are disabled in settings.")

    async def check_python_syntax(self, args: dict[str, Any]) -> dict[str, Any]:
        self.ensure_execution_enabled()
        target = self.sandbox.resolve(args["path"], must_exist=True)
        if target.suffix.lower() != ".py":
            return {"ok": False, "error": "check_python_syntax only accepts .py files."}
        command = [python_interpreter(self.settings), "-m", "py_compile", str(target)]
        from ..execution import run_execution
        return await run_execution(command, self.settings, operation="check_python_syntax", chat_id=self.chat_id, scope=args.get("scope"))

    async def run_python_file(self, args: dict[str, Any]) -> dict[str, Any]:
        self.ensure_execution_enabled()
        target = self.sandbox.resolve(args["path"], must_exist=True)
        if target.suffix.lower() != ".py":
            return {"ok": False, "error": "run_python_file only accepts .py files."}
        user_args = [str(item) for item in (args.get("args") or [])]
        command = [python_interpreter(self.settings), str(target), *user_args]
        from ..execution import run_execution
        result = await run_execution(command, self.settings, operation="run_python_file", chat_id=self.chat_id, scope=args.get("scope"))
        result["path"] = self.sandbox.relative(target)
        return result

    async def run_python_tests(self, args: dict[str, Any]) -> dict[str, Any]:
        self.ensure_execution_enabled()
        raw_path = args.get("path_or_dir") or args.get("scope") or self.settings.execution_scope or "."
        target = self.sandbox.resolve(raw_path, must_exist=True)
        python = python_interpreter(self.settings)
        from ..execution import run_execution
        pytest_check = await run_execution([python, "-c", "import pytest"], self.settings,
            operation="check_pytest_available", chat_id=self.chat_id, scope=args.get("scope"), timeout=5, output_limit=2000)
        if pytest_check.get("exit_code") == 0:
            command = [python, "-m", "pytest", str(target)]
            runner = "pytest"
        elif pytest_check.get("code") or pytest_check.get("change_error"):
            return pytest_check
        elif target.is_dir():
            command = [python, "-m", "unittest", "discover", "-s", str(target)]
            runner = "unittest"
        else:
            command = [python, "-m", "unittest", "discover", "-s", str(target.parent), "-p", target.name]
            runner = "unittest"
        result = await run_execution(command, self.settings, operation="run_python_tests", chat_id=self.chat_id, scope=args.get("scope"))
        result["runner"] = runner
        result["path"] = self.sandbox.relative(target)
        return result

    async def check_html_file(self, args: dict[str, Any]) -> dict[str, Any]:
        self.ensure_execution_enabled()
        target = self.sandbox.resolve(args["path"], must_exist=True)
        if target.suffix.lower() not in {".html", ".htm"}:
            return {"ok": False, "error": "check_html_file only accepts .html or .htm files."}
        return await check_html_with_playwright(self.settings, self.sandbox, target)

    def queue_or_run(self, action_type: str, payload: dict[str, Any], chat_id: str | None) -> dict[str, Any]:
        deletion = file_provenance.deletion_policy(self.settings, self.sandbox, payload["path"]) if action_type == "delete_file" else None
        needs_confirmation = (
            action_type in {"write_file", "finish_file_write", "replace_in_file", "apply_patch", "image_sidecars", "copy_skill_resource"} and self.settings.confirm_writes
        ) or (
            deletion and deletion["needs_confirmation"]
        )
        if needs_confirmation:
            if not chat_id:
                return {"ok": False, "error": "This action requires a chat id for confirmation."}
            pending = db.create_pending_action(chat_id, action_type, payload)
            return {
                "ok": True,
                "pending": True,
                "pending_action": pending,
                "message": "No workspace file has been changed yet. Action queued for UI confirmation.",
            }
        result = execute_mutation(self.settings, action_type, payload, chat_id=chat_id)
        if result.get("ok"):
            rebuild_workspace_index(self.sandbox)
        result["pending"] = False
        return result

    def active_draft_guidance(self) -> dict[str, Any]:
        drafts = []
        for session_id, session in self.write_sessions.items():
            _, staged = self.write_store.paths(session_id)
            drafts.append({
                "session_id": session_id, "path": session["path"], "total_bytes": staged.stat().st_size,
                "read": {"name": "read_staged_file", "arguments": {"session_id": session_id}},
                "pause": {"name": "pause_file_write", "arguments": {"session_id": session_id}},
            })
        return {
            "active_drafts": drafts,
            "next_step": (
                "These drafts are already active; do not restart or repeatedly list them. "
                "Send the complete file using write_file(path, content) for an exact active path, "
                "or send the next AGENT_FILE_CONTENT block with the current byte offset. "
                "For a partial draft, full-file content must preserve its existing prefix; inspect/patch it otherwise. "
                "For other tools or a different filename, call the listed pause action first. "
                "Only a successful finalization result confirms the destination was saved."
            ) if drafts else "No draft is active in this turn. Do not repeat a completed write. Resume a retained draft explicitly if needed.",
        }

    def draft_workflow_error(self, code: str, message: str) -> dict[str, Any]:
        return {"ok": False, "code": code, "error": message,
                "destination_changed": False, "retry_unchanged": False, **self.active_draft_guidance()}

    def recover_write_without_path(self, args: dict[str, Any], chat_id: str | None) -> dict[str, Any]:
        return self.write_active_draft(args, chat_id)

    def write_active_draft(self, args: dict[str, Any], chat_id: str | None) -> dict[str, Any]:
        path, content = args.get("path"), args.get("content")
        if path:
            target = self.sandbox.resolve(path, for_write=True)
            candidates = [sid for sid, session in self.write_sessions.items()
                          if self.sandbox.resolve(session["path"], for_write=True) == target]
        else:
            candidates = list(self.write_sessions) if len(self.write_sessions) == 1 else []
        if len(candidates) != 1:
            return self.draft_workflow_error("staged_target_mismatch",
                "write_file does not identify one active draft. This is a staged-workflow mismatch, not a delete/overwrite denial. Use an exact active path or pause the draft before writing a different file.")
        if not isinstance(content, str) or not content.strip():
            return self.draft_workflow_error("staged_content_required", "Provide non-empty full-file content in write_file; no source was staged.")
        session_id, session, staged = self.active_draft({"session_id": candidates[0]})
        target = self.sandbox.resolve(session["path"], for_write=True)
        raw = normalize_tool_file_content(target, content).encode("utf-8")
        if not raw.strip():
            return self.draft_workflow_error("staged_content_required", "The supplied file content is empty after removing its code fence. No source was staged.")
        previous = staged.read_bytes()
        if not raw.startswith(previous):
            return self.draft_workflow_error("staged_prefix_conflict",
                "The supplied full file changes or omits already-staged source. Nothing was appended or replaced. Read and patch the draft, or pause it before an intentional full rewrite. Do not resend unchanged content.")
        changed = raw != previous
        if changed:
            session["preserve_bytes"] = True
            self.write_store.replace_draft(session_id, session, raw, "write_file_to_draft")
        try:
            finish = self.finish_file_write({"session_id": session_id}, chat_id)
        except WorkspaceError as exc:
            finish = {"ok": False, "error": str(exc)}
        return {
            **finish, "operation": "write_file_to_draft", "session_id": session_id,
            "path": session["path"], "draft_changed": changed, "total_bytes": len(raw),
            "finish_result": finish,
            **({"retry_unchanged": False, "next_step": "Inspect the destination and retained draft, then resolve the reported finalization blocker. Do not delete the destination or repeatedly submit the same source to evade a conflict or permission check."} if not finish.get("ok") else {}),
            "message": ("Full-file content was routed through the active draft and normal finalization checks. "
                        + ("Await approval; the destination is not saved yet." if finish.get("pending")
                           else "The destination was saved; inspect/test it next." if finish.get("ok")
                           else "Source is retained in the draft, but the destination was not saved. Resolve the reported finalization error; do not repeat the same write.")),
        }

    def start_file_write(self, args: dict[str, Any]) -> dict[str, Any]:
        target = self.sandbox.resolve(args["path"], for_write=True)
        if target.exists():
            target = self.sandbox.resolve(target, must_exist=True)
        resume_id = str(args.get("resume_session_id") or "")
        if resume_id:
            session = self.write_store.load(resume_id)
            if self.sandbox.relative(target) != session["path"]:
                raise WorkspaceError("Resume path must match the original staged destination.")
            self.write_sessions[resume_id] = session
            return {
                "ok": True, "session_id": resume_id, "path": session["path"],
                "resumed": True, "plan": session.get("plan", ""),
                "message": "Resume from the exact staged end; do not repeat earlier content. Use read_staged_file to inspect it.",
            }
        for session_id, item in self.write_sessions.items():
            if self.sandbox.resolve(item["path"], for_write=True) == target:
                self.active_draft({"session_id": session_id})
                return {"ok": True, "session_id": session_id, "path": item["path"], "already_active": True,
                        "message": "This draft is already active; no new session was created.", **self.active_draft_guidance()}
        session_id = uuid.uuid4().hex
        _, staged = self.write_store.paths(session_id)
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_text("", encoding="utf-8")
        self.write_sessions[session_id] = {
            "path": self.sandbox.relative(target),
            "staged_path": self.sandbox.relative(staged),
            "chat_id": self.write_store.chat_id,
            "status": "active",
            "plan": str(args.get("plan") or "")[:8000],
            "original_sha256": hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None,
            "chunks": [],
        }
        self.write_store.save(session_id, self.write_sessions[session_id])
        return {
            "ok": True,
            "session_id": session_id,
            "path": self.sandbox.relative(target),
            "message": (
                "Staged file write started. Output visible AGENT_FILE_CONTENT blocks for new source. "
                "You can read, patch, rewind, recover a rejected response, finish or pause this draft using staged tools."
            ),
        }

    def append_file_chunk(self, args: dict[str, Any]) -> dict[str, Any]:
        session_id = str(args.get("session_id") or "")
        session = self.write_sessions.get(session_id)
        if not session:
            return {"ok": False, "error": "Unknown or expired staged write session. Start again with start_file_write."}
        staged = self.sandbox.resolve(session["staged_path"], must_exist=True)
        content = str(args.get("content") or "")
        if not args.get("literal"):
            content = decode_tool_text(content)
        chunk_limit = max(500, int(self.settings.max_write_chunk_chars or 2000))
        if len(content) > chunk_limit:
            return {
                "ok": False,
                "error": f"Chunk is {len(content)} characters; configured max_write_chunk_chars is {chunk_limit}. Send a smaller chunk.",
                "session_id": session_id,
                "path": session["path"],
            }
        start_bytes = staged.stat().st_size
        with staged.open("a", encoding="utf-8", newline="") as handle:
            handle.write(content)
        session.setdefault("chunks", []).append({
            "start_byte": start_bytes, "end_byte": staged.stat().st_size,
            "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        })
        self.write_store.save(session_id, session)
        return {
            "ok": True,
            "session_id": session_id,
            "path": session["path"],
            "operation": "append_file_chunk",
            "bytes": len(content.encode("utf-8")),
            "total_bytes": staged.stat().st_size,
        }

    def finish_file_write(self, args: dict[str, Any], chat_id: str | None) -> dict[str, Any]:
        session_id, session, staged = self.active_draft(args)
        payload = {
            "path": session["path"], "staged_path": session["staged_path"], "session_id": session_id,
            "staged_sha256": hashlib.sha256(staged.read_bytes()).hexdigest(),
            "preserve_bytes": bool(session.get("preserve_bytes")),
        }
        if "original_sha256" in session:
            payload["original_sha256"] = session["original_sha256"]
        result = self.queue_or_run("finish_file_write", payload, chat_id)
        if result.get("ok"):
            session["status"] = "pending" if result.get("pending") else "finished"
            self.write_store.save(session_id, session)
            self.write_sessions.pop(session_id, None)
        return result

    def read_staged_file(self, args: dict[str, Any]) -> dict[str, Any]:
        session_id = str(args.get("session_id") or "")
        session = self.write_sessions.get(session_id) or self.write_store.load(session_id)
        staged = self.sandbox.resolve(session["staged_path"], must_exist=True)
        limit = max(1, min(100_000, int(args.get("max_chars") or 16000)))
        content, span = read_text_range(staged, int(args.get("start_char") or 0), limit, bool(args.get("tail")))
        return {
            **make_read_result(session["path"], "staged_source", content, False, span),
            "session_id": session_id, "plan": session.get("plan", ""),
            "total_bytes": staged.stat().st_size, "sha256": hashlib.sha256(staged.read_bytes()).hexdigest(),
            "rejected_responses": session.get("rejected_responses", [])[-3:],
        }

    def active_draft(self, args: dict[str, Any]) -> tuple[str, dict[str, Any], Path]:
        session_id = str(args.get("session_id") or "")
        if session_id not in self.write_sessions:
            raise WorkspaceError("Resume this draft with start_file_write(resume_session_id=...) before editing or finalizing it.")
        # Re-load to reject pending/finalized sessions even if another toolkit changed them.
        session = self.write_store.load(session_id)
        self.write_sessions[session_id] = session
        _, staged = self.write_store.paths(session_id)
        return session_id, session, staged

    def patch_staged_file(self, args: dict[str, Any]) -> dict[str, Any]:
        session_id, session, staged = self.active_draft(args)
        text = staged.read_bytes().decode("utf-8")
        updated, count = apply_text_edits(text, args.get("edits"))
        result = self.write_store.replace_draft(session_id, session, updated.encode("utf-8"), "patch_staged_file")
        return {**result, "replacements": count}

    def rewind_staged_file(self, args: dict[str, Any]) -> dict[str, Any]:
        session_id, session, staged = self.active_draft(args)
        raw = staged.read_bytes()
        offset = args.get("offset_bytes")
        if type(offset) is not int or not 0 <= offset < len(raw):
            raise WorkspaceError(f"offset_bytes must be an integer from 0 to {len(raw) - 1}; use read_staged_file to inspect the draft.")
        try:
            raw[:offset].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WorkspaceError("offset_bytes splits a UTF-8 character; choose a complete character boundary.") from exc
        return self.write_store.replace_draft(session_id, session, raw[:offset], "rewind_staged_file")

    def recover_staged_response(self, args: dict[str, Any]) -> dict[str, Any]:
        session_id, session, staged = self.active_draft(args)
        response_id = str(args.get("response_id") or "")
        if not any(item["response_id"] == response_id for item in session.get("rejected_responses", [])):
            raise WorkspaceError("This response is not retained for the active draft.")
        response = self.write_store.load_response(session_id, response_id)
        raw = staged.read_bytes()
        if response.get("staged_sha256") != hashlib.sha256(raw).hexdigest():
            raise WorkspaceError("Draft changed since this response was rejected; inspect current source instead of replaying a stale response.")
        header = response.get("header") or {}
        if header.get("session_id") != session_id or str(header.get("offset_bytes")) != str(len(raw)):
            raise WorkspaceError("Retained response has no unambiguous matching session/byte offset; use inspected source in a new block instead.")
        text = response["content"]
        start, end = args.get("start_char"), args.get("end_char")
        if type(start) is not int or type(end) is not int or not header["content_start_char"] <= start < end <= len(text_for_read_offsets(text)):
            raise WorkspaceError("Select a non-empty source range after the opening marker and within the retained response.")
        source = source_range_at_read_offsets(text, start, end)
        if "AGENT_FILE_CONTENT" in source:
            raise WorkspaceError("Selected range includes a transfer marker; exclude framing from the source range.")
        result = self.write_store.replace_draft(session_id, session, raw + source.encode("utf-8"), "recover_staged_response")
        return {**result, "response_id": response_id, "recovered_chars": len(source),
                "message": "Selected source appended. Inspect/repair if needed; the draft is not finalized."}

    def assemble_files(self, args: dict[str, Any], chat_id: str | None) -> dict[str, Any]:
        parts = args.get("parts")
        if not isinstance(parts, list) or not 1 <= len(parts) <= 100:
            raise WorkspaceError("assemble_files requires 1 to 100 ordered workspace paths.")
        target = self.sandbox.resolve(args["path"], for_write=True)
        sources = [self.sandbox.resolve(str(part), must_exist=True) for part in parts]
        if any(not path.is_file() or path == target for path in sources):
            raise WorkspaceError("Parts must be existing files, distinct from the destination.")
        if sum(path.stat().st_size for path in sources) > 20_000_000:
            raise WorkspaceError("Combined parts exceed the 20 MB assembly limit.")
        # Snapshot exactly what is being approved; later changes to parts must not
        # silently alter a queued operation.
        content = "".join(path.read_bytes().decode("utf-8") for path in sources)
        started = self.start_file_write({"path": args["path"], "plan": "Assemble existing parts in order."})
        session_id = started["session_id"]
        self.write_sessions[session_id]["preserve_bytes"] = True
        staged = self.sandbox.resolve(self.write_sessions[session_id]["staged_path"], must_exist=True)
        staged.write_bytes(content.encode("utf-8"))
        self.write_store.save(session_id, self.write_sessions[session_id])
        result = self.finish_file_write({"session_id": session_id}, chat_id)
        result["parts"] = [self.sandbox.relative(path) for path in sources]
        return result

    async def web_search(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.settings.allow_web_search:
            return {"ok": False, "error": "Web search is disabled in settings."}
        query = str(args.get("query") or "")
        payload = {
            "query": query,
            "max_results": int(args.get("max_results") or 5),
        }
        provider = self.settings.effective_web_search_provider
        endpoint = self.settings.web_search_endpoint.strip()
        if provider == "local_mcp":
            result = await local_mcp_request(self.settings, SEARCH_TOOL, {"query": query, "limit": max(1, min(10, payload["max_results"]))})
            result["query"] = query
            result["content"] = result.pop("text")
            db.add_log(db.active_workspace()["id"], None, "info", "web_search", {"source": "local_mcp", "query": query, "truncated": result["truncated"]})
            return result
        if provider == "http_adapter" or (endpoint and provider == "auto"):
            if not endpoint:
                return {"ok": False, "error": "HTTP adapter web search is selected, but no endpoint is configured."}
            validate_search_adapter_endpoint(endpoint)
            async with httpx.AsyncClient(timeout=45) as client:
                try:
                    response = await client.post(endpoint, json=payload)
                except httpx.HTTPError:
                    response = await client.get(endpoint, params=payload)
                response.raise_for_status()
            try:
                content = response.json()
            except ValueError:
                content = response.text
            source = "http_adapter"
        elif provider == "builtin_duckduckgo":
            content = await builtin_duckduckgo_search(query, payload["max_results"])
            source = "builtin_duckduckgo"
        elif provider == "valyu":
            self.check_valyu_call_budget()
            content = await valyu_search(self.settings, query, payload["max_results"])
            source = "valyu"
        else:
            content = await LMStudioClient(self.settings).mcp_web_search(query, payload["max_results"])
            source = "lmstudio_mcp"
        results = normalize_web_results(content, include_paid_metadata=source == "valyu")
        db.add_log(
            db.active_workspace()["id"],
            None,
            "info",
            "web_search",
            {
                "query": query,
                "source": source,
                "result_count": len(results),
                "raw_type": type(content).__name__,
                "raw": content,
            },
        )
        return {"ok": True, "query": query, "source": source, "results": results}

    async def read_web_page(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.settings.allow_web_search or self.settings.effective_web_search_provider != "local_mcp":
            return {"ok": False, "error": "read_web_page requires Local Web Search MCP to be selected and web search enabled."}
        url = str(args.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise WorkspaceError("read_web_page requires an HTTP(S) URL without embedded credentials.")
        result = await local_mcp_request(self.settings, PAGE_TOOL, {"url": url, "maxContentLength": self.settings.local_web_mcp_max_chars})
        result["url"] = url
        result["content"] = result.pop("text")
        db.add_log(db.active_workspace()["id"], None, "info", "read_web_page", {"source": "local_mcp", "url": url, "truncated": result["truncated"]})
        return result

    async def extract_url_content(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.settings.allow_web_search:
            return {"ok": False, "error": "Web search is disabled in settings."}
        if self.settings.effective_web_search_provider != "valyu":
            return {"ok": False, "error": "extract_url_content is only available when Valyu API is selected. No Valyu request was sent. Use browser tools to read pages if enabled."}
        self.check_valyu_call_budget()
        content = await valyu_contents(self.settings, args)
        results = normalize_content_results(content)
        db.add_log(
            db.active_workspace()["id"],
            None,
            "info",
            "extract_url_content",
            {
                "source": "valyu",
                "url_count": len(args.get("urls") or []),
                "result_count": len(results),
                "cost": content.get("total_cost_dollars") if isinstance(content, dict) else None,
                "raw": content,
            },
        )
        return {"ok": True, "source": "valyu", "results": results}

    def check_valyu_call_budget(self) -> None:
        limit = max(1, int(self.settings.valyu_max_calls_per_turn or 3))
        if self.valyu_calls >= limit:
            raise WorkspaceError(f"Valyu paid-call limit reached for this turn ({limit}). Ask the user before making more Valyu calls.")
        self.valyu_calls += 1


def python_interpreter(settings: AppSettings) -> str:
    configured = settings.python_interpreter.strip()
    if configured:
        return configured
    if os.name == "nt":
        candidate = APP_ROOT / ".venv" / "Scripts" / "python.exe"
    else:
        candidate = APP_ROOT / ".venv" / "bin" / "python"
    if candidate.exists():
        return str(candidate)
    return sys.executable or "python"


def truncate_output(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    keep = max(0, max_chars)
    return text[:keep] + "\n[truncated output]", True


def kill_process_tree(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            return
        except Exception:
            pass
    process.kill()


async def check_html_with_playwright(settings: AppSettings, sandbox: WorkspaceSandbox, target: Path) -> dict[str, Any]:
    try:
        from playwright.async_api import async_playwright
    except Exception as exc:
        return {
            "ok": False,
            "operation": "check_html_file",
            "error": f"Playwright is not installed or unavailable: {exc}",
        }

    run_id = uuid.uuid4().hex
    artifact_dir = sandbox.root / ".agent_runs" / run_id
    artifact_dir.mkdir(parents=True, exist_ok=True)
    screenshot_rel = f".agent_runs/{run_id}/screenshot.jpg"
    screenshot_path = sandbox.resolve(screenshot_rel, for_write=True)
    console_messages: list[dict[str, str]] = []
    page_errors: list[str] = []
    failed_requests: list[dict[str, str]] = []
    http_errors: list[dict[str, Any]] = []
    timeout_ms = max(1000, int(settings.execution_timeout_seconds or 30) * 1000)
    start = time.perf_counter()
    rel_target = sandbox.relative(target)
    url = workspace_preview_url(sandbox.root, rel_target)
    interactive_guidance = (
        "For interactive testing, call browser_open_workspace_file with the same workspace-relative path, then use browser_observe/browser_click/browser_type/browser_upload as needed. "
        "Alternatively pass interactive_url exactly to browser_open. Never construct a file:// URL."
        if settings.allow_browser_tools
        else "Interactive browser testing is unavailable until Enable browser agent is turned on. Do not try a file:// URL."
    )
    final_url = url
    title = ""
    text_excerpt = ""
    screenshot = ""
    dns_cache: dict[str, bool] = {}
    def record_failed_request(url: str, failure: str, *, policy_blocked: bool = False) -> None:
        if failed_requests and failed_requests[-1].get("url") == url and failed_requests[-1].get("policy_blocked"):
            return
        failed_requests.append({"url": url, "failure": failure[:500], **({"policy_blocked": True} if policy_blocked else {})})

    async def route_with_policy(route: Any) -> None:
        allowed, reason = await evaluate_url_policy(settings, route.request.url, dns_cache)
        if allowed and settings.browser_network_policy == "local-assets" and route.request.method.upper() not in {"GET", "HEAD"}:
            allowed, reason = False, "approved asset hosts allow GET and HEAD requests only"
        if allowed:
            await route.continue_()
        else:
            record_failed_request(route.request.url, reason, policy_blocked=True)
            await route.abort("blockedbyclient")

    async def route_websocket(route: Any) -> None:
        allowed, _ = await evaluate_url_policy(settings, route.url, dns_cache)
        if allowed:
            await route.connect_to_server()
        else:
            await route.close(code=1008, reason="Blocked by browser network policy")

    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel="msedge", headless=True)
            context = await browser.new_context(service_workers="block")
            await context.clear_permissions()
            if settings.browser_network_policy != "unrestricted":
                await context.route("**/*", route_with_policy)
                await context.route_web_socket("**/*", route_websocket)
            page = await context.new_page()
            page.on("console", lambda msg: console_messages.append({"type": msg.type, "text": msg.text}))
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on("requestfailed", lambda req: record_failed_request(req.url, str(req.failure)))
            page.on("response", lambda response: http_errors.append({"url": response.url, "status": response.status}) if response.status >= 400 else None)
            await page.goto(url, wait_until="networkidle", timeout=timeout_ms)
            final_url = page.url
            title = await page.title()
            text_excerpt = (await page.locator("body").inner_text(timeout=3000))[:4000]
            if settings.browser_capture_screenshots:
                await page.screenshot(path=str(screenshot_path), type="jpeg", quality=82, full_page=True)
                screenshot = screenshot_rel
            await context.close()
            await browser.close()
    except Exception as exc:
        return {
            "ok": False,
            "operation": "check_html_file",
            "path": rel_target,
            "url": url,
            "interactive_url": url,
            "browser_open_workspace_file_args": {"path": rel_target},
            "browser_open_args": {"url": url},
            "next_step": interactive_guidance,
            "error": str(exc),
            "console": console_messages,
            "page_errors": page_errors,
            "failed_requests": failed_requests[:20],
            "http_errors": http_errors[:20],
            "diagnostics_passed": False,
            "duration": round(time.perf_counter() - start, 3),
        }
    return {
        "ok": not (page_errors or failed_requests or http_errors or any(item["type"] == "error" for item in console_messages)),
        "diagnostics_passed": not (page_errors or failed_requests or http_errors or any(item["type"] == "error" for item in console_messages)),
        "operation": "check_html_file",
        "path": rel_target,
        "url": url,
        "interactive_url": url,
        "browser_open_workspace_file_args": {"path": rel_target},
        "browser_open_args": {"url": url},
        "next_step": interactive_guidance,
        "final_url": final_url,
        "title": title,
        "text_excerpt": text_excerpt,
        "console": console_messages[:50],
        "page_errors": page_errors,
        "failed_requests": failed_requests[:20],
        "http_errors": http_errors[:20],
        "screenshot_path": screenshot,
        "screenshot_url": f"/api/workspace/raw?path={quote(screenshot)}" if screenshot else "",
        "duration": round(time.perf_counter() - start, 3),
    }


def is_local_browser_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme in {"file", "data", "blob", "about"}:
        return True
    if parsed.scheme in {"http", "https", "ws", "wss"}:
        host = (parsed.hostname or "").lower()
        return host in {"localhost", "127.0.0.1", "::1"}
    return False


def execute_mutation(
    settings: AppSettings,
    action_type: str,
    payload: dict[str, Any],
    chat_id: str | None = None,
    action_id: str | None = None,
) -> dict[str, Any]:
    sandbox = WorkspaceSandbox(settings.workspace_root)
    paths = [item["path"] for item in payload.get("files", [])] if action_type == "image_sidecars" else [payload.get("path")]
    if action_type == "execution_permission":
        from ..execution import approve_permission
        return approve_permission(payload, chat_id)
    if action_type == "execution_changes":
        from ..execution_changes import apply_changes
        return apply_changes(settings, payload["execution_id"], chat_id, approved=True, action_id=action_id)
    before = {}
    if action_type != "delete_file":
        for path in paths:
            if path:
                target = sandbox.resolve(path, for_write=True)
                target = sandbox.resolve(target)
                stamp = file_provenance.fingerprint(target)
                before[target] = (stamp, file_provenance.owned(sandbox, target, stamp) if stamp else False)
    result = _execute_mutation(settings, action_type, payload, chat_id, action_id)
    if result.get("ok") and before:
        changes = []
        for target, (stamp, was_owned) in before.items():
            after = file_provenance.record(sandbox, target, stamp, was_owned)
            changes.append({"path": sandbox.relative(target), "before_sha256": (stamp or {}).get("sha256"),
                            "sha256": (after or {}).get("sha256")})
        result["file_versions"] = changes
    return result


def _execute_mutation(
    settings: AppSettings, action_type: str, payload: dict[str, Any],
    chat_id: str | None = None, action_id: str | None = None,
) -> dict[str, Any]:
    sandbox = WorkspaceSandbox(settings.workspace_root)
    chat = db.get_chat(chat_id) if chat_id else None
    workspace_id = chat["workspace_id"] if chat else db.active_workspace()["id"]
    if action_type == "execution_file":
        from ..execution_changes import publish_file
        return publish_file(settings, payload, chat_id, action_id)
    if action_type == "copy_skill_resource":
        from ..skill_runtime import file_hash
        target = sandbox.resolve(payload["path"], for_write=True)
        if target.exists() and not target.is_file():
            raise WorkspaceError("The skill copy destination is no longer a file.")
        staged = sandbox.resolve(payload["staged_path"], must_exist=True)
        if file_hash(staged) != payload["staged_sha256"]:
            raise WorkspaceError("Staged skill asset changed; request a fresh copy and approval.")
        if (file_hash(target) if target.is_file() else None) != payload["original_sha256"]:
            raise WorkspaceError("Destination changed while the skill copy was pending.")
        existed = target.exists()
        backup = backup_target(settings, workspace_id, chat_id, action_id, action_type, target) if existed else None
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            shutil.copyfile(staged, temporary)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        return {"ok": True, "operation": action_type, "path": sandbox.relative(target),
                "bytes": target.stat().st_size, "backup": backup,
                "change_type": "modified" if existed else "created"}
    if action_type == "write_file":
        target = sandbox.resolve(payload["path"], for_write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        content = normalize_tool_file_content(target, str(payload.get("content") or ""))
        if should_reject_empty_write(target, content, payload):
            raise WorkspaceError("Refusing to write an empty code/document file. Provide content or pass allow_empty=true intentionally.")
        existed = target.exists()
        backup = backup_target(settings, workspace_id, chat_id, action_id, action_type, target) if existed else None
        before = target.read_text(encoding="utf-8", errors="replace") if existed else None
        target.write_text(content, encoding="utf-8")
        result = {
            "ok": True,
            "path": sandbox.relative(target),
            "operation": "write_file",
            "change_type": "modified" if existed else "created",
            "previous_bytes": len(before.encode("utf-8")) if before is not None else 0,
            "bytes": len(content.encode("utf-8")),
        }
        if backup:
            result["backup"] = backup
        return result

    if action_type == "image_sidecars":
        validated = image_sessions.validate_sidecar_action(payload, chat_id)
        staged: list[tuple[Path, Path, dict[str, str]]] = []
        stage_root = sandbox.resolve(f".agent_runs/image_sessions/{payload['session_id']}/pending-{action_id or uuid.uuid4().hex}", for_write=True)
        stage_root.mkdir(parents=True, exist_ok=True)
        try:
            for index, item in enumerate(validated["files"]):
                target = sandbox.resolve(item["path"], for_write=True)
                target.parent.mkdir(parents=True, exist_ok=True)
                temp = stage_root / f"{index:04d}.txt"
                temp.write_text(item["content"].strip() + "\n", encoding="utf-8")
                staged.append((target, temp, item))
            backups = []
            existed_paths = {target: target.exists() for target, _, _ in staged}
            for target, _, _ in staged:
                if target.exists():
                    backup = backup_target(settings, workspace_id, chat_id, action_id, action_type, target)
                    if backup:
                        backups.append(backup)
            written = []
            for target, temp, item in staged:
                shutil.move(str(temp), str(target))
                written.append({
                    "image_path": item["image_path"],
                    "path": sandbox.relative(target),
                    "bytes": target.stat().st_size,
                    "change_type": "modified" if existed_paths[target] else "created",
                })
            completion = image_sessions.finalize_sidecar_action(payload)
            return {
                "ok": True,
                "operation": "image_sidecars",
                "session_id": payload["session_id"],
                "batch_id": payload["batch_id"],
                "files": written,
                "backups": backups,
                "completion": completion,
                **completion,
            }
        finally:
            if stage_root.exists():
                shutil.rmtree(stage_root, ignore_errors=True)

    if action_type == "finish_file_write":
        target = sandbox.resolve(payload["path"], for_write=True)
        if target.exists():
            target = sandbox.resolve(target, must_exist=True)
        if "original_sha256" in payload:
            actual = hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
            if actual != payload["original_sha256"]:
                raise WorkspaceError("Destination changed since this write began. Staged content was kept; inspect both versions before starting a new write.")
        staged = sandbox.resolve(payload["staged_path"], must_exist=True)
        if not staged.is_file():
            raise WorkspaceError("Staged write content is not a file.")
        raw = staged.read_bytes()
        if payload.get("staged_sha256") and hashlib.sha256(raw).hexdigest() != payload["staged_sha256"]:
            raise WorkspaceError("Staged content changed after finalization was requested; request a new approval.")
        content = raw.decode("utf-8")
        if not payload.get("preserve_bytes"):
            content = normalize_tool_file_content(target, content)
        if should_reject_empty_write(target, content, payload):
            raise WorkspaceError("Refusing to finish an empty staged write for a code/document file. Append content first or pass allow_empty=true intentionally.")
        staged.write_bytes(content.encode("utf-8"))
        target.parent.mkdir(parents=True, exist_ok=True)
        existed = target.exists()
        backup = backup_target(settings, workspace_id, chat_id, action_id, action_type, target) if existed else None
        before = target.read_text(encoding="utf-8", errors="replace") if existed else None
        staged.replace(target)
        result = {
            "ok": True,
            "path": sandbox.relative(target),
            "operation": "finish_file_write",
            "change_type": "modified" if existed else "created",
            "previous_bytes": len(before.encode("utf-8")) if before is not None else 0,
            "bytes": target.stat().st_size,
        }
        if backup:
            result["backup"] = backup
        return result

    if action_type == "start_file_write":
        target = sandbox.resolve(payload["path"], for_write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        backup = backup_target(settings, workspace_id, chat_id, action_id, action_type, target) if target.exists() else None
        before = target.read_text(encoding="utf-8", errors="replace") if target.exists() else None
        target.write_text("", encoding="utf-8")
        result = {
            "ok": True,
            "path": sandbox.relative(target),
            "operation": "start_file_write",
            "previous_bytes": len(before.encode("utf-8")) if before is not None else 0,
            "bytes": 0,
            "message": "File created/truncated. Continue with append_file_chunk.",
        }
        if backup:
            result["backup"] = backup
        return result

    if action_type == "append_file_chunk":
        target = sandbox.resolve(payload["path"], for_write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        content = str(payload.get("content") or "")
        with target.open("a", encoding="utf-8", newline="") as handle:
            handle.write(content)
        return {
            "ok": True,
            "path": sandbox.relative(target),
            "operation": "append_file_chunk",
            "bytes": len(content.encode("utf-8")),
            "total_bytes": target.stat().st_size,
        }

    if action_type == "replace_in_file":
        target = sandbox.resolve(payload["path"], must_exist=True)
        backup = backup_target(settings, workspace_id, chat_id, action_id, action_type, target)
        text, _ = read_text_file(target, max_bytes=max(settings.max_file_bytes, target.stat().st_size))
        old_text = str(payload.get("old_text") or "")
        new_text = str(payload.get("new_text") or "")
        updated = replace_compatible_text(text, old_text, new_text)
        target.write_text(updated, encoding="utf-8", newline="")
        return {
            "ok": True,
            "path": sandbox.relative(target),
            "operation": "replace_in_file",
            "change_type": "modified",
            "replacements": 1,
            "backup": backup,
        }

    if action_type == "apply_patch":
        target = sandbox.resolve(payload["path"], must_exist=True)
        backup = backup_target(settings, workspace_id, chat_id, action_id, action_type, target)
        text, _ = read_text_file(target, max_bytes=max(settings.max_file_bytes, target.stat().st_size))
        updated, replacements = apply_text_edits(text, payload.get("edits"))
        target.write_text(updated, encoding="utf-8", newline="")
        return {
            "ok": True,
            "path": sandbox.relative(target),
            "operation": "apply_patch",
            "change_type": "modified",
            "replacements": replacements,
            "backup": backup,
        }

    if action_type == "delete_file":
        deletion = file_provenance.deletion_policy(settings, sandbox, payload["path"])
        if deletion["needs_confirmation"] and not action_id:
            raise WorkspaceError("Deleting existing or externally modified files requires UI confirmation.")
        target = sandbox.resolve(payload["path"], must_exist=True)
        if target == sandbox.root:
            raise WorkspaceError("Refusing to delete the workspace root.")
        rel = sandbox.relative(target)
        backup = backup_target(settings, workspace_id, chat_id, action_id, action_type, target)
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        file_provenance.forget(sandbox, deletion["files"])
        return {"ok": True, "path": rel, "operation": "delete_file", "change_type": "deleted", "backup": backup}

    raise WorkspaceError(f"Unknown action type: {action_type}")


def normalize_web_results(content: Any, include_paid_metadata: bool = False) -> list[dict[str, Any]]:
    raw_items: list[Any]
    if isinstance(content, dict):
        for key in ("results", "items", "data"):
            if isinstance(content.get(key), list):
                raw_items = content[key]
                break
        else:
            if isinstance(content.get("output"), list):
                extracted = []
                for item in content["output"]:
                    if not isinstance(item, dict):
                        continue
                    if item.get("type") == "tool_call" and item.get("output"):
                        extracted.extend(extract_result_items(item["output"]))
                    elif item.get("type") == "message" and item.get("content"):
                        extracted.extend(extract_result_items(item["content"]))
                raw_items = extracted or [content]
            else:
                raw_items = [content]
    elif isinstance(content, list):
        raw_items = content
    else:
        raw_items = extract_result_items(content) or [{"snippet": str(content)}]
    normalized = []
    for item in raw_items[:10]:
        if isinstance(item, dict):
            title = item.get("title") or item.get("name") or item.get("source") or "Result"
            url = item.get("url") or item.get("link") or item.get("href") or ""
            snippet = item.get("snippet") or item.get("content") or item.get("text") or item.get("summary") or item.get("description") or ""
            result = {
                "title": str(title),
                "url": str(url),
                "snippet": str(snippet),
                "source": item.get("source") or "",
                "relevance_score": item.get("relevance_score"),
                "publication_date": item.get("publication_date"),
            }
            if include_paid_metadata:
                result["price"] = item.get("price")
            normalized.append(result)
        else:
            normalized.append({"title": "Result", "url": "", "snippet": str(item), "source": ""})
    return normalized


def normalize_content_results(content: Any) -> list[dict[str, Any]]:
    if not isinstance(content, dict):
        return [{"url": "", "status": "unknown", "title": "Result", "content": str(content)}]
    results = content.get("results")
    if not isinstance(results, list):
        return []
    normalized = []
    for item in results:
        if not isinstance(item, dict):
            continue
        normalized.append({
            "url": str(item.get("url") or ""),
            "status": str(item.get("status") or ""),
            "title": str(item.get("title") or item.get("url") or "Result"),
            "description": str(item.get("description") or ""),
            "content": str(item.get("content") or ""),
            "source": item.get("source") or "",
            "source_type": item.get("source_type") or "",
            "price": item.get("price"),
            "length": item.get("length"),
            "screenshot_url": item.get("screenshot_url"),
        })
    return normalized


async def builtin_duckduckgo_search(query: str, max_results: int = 5) -> dict[str, Any]:
    if not query.strip():
        return {"results": []}
    headers = {
        "User-Agent": "Mozilla/5.0 LocalLMAgent/1.0",
        "Accept": "text/html,application/xhtml+xml",
    }
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers=headers) as client:
            response = await client.get("https://html.duckduckgo.com/html/", params={"q": query})
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise WorkspaceError(f"Built-in DuckDuckGo search failed ({type(exc).__name__}): {exc}. No other search provider was used.") from exc
    if response.status_code == 202 or "challenge-form" in response.text or "anomaly.js" in response.text:
        raise WorkspaceError("DuckDuckGo returned a bot challenge instead of search results. Try again later; no other search provider was used.")
    parser = DuckDuckGoHTMLParser(max_results=max_results)
    parser.feed(response.text)
    if not parser.results and "no-results" not in response.text and "No results found" not in response.text:
        raise WorkspaceError("DuckDuckGo returned an unrecognized page without search results. No other search provider was used.")
    return {"results": parser.results}


async def valyu_search(settings: AppSettings, query: str, max_results: int = 5) -> dict[str, Any]:
    token = settings.valyu_api_key.strip()
    if not token:
        raise WorkspaceError("Valyu web search is selected, but no Valyu API token is configured.")
    body: dict[str, Any] = {
        "query": query,
        "max_num_results": max(1, min(20, int(max_results or 5))),
        "search_type": settings.valyu_search_type or "web",
        "response_length": settings.valyu_response_length or "short",
        "is_tool_call": True,
    }
    if settings.valyu_search_max_price is not None:
        body["max_price"] = settings.valyu_search_max_price
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(
            "https://api.valyu.ai/v1/search",
            headers=valyu_headers(token),
            json=body,
        )
        response.raise_for_status()
        return response.json()


async def valyu_contents(settings: AppSettings, args: dict[str, Any]) -> dict[str, Any]:
    token = settings.valyu_api_key.strip()
    if not token:
        raise WorkspaceError("extract_url_content requires a Valyu API token in settings.")
    urls = [str(url).strip() for url in args.get("urls") or [] if str(url).strip()]
    if not urls:
        raise WorkspaceError("extract_url_content requires at least one URL.")
    body: dict[str, Any] = {
        "urls": urls[:5],
        "response_length": args.get("response_length") or settings.valyu_response_length or "short",
        "summary": args.get("summary", False),
        "screenshot": bool(args.get("screenshot") or False),
    }
    if settings.valyu_contents_max_price_dollars is not None:
        body["max_price_dollars"] = settings.valyu_contents_max_price_dollars
    async with httpx.AsyncClient(timeout=90) as client:
        response = await client.post(
            "https://api.valyu.ai/v1/contents",
            headers=valyu_headers(token),
            json=body,
        )
        response.raise_for_status()
        return response.json()


def valyu_headers(token: str) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "X-API-Key": token,
    }


class DuckDuckGoHTMLParser(HTMLParser):
    def __init__(self, max_results: int = 5):
        super().__init__(convert_charrefs=True)
        self.max_results = max(1, min(10, max_results))
        self.results: list[dict[str, str]] = []
        self._seen_urls: set[str] = set()
        self._active_link: dict[str, Any] | None = None
        self._active_snippet: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key: value or "" for key, value in attrs}
        css_class = attr.get("class", "")
        if tag == "a":
            href = attr.get("href", "")
            if self._looks_like_result_link(href, css_class):
                self._active_link = {"url": clean_duckduckgo_url(href), "text": []}
        if tag in {"a", "div", "span", "td"} and self._looks_like_snippet(css_class):
            self._active_snippet = []

    def handle_data(self, data: str) -> None:
        if self._active_link is not None:
            self._active_link["text"].append(data)
        if self._active_snippet is not None:
            self._active_snippet.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._active_link is not None:
            title = normalize_space(" ".join(self._active_link["text"]))
            url = str(self._active_link["url"])
            self._active_link = None
            if title and self._is_allowed_url(url) and url not in self._seen_urls:
                self._seen_urls.add(url)
                self.results.append({"title": title, "url": url, "snippet": "", "source": "DuckDuckGo"})
        if tag in {"a", "div", "span", "td"} and self._active_snippet is not None:
            snippet = normalize_space(" ".join(self._active_snippet))
            self._active_snippet = None
            if snippet and self.results and not self.results[-1].get("snippet"):
                self.results[-1]["snippet"] = snippet

    def _looks_like_result_link(self, href: str, css_class: str) -> bool:
        if len(self.results) >= self.max_results:
            return False
        if "result__a" in css_class or "result-link" in css_class:
            return True
        return "uddg=" in href

    def _looks_like_snippet(self, css_class: str) -> bool:
        return "result__snippet" in css_class or "result-snippet" in css_class

    def _is_allowed_url(self, url: str) -> bool:
        parsed = urlparse(url)
        return parsed.scheme in {"http", "https"} and "duckduckgo.com" not in parsed.netloc


def clean_duckduckgo_url(url: str) -> str:
    if url.startswith("//"):
        url = f"https:{url}"
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    if "uddg" in query and query["uddg"]:
        return unquote(query["uddg"][0])
    return url


def normalize_space(text: str) -> str:
    return " ".join(text.split())


def normalize_tool_file_content(target: Path, content: str) -> str:
    if target.suffix.lower() not in FENCE_UNWRAP_EXTENSIONS:
        return content
    text = content.strip()
    if not text.startswith("``"):
        return content
    first_line, separator, rest = text.partition("\n")
    if not separator:
        return content
    fence = ""
    for char in first_line:
        if char == "`":
            fence += char
        else:
            break
    if len(fence) < 2:
        return content
    body = rest
    lines = body.splitlines()
    if lines and lines[-1].strip() == fence:
        body = "\n".join(lines[:-1])
        if rest.endswith("\n"):
            body += "\n"
    return body


def should_reject_empty_write(target: Path, content: str, payload: dict[str, Any]) -> bool:
    if payload.get("allow_empty") is True:
        return False
    return target.suffix.lower() in NON_EMPTY_WRITE_EXTENSIONS and not content.strip()


def decode_tool_text(text: str) -> str:
    return text.replace("{{LT}}", "<").replace("{{GT}}", ">")


def decode_payload_markers(value: Any) -> Any:
    if isinstance(value, str):
        return decode_tool_text(value)
    if isinstance(value, list):
        return [decode_payload_markers(item) for item in value]
    if isinstance(value, dict):
        return {key: decode_payload_markers(item) for key, item in value.items()}
    return value


def slice_read_content(text: str, args: dict[str, Any], default_max_chars: int) -> tuple[str, dict[str, Any]]:
    total_chars = len(text)
    requested_max = args.get("max_chars")
    max_chars = clamp_int(requested_max, default=min(default_max_chars, total_chars or default_max_chars), minimum=1, maximum=max(1, default_max_chars))
    if args.get("tail"):
        start = max(0, total_chars - max_chars)
    else:
        start = clamp_int(args.get("start_char"), default=0, minimum=0, maximum=max(0, total_chars))
    end = min(total_chars, start + max_chars)
    content = text[start:end]
    range_info = {
        "start_char": start,
        "end_char": end,
        "total_chars_returned_by_reader": total_chars,
        "tail": bool(args.get("tail")),
        "partial": start > 0 or end < total_chars,
    }
    return content, range_info


def make_read_result(
    path: str,
    kind: str,
    content: str,
    source_truncated: bool,
    range_info: dict[str, Any],
) -> dict[str, Any]:
    partial = bool(range_info.get("partial"))
    result = {
        "ok": True,
        "path": path,
        "kind": kind,
        "content": content,
        "truncated": bool(source_truncated),
        "source_truncated": bool(source_truncated),
        "partial": partial,
        "range": range_info,
    }
    if partial:
        result["range_note"] = (
            f"Requested character range {range_info['start_char']}:{range_info['end_char']} was returned successfully. "
            "This is a partial range, not a read failure or stale cache. Request another start_char/tail range only if needed."
        )
    return result


def preferred_line_ending(text: str) -> str:
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    cr = text.count("\r") - crlf
    if crlf >= lf and crlf >= cr and crlf:
        return "\r\n"
    if lf >= cr and lf:
        return "\n"
    if cr:
        return "\r"
    return "\n"


def adapt_line_endings(text: str, line_ending: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", line_ending)


def compatible_fragment(text: str, fragment: str) -> tuple[str, str]:
    if fragment in text:
        return fragment, preferred_line_ending(text)
    line_ending = preferred_line_ending(text)
    adapted = adapt_line_endings(fragment, line_ending)
    if adapted in text:
        return adapted, line_ending
    raise WorkspaceError("Exact old_text was not found in the file, including after newline-style normalization.")


def replace_compatible_text(text: str, old_text: str, new_text: str) -> str:
    if not old_text:
        raise WorkspaceError("old_text cannot be empty.")
    matched, line_ending = compatible_fragment(text, old_text)
    replacement = adapt_line_endings(new_text, line_ending)
    if matched == replacement:
        raise WorkspaceError("Requested replacement is a no-op: old_text and new_text are identical after newline normalization.")
    return text.replace(matched, replacement, 1)


def extract_result_items(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return normalize_dict_payload(value)
    text = str(value)
    try:
        parsed = json.loads(text)
        return normalize_dict_payload(parsed)
    except (TypeError, ValueError):
        return [{"snippet": text}] if text.strip() else []


def normalize_dict_payload(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("results", "items", "data"):
            if isinstance(payload.get(key), list):
                return payload[key]
        return [payload]
    return [{"snippet": str(payload)}]


def backup_target(
    settings: AppSettings,
    workspace_id: str,
    chat_id: str | None,
    action_id: str | None,
    operation: str,
    target: Path,
) -> dict[str, Any]:
    sandbox = WorkspaceSandbox(settings.workspace_root)
    if not target.exists():
        return {}
    rel = sandbox.relative(target)
    stamp = db.now_iso().replace(":", "-").replace(".", "-")
    backup_root = sandbox.root / ".agent_backups" / stamp
    backup_path = backup_root / rel
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    kind = "directory" if target.is_dir() else "file"
    if target.is_dir():
        shutil.copytree(target, backup_path)
    else:
        shutil.copy2(target, backup_path)
    backup = db.create_backup(
        workspace_id=workspace_id,
        chat_id=chat_id,
        action_id=action_id,
        operation=operation,
        original_path=rel,
        backup_path=sandbox.relative(backup_path),
        original_kind=kind,
    )
    return backup


def restore_backup(settings: AppSettings, backup_id: str) -> dict[str, Any]:
    backup = db.get_backup(backup_id)
    if not backup:
        raise WorkspaceError("Backup not found.")
    sandbox = WorkspaceSandbox(settings.workspace_root)
    source = sandbox.resolve(backup["backup_path"], must_exist=True)
    target = sandbox.resolve(backup["original_path"], for_write=True)
    if target.exists():
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, target)
    else:
        shutil.copy2(source, target)
    db.mark_backup_restored(backup_id)
    return {"ok": True, "backup_id": backup_id, "path": sandbox.relative(target)}


def preview_mutation(settings: AppSettings, action_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    sandbox = WorkspaceSandbox(settings.workspace_root)
    try:
        if action_type == "copy_skill_resource":
            target = sandbox.resolve(payload["path"], for_write=True)
            staged = sandbox.resolve(payload["staged_path"], must_exist=True)
            return {"ok": True, "operation": action_type, "path": sandbox.relative(target),
                    "summary": f"Copy skill asset {payload['resource']} ({staged.stat().st_size:,} bytes). Existing files are backed up.",
                    "diff": "", "diff_truncated": False}
        if action_type == "image_sidecars":
            validated = image_sessions.validate_sidecar_action(payload)
            diffs: list[str] = []
            for item in validated["files"]:
                target = sandbox.resolve(item["path"], for_write=True)
                old_text = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
                preview = make_text_diff_preview(
                    operation="modify" if target.exists() else "create",
                    path=sandbox.relative(target),
                    old_text=old_text,
                    new_text=item["content"].strip() + "\n",
                    old_truncated=False,
                    new_truncated=False,
                )
                diffs.append(preview.get("diff") or "")
            combined = "\n".join(diffs)
            return {
                "ok": True,
                "operation": "image_sidecars",
                "path": f"{len(validated['files'])} caption sidecars",
                "summary": f"Create or update {len(validated['files'])} matching caption sidecars.",
                "diff": combined[:MAX_DIFF_CHARS],
                "diff_truncated": len(combined) > MAX_DIFF_CHARS,
            }
        if action_type == "write_file":
            target = sandbox.resolve(payload["path"], for_write=True)
            new_text = str(payload.get("content") or "")
            old_text = ""
            exists = target.exists()
            if exists:
                old_text, old_truncated = read_text_file(
                    target,
                    max_bytes=max(settings.max_file_bytes, target.stat().st_size),
                )
            else:
                old_truncated = False
            return make_text_diff_preview(
                operation="modify" if exists else "create",
                path=sandbox.relative(target),
                old_text=old_text,
                new_text=new_text,
                old_truncated=old_truncated,
                new_truncated=False,
            )

        if action_type == "finish_file_write":
            target = sandbox.resolve(payload["path"], for_write=True)
            staged = sandbox.resolve(payload["staged_path"], must_exist=True)
            new_text, new_truncated = read_text_file(
                staged,
                max_bytes=max(settings.max_file_bytes, staged.stat().st_size),
            )
            old_text = ""
            exists = target.exists()
            if exists:
                old_text, old_truncated = read_text_file(
                    target,
                    max_bytes=max(settings.max_file_bytes, target.stat().st_size),
                )
            else:
                old_truncated = False
            return make_text_diff_preview(
                operation="modify" if exists else "create",
                path=sandbox.relative(target),
                old_text=old_text,
                new_text=new_text,
                old_truncated=old_truncated,
                new_truncated=new_truncated,
            )

        if action_type == "start_file_write":
            target = sandbox.resolve(payload["path"], for_write=True)
            old_text = ""
            exists = target.exists()
            if exists:
                old_text, old_truncated = read_text_file(
                    target,
                    max_bytes=max(settings.max_file_bytes, target.stat().st_size),
                )
            else:
                old_truncated = False
            return make_text_diff_preview(
                operation="truncate" if exists else "create",
                path=sandbox.relative(target),
                old_text=old_text,
                new_text="",
                old_truncated=old_truncated,
                new_truncated=False,
            )

        if action_type == "append_file_chunk":
            target = sandbox.resolve(payload["path"], for_write=True)
            old_text = ""
            if target.exists():
                old_text, old_truncated = read_text_file(
                    target,
                    max_bytes=max(settings.max_file_bytes, target.stat().st_size),
                )
            else:
                old_truncated = False
            new_text = old_text + str(payload.get("content") or "")
            return make_text_diff_preview(
                operation="append",
                path=sandbox.relative(target),
                old_text=old_text,
                new_text=new_text,
                old_truncated=old_truncated,
                new_truncated=False,
            )

        if action_type == "replace_in_file":
            target = sandbox.resolve(payload["path"], must_exist=True)
            old_text, old_truncated = read_text_file(
                target,
                max_bytes=max(settings.max_file_bytes, target.stat().st_size),
            )
            old_fragment = str(payload.get("old_text") or "")
            new_fragment = str(payload.get("new_text") or "")
            try:
                new_text = replace_compatible_text(old_text, old_fragment, new_fragment)
            except WorkspaceError as exc:
                return {
                    "ok": False,
                    "operation": "replace",
                    "path": sandbox.relative(target),
                    "error": str(exc),
                }
            return make_text_diff_preview(
                operation="replace",
                path=sandbox.relative(target),
                old_text=old_text,
                new_text=new_text,
                old_truncated=old_truncated,
                new_truncated=False,
            )

        if action_type == "apply_patch":
            target = sandbox.resolve(payload["path"], must_exist=True)
            old_text, old_truncated = read_text_file(
                target,
                max_bytes=max(settings.max_file_bytes, target.stat().st_size),
            )
            new_text, _ = apply_text_edits(old_text, payload.get("edits"))
            return make_text_diff_preview(
                operation="patch",
                path=sandbox.relative(target),
                old_text=old_text,
                new_text=new_text,
                old_truncated=old_truncated,
                new_truncated=False,
            )

        if action_type == "delete_file":
            target = sandbox.resolve(payload["path"], must_exist=True)
            if target == sandbox.root:
                raise WorkspaceError("Refusing to delete the workspace root.")
            rel = sandbox.relative(target)
            if target.is_dir():
                entries = []
                for child in sorted(target.rglob("*"))[:200]:
                    entries.append(str(child.relative_to(sandbox.root)).replace("\\", "/"))
                return {
                    "ok": True,
                    "operation": "delete",
                    "path": rel,
                    "kind": "directory",
                    "summary": f"Delete directory with {len(entries)} listed item(s).",
                    "directory_entries": entries,
                    "truncated": len(entries) >= 200,
                }
            kind = classify(target)
            if kind == "binary" or kind == "image":
                return {
                    "ok": True,
                    "operation": "delete",
                    "path": rel,
                    "kind": kind,
                    "summary": f"Delete {kind} file ({target.stat().st_size} bytes).",
                }
            old_text, old_truncated = read_text_file(
                target,
                max_bytes=max(settings.max_file_bytes, target.stat().st_size),
            )
            return make_text_diff_preview(
                operation="delete",
                path=rel,
                old_text=old_text,
                new_text="",
                old_truncated=old_truncated,
                new_truncated=False,
            )

        return {"ok": False, "operation": action_type, "error": f"No preview available for {action_type}."}
    except Exception as exc:
        return {"ok": False, "operation": action_type, "error": str(exc)}


def apply_text_edits(text: str, edits_payload: Any) -> tuple[str, int]:
    if not isinstance(edits_payload, list) or not edits_payload:
        raise WorkspaceError("apply_patch requires at least one edit.")
    updated = text
    replacements = 0
    for index, edit in enumerate(edits_payload, start=1):
        if not isinstance(edit, dict):
            raise WorkspaceError(f"Patch edit {index} is not an object.")
        old_text = str(edit.get("old_text") or "")
        new_text = str(edit.get("new_text") or "")
        replace_all = bool(edit.get("replace_all"))
        if not old_text:
            raise WorkspaceError(f"Patch edit {index} has empty old_text.")
        try:
            matched_text, line_ending = compatible_fragment(updated, old_text)
        except WorkspaceError as exc:
            raise WorkspaceError(f"Patch edit {index} {str(exc).removeprefix('Exact old_text ')}") from exc
        matches = updated.count(matched_text)
        if matches == 0:
            raise WorkspaceError(f"Patch edit {index} old_text was not found.")
        if matches > 1 and not replace_all:
            raise WorkspaceError(
                f"Patch edit {index} matched {matches} times. Use more surrounding context or set replace_all=true."
            )
        adapted_new_text = adapt_line_endings(new_text, line_ending)
        if matched_text == adapted_new_text:
            raise WorkspaceError(
                f"Patch edit {index} is a no-op: old_text and new_text are identical after newline normalization."
            )
        updated = updated.replace(matched_text, adapted_new_text) if replace_all else updated.replace(matched_text, adapted_new_text, 1)
        replacements += matches if replace_all else 1
    return updated, replacements


def make_text_diff_preview(
    operation: str,
    path: str,
    old_text: str,
    new_text: str,
    old_truncated: bool,
    new_truncated: bool,
) -> dict[str, Any]:
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
            lineterm="",
        )
    )
    diff = "\n".join(diff_lines)
    diff_truncated = len(diff) > MAX_DIFF_CHARS
    if diff_truncated:
        diff = diff[:MAX_DIFF_CHARS] + "\n... diff truncated ..."
    return {
        "ok": True,
        "operation": operation,
        "path": path,
        "kind": "text",
        "summary": summarize_diff(operation, path, old_lines, new_lines),
        "diff": diff,
        "old_line_count": len(old_lines),
        "new_line_count": len(new_lines),
        "old_truncated": old_truncated,
        "new_truncated": new_truncated,
        "diff_truncated": diff_truncated,
    }


def summarize_diff(operation: str, path: str, old_lines: list[str], new_lines: list[str]) -> str:
    if operation == "create":
        return f"Create {path} with {len(new_lines)} line(s)."
    if operation == "delete":
        return f"Delete {path}, removing {len(old_lines)} line(s)."
    added = max(0, len(new_lines) - len(old_lines))
    removed = max(0, len(old_lines) - len(new_lines))
    if added and removed:
        return f"Modify {path}: {added} net line(s) added and {removed} net line(s) removed."
    if added:
        return f"Modify {path}: {added} net line(s) added."
    if removed:
        return f"Modify {path}: {removed} net line(s) removed."
    return f"Modify {path}: line count unchanged."


def clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def select_pdf_pages(path: Path, args: dict[str, Any], hard_max_pages: int = 12) -> list[int]:
    with fitz.open(path) as doc:
        page_count = len(doc)
    raw_pages = args.get("pages")
    if isinstance(raw_pages, list) and raw_pages:
        pages = []
        for item in raw_pages:
            try:
                page = int(item)
            except (TypeError, ValueError):
                continue
            if 1 <= page <= page_count and page not in pages:
                pages.append(page)
        if not pages:
            raise WorkspaceError("No valid PDF pages were provided.")
        return pages[:hard_max_pages]
    start_page = clamp_int(args.get("start_page"), default=1, minimum=1, maximum=max(1, page_count))
    max_pages = clamp_int(args.get("max_pages"), default=3, minimum=1, maximum=hard_max_pages)
    end_page = min(page_count, start_page + max_pages - 1)
    return list(range(start_page, end_page + 1))


def render_pdf_pages(settings: AppSettings, rel_path: str, pages: list[int], dpi: int = 144) -> dict[str, Any]:
    sandbox = WorkspaceSandbox(settings.workspace_root)
    target = sandbox.resolve(rel_path, must_exist=True)
    if classify(target) != "pdf":
        raise WorkspaceError("PDF page rendering only works on PDF files.")
    scale = dpi / 72
    rendered: list[dict[str, Any]] = []
    with fitz.open(target) as doc:
        for page_number in pages:
            if page_number < 1 or page_number > len(doc):
                continue
            page = doc[page_number - 1]
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            png_bytes = pixmap.tobytes("png")
            rendered.append(
                {
                    "page": page_number,
                    "width": pixmap.width,
                    "height": pixmap.height,
                    "mime_type": "image/png",
                    "data_url": f"data:image/png;base64,{base64.b64encode(png_bytes).decode('ascii')}",
                }
            )
    if not rendered:
        raise WorkspaceError("No PDF pages could be rendered.")
    return {"path": sandbox.relative(target), "kind": "pdf_pages", "pages": rendered, "dpi": dpi}


def local_ocr_pdf_pages(path: Path, pages: list[int], dpi: int) -> dict[str, Any]:
    try:
        import pytesseract
    except ImportError:
        return {"ok": False, "error": "pytesseract is not installed."}
    scale = dpi / 72
    chunks: list[str] = []
    try:
        with fitz.open(path) as doc:
            for page_number in pages:
                if page_number < 1 or page_number > len(doc):
                    continue
                page = doc[page_number - 1]
                pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                image = Image.open(io.BytesIO(pixmap.tobytes("png")))
                text = pytesseract.image_to_string(image).strip()
                chunks.append(f"\n\n--- OCR Page {page_number} ---\n{text}")
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    content = "".join(chunks).strip()
    if not content:
        return {"ok": False, "error": "OCR produced no text."}
    return {"ok": True, "content": content}


def list_document_images(path: Path, max_images: int = 6) -> list[dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix not in {".docx", ".odt"}:
        return []
    try:
        with ZipFile(path) as archive:
            members = []
            for name in archive.namelist():
                normalized = name.replace("\\", "/")
                if suffix == ".docx" and not normalized.startswith("word/media/"):
                    continue
                if suffix == ".odt" and not normalized.startswith("Pictures/"):
                    continue
                mime_type = mimetypes.guess_type(normalized)[0]
                if mime_type and mime_type.startswith("image/"):
                    info = archive.getinfo(name)
                    members.append(
                        {
                            "name": Path(normalized).name,
                            "archive_path": normalized,
                            "mime_type": mime_type,
                            "size": info.file_size,
                        }
                    )
            return members[:max_images]
    except (BadZipFile, OSError):
        return []


def read_document_images(settings: AppSettings, rel_path: str, max_images: int = 6) -> dict[str, Any]:
    sandbox = WorkspaceSandbox(settings.workspace_root)
    target = sandbox.resolve(rel_path, must_exist=True)
    suffix = target.suffix.lower()
    if suffix not in {".docx", ".odt"}:
        raise WorkspaceError("Embedded image extraction is available for DOCX and ODT files.")
    images: list[dict[str, Any]] = []
    with ZipFile(target) as archive:
        for item in list_document_images(target, max_images=max_images):
            raw = archive.read(item["archive_path"])
            images.append(
                {
                    **item,
                    "data_url": f"data:{item['mime_type']};base64,{base64.b64encode(raw).decode('ascii')}",
                }
            )
    if not images:
        raise WorkspaceError("No embedded document images found.")
    return {"path": sandbox.relative(target), "kind": "document_images", "images": images}


def read_context_file(settings: AppSettings, rel_path: str) -> dict[str, Any]:
    sandbox = WorkspaceSandbox(settings.workspace_root)
    target = sandbox.resolve(rel_path, must_exist=True)
    kind = classify(target)
    rel = sandbox.relative(target)
    if kind == "image":
        image_payload = model_image_payload(target)
        return {
            "path": rel,
            "kind": kind,
            **image_payload,
        }
    if kind == "pdf":
        text, truncated = read_pdf_text(target, max_chars=settings.max_file_bytes)
        return {"path": rel, "kind": kind, "content": text, "truncated": truncated}
    if kind == "document":
        text, truncated = read_document_text(target, max_chars=settings.max_file_bytes)
        return {"path": rel, "kind": kind, "content": text, "truncated": truncated}
    text, truncated = read_text_file(target, max_bytes=settings.max_file_bytes)
    return {"path": rel, "kind": kind, "content": text, "truncated": truncated}


def model_image_payload(target: Path) -> dict[str, Any]:
    source_mime = mimetypes.guess_type(target.name)[0] or "image/png"
    if source_mime in {"image/png", "image/jpeg"}:
        encoded = base64.b64encode(target.read_bytes()).decode("ascii")
        return {
            "mime_type": source_mime,
            "source_mime_type": source_mime,
            "normalized": False,
            "data_url": f"data:{source_mime};base64,{encoded}",
        }

    with Image.open(target) as image:
        try:
            image.seek(0)
        except EOFError:
            pass
        has_alpha = image.mode in {"RGBA", "LA"} or "transparency" in image.info
        output = io.BytesIO()
        if has_alpha:
            image.convert("RGBA").save(output, format="PNG", optimize=True)
            mime_type = "image/png"
        else:
            image.convert("RGB").save(output, format="JPEG", quality=92, optimize=True)
            mime_type = "image/jpeg"
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return {
        "mime_type": mime_type,
        "source_mime_type": source_mime,
        "normalized": True,
        "data_url": f"data:{mime_type};base64,{encoded}",
    }
