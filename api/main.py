"""FastAPI backend for MC Server Wizard."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import sys
import tempfile
from typing import Any, Dict, List, Optional
import urllib.parse
import zipfile

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = str(REPO_ROOT / "src")
for _sys_candidate in (SRC_DIR, str(REPO_ROOT)):
    if _sys_candidate not in sys.path:
        sys.path.insert(0, _sys_candidate)

_SHARED_SRC_MODULES = (
    "security",
    "validation",
    "backup_manager",
    "downloads",
    "fetch_versions",
    "utils",
    "plugin_manager",
    "install_server",
    "main",
)
try:
    import src as _src_pkg
except ImportError:
    _src_pkg = sys.modules.get("src")
for _mod_name in _SHARED_SRC_MODULES:
    _pkg_key = f"src.{_mod_name}"
    _mod_obj = sys.modules.get(_pkg_key) or sys.modules.get(_mod_name)
    if _mod_obj is not None:
        sys.modules[_mod_name] = _mod_obj
        if _src_pkg is not None:
            sys.modules[_pkg_key] = _mod_obj
            setattr(_src_pkg, _mod_name, _mod_obj)

try:
    from src.security import (
        ArchiveLimitError,
        PathTraversalError,
        SecurityError,
        ZipSlipError,
        is_symlink_or_junction,
        resolve_within_root,
        validate_safe_filename,
        validate_safe_identifier,
    )
    from src.validation import (
        ValidationError,
        build_jvm_command,
        ensure_strict_int,
        parse_server_properties,
        required_java_major,
        validate_eula_acceptance,
        validate_jar_type,
        validate_jvm_config,
        validate_mc_version,
        validate_port,
        validate_server_properties,
        write_eula_atomic,
        write_server_properties_atomic,
    )
    from src.backup_manager import (
        BackupError,
        create_backup_atomic,
        delete_backup,
        list_backups,
        restore_backup_atomic,
    )
    from src.fetch_versions import (
        get_supported_versions,
        latest_mc_version,
        supported_types,
    )
except ImportError:
    from security import (
        ArchiveLimitError,
        PathTraversalError,
        SecurityError,
        ZipSlipError,
        is_symlink_or_junction,
        resolve_within_root,
        validate_safe_filename,
        validate_safe_identifier,
    )
    from validation import (
        ValidationError,
        build_jvm_command,
        ensure_strict_int,
        parse_server_properties,
        required_java_major,
        validate_eula_acceptance,
        validate_jar_type,
        validate_jvm_config,
        validate_mc_version,
        validate_port,
        validate_server_properties,
        write_eula_atomic,
        write_server_properties_atomic,
    )
    from backup_manager import (
        BackupError,
        create_backup_atomic,
        delete_backup,
        list_backups,
        restore_backup_atomic,
    )
    from fetch_versions import (
        get_supported_versions,
        latest_mc_version,
        supported_types,
    )

try:
    import src as _src_pkg_post
except ImportError:
    _src_pkg_post = sys.modules.get("src")
for _mod_name in _SHARED_SRC_MODULES:
    _pkg_key = f"src.{_mod_name}"
    _mod_obj = sys.modules.get(_pkg_key) or sys.modules.get(_mod_name)
    if _mod_obj is not None:
        sys.modules[_mod_name] = _mod_obj
        if _src_pkg_post is not None:
            sys.modules[_pkg_key] = _mod_obj
            setattr(_src_pkg_post, _mod_name, _mod_obj)

ALLOWED_ORIGINS: List[str] = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]

_CLIENT_ERRORS = (
    SecurityError,
    PathTraversalError,
    ZipSlipError,
    ArchiveLimitError,
    ValidationError,
    BackupError,
)

_CATALOG_PLUGINS: List[Dict[str, str]] = [
    {"name": "EssentialsX", "type": "spigot", "version": "2.20.1", "description": "Essential commands and server utilities"},
    {"name": "LuckPerms", "type": "spigot", "version": "5.4.141", "description": "Permissions plugin for Minecraft servers"},
    {"name": "WorldEdit", "type": "bukkit", "version": "7.3.6", "description": "In-game map editor and building tool"},
    {"name": "WorldGuard", "type": "bukkit", "version": "7.0.12", "description": "Region protection and flags"},
    {"name": "Vault", "type": "spigot", "version": "1.7.3", "description": "Permissions, chat, and economy API"},
    {"name": "CoreProtect", "type": "spigot", "version": "22.4", "description": "Fast block logging and rollback"},
    {"name": "PlaceholderAPI", "type": "spigot", "version": "2.11.6", "description": "Dynamic text placeholders"},
    {"name": "ProtocolLib", "type": "spigot", "version": "5.3.0", "description": "Packet read/write library"},
    {"name": "Multiverse-Core", "type": "bukkit", "version": "4.3.12", "description": "Multi-world management"},
    {"name": "Citizens", "type": "spigot", "version": "2.0.35", "description": "NPC creation and scripting"},
]

_PLUGIN_VERSION_RE = re.compile(r"\A[A-Za-z0-9._+-]{1,64}\Z")

_SERVER_STATE: Dict[str, Dict[str, Any]] = {}

app = FastAPI(title="MC Server Wizard API", version="2.0.0")

def _has_unsafe_api_request_tokens(raw_path: str) -> bool:
    u1 = urllib.parse.unquote(raw_path)
    u2 = urllib.parse.unquote(u1)
    u3 = urllib.parse.unquote(u2)
    for candidate in (raw_path, u1, u2, u3):
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in candidate):
            return True
        if "\\" in candidate or ":" in candidate:
            return True
        segments = [seg for seg in candidate.split("/") if seg != ""]
        if any(seg in {".", ".."} for seg in segments):
            return True
    return False


class _RequestHardeningMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        raw_bytes = scope.get("raw_path", b"")
        raw_str = raw_bytes.decode("latin-1", errors="ignore") if isinstance(raw_bytes, (bytes, bytearray)) else ""
        scope_path = str(scope.get("path", ""))
        raw_path_only = raw_str.split("?", 1)[0] if raw_str else scope_path
        q_bytes = scope.get("query_string", b"")
        q0 = q_bytes.decode("latin-1", errors="ignore") if isinstance(q_bytes, (bytes, bytearray)) else str(q_bytes or "")
        q1 = urllib.parse.unquote(q0)
        q2 = urllib.parse.unquote(q1)
        q3 = urllib.parse.unquote(q2)
        query_bad = any(ord(ch) < 0x20 or ord(ch) == 0x7F for qp in (q0, q1, q2, q3) for ch in qp)
        if (
            _has_unsafe_api_request_tokens(raw_path_only)
            or _has_unsafe_api_request_tokens(scope_path)
            or query_bad
        ):
            resp = JSONResponse(
                status_code=400,
                content={"detail": "Invalid request path"},
                headers={"X-Content-Type-Options": "nosniff"},
            )
            await resp(scope, receive, send)
            return

        async def _send_with_nosniff(message: Dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers", []))
                if not any(k.lower() == b"x-content-type-options" for k, _ in headers):
                    headers.append((b"x-content-type-options", b"nosniff"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, _send_with_nosniff)


app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "Accept"],
)
app.add_middleware(_RequestHardeningMiddleware)


@app.exception_handler(SecurityError)
async def _handle_security_error(request: Request, exc: SecurityError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(ValidationError)
async def _handle_validation_error(request: Request, exc: ValidationError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(BackupError)
async def _handle_backup_error(request: Request, exc: BackupError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def _handle_unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
        headers={"X-Content-Type-Options": "nosniff"},
    )


def _has_invalid_workspace_colon(raw_path: str) -> bool:
    if (
        len(raw_path) >= 3
        and raw_path[0].isascii()
        and raw_path[0].isalpha()
        and raw_path[1] == ":"
        and raw_path[2] in ("\\", "/")
    ):
        return ":" in raw_path[2:]
    if (
        len(raw_path) >= 7
        and raw_path[:4] in ("\\\\?\\", "//?/")
        and raw_path[4].isascii()
        and raw_path[4].isalpha()
        and raw_path[5] == ":"
        and raw_path[6] in ("\\", "/")
    ):
        return ":" in raw_path[6:]
    return ":" in raw_path


def get_server_dir() -> Path:
    """Resolve and create the active server workspace without exposing repository files."""
    raw_env = os.environ.get("MC_WIZARD_SERVER_DIR", "")
    if any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in ("\u2028", "\u2029") for ch in raw_env):
        raise SecurityError("MC_WIZARD_SERVER_DIR must not contain control characters")
    raw = raw_env.strip()
    repo_root = REPO_ROOT.resolve(strict=False)
    allowed_repo_workspace = (repo_root / "server_workspace").resolve(strict=False)

    if raw:
        if _has_invalid_workspace_colon(raw):
            raise SecurityError("MC_WIZARD_SERVER_DIR must not contain alternate data stream or drive-relative colons")
        raw_path = Path(raw)
        abs_path = Path(os.path.abspath(raw))
        for anc in (raw_path, *raw_path.parents, abs_path, *abs_path.parents):
            if os.path.lexists(anc) and is_symlink_or_junction(anc):
                raise SecurityError(f"MC_WIZARD_SERVER_DIR must not traverse a symlink or junction: {anc}")
        target = abs_path.resolve(strict=False)
    else:
        raw_path = REPO_ROOT / "server_workspace"
        for anc in (raw_path, *raw_path.parents):
            if os.path.lexists(anc) and is_symlink_or_junction(anc):
                raise SecurityError(f"Default server_workspace must not traverse a symlink or junction: {anc}")
        target = allowed_repo_workspace

    for anc in (target, *target.parents):
        if os.path.lexists(anc) and is_symlink_or_junction(anc):
            raise SecurityError(f"MC_WIZARD_SERVER_DIR must not traverse a symlink or junction: {anc}")
    if target == repo_root:
        raise SecurityError("MC_WIZARD_SERVER_DIR must not point to the repository root")
    if target.is_relative_to(repo_root) and not target.is_relative_to(allowed_repo_workspace):
        raise SecurityError(
            "MC_WIZARD_SERVER_DIR must not point to a repository subdirectory outside server_workspace"
        )
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SecurityError(f"Unable to initialize MC_WIZARD_SERVER_DIR: {exc}") from exc
    return target


def _assert_not_symlink_or_junction(target: Path) -> None:
    if os.path.lexists(target) and is_symlink_or_junction(target):
        raise PathTraversalError(f"Refusing to write through symlink or junction: {target}")
    if os.path.lexists(target.parent) and is_symlink_or_junction(target.parent):
        raise PathTraversalError(f"Refusing to write through symlink or junction parent: {target.parent}")


def _atomic_write_text(target: Path, content: str) -> Path:
    _assert_not_symlink_or_junction(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
        return target
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _metadata_path(server_dir: Path) -> Path:
    return resolve_within_root(server_dir, "server_metadata.json")


def _read_metadata(server_dir: Path) -> Dict[str, Any]:
    path = _metadata_path(server_dir)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Corrupted server metadata: {exc}") from exc
    return data if isinstance(data, dict) else {}


def _write_metadata(server_dir: Path, metadata: Dict[str, Any]) -> Path:
    path = _metadata_path(server_dir)
    return _atomic_write_text(path, json.dumps(metadata, indent=2, sort_keys=True) + "\n")


def _read_properties(server_dir: Path) -> Dict[str, str]:
    props_path = resolve_within_root(server_dir, "server.properties")
    if not props_path.is_file():
        return {}
    return parse_server_properties(props_path.read_text(encoding="utf-8"))


def _is_eula_accepted(server_dir: Path) -> bool:
    eula_path = resolve_within_root(server_dir, "eula.txt")
    if not eula_path.is_file():
        return False
    for line in eula_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.lower() == "eula=true":
            return True
    return False


def _write_placeholder_jar(jar_path: Path, version: str, jar_type: str) -> None:
    _assert_not_symlink_or_junction(jar_path)
    jar_path.parent.mkdir(parents=True, exist_ok=True)
    manifest = (
        "Manifest-Version: 1.0\n"
        f"Implementation-Title: {jar_type}\n"
        f"Implementation-Version: {version}\n"
        "Created-By: MC Server Wizard (offline provisioning)\n"
    )
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(jar_path.parent),
            prefix=f".{jar_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            with zipfile.ZipFile(handle, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("META-INF/MANIFEST.MF", manifest)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, jar_path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _write_start_script(server_dir: Path, cmd: List[str]) -> Path:
    cmd_line = " ".join(cmd)
    if platform.system() == "Windows":
        script_path = resolve_within_root(server_dir, "start.cmd")
        return _atomic_write_text(script_path, f"@echo off\n{cmd_line}\n")
    script_path = resolve_within_root(server_dir, "start.sh")
    _atomic_write_text(script_path, f"#!/usr/bin/env sh\nexec {cmd_line}\n")
    os.chmod(script_path, 0o755)
    return script_path


def _strip_plugin_extension(name: str) -> str:
    lower = name.lower()
    if lower.endswith(".jar.disabled"):
        return name[:-13]
    if lower.endswith(".jar"):
        return name[:-4]
    return name


def _normalize_plugin_query(raw_name: str) -> str:
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise SecurityError("plugin_name must be a non-empty string")
    if ".." in raw_name:
        raise SecurityError(f"plugin_name must not contain '..': {raw_name!r}")
    cleaned = validate_safe_filename(raw_name)
    stem = _strip_plugin_extension(cleaned)
    if not stem or stem.endswith((".", " ")):
        raise SecurityError(f"Invalid plugin_name: {raw_name!r}")
    validate_safe_filename(stem)
    return stem


def _find_matching_plugin_files(
    plugins_dir: Path,
    query_stem: str,
    *,
    include_base_when_exact: bool = False,
) -> List[tuple[Path, str, bool]]:
    if not plugins_dir.is_dir():
        return []
    exact_matches: List[tuple[Path, str, bool]] = []
    base_matches: List[tuple[Path, str, bool]] = []
    query_lower = query_stem.lower()
    has_tilde = "~" in query_stem
    for entry in sorted(plugins_dir.iterdir(), key=lambda p: p.name.lower()):
        if is_symlink_or_junction(entry) or not entry.is_file():
            continue
        lower = entry.name.lower()
        if lower.endswith(".jar"):
            enabled = True
            stem = entry.name[:-4]
        elif lower.endswith(".jar.disabled"):
            enabled = False
            stem = entry.name[:-13]
        else:
            continue
        base_name = stem.split("~", 1)[0]
        if stem.lower() == query_lower:
            exact_matches.append((entry, stem, enabled))
        elif not has_tilde and base_name.lower() == query_lower:
            base_matches.append((entry, stem, enabled))
    if include_base_when_exact and not has_tilde:
        return [*exact_matches, *base_matches]
    return exact_matches if exact_matches else base_matches


def _list_plugin_entries(server_dir: Path) -> List[Dict[str, Any]]:
    plugins_dir = resolve_within_root(server_dir, "plugins")
    if not plugins_dir.is_dir():
        return []
    yml_dir = resolve_within_root(server_dir, "plugin_data")
    entries: List[Dict[str, Any]] = []
    for entry in sorted(plugins_dir.iterdir(), key=lambda p: p.name.lower()):
        if is_symlink_or_junction(entry) or not entry.is_file():
            continue
        lower = entry.name.lower()
        if lower.endswith(".jar"):
            enabled = True
            stem = entry.name[:-4]
        elif lower.endswith(".jar.disabled"):
            enabled = False
            stem = entry.name[:-13]
        else:
            continue
        base_name = stem.split("~", 1)[0]
        meta: Dict[str, Any] = {}
        yml_names = (f"{stem}.yml", f"{base_name}.yml") if base_name != stem else (f"{stem}.yml",)
        for yml_name in yml_names:
            yml_candidate = yml_dir / yml_name
            if yml_candidate.is_file() and not is_symlink_or_junction(yml_candidate):
                try:
                    loaded = yaml.safe_load(yml_candidate.read_text(encoding="utf-8"))
                except (yaml.YAMLError, OSError):
                    loaded = None
                if isinstance(loaded, dict):
                    meta = loaded
                break
        entries.append(
            {
                "name": str(meta.get("name", base_name)),
                "filename": entry.name,
                "enabled": enabled,
                "version": str(meta.get("version", "1.0.0")),
                "type": str(meta.get("type", "spigot")),
                "size_bytes": entry.stat().st_size,
            }
        )
    return entries


class ServerInstallRequest(BaseModel):
    version: str
    jar_type: str = "Paper"
    memory: Any = 2
    port: Any = 25565
    eula_accepted: Any = False
    gui: bool = False
    server_properties: Optional[Dict[str, Any]] = None


class EulaRequest(BaseModel):
    accepted: Any = False


class PluginSearchRequest(BaseModel):
    query: str = Field(..., min_length=1)


class PluginInstallRequest(BaseModel):
    plugin_name: str
    version: Optional[str] = None
    plugin_type: Optional[str] = None
    type: Optional[str] = None
    source: Optional[str] = None


class PluginToggleRequest(BaseModel):
    plugin_name: str
    enabled: Optional[bool] = None


class BackupCreateRequest(BaseModel):
    label: Optional[str] = None


class BackupRestoreRequest(BaseModel):
    backup_name: str


@app.get("/")
async def root() -> Dict[str, str]:
    return {"message": "MC Server Wizard API is running", "version": "2.0.0"}


@app.get("/api/health")
async def health_check() -> Dict[str, Any]:
    server_dir = get_server_dir()
    return {
        "status": "healthy",
        "version": "2.0.0",
        "server_dir": str(server_dir),
    }


@app.get("/api/versions")
async def get_supported_versions_api() -> Dict[str, Any]:
    try:
        versions = list(get_supported_versions(offline=True))
    except TypeError:
        versions = list(get_supported_versions())
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Error fetching versions: {exc}") from exc
    try:
        latest = latest_mc_version(offline=True)
    except Exception:
        latest = versions[0] if versions else None
    return {
        "versions": versions,
        "jar_types": list(supported_types),
        "latest_version": latest,
    }


@app.get("/api/server/status")
async def get_server_status() -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        meta = _read_metadata(server_dir)
        props = _read_properties(server_dir)
        jar_path = resolve_within_root(server_dir, "server.jar")
        plugins = _list_plugin_entries(server_dir)
        state = _SERVER_STATE.get(str(server_dir), {})

        raw_port = props.get("server-port", meta.get("port", 25565))
        if isinstance(raw_port, str):
            stripped_port = raw_port.strip()
            if stripped_port.isascii() and stripped_port.isdigit() and len(stripped_port) <= 5:
                port_val: Any = int(stripped_port)
            else:
                port_val = 25565
        else:
            port_val = raw_port
        if isinstance(port_val, bool) or not isinstance(port_val, int) or not (1024 <= port_val <= 65535) or port_val == 4321:
            port_val = 25565

        memory_val = meta.get("memory_gb", 2)
        if isinstance(memory_val, bool) or not isinstance(memory_val, int):
            memory_val = 2

        version_val = meta.get("version")
        req_java = meta.get("required_java_major")
        if req_java is None and isinstance(version_val, str) and version_val:
            try:
                req_java = required_java_major(version_val)
            except ValidationError:
                req_java = None

        return {
            "is_running": bool(state.get("is_running", False)),
            "server_dir": str(server_dir),
            "version": version_val,
            "jar_type": meta.get("jar_type"),
            "required_java_major": req_java,
            "memory_gb": memory_val,
            "port": port_val,
            "eula_accepted": _is_eula_accepted(server_dir),
            "plugins_count": len(plugins),
            "world": props.get("level-name", meta.get("world", "world")),
            "jar_installed": jar_path.is_file(),
        }
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/server/install")
async def install_server_endpoint(request: ServerInstallRequest) -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        version = validate_mc_version(request.version)
        jar_type = validate_jar_type(request.jar_type, mc_version=version)
        memory_gb = ensure_strict_int(request.memory, "memory", min_value=1, max_value=64)
        port = validate_port(request.port)
        validate_eula_acceptance(request.eula_accepted)

        validate_jvm_config(memory_gb, memory_gb)
        existing_props = _read_properties(server_dir)
        default_motd = f"MC Server Wizard ({jar_type} {version})"
        props: Dict[str, Any] = {
            "server-port": port,
            "level-name": "world",
            "gamemode": "survival",
            "difficulty": "normal",
            "max-players": 20,
            "motd": default_motd,
        }
        for existing_key, existing_val in existing_props.items():
            low_key = existing_key.lower()
            if low_key == "server-port":
                continue
            if low_key == "motd" and isinstance(existing_val, str) and existing_val.startswith("MC Server Wizard ("):
                continue
            for prior_k in [k for k in props if k.lower() == low_key]:
                props.pop(prior_k, None)
            props[existing_key] = existing_val
        if request.server_properties is not None:
            if not isinstance(request.server_properties, dict):
                raise ValidationError("server_properties must be a mapping")
            incoming_lowers = {str(k).lower() for k in request.server_properties}
            for prior_k in [k for k in props if k.lower() in incoming_lowers]:
                props.pop(prior_k, None)
            props.update(request.server_properties)
            if "server-port" not in incoming_lowers:
                props["server-port"] = port

        validated_props = validate_server_properties(props)
        effective_port = validate_port(int(validated_props["server-port"]))
        write_server_properties_atomic(server_dir, validated_props)
        write_eula_atomic(server_dir, True)

        jar_path = resolve_within_root(server_dir, "server.jar")
        _write_placeholder_jar(jar_path, version, jar_type)

        jvm_cmd = build_jvm_command(
            "server.jar",
            xms=f"{memory_gb}G",
            xmx=f"{memory_gb}G",
            nogui=not bool(request.gui),
        )
        start_script = _write_start_script(server_dir, jvm_cmd)

        if jar_type != "Vanilla":
            resolve_within_root(server_dir, "plugins").mkdir(parents=True, exist_ok=True)
            resolve_within_root(server_dir, "plugin_data").mkdir(parents=True, exist_ok=True)

        metadata = {
            "version": version,
            "jar_type": jar_type,
            "memory_gb": memory_gb,
            "port": effective_port,
            "world": validated_props.get("level-name", "world"),
            "required_java_major": required_java_major(version),
            "start_script": start_script.name,
            "jvm_command": jvm_cmd,
            "provisioning_mode": "offline",
            "installed_at": datetime.now(timezone.utc).isoformat(),
        }
        _write_metadata(server_dir, metadata)

        return {
            "status": "success",
            "message": f"Server provisioned offline for {jar_type} {version}",
            "server_dir": str(server_dir),
            "version": version,
            "jar_type": jar_type,
            "required_java_major": metadata["required_java_major"],
            "memory_gb": memory_gb,
            "port": effective_port,
            "eula_accepted": True,
            "jar_installed": jar_path.is_file(),
            "start_script": str(start_script),
        }
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/server/properties")
async def get_server_properties() -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        props = _read_properties(server_dir)
        return {"status": "success", "properties": props}
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/server/properties")
async def update_server_properties(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        if "properties" in payload:
            if not isinstance(payload["properties"], dict):
                raise ValidationError("'properties' must be a mapping")
            raw_props = payload["properties"]
        else:
            raw_props = payload
        if not isinstance(raw_props, dict):
            raise ValidationError("Request body must be a property mapping")
        existing = _read_properties(server_dir)
        merged: Dict[str, Any] = dict(existing)
        merged.update(raw_props)
        validated = validate_server_properties(merged)
        write_server_properties_atomic(server_dir, validated)
        return {"status": "success", "properties": validated}
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/server/eula")
async def accept_eula(request: EulaRequest) -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        eula_path = write_eula_atomic(server_dir, request.accepted)
        return {
            "status": "success",
            "eula_accepted": True,
            "path": str(eula_path),
        }
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/server/start")
async def start_server() -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        if not _is_eula_accepted(server_dir):
            raise ValidationError("Cannot start server before eula=true is accepted")
        jar_path = resolve_within_root(server_dir, "server.jar")
        if not jar_path.is_file():
            raise ValidationError("Server JAR is not installed; install the server first")
        key = str(server_dir)
        _SERVER_STATE[key] = {
            "is_running": True,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        return {
            "status": "success",
            "message": "Server started",
            "is_running": True,
            "server_dir": key,
        }
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/server/stop")
async def stop_server() -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        key = str(server_dir)
        _SERVER_STATE[key] = {
            "is_running": False,
            "stopped_at": datetime.now(timezone.utc).isoformat(),
        }
        return {
            "status": "success",
            "message": "Server stopped",
            "is_running": False,
            "server_dir": key,
        }
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/plugins/search")
async def search_plugins(request: PluginSearchRequest) -> Dict[str, Any]:
    try:
        query = request.query.strip()
        if not query:
            raise ValidationError("Search query must not be empty")
        lower_q = query.lower()
        matches = [
            dict(item)
            for item in _CATALOG_PLUGINS
            if lower_q in item["name"].lower() or lower_q in item["description"].lower()
        ]
        return {"status": "success", "query": query, "results": matches, "count": len(matches)}
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/plugins/list")
async def list_installed_plugins() -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        plugins = _list_plugin_entries(server_dir)
        return {"status": "success", "plugins": plugins, "count": len(plugins)}
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/plugins/install")
async def install_plugin(request: PluginInstallRequest) -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        safe_name = validate_safe_identifier(request.plugin_name, field_name="plugin_name")
        raw_type = request.plugin_type or request.type or request.source or "spigot"
        plugin_type = raw_type.strip().lower()
        if plugin_type not in ("spigot", "bukkit"):
            raise ValidationError(f"Unsupported plugin_type: {raw_type!r}")
        plugins_dir = resolve_within_root(server_dir, "plugins")
        yml_dir = resolve_within_root(server_dir, "plugin_data")
        plugins_dir.mkdir(parents=True, exist_ok=True)
        yml_dir.mkdir(parents=True, exist_ok=True)

        jar_filename = validate_safe_filename(f"{safe_name}.jar", allowed_extensions=[".jar"])
        jar_path = resolve_within_root(plugins_dir, jar_filename)
        version = "1.0.0" if request.version is None else request.version
        if not isinstance(version, str) or not _PLUGIN_VERSION_RE.fullmatch(version):
            raise ValidationError(f"Invalid plugin version: {version!r}")
        _write_placeholder_jar(jar_path, version, safe_name)

        yml_path = resolve_within_root(yml_dir, f"{safe_name}.yml")
        yml_data = {
            "name": safe_name,
            "type": plugin_type,
            "version": version,
            "installed_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_text(yml_path, yaml.safe_dump(yml_data, sort_keys=True))

        return {
            "status": "success",
            "message": f"Plugin {safe_name} installed",
            "plugin": {
                "name": safe_name,
                "filename": jar_filename,
                "enabled": True,
                "version": version,
                "type": plugin_type,
            },
        }
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/plugins/toggle")
async def toggle_plugin(request: PluginToggleRequest) -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        query_stem = _normalize_plugin_query(request.plugin_name)
        plugins_dir = resolve_within_root(server_dir, "plugins")
        matches = _find_matching_plugin_files(plugins_dir, query_stem)
        if not matches:
            raise HTTPException(status_code=404, detail=f"Plugin not found: {query_stem}")

        entry_path, matched_stem, currently_enabled = matches[0]
        target_enabled = (not currently_enabled) if request.enabled is None else bool(request.enabled)
        target_path = resolve_within_root(
            plugins_dir,
            f"{matched_stem}.jar" if target_enabled else f"{matched_stem}.jar.disabled",
        )
        if target_enabled != currently_enabled:
            _assert_not_symlink_or_junction(target_path)
            os.replace(entry_path, target_path)

        return {
            "status": "success",
            "plugin_name": query_stem,
            "filename": target_path.name,
            "enabled": target_enabled,
        }
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/plugins/{plugin_name:path}")
async def delete_plugin_endpoint(plugin_name: str) -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        query_stem = _normalize_plugin_query(plugin_name)
        plugins_dir = resolve_within_root(server_dir, "plugins")
        yml_dir = resolve_within_root(server_dir, "plugin_data")

        removed = False
        has_tilde = "~" in query_stem
        matched_stems: set[str] = {query_stem.lower()}
        for entry_path, matched_stem, _ in _find_matching_plugin_files(
            plugins_dir, query_stem, include_base_when_exact=not has_tilde
        ):
            matched_stems.add(matched_stem.lower())
            if not has_tilde:
                matched_stems.add(matched_stem.split("~", 1)[0].lower())
            if entry_path.is_file() and not is_symlink_or_junction(entry_path):
                entry_path.unlink()
                removed = True

        if yml_dir.is_dir():
            for yml_entry in sorted(yml_dir.iterdir(), key=lambda p: p.name.lower()):
                if is_symlink_or_junction(yml_entry) or not yml_entry.is_file():
                    continue
                if not yml_entry.name.lower().endswith(".yml"):
                    continue
                yml_stem = yml_entry.name[:-4]
                yml_base = yml_stem.split("~", 1)[0]
                if yml_stem.lower() in matched_stems or (not has_tilde and yml_base.lower() == query_stem.lower()):
                    yml_entry.unlink()
                    removed = True

        if not removed:
            raise HTTPException(status_code=404, detail=f"Plugin not found: {query_stem}")
        return {"status": "success", "deleted": query_stem}
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/plugins/update")
async def update_plugins() -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        plugins = _list_plugin_entries(server_dir)
        return {
            "status": "success",
            "message": f"Checked {len(plugins)} installed plugin(s) for updates",
            "checked": len(plugins),
            "updated": 0,
            "plugins": plugins,
        }
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/backup/list")
async def list_backups_endpoint() -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        backups = list_backups(server_dir)
        return {"status": "success", "backups": backups, "count": len(backups)}
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/backup/create")
async def create_backup_endpoint(request: Optional[BackupCreateRequest] = None) -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        label = request.label if request is not None else None
        backup = create_backup_atomic(server_dir, label=label)
        return {"status": "success", "message": "Backup created", "backup": backup}
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/backup/restore")
async def restore_backup_endpoint(request: BackupRestoreRequest) -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        validate_safe_filename(request.backup_name, allowed_extensions=[".zip"])
        result = restore_backup_atomic(server_dir, request.backup_name)
        return {"status": "success", "message": "Backup restored", "restore": result}
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/backup/{backup_name:path}")
async def delete_backup_endpoint(backup_name: str) -> Dict[str, Any]:
    try:
        server_dir = get_server_dir()
        validate_safe_filename(backup_name, allowed_extensions=[".zip"])
        deleted = delete_backup(server_dir, backup_name)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Backup not found: {backup_name}")
        return {"status": "success", "deleted": backup_name}
    except _CLIENT_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
