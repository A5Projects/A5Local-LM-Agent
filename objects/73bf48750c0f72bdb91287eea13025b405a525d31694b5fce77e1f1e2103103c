from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator


APP_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = APP_ROOT / "data"
STATIC_DIR = APP_ROOT / "static"
DEFAULT_WORKSPACE = APP_ROOT / "workspace"
SETTINGS_PATH = DATA_DIR / "settings.json"
MODES_DIR = Path(__file__).resolve().parent / "modes"
DEFAULT_STOREPACKS = APP_ROOT / "libraries/godot/Storepacks"
DEFAULT_BLENDER = APP_ROOT / "runtime/blender/blender-5.3.0-windows-x64/blender.exe"

DEFAULT_BROWSER_ASSET_HOSTS = [
    "cdn.jsdelivr.net",
    "unpkg.com",
    "cdnjs.cloudflare.com",
    "esm.sh",
    "cdn.skypack.dev",
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "ajax.googleapis.com",
    "code.jquery.com",
    "cdn.tailwindcss.com",
    "cdn.babylonjs.com",
    "aframe.io",
]


ScyllaVoice = Literal["ariadne", "felix", "gwen", "ink", "kincade", "max", "orpheus",
                      "poppy", "priya", "rex", "scylla", "stone", "thistle", "tuesday"]
ScyllaQuality = Literal["standard", "detailed"]


class AppSettings(BaseModel):
    @field_validator("preview_allowed_local_origins")
    @classmethod
    def validate_preview_origins(cls, values):
        result = []
        for value in values:
            parsed = urlsplit(value.strip())
            if (parsed.scheme not in {"http", "https"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
                    or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
                raise ValueError("Preview local origins must be HTTP(S) loopback origins, including an optional port.")
            port = parsed.port
            host = "[::1]" if parsed.hostname == "::1" else parsed.hostname
            origin = f"{parsed.scheme}://{host}" + (f":{port}" if port else "")
            if origin not in result:
                result.append(origin)
        return result

    model_provider: Literal["lmstudio", "openai"] = "lmstudio"
    openai_base_url: str = "http://127.0.0.1:8080/v1"
    openai_api_key: str = ""
    openai_model: str = ""
    openai_context_tokens: int = Field(default=0, ge=0, le=2_000_000)
    openai_request_timeout_seconds: int = Field(default=900, ge=60, le=7200)
    lmstudio_base_url: str = "http://127.0.0.1:1234/v1"
    lmstudio_api_key: str = ""
    model: str = ""
    recent_models: list[str] = []
    unload_other_models_before_load: bool = False
    auto_eject_model_after_run: bool = False
    workspace_root: str = Field(default_factory=lambda: str(DEFAULT_WORKSPACE))
    active_mode: str = "plan"
    confirm_writes: bool = True
    confirm_deletes: bool = True
    allow_delete: bool = False
    allow_delete_agent_created: bool = True
    allow_web_search: bool = False
    web_search_provider: str = "lmstudio_mcp"
    web_search_endpoint: str = ""
    local_web_mcp_script: str = ""
    local_web_mcp_node: str = "node"
    local_web_mcp_timeout_seconds: int = Field(default=120, ge=10, le=300)
    local_web_mcp_max_chars: int = Field(default=12000, ge=1000, le=50000)
    lmstudio_web_search_plugin: str = "mcp/web-search"
    valyu_api_key: str = ""
    valyu_search_type: str = "web"
    valyu_response_length: str = "short"
    valyu_search_max_price: float | None = None
    valyu_contents_max_price_dollars: float | None = 0.05
    valyu_max_calls_per_turn: int = 3
    max_history_messages: int = 6
    max_tool_rounds: int = Field(default=20, ge=1, le=5000)
    auto_extend_tool_rounds: bool = True
    tool_round_hard_limit: int = Field(default=500, ge=1, le=5000)
    model_context_tokens: int = 0
    agent_completion_token_limit: int = 24_576
    staged_completion_token_limit: int = 32_768
    context_rollover_enabled: bool = True
    context_rollover_threshold_percent: int = 85
    context_rollover_summary_tokens: int = 6_144
    max_file_bytes: int = 300_000
    prefer_staged_writes: bool = True
    max_write_chunk_chars: int = 8000
    tool_result_verbosity: str = "normal"
    pdf_visual_max_pages: int = 4
    pdf_visual_dpi: int = 144
    pdf_ocr_max_pages: int = 4
    pdf_ocr_dpi: int = 180
    image_folder_handling: str = "auto"
    image_managed_threshold: int = 20
    image_batch_size: int = 8
    image_contact_sheet_size: int = 20
    image_model_max_edge: int = 1280
    image_model_high_edge: int = 2048
    allow_image_tools: bool = True
    allow_execution_tools: bool = False
    allow_video_tools: bool = False
    allow_blender_tools: bool = False
    allow_blender_live_tools: bool = False
    allow_godot_tools: bool = False
    godot_storepacks_dir: str = ""
    blender_executable: str = ""

    @field_validator("godot_storepacks_dir", "blender_executable")
    @classmethod
    def local_creative_path(cls, value, info):
        value = value.strip().strip('"').strip()
        if value:
            path = Path(value)
            if not path.is_absolute() or path.drive.startswith("\\") or ".." in path.parts or path == Path(path.anchor):
                raise ValueError("Use an absolute local path, not a network path or drive root.")
            if info.field_name == "blender_executable" and path.name.lower() != "blender.exe":
                raise ValueError("Select the trusted installation's blender.exe.")
        return value

    video_timeout_seconds: int = Field(default=900, ge=30, le=7200)
    video_render_concurrency: int = Field(default=2, ge=1, le=8)
    scylla_voice: ScyllaVoice = "felix"
    scylla_quality: ScyllaQuality = "detailed"
    scylla_pace: float = Field(default=-0.5, ge=-2, le=2)
    python_interpreter: str = ""
    skill_node_interpreter: str = "node"
    execution_timeout_seconds: int = 30
    execution_max_output_chars: int = 20_000
    execution_mode: Literal["sandboxed", "trusted"] = "sandboxed"
    execution_network_policy: Literal["offline", "approved-local"] = "approved-local"
    execution_allowed_local_origins: list[str] = Field(default_factory=list)
    execution_scope: str = "."
    execution_copy_limit_gib: int = Field(default=10, ge=1, le=1024)

    @model_validator(mode="before")
    @classmethod
    def initial_execution_origins(cls, data):
        if isinstance(data, dict) and "execution_allowed_local_origins" not in data:
            data = dict(data)
            origins = []
            for key, fallback in (("lmstudio_base_url", "http://127.0.0.1:1234/v1"), ("openai_base_url", "http://127.0.0.1:8080/v1")):
                parsed = urlsplit(data.get(key) or fallback)
                if parsed.scheme in {"http", "https"} and parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
                    host = "[::1]" if parsed.hostname == "::1" else parsed.hostname
                    port = parsed.port or (443 if parsed.scheme == "https" else 80)
                    if port != 8765:
                        origins.append(f"{parsed.scheme}://{host}:{port}")
            data["execution_allowed_local_origins"] = list(dict.fromkeys(origins))
        return data

    @field_validator("execution_allowed_local_origins")
    @classmethod
    def validate_execution_origins(cls, values):
        origins = cls.validate_preview_origins(values)
        if any((urlsplit(value).port or (443 if value.startswith("https:") else 80)) == 8765 for value in origins):
            raise ValueError("The agent control port cannot be approved for scripts.")
        return origins
    allow_browser_tools: bool = False
    browser_network_policy: str = "local-only"
    preview_network_policy: Literal["follow-browser", "local-only", "local-assets", "unrestricted"] = "local-only"
    preview_port: int = Field(default=8766, ge=1024, le=65535)
    preview_allowed_local_origins: list[str] = ["http://127.0.0.1:1234", "http://localhost:1234", "http://127.0.0.1:8080", "http://localhost:8080"]
    browser_idle_timeout_minutes: int = 30
    browser_action_timeout_seconds: int = 30
    browser_allowed_local_origins: list[str] = Field(
        default_factory=lambda: ["http://127.0.0.1:8765", "http://localhost:8765"]
    )
    browser_allowed_asset_hosts: list[str] = Field(default_factory=lambda: list(DEFAULT_BROWSER_ASSET_HOSTS))
    browser_capture_screenshots: bool = True
    browser_allow_downloads: bool = True
    browser_allow_local_uploads: bool = True
    browser_screenshot: bool = True
    lmstudio_request_timeout_seconds: int = 900
    temperature: float = 0.2
    extra_system_prompt_enabled: bool = False
    active_extra_system_prompt_id: str = ""

    @field_validator("openai_base_url")
    @classmethod
    def normalize_openai_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Server URL must be an HTTP or HTTPS address.")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Server URL must not contain credentials, a query, or a fragment.")
        return value if parsed.path else value + "/v1"

    @property
    def provider_label(self) -> str:
        return "OpenAI-compatible server" if self.model_provider == "openai" else "LM Studio"

    @property
    def server_base_url(self) -> str:
        return self.openai_base_url if self.model_provider == "openai" else self.lmstudio_base_url

    @property
    def server_api_key(self) -> str:
        return self.openai_api_key if self.model_provider == "openai" else self.lmstudio_api_key

    @property
    def request_model(self) -> str:
        return (self.openai_model if self.model_provider == "openai" else self.model).strip()

    @property
    def context_override_tokens(self) -> int:
        return self.openai_context_tokens if self.model_provider == "openai" else self.model_context_tokens

    @property
    def request_timeout_seconds(self) -> int:
        return self.openai_request_timeout_seconds if self.model_provider == "openai" else self.lmstudio_request_timeout_seconds

    @property
    def effective_web_search_provider(self) -> str:
        provider = self.web_search_provider.strip() or "lmstudio_mcp"
        if self.model_provider == "openai" and provider in {"lmstudio_mcp", "auto"} and not (provider == "auto" and self.web_search_endpoint):
            return "builtin_duckduckgo"
        return provider


def ensure_app_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DEFAULT_WORKSPACE.mkdir(parents=True, exist_ok=True)


def load_settings() -> AppSettings:
    ensure_app_dirs()
    if not SETTINGS_PATH.exists():
        settings = AppSettings()
        save_settings(settings)
        return settings
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        if data.get("preview_network_policy", "follow-browser") == "follow-browser":
            data["preview_network_policy"] = "local-only" if data.get("browser_network_policy", "local-only") == "local-only" else "local-assets"
        if "web_search_provider" not in data and data.get("web_search_endpoint"):
            data["web_search_provider"] = "http_adapter"
        if data.get("max_write_chunk_chars") == 2000:
            data["max_write_chunk_chars"] = 8000
        if data.get("browser_network_policy") == "allow-all":
            data["browser_network_policy"] = "unrestricted"
        if "browser_capture_screenshots" not in data and "browser_screenshot" in data:
            data["browser_capture_screenshots"] = bool(data.get("browser_screenshot"))
        return AppSettings(**data)
    except Exception:
        return AppSettings()


def save_settings(settings: AppSettings) -> AppSettings:
    ensure_app_dirs()
    SETTINGS_PATH.write_text(
        json.dumps(settings.model_dump(), indent=2),
        encoding="utf-8",
    )
    return settings


def update_settings(payload: dict[str, Any]) -> AppSettings:
    current = load_settings().model_dump()
    current.update(payload)
    settings = AppSettings(**current)
    return save_settings(settings)
