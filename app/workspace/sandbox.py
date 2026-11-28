from __future__ import annotations

import os
from pathlib import Path


class WorkspaceError(ValueError):
    pass


class WorkspaceSandbox:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve(strict=False)
        self.root.mkdir(parents=True, exist_ok=True)
        self.root = self.root.resolve(strict=True)

    def relative(self, path: str | Path) -> str:
        resolved = self.resolve(path, must_exist=False)
        return str(resolved.relative_to(self.root)).replace("\\", "/")

    def resolve(self, path: str | Path, must_exist: bool = False, for_write: bool = False) -> Path:
        raw = Path(str(path).strip().strip('"'))
        if str(raw) in ("", "."):
            candidate = self.root
        elif raw.is_absolute():
            candidate = raw
        else:
            candidate = self.root / raw

        if must_exist:
            if not candidate.exists():
                raise WorkspaceError(f"Path does not exist: {path}")
            resolved = candidate.resolve(strict=True)
        elif for_write:
            resolved = self._resolve_for_write(candidate)
        else:
            resolved = candidate.resolve(strict=False)

        self._assert_inside(resolved)
        return resolved

    def _resolve_for_write(self, candidate: Path) -> Path:
        parent = candidate.parent
        probe = parent
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        if not probe.exists():
            raise WorkspaceError("No existing parent directory for write target.")
        resolved_probe = probe.resolve(strict=True)
        try:
            remainder = candidate.relative_to(probe)
        except ValueError:
            remainder = Path(candidate.name)
        return resolved_probe / remainder

    def _assert_inside(self, resolved: Path) -> None:
        root_s = os.path.normcase(str(self.root))
        target_s = os.path.normcase(str(resolved))
        try:
            common = os.path.commonpath([root_s, target_s])
        except ValueError as exc:
            raise WorkspaceError("Path escapes the configured workspace.") from exc
        if common != root_s:
            raise WorkspaceError("Path escapes the configured workspace.")

