"""Bounded inputs for emergency compaction of an already-oversized transcript."""
from __future__ import annotations

import json
from typing import Any

from .file_continuation import source_outline
from .lmstudio_client import context_safe_value, wire_messages


def summary_record_chunks(messages: list[dict[str, Any]], max_chars: int) -> list[str]:
    """Keep dialogue in chronological order instead of dropping all older turns.

    This path is used only if the transcript already exceeds the summary request's
    budget (e.g. a very large tool result or imported chat). Code is recoverable
    from files; preserve its symbols and location rather than re-summarizing every
    implementation line. Images remain pinned separately in the running context.
    """
    chunks: list[str] = []
    current = ""
    max_chars = max(2000, max_chars)
    for original in messages:
        if original.get("role") == "system" or original.get("_agent_transient"):
            # Original system instructions are supplied separately. Compacted
            # memory in additional system messages is data and must be merged.
            if original is messages[0] or original.get("_agent_transient"):
                continue
        message = wire_messages([original])[0]
        if original.get("_agent_staged_content"):
            source = str(message.get("content") or "")
            message["content"] = {
                "staged_session": original["_agent_staged_content"],
                "destination": original.get("_agent_staged_path"),
                "note": "Source retained on disk; read_staged_file while active or read_file after finalization retrieves exact ranges.",
                "outline": source_outline(source, 50),
                "tail": source[-1500:],
            }
        elif message.get("role") == "tool":
            try:
                result = json.loads(message.get("content") or "")
                if isinstance(result, dict) and isinstance(result.get("content"), str) and len(result["content"]) > 12000:
                    source = result.pop("content")
                    result.update(
                        source_chars=len(source), source_outline=source_outline(source, 40),
                        source_excerpt=source[:1500] + "\n[read the source for omitted middle]\n" + source[-1500:],
                    )
                    message["content"] = result
            except (ValueError, TypeError):
                pass
        record = json.dumps(context_safe_value(message), ensure_ascii=False, default=str) + "\n"
        # Oversized individual messages are fragmented, not silently discarded.
        while record:
            room = max_chars - len(current)
            current += record[:room]
            record = record[room:]
            if len(current) == max_chars:
                chunks.append(current)
                current = ""
    if current:
        chunks.append(current)
    return chunks
