"""Import-safe FastAPI wrapper re-exporting the canonical MC Server Wizard API."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
from typing import Any, Callable, List, Optional
import urllib.parse

API_DIR = Path(__file__).resolve().parent
REPO_ROOT = API_DIR.parent
SRC_DIR = REPO_ROOT / "src"

for _candidate_dir in (REPO_ROOT, API_DIR, SRC_DIR):
    _candidate_str = str(_candidate_dir)
    if _candidate_str not in sys.path:
        if _candidate_dir == REPO_ROOT:
            sys.path.insert(0, _candidate_str)
        else:
            sys.path.append(_candidate_str)

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from api.main import (
    ALLOWED_ORIGINS,
    BackupCreateRequest,
    BackupRestoreRequest,
    EulaRequest,
    PathTraversalError,
    PluginInstallRequest,
    PluginSearchRequest,
    PluginToggleRequest,
    SecurityError,
    ServerInstallRequest,
    ValidationError,
    accept_eula,
    app,
    create_backup_endpoint,
    delete_backup_endpoint,
    delete_plugin_endpoint,
    get_server_dir,
    get_server_properties,
    get_server_status,
    get_supported_versions,
    get_supported_versions_api,
    health_check,
    install_plugin,
    install_server_endpoint,
    list_backups_endpoint,
    list_installed_plugins,
    resolve_within_root,
    restore_backup_endpoint,
    root,
    search_plugins,
    start_server,
    stop_server,
    toggle_plugin,
    update_plugins,
    update_server_properties,
    validate_port,
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})


class ServerStatusResponse(BaseModel):
    is_running: bool
    server_dir: str
    version: Optional[str] = None
    jar_type: Optional[str] = None


class VersionResponse(BaseModel):
    versions: List[str]
    jar_types: Optional[List[str]] = None


def _ensure_no_symlink_chain(base_root: Path, target: Path) -> None:
    current = base_root
    rel_parts = target.relative_to(base_root).parts
    for part in rel_parts:
        current = current / part
        if current.is_symlink():
            raise PathTraversalError(f"Symlinked frontend asset is not allowed: {current}")


def resolve_safe_frontend_asset(requested_asset: str, *, repo_root: Optional[Path] = None) -> Path:
    """Resolve an explicitly requested frontend asset strictly under repo_root/frontend."""
    if not isinstance(requested_asset, str) or not requested_asset.strip():
        raise SecurityError("Requested frontend asset must be a non-empty relative path")

    effective_root = (repo_root if repo_root is not None else REPO_ROOT).resolve(strict=False)
    allowed_build = resolve_within_root(effective_root, "frontend", "build")
    allowed_demo = resolve_within_root(effective_root, "frontend", "demo.html")
    candidate = resolve_within_root(effective_root, requested_asset.strip())

    if candidate not in (allowed_build, allowed_demo):
        raise SecurityError(
            "Only 'frontend/build' or 'frontend/demo.html' may be mounted as frontend assets"
        )

    _ensure_no_symlink_chain(effective_root, candidate)
    return candidate


def mount_safe_frontend(
    target_app: FastAPI,
    requested_asset: str,
    *,
    repo_root: Optional[Path] = None,
) -> Path:
    """Mount frontend/build or frontend/demo.html onto target_app when explicitly requested."""
    asset_path = resolve_safe_frontend_asset(requested_asset, repo_root=repo_root)
    existing_paths = {getattr(route, "path", None) for route in target_app.routes}

    if asset_path.name == "build":
        if not asset_path.is_dir():
            raise FileNotFoundError(f"Frontend build directory does not exist: {asset_path}")
        if "/static" not in existing_paths:
            target_app.mount("/static", _SafeStaticFiles(directory=str(asset_path), html=True), name="static")
        return asset_path

    if not asset_path.is_file():
        raise FileNotFoundError(f"Frontend demo file does not exist: {asset_path}")

    demo_file = str(asset_path)
    if "/demo.html" not in existing_paths:
        @target_app.get("/demo.html", include_in_schema=False)
        async def _serve_demo_html() -> FileResponse:
            return FileResponse(demo_file, media_type="text/html")

    if "/demo" not in existing_paths:
        @target_app.get("/demo", include_in_schema=False)
        async def _serve_demo_alias() -> FileResponse:
            return FileResponse(demo_file, media_type="text/html")

    return asset_path


def _has_unsafe_request_tokens(raw_path: str) -> bool:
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


class _SafeStaticFiles(StaticFiles):
    def lookup_path(self, path: str) -> Any:
        if _has_unsafe_request_tokens(path):
            raise ValueError("Unsafe static asset path")
        return super().lookup_path(path)

    async def get_response(self, path: str, scope: Any) -> Response:
        raw_bytes = scope.get("raw_path", b"") if isinstance(scope, dict) else b""
        raw_str = raw_bytes.decode("latin-1", errors="ignore") if isinstance(raw_bytes, (bytes, bytearray)) else ""
        scope_path = scope.get("path", "") if isinstance(scope, dict) else ""
        if (
            _has_unsafe_request_tokens(path)
            or (raw_str and _has_unsafe_request_tokens(raw_str))
            or (scope_path and _has_unsafe_request_tokens(scope_path))
        ):
            return JSONResponse(
                status_code=400,
                content={"detail": "Invalid static asset path"},
                headers={"X-Content-Type-Options": "nosniff"},
            )
        try:
            return await super().get_response(path, scope)
        except (ValueError, OSError):
            return JSONResponse(
                status_code=400,
                content={"detail": "Invalid static asset path"},
                headers={"X-Content-Type-Options": "nosniff"},
            )


class _WrapperRequestHardeningMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if not isinstance(scope, dict) or scope.get("type") != "http":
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
            _has_unsafe_request_tokens(raw_path_only)
            or _has_unsafe_request_tokens(scope_path)
            or query_bad
        ):
            resp = JSONResponse(
                status_code=400,
                content={"detail": "Invalid request path"},
                headers={"X-Content-Type-Options": "nosniff"},
            )
            await resp(scope, receive, send)
            return

        async def _send_with_nosniff(message: Any) -> None:
            if isinstance(message, dict) and message.get("type") == "http.response.start":
                hdrs = list(message.get("headers", []))
                if not any(k.lower() == b"x-content-type-options" for k, _ in hdrs):
                    hdrs.append((b"x-content-type-options", b"nosniff"))
                    message = {**message, "headers": hdrs}
            await send(message)

        await self.app(scope, receive, _send_with_nosniff)


def create_wrapper_app(
    *,
    frontend_asset: Optional[str] = None,
    repo_root: Optional[Path] = None,
) -> FastAPI:
    """Build an isolated FastAPI instance sharing api.main routes plus optional safe static mount."""
    if frontend_asset is None:
        return app

    configured = FastAPI(title=app.title, version=app.version)
    configured.add_middleware(
        CORSMiddleware,
        allow_origins=list(ALLOWED_ORIGINS),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "Accept"],
    )
    configured.add_middleware(_WrapperRequestHardeningMiddleware)
    for exc_cls, handler in app.exception_handlers.items():
        configured.add_exception_handler(exc_cls, handler)
    configured.include_router(app.router)
    mount_safe_frontend(configured, frontend_asset, repo_root=repo_root)
    return configured


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Run MC Server Wizard FastAPI server.")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--frontend-asset",
        default=os.environ.get("MC_WIZARD_FRONTEND_ASSET", "").strip() or None,
        help="Optional explicit asset ('frontend/build' or 'frontend/demo.html').",
    )
    args = parser.parse_args(argv)

    if args.host not in ALLOWED_LOOPBACK_HOSTS:
        raise SecurityError(f"Server must bind to loopback host only, got: {args.host!r}")
    checked_port = validate_port(args.port)
    serving_app = create_wrapper_app(frontend_asset=args.frontend_asset)

    import uvicorn

    uvicorn.run(serving_app, host=args.host, port=checked_port)


__all__ = [
    "ALLOWED_ORIGINS",
    "API_DIR",
    "BackupCreateRequest",
    "BackupRestoreRequest",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "EulaRequest",
    "PathTraversalError",
    "PluginInstallRequest",
    "PluginSearchRequest",
    "PluginToggleRequest",
    "REPO_ROOT",
    "SRC_DIR",
    "SecurityError",
    "ServerInstallRequest",
    "ServerStatusResponse",
    "ValidationError",
    "VersionResponse",
    "accept_eula",
    "app",
    "create_backup_endpoint",
    "create_wrapper_app",
    "delete_backup_endpoint",
    "delete_plugin_endpoint",
    "get_server_dir",
    "get_server_properties",
    "get_server_status",
    "get_supported_versions",
    "get_supported_versions_api",
    "health_check",
    "install_plugin",
    "install_server_endpoint",
    "list_backups_endpoint",
    "list_installed_plugins",
    "main",
    "mount_safe_frontend",
    "resolve_safe_frontend_asset",
    "resolve_within_root",
    "restore_backup_endpoint",
    "root",
    "search_plugins",
    "start_server",
    "stop_server",
    "toggle_plugin",
    "update_plugins",
    "update_server_properties",
]

if __name__ == "__main__":
    main()
