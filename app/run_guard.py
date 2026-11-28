"""Evidence-based budgets and loop detection; independent of model self-assessment."""
from __future__ import annotations

from collections import Counter, deque
import hashlib
import json
import math


VOLATILE = {"duration", "timestamp", "created_at", "updated_at", "last_activity", "backup", "backups",
            "screenshot_path", "screenshot_url", "session_id", "batch_id", "execution_id", "job_id", "ref", "id", "query"}


def stable(value):
    if isinstance(value, dict):
        return {k: stable(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [stable(v) for v in value]
    return value


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def result_urls(value) -> set[str]:
    if isinstance(value, dict):
        urls = {str(v).split("#")[0].rstrip("/") for k, v in value.items() if k in {"url", "link", "href"} and isinstance(v, str)}
        for item in value.values():
            urls.update(result_urls(item))
        return urls
    if isinstance(value, list):
        return set().union(*(result_urls(item) for item in value)) if value else set()
    return set()


class RunGuard:
    def __init__(self, settings):
        self.limit = settings.max_tool_rounds
        self.hard_limit = max(self.limit, settings.tool_round_hard_limit)
        self.auto_extend = settings.auto_extend_tool_rounds
        self.rounds = deque(maxlen=12)
        self.outcomes = deque(maxlen=24)
        self.seen: set[str] = set()
        self.file_versions: dict[str, set[str]] = {}
        self.urls: set[str] = set()
        self.search_stalls = 0
        self.failures: Counter = Counter()
        self.revision = 0
        self.warning = ""
        self.recovery_rounds = 0
        self.round_progress = False
        self.round_pending = False
        self.suspect = ""
        self.blocked_targets: set[tuple[str, str]] = set()

    def begin_round(self):
        self.round_progress = False
        self.round_pending = False
        self.suspect = ""
        self.blocked_targets.clear()

    def blocked(self, name: str, args: dict) -> bool:
        family = "edit" if name in {"replace_in_file", "apply_patch"} else name
        return (family, str(args.get("path") or args.get("session_id") or "")) in self.blocked_targets

    def observe(self, name: str, args: dict, result: dict):
        if result.get("pending"):
            self.round_pending = True
            return
        success = bool(result.get("ok", False))
        target = str(args.get("path") or args.get("session_id") or "")
        family = "edit" if name in {"replace_in_file", "apply_patch"} else name
        failure_key = (family, target)
        if not success:
            self.failures[failure_key] += 1
            if self.failures[failure_key] >= 4:
                self.suspect = f"Repeated {family} failures for {target or 'the same operation'}. Inspect the error and change strategy."
        else:
            self.failures.pop(failure_key, None)

        versions = result.get("file_versions") or []
        if versions and success:
            novel = False
            for version in versions:
                path, before, after = version["path"], version.get("before_sha256"), version.get("sha256")
                known = self.file_versions.setdefault(path, set())
                if before:
                    known.add(before)
                novel |= bool(after and after != before and after not in known)
                if after:
                    known.add(after)
            if novel:
                self.revision += 1
            evidence = ("write", [(v["path"], v.get("sha256")) for v in versions])
        elif name == "web_search":
            urls = result_urls(result)
            novel = success and bool(urls - self.urls)
            self.urls.update(urls)
            self.search_stalls = 0 if novel else self.search_stalls + 1
            if self.search_stalls >= 6:
                self.suspect = "Six searches yielded no new source URLs. Inspect existing sources or change approach instead of rewording the same search."
            evidence = ("search", sorted(urls))
        elif result.get("kind") == "browser_observation":
            # Ignore screenshot filenames and refreshed element references, but
            # permit distinct controls and verification after a code change.
            evidence = ("browser", self.revision, name, args,
                        stable({k: result.get(k) for k in ("url", "visible_text", "elements", "page_errors", "downloads")}))
            novel = success and digest(evidence) not in self.seen
        else:
            evidence = (name, target, self.revision, stable(result))
            novel = success and digest(evidence) not in self.seen
        signature = digest(evidence)
        self.seen.add(signature)
        self.outcomes.append(signature)
        self.round_progress |= bool(novel)
        if not novel:
            tail = list(self.outcomes)
            for period in range(1, 5):
                if len(tail) >= period * 3 and tail[-period:] == tail[-2 * period:-period] == tail[-3 * period:-2 * period]:
                    self.suspect = f"A repeating {period}-step tool/result cycle made no new progress. Use the existing result or choose a different strategy."
                    break
        if self.suspect and not novel:
            self.blocked_targets.add(failure_key)

    def end_round(self) -> dict | None:
        # Approval requests are not failed work, nor grounds for extending a run.
        self.rounds.append(self.round_progress)
        if self.round_pending and not self.round_progress:
            return None
        if self.warning:
            if self.round_progress:
                self.warning = ""
                self.recovery_rounds = 0
                self.outcomes.clear()
                return {"kind": "recovered", "text": "Progress resumed after the loop warning."}
            self.recovery_rounds += 1
            if self.recovery_rounds >= 3:
                return {"kind": "stop", "text": self.warning + " No verified progress during three recovery rounds. Work is retained; this run can be continued."}
            return None
        stalled = len(self.rounds) == self.rounds.maxlen and not any(self.rounds)
        if self.suspect or stalled:
            self.warning = self.suspect or "Twelve rounds produced no new tool evidence or saved changes. Take a concrete new action, finish, or report the blocker."
            return {"kind": "warning", "text": self.warning + " You have three recovery rounds to change strategy; do not repeat completed operations."}
        return None

    def extend(self, used: int) -> bool:
        recent = list(self.rounds)
        if (not self.auto_extend or self.warning or used >= self.hard_limit or not recent
                or sum(recent) < max(1, math.ceil(len(recent) / 4)) or not any(recent[-3:])):
            return False
        self.limit = min(self.hard_limit, max(used, self.limit) + 50)
        return True

    def context_reset(self):
        # Compaction permits recovery reads, but must not reset accumulated
        # stagnation or allow old writes/search results to earn fresh credit.
        self.outcomes.clear()
