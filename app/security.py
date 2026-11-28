"""Keep credentials out of model-visible tool errors."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, quote, quote_plus, urlsplit


def is_credential_parameter(name: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", name.lower())
    return any(marker in normalized for marker in ("apikey", "token", "secret", "password", "authorization")) or normalized in {"key", "auth", "signature", "sig"}


def validate_search_adapter_endpoint(endpoint: str) -> None:
    parsed = urlsplit(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("HTTP adapter requires an HTTP or HTTPS endpoint.")
    if parsed.hostname.lower() == "mcp.valyu.ai":
        raise ValueError(
            "The Valyu MCP endpoint cannot be used as an HTTP search adapter. "
            "Select Valyu API and use its token field, or select Built-in DuckDuckGo."
        )
    if parsed.username or parsed.password or any(is_credential_parameter(key) for key, _ in parse_qsl(parsed.query)):
        raise ValueError("HTTP adapter URLs must not contain credentials. Use a provider with a dedicated token field.")


def redact_tool_error(error: Exception, settings) -> str:
    text = str(error)
    secrets = [getattr(settings, key, "") for key in ("valyu_api_key", "openai_api_key", "lmstudio_api_key")]
    try:
        endpoint = urlsplit(settings.web_search_endpoint)
        secrets.extend(value for key, value in parse_qsl(endpoint.query) if is_credential_parameter(key))
        if endpoint.password:
            secrets.append(endpoint.password)
    except ValueError:
        # Error reporting must still work if the saved endpoint is malformed.
        pass
    for secret in sorted(set(filter(None, secrets)), key=len, reverse=True):
        for value in {secret, quote(secret, safe=""), quote_plus(secret)}:
            text = text.replace(value, "[REDACTED]")
    # Also cover credentials in redirect URLs, not just configured credentials.
    text = re.sub(r"(?i)(https?://)[^\s/@]+:[^\s/@]+@", r"\1[REDACTED]@", text)
    def redact_parameter(match: re.Match) -> str:
        return match[1] + "[REDACTED]" if is_credential_parameter(match[2]) else match[0]
    return re.sub(r"([?&]([^=&#\s]+)=)([^&#\s\"'<>]+)", redact_parameter, text)
