"""User-driven, preview-first installation. Never execute downloaded package contents."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import threading
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlsplit

import httpx
import yaml

from . import config, db, skills
from .workspace.sandbox import WorkspaceError

MAX_DOWNLOAD = 100 * 1024 * 1024
MAX_EXPANDED = 500 * 1024 * 1024
INSTALL_LOCK = threading.RLock()


def cache_root() -> Path:
    root = config.DATA_DIR / "skill_imports"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def remove_owned(path: Path, parent: Path) -> None:
    resolved = skills.inside(parent, path)
    if resolved == parent.resolve() or path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise WorkspaceError("Refusing to remove an unsafe skill artifact path.")
    if path.exists():
        skills.resource_files(path)
        shutil.rmtree(path)


def copy_package(source: Path, target: Path) -> None:
    files = skills.resource_files(source)
    total = 0
    for file in files:
        total += file.stat().st_size
        if total > MAX_EXPANDED:
            raise WorkspaceError("Skill package exceeds 500 MiB.")
        dest = target / file.relative_to(source)
        skills.inside(target, dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, dest)


def safe_member(name: str) -> PurePosixPath:
    path = PurePosixPath(name.replace("\\", "/"))
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    if path.is_absolute() or ".." in path.parts or any(
        ":" in p or p.rstrip(". ") != p or p.split(".")[0].upper() in reserved for p in path.parts
    ):
        raise WorkspaceError("Unsafe path in skill archive.")
    return path


def extract_archive(archive: Path, destination: Path) -> None:
    if archive.stat().st_size > MAX_DOWNLOAD:
        raise WorkspaceError("Skill archive exceeds 100 MiB.")
    seen, expanded = set(), 0
    with zipfile.ZipFile(archive) as bundle:
        members = bundle.infolist()
        if len(members) > skills.MAX_RESOURCES:
            raise WorkspaceError("Skill archive exceeds 10,000 entries.")
        for member in members:
            path = safe_member(member.filename)
            mode = member.external_attr >> 16
            if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) and not (stat.S_ISDIR(mode) or stat.S_ISREG(mode))):
                raise WorkspaceError("Links and special files are not accepted in skill archives.")
            key = str(path).casefold()
            if key in seen:
                raise WorkspaceError("Duplicate/case-colliding archive paths are not accepted.")
            seen.add(key)
            expanded += member.file_size
            if expanded > MAX_EXPANDED:
                raise WorkspaceError("Expanded skill archive exceeds 500 MiB.")
            output = skills.inside(destination, destination / str(path))
            if member.is_dir():
                output.mkdir(parents=True, exist_ok=True)
            else:
                output.parent.mkdir(parents=True, exist_ok=True)
                copied = 0
                with bundle.open(member) as src, output.open("xb") as dst:
                    while chunk := src.read(1024 * 1024):
                        copied += len(chunk)
                        if copied > member.file_size:
                            raise WorkspaceError("Archive size does not match its manifest.")
                        dst.write(chunk)


def github_archive(url: str, destination: Path) -> tuple[dict, str]:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise WorkspaceError("Use a public HTTPS github.com repository or /tree/ref/folder URL.")
    segments = [unquote(p) for p in parsed.path.strip("/").split("/")]
    if len(segments) < 2 or not all(re.fullmatch(r"[\w.-]+", p) for p in segments[:2]):
        raise WorkspaceError("Invalid GitHub repository URL.")
    owner, repo = segments[:2]
    repo = repo.removesuffix(".git")
    api = f"https://api.github.com/repos/{owner}/{repo}"
    with httpx.Client(timeout=60, follow_redirects=False, headers={"Accept": "application/vnd.github+json", "User-Agent": "Local-LM-Agent-Skills"}) as client:
        if len(segments) == 2:
            result = client.get(api)
            result.raise_for_status()
            ref = str(result.json()["default_branch"])
            response = client.get(api + "/commits/" + quote(ref, safe=""))
            response.raise_for_status()
            commit, subpath = response.json()["sha"], ""
        else:
            if segments[2] != "tree" or len(segments) < 4 or len(segments) > 20:
                raise WorkspaceError("Use a repository URL or its /tree/ref/folder URL.")
            commit, subpath, ref = "", "", ""
            # Longest matching Git ref also supports branch names containing '/'.
            for end in range(len(segments), 3, -1):
                ref = "/".join(segments[3:end])
                response = client.get(api + "/commits/" + quote(ref, safe=""))
                if response.status_code == 404:
                    continue
                response.raise_for_status()
                commit, subpath = response.json()["sha"], "/".join(segments[end:])
                break
            if not commit:
                raise WorkspaceError("GitHub branch/revision could not be resolved.")
        if not re.fullmatch(r"[a-f0-9]{40,64}", commit):
            raise WorkspaceError("Unexpected GitHub revision response.")
        total = 0
        with client.stream("GET", f"https://codeload.github.com/{owner}/{repo}/zip/{commit}") as response:
            response.raise_for_status()
            with destination.open("xb") as handle:
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > MAX_DOWNLOAD:
                        raise WorkspaceError("GitHub archive exceeds 100 MiB. Import a downloaded skill folder instead.")
                    handle.write(chunk)
    return {"type": "github", "url": url, "revision": commit, "ref": ref}, subpath


def candidates(root: Path) -> list[Path]:
    found, visited = [], 0
    for parent, dirs, names in os.walk(root, followlinks=False):
        visited += 1
        if visited > 2000:
            raise WorkspaceError("Too many directories; select a narrower skill folder.")
        current = Path(parent)
        skills.inside(root, current)
        dirs[:] = sorted(d for d in dirs if d not in {".git", "node_modules", ".venv", "__pycache__"}
                         and not (current / d).is_symlink() and not (hasattr(current / d, "is_junction") and (current / d).is_junction()))
        if "SKILL.md" in names:
            found.append(current)
            dirs[:] = []
        elif len(current.relative_to(root).parts) >= 6:
            dirs[:] = []
    return found


def preview(workspace: str, *, local_path: str = "", url: str = "", archive: bytes | None = None) -> dict:
    skills.ensure_tables()
    token = uuid.uuid4().hex
    stage = cache_root() / token
    stage.mkdir()
    try:
        subpath = ""
        if url or archive is not None:
            zip_path = stage / "source.zip"
            if url:
                provenance, subpath = github_archive(url, zip_path)
            else:
                if len(archive) > MAX_DOWNLOAD:
                    raise WorkspaceError("Skill archive exceeds 100 MiB.")
                zip_path.write_bytes(archive)
                provenance = {"type": "archive", "sha256": hashlib.sha256(archive).hexdigest()}
            source = stage / "unpacked"
            source.mkdir()
            extract_archive(zip_path, source)
            if url:
                roots = list(source.iterdir())
                if len(roots) != 1 or not roots[0].is_dir():
                    raise WorkspaceError("Unexpected GitHub archive structure.")
                source = skills.resource_path(roots[0], subpath or ".")
        else:
            source = skills.canonical(local_path)
            if source.name == "SKILL.md":
                source = source.parent
            if not source.is_dir():
                raise WorkspaceError("Choose a local skill directory or a directory containing skills.")
            provenance = {"type": "folder", "path": str(source)}
        items, errors = [], []
        total_bytes, total_files = 0, 0
        for index, folder in enumerate(candidates(source)):
            try:
                item = skills.parse_skill(folder)
                directory = folder.name
                safe_member(directory)
                if not re.fullmatch(r"[\w.-]+", directory) or directory in {".", ".."}:
                    raise WorkspaceError("Skill directory name is not portable.")
                files = skills.resource_files(folder)
                total_bytes += sum(file.stat().st_size for file in files)
                total_files += len(files)
                if total_bytes > MAX_EXPANDED or total_files > skills.MAX_RESOURCES:
                    raise WorkspaceError("Combined skill import exceeds 500 MiB or 10,000 files. Select a narrower source.")
                cached = stage / "packages" / str(index) / directory
                copy_package(folder, cached)
                hashes = skills.fingerprints(cached)
                targets = {"user": Path.home() / ".agents/skills" / directory,
                           "workspace": skills.canonical(workspace) / ".agents/skills" / directory}
                items.append({"key": str(index), "directory": directory, "name": item["name"],
                              "description": item["description"], "warnings": item["warnings"], "blocked": item["blocked"],
                              "fingerprints": hashes, "conflicts": {scope: p.exists() for scope, p in targets.items()}})
            except (OSError, ValueError, RecursionError, yaml.YAMLError) as exc:
                errors.append({"path": str(folder), "error": str(exc)})
        if not items:
            raise WorkspaceError("No installable SKILL.md folders found. " + json.dumps(errors))
        record = {"token": token, "workspace": str(skills.canonical(workspace)), "provenance": provenance, "items": items, "errors": errors}
        (stage / "preview.json").write_text(json.dumps(record), encoding="utf-8")
        return public_preview(record)
    except BaseException:
        remove_owned(stage, cache_root())
        raise


def public_preview(record: dict) -> dict:
    return {**record, "items": [{k: v for k, v in i.items() if k != "fingerprints"} for i in record["items"]]}


def load_preview(token: str, workspace: str) -> tuple[Path, dict]:
    if not re.fullmatch(r"[a-f0-9]{32}", token):
        raise WorkspaceError("Invalid skill import token.")
    stage = skills.inside(cache_root(), cache_root() / token)
    record = json.loads((stage / "preview.json").read_text(encoding="utf-8"))
    if record["workspace"] != str(skills.canonical(workspace)):
        raise WorkspaceError("The workspace changed; preview the import again.")
    return stage, record


def install(workspace: str, token: str, keys: list[str], scope: str = "user", replace: bool = False, approve: bool = True) -> dict:
    if scope not in {"user", "workspace"}:
        raise WorkspaceError("Installation scope must be user or workspace.")
    with INSTALL_LOCK:
        stage, record = load_preview(token, workspace)
        selected = [i for i in record["items"] if i["key"] in keys]
        if not selected or len(selected) != len(set(keys)):
            raise WorkspaceError("Select valid skills from the import preview.")
        anchor = skills.canonical(Path.home() if scope == "user" else workspace)
        root = skills.inside(anchor, anchor / ".agents/skills")
        root.mkdir(parents=True, exist_ok=True)
        root = root.resolve()
        names = set()
        for item in selected:
            if item["directory"].casefold() in names:
                raise WorkspaceError("Selected packages have duplicate directory names; import separately.")
            names.add(item["directory"].casefold())
            target = skills.inside(root, root / item["directory"])
            if target.exists() and not replace:
                raise WorkspaceError(f"{item['directory']} already exists. Explicit replacement confirmation is required.")
            if target.exists():
                skills.fingerprints(target)
        installed = []
        for item in selected:
            target = root / item["directory"]
            source = stage / "packages" / item["key"] / item["directory"]
            if skills.fingerprints(source) != item["fingerprints"]:
                raise WorkspaceError("Import preview contents changed; preview again.")
            temporary = root / (".import-" + uuid.uuid4().hex)
            backup = root / (".previous-" + uuid.uuid4().hex)
            try:
                copy_package(source, temporary)
                if target.exists():
                    skills.inside(root, target)
                    target.rename(backup)
                temporary.rename(target)
                skill_id = skills.path_id(target)
                with db.connect() as conn:
                    conn.execute("""insert into skill_installs values(?,?,?,?,?) on conflict(id) do update set
                        provenance=excluded.provenance,fingerprints=excluded.fingerprints,updated_at=excluded.updated_at""",
                                 (skill_id, str(target), json.dumps(record["provenance"]), json.dumps(item["fingerprints"]), db.now_iso()))
                skills.preference(skill_id, True, approve)
                installed.append(skill_id)
                # Retain replaced content for recovery, outside discovery roots.
                if backup.exists():
                    recovery = cache_root() / ("backup-" + uuid.uuid4().hex)
                    copy_package(backup, recovery)
                    remove_owned(backup, root)
            except BaseException:
                if not target.exists() and backup.exists():
                    backup.rename(target)
                raise
            finally:
                if temporary.exists():
                    remove_owned(temporary, root)
        db.add_log(None, None, "info", "skills_installed", {"ids": installed, "source": record["provenance"], "scope": scope})
        return {"ok": True, "installed": installed}


def uninstall(registry: skills.SkillRegistry, skill_id: str) -> dict:
    with INSTALL_LOCK:
        item = registry.items.get(skill_id)
        with db.connect() as conn:
            record = conn.execute("select * from skill_installs where id=?", (skill_id,)).fetchone()
        if not item or not record or skills.path_id(record["path"]) != skill_id:
            raise WorkspaceError("This skill is externally managed; disable it instead.")
        root = Path(record["path"])
        if skills.fingerprints(root) != json.loads(record["fingerprints"]):
            raise WorkspaceError("Installed files have changed; uninstall refused to protect your edits. Disable the skill instead.")
        remove_owned(root, root.parent)
        with db.connect() as conn:
            conn.execute("delete from skill_installs where id=?", (skill_id,))
        skills.preference(skill_id, False)
        db.add_log(None, None, "info", "skill_uninstalled", {"id": skill_id, "path": str(root)})
        return {"ok": True}
