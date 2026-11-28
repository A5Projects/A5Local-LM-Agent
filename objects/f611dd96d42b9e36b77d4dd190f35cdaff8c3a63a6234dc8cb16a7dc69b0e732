"""Conservative handling of reasoning envelopes, never a global tag scrubber."""
from __future__ import annotations

import re
from typing import Any


TAG = r"</?think(?:ing)?\s*>"
CHANNEL = r"<\|?channel\|?>\s*(?:analysis|thought|final)"
MARKER_RE = re.compile(f"{TAG}|{CHANNEL}", re.I)


def unquoted_markers(text: str) -> list[re.Match[str]]:
    # Code spans/fences (including unfinished ones) and quoted strings are data.
    # Apostrophes within words must not start a quoted string.
    result = []
    i = 0
    while i < len(text):
        char = text[i]
        if char == "`" or (text.startswith("~~~", i) and (i == 0 or text[i - 1] == "\n")):
            end = i + 1
            while end < len(text) and text[end] == char:
                end += 1
            delimiter = text[i:end]
            close = text.find(delimiter, end)
            i = len(text) if close < 0 else close + len(delimiter)
            continue
        if char in "\"'" and (i == 0 or not text[i - 1].isalnum()):
            close = i + 1
            while close < len(text) and text[close] != "\n":
                if text[close] == "\\":
                    close += 2
                    continue
                if text[close] == char:
                    i = close + 1
                    break
                close += 1
            else:
                i += 1
            continue
        if char == "\\" and i + 1 < len(text):
            i += 2
            continue
        match = MARKER_RE.match(text, i)
        if match:
            result.append(match)
            i = match.end()
        else:
            i += 1
    return result


def split_reasoning(content: str) -> tuple[str, str]:
    """Only unwrap a leading envelope; never reinterpret its final answer."""
    markers = unquoted_markers(content)
    if not markers:
        return "", content
    first = markers[0]
    token = first.group().lower()
    if not content[:first.start()].strip():
        if token.startswith("</") or token.endswith("final"):
            return "", content[first.end():].strip()
        for end in markers[1:]:
            if end.group().lower().startswith("</") or end.group().lower().endswith("final"):
                return content[first.end():end.start()].strip(), content[end.end():].strip()
        return content[first.end():].strip(), ""
    # Some templates omit the opening tag. Accept only a standalone closing
    # delimiter, not an inline discussion of one in ordinary answer prose.
    for end in markers:
        if not end.group().startswith("</"):
            continue
        line_start = content.rfind("\n", 0, end.start()) + 1
        line_end = content.find("\n", end.end())
        if line_end < 0:
            line_end = len(content)
        if not content[line_start:end.start()].strip() and not content[end.end():line_end].strip():
            return content[:end.start()].strip(), content[end.end():].strip()
    return "", content


def assistant_text(message: dict[str, Any]) -> tuple[str, str]:
    content = message.get("content") or ""
    reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
    # Separate fields are authoritative. Parsing content a second time corrupts
    # code examples and can invent additional thinking blocks.
    if reasoning:
        return reasoning, content
    return split_reasoning(content)


def malformed_reasoning_boundary(message: dict[str, Any]) -> str:
    reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
    content = message.get("content") or ""
    # A server may consume a literal closing tag in a quoted example as a real
    # delimiter (or stop on a special-token example). Do not guess at missing
    # text or execute anything extracted from this fragment.
    quoted_marker = re.search(r"[`\"']<(?:/?think(?:ing)?|\|[^<>\n]+\|)>[.\s]*$", reasoning, re.I)
    if quoted_marker and (not content.strip() or content.lstrip().startswith(("`", '"', "'", ","))):
        return "The server response split or stopped inside a quoted reasoning/control-tag example."
    # Some servers remove the literal tag entirely. The remaining evidence is
    # an unfinished inline-code opener in reasoning and its closer in content.
    # Exclude fences, balanced spans, and answers that start a new code example.
    last_line = reasoning.rsplit("\n", 1)[-1]
    trailing = re.search(r"(?<!`)(`{1,2})\s*$", last_line)
    if trailing:
        delimiter = trailing.group(1)
        runs = re.findall(r"`+", last_line)
        suffix = content.lstrip()
        rest = suffix[len(delimiter):] if suffix.startswith(delimiter) else ""
        if runs.count(delimiter) % 2 and rest and (rest[0].isspace() or rest[0] in ",.;:"):
            return "The server response split an unfinished quoted code example between reasoning and answer fields."
    return ""
