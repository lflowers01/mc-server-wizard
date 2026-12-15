"""Verification tests for MC Server Wizard API wrappers and stdlib HTTP handler."""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
import sys
from typing import Any, Dict, Iterator, List, Optional, Tuple
import zipfile

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import Mount
import httpx
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
for _candidate in (REPO_ROOT, SRC_DIR):
    _candidate_str = str(_candidate)
    if _candidate_str not in sys.path:
        sys.path.insert(0, _candidate_str)

import api.final_working_server as final_working_server
import api.main as api_main
import api.simple_main as simple_main
import api.working_server as working_server


@pytest.fixture(autouse=True)
def reset_wizard_state(
    isolated_workspace_and_no_network: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Path]:
    monkeypatch.delenv("MC_WIZARD_FRONTEND_ASSET", raising=False)
    api_main._SERVER_STATE.clear()
    yield isolated_workspace_and_no_network
    api_main._SERVER_STATE.clear()


def _asgi_request(
    target_app: FastAPI,
    method: str,
    path: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    json_body: Any = None,
) -> httpx.Response:
    async def _run() -> httpx.Response:
        transport = httpx.ASGITransport(app=target_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, path, headers=headers, json=json_body)

    return asyncio.run(_run())


def _raw_asgi_get_status(target_app: FastAPI, raw_path: str) -> Tuple[int, bytes]:
    async def _run() -> Tuple[int, bytes]:
        status_code = 500
        chunks: List[bytes] = []
        delivered = False

        async def receive() -> Dict[str, Any]:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": b"", "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message: Dict[str, Any]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
            elif message.get("type") == "http.response.body":
                body_chunk = message.get("body", b"")
                if body_chunk:
                    chunks.append(bytes(body_chunk))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": raw_path,
            "raw_path": raw_path.encode("utf-8"),
            "query_string": b"",
            "root_path": "",
            "headers": [(b"host", b"testserver")],
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 8000),
        }
        await target_app(scope, receive, send)
        return status_code, b"".join(chunks)

    return asyncio.run(_run())


def _extract_cors_configs(target_app: FastAPI) -> List[Dict[str, Any]]:
    configs: List[Dict[str, Any]] = []
    for mw in target_app.user_middleware:
        if getattr(mw, "cls", None) is CORSMiddleware:
            opts = getattr(mw, "kwargs", None)
            if opts is None:
                opts = getattr(mw, "options", {})
            configs.append(dict(opts))
    return configs


def _assert_hardened_cors(target_app: FastAPI) -> None:
    configs = _extract_cors_configs(target_app)
    assert len(configs) >= 1
    for cfg in configs:
        origins = list(cfg.get("allow_origins", []))
        methods = list(cfg.get("allow_methods", []))
        headers = list(cfg.get("allow_headers", []))
        assert origins
        assert "*" not in origins
        if cfg.get("allow_credentials"):
            assert "*" not in origins
            assert "*" not in methods
            assert "*" not in headers


class _InMemorySocket:
    def __init__(self, request_bytes: bytes) -> None:
        self._rfile = io.BytesIO(request_bytes)
        self._sent = bytearray()

    def makefile(self, mode: str, buffering: int = -1) -> Any:
        if "r" in mode:
            return self._rfile
        return self

    def sendall(self, data: bytes | bytearray | memoryview) -> None:
        self._sent.extend(data)

    def write(self, data: bytes | bytearray | memoryview) -> int:
        self._sent.extend(data)
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    @property
    def closed(self) -> bool:
        return False

    def settimeout(self, timeout: Optional[float]) -> None:
        pass

    def setsockopt(self, *args: Any, **kwargs: Any) -> None:
        pass

    def getvalue(self) -> bytes:
        return bytes(self._sent)


class _StubServer:
    server_address = ("127.0.0.1", 8000)


class _SilentMCServerHandler(final_working_server.MCServerHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return


def _invoke_mc_handler(
    method: str,
    raw_target: str,
    *,
    body: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    req_headers = dict(headers or {})
    lines = [
        f"{method} {raw_target} HTTP/1.1",
        "Host: 127.0.0.1:8000",
        "Connection: close",
    ]
    for k, v in req_headers.items():
        lines.append(f"{k}: {v}")
    if body is not None and not any(k.lower() == "content-length" for k in req_headers):
        lines.append(f"Content-Length: {len(body)}")
    raw_request = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + (body or b"")

    sock = _InMemorySocket(raw_request)
    _SilentMCServerHandler(sock, ("127.0.0.1", 51234), _StubServer())  # type: ignore[arg-type]
    raw_response = sock.getvalue()
    head_bytes, sep, resp_body = raw_response.partition(b"\r\n\r\n")
    assert sep == b"\r\n\r\n"
    header_lines = head_bytes.decode("latin-1").split("\r\n")
    status_code = int(header_lines[0].split(" ", 2)[1])
    parsed_headers: Dict[str, str] = {}
    for line in header_lines[1:]:
        if ":" in line:
            h_key, h_val = line.split(":", 1)
            parsed_headers[h_key.strip().lower()] = h_val.strip()
    return status_code, parsed_headers, resp_body


def test_wrappers_clean_import_and_expose_hardened_app() -> None:
    assert isinstance(api_main.app, FastAPI)
    assert isinstance(simple_main.app, FastAPI)
    assert isinstance(working_server.app, FastAPI)
    assert isinstance(final_working_server.app, FastAPI)

    assert simple_main.app is api_main.app
    assert working_server.app is api_main.app
    assert final_working_server.app is api_main.app
    assert simple_main.create_wrapper_app() is api_main.app
    assert working_server.create_working_app() is api_main.app

    for module in (simple_main, working_server, final_working_server):
        assert "*" not in module.ALLOWED_ORIGINS
        _assert_hardened_cors(module.app)


@pytest.mark.parametrize("wrapper_module", [simple_main, working_server])
def test_wrappers_enforce_cors_origin_allowlist(wrapper_module: Any) -> None:
    evil_get = _asgi_request(
        wrapper_module.app,
        "GET",
        "/api/health",
        headers={"Origin": "https://evil.example"},
    )
    assert evil_get.status_code == 200
    assert "access-control-allow-origin" not in {
        k.lower(): v for k, v in evil_get.headers.items()
    }

    evil_preflight = _asgi_request(
        wrapper_module.app,
        "OPTIONS",
        "/api/health",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert evil_preflight.headers.get("access-control-allow-origin") not in (
        "*",
        "https://evil.example",
    )

    allowed_get = _asgi_request(
        wrapper_module.app,
        "GET",
        "/api/health",
        headers={"Origin": "http://localhost:3000"},
    )
    assert allowed_get.status_code == 200
    assert allowed_get.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert allowed_get.headers.get("access-control-allow-credentials") == "true"


@pytest.mark.parametrize(
    "wrapper_module,factory_name",
    [
        (simple_main, "create_wrapper_app"),
        (working_server, "create_working_app"),
    ],
)
def test_wrappers_block_cwd_and_static_traversal(
    wrapper_module: Any,
    factory_name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mounts = [r for r in wrapper_module.app.routes if isinstance(r, Mount)]
    assert mounts == []

    fake_cwd = tmp_path / "fake_cwd"
    fake_cwd.mkdir()
    (fake_cwd / "cwd_secret.txt").write_text("SENSITIVE_CWD_DATA", encoding="utf-8")
    (fake_cwd / "README.MD").write_text("FAKE_README", encoding="utf-8")
    monkeypatch.chdir(fake_cwd)

    for probe in ("/cwd_secret.txt", "/README.MD", "/README.md", "/requirements.txt"):
        resp = _asgi_request(wrapper_module.app, "GET", probe)
        assert resp.status_code == 404
        assert "SENSITIVE_CWD_DATA" not in resp.text

    raw_status, raw_body = _raw_asgi_get_status(wrapper_module.app, "/../cwd_secret.txt")
    assert raw_status in (400, 404)
    assert b"SENSITIVE_CWD_DATA" not in raw_body

    factory = getattr(wrapper_module, factory_name)
    for unsafe_asset in (
        "",
        ".",
        "..",
        "../cwd_secret.txt",
        "README.md",
        "api/main.py",
        "frontend/../api/main.py",
        "frontend/evil.html",
    ):
        with pytest.raises(wrapper_module.SecurityError):
            wrapper_module.resolve_safe_frontend_asset(unsafe_asset, repo_root=tmp_path)
        with pytest.raises(wrapper_module.SecurityError):
            factory(frontend_asset=unsafe_asset, repo_root=tmp_path)

    fake_repo = tmp_path / "fake_repo"
    build_dir = fake_repo / "frontend" / "build"
    build_dir.mkdir(parents=True)
    (build_dir / "index.html").write_text("<html>Build OK</html>", encoding="utf-8")
    (fake_repo / "frontend" / "demo.html").write_text("<html>Demo OK</html>", encoding="utf-8")
    (fake_repo / "README.MD").write_text("REPO_ROOT_SECRET", encoding="utf-8")

    mounted_build_app = factory(frontend_asset="frontend/build", repo_root=fake_repo)
    _assert_hardened_cors(mounted_build_app)
    assert _asgi_request(mounted_build_app, "GET", "/static/index.html").status_code == 200
    assert _asgi_request(mounted_build_app, "GET", "/static/index.html%00").status_code == 400
    assert _asgi_request(mounted_build_app, "GET", "/static/index.html%5c").status_code == 400
    nul_status, _ = _raw_asgi_get_status(mounted_build_app, "/static/index.html\x00")
    assert nul_status == 400
    leak_check = _asgi_request(mounted_build_app, "GET", "/README.MD")
    assert leak_check.status_code == 404
    assert "REPO_ROOT_SECRET" not in leak_check.text

    mounted_demo_app = factory(frontend_asset="frontend/demo.html", repo_root=fake_repo)
    _assert_hardened_cors(mounted_demo_app)
    assert _asgi_request(mounted_demo_app, "GET", "/demo.html").status_code == 200
    assert _asgi_request(mounted_demo_app, "GET", "/README.MD").status_code == 404

    with pytest.raises(wrapper_module.SecurityError):
        wrapper_module.main(["--host", "0.0.0.0"])


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "/../README.MD",
        "/api/../README.MD",
        "/api/%2e%2e/versions",
        "/%252e%252e/README.MD",
        "/%00",
        "/api/%00",
        "/api/%00/health",
        "/api/plugins/%00WorldEdit",
        "/api\\..\\README.MD",
        "/api/%5c../README.MD",
    ],
)
def test_mc_server_handler_rejects_traversal_and_null_byte_paths(unsafe_path: str) -> None:
    status, headers, raw_body = _invoke_mc_handler("GET", unsafe_path)
    assert status == 400
    assert headers.get("content-type", "").startswith("application/json")
    assert headers.get("x-content-type-options") == "nosniff"
    payload = json.loads(raw_body.decode("utf-8"))
    assert "detail" in payload

    head_status, _, head_body = _invoke_mc_handler("HEAD", unsafe_path)
    assert head_status == 400
    assert head_body == b""


@pytest.mark.parametrize(
    "repo_path",
    [
        "/README.MD",
        "/README.md",
        "/requirements.txt",
        "/src/security.py",
        "/pyproject.toml",
    ],
)
def test_mc_server_handler_returns_404_on_arbitrary_repo_files(repo_path: str) -> None:
    status, headers, raw_body = _invoke_mc_handler("GET", repo_path)
    assert status == 404
    assert headers.get("content-type", "").startswith("application/json")
    payload = json.loads(raw_body.decode("utf-8"))
    assert payload == {"detail": "Not Found"}


def test_mc_server_handler_serves_health_and_versions_as_200_json(
    reset_wizard_state: Path,
) -> None:
    h_status, h_headers, h_body = _invoke_mc_handler(
        "GET",
        "/api/health",
        headers={"Origin": "http://localhost:3000"},
    )
    assert h_status == 200
    assert h_headers.get("content-type", "").startswith("application/json")
    assert h_headers.get("x-content-type-options") == "nosniff"
    assert h_headers.get("access-control-allow-origin") == "http://localhost:3000"
    health_json = json.loads(h_body.decode("utf-8"))
    assert health_json["status"] == "healthy"
    assert health_json["version"] == "2.0.0"
    assert Path(health_json["server_dir"]) == reset_wizard_state.resolve(strict=False)

    _, evil_headers, _ = _invoke_mc_handler(
        "GET",
        "/api/health",
        headers={"Origin": "https://attacker.invalid"},
    )
    assert "access-control-allow-origin" not in evil_headers

    v_status, v_headers, v_body = _invoke_mc_handler("GET", "/api/versions")
    assert v_status == 200
    assert v_headers.get("content-type", "").startswith("application/json")
    versions_json = json.loads(v_body.decode("utf-8"))
    assert isinstance(versions_json.get("versions"), list)
    assert len(versions_json["versions"]) > 0
    assert "Paper" in versions_json.get("jar_types", [])

    with final_working_server.create_http_server("127.0.0.1", 0) as httpd:
        assert httpd.RequestHandlerClass is final_working_server.MCServerHandler
    with pytest.raises(final_working_server.SecurityError):
        final_working_server.create_http_server("0.0.0.0", 0)


def test_plugin_install_accepts_and_persists_bukkit_type_and_version(
    reset_wizard_state: Path,
) -> None:
    install_body = {
        "plugin_name": "WorldEdit",
        "type": "bukkit",
        "version": "7.3.6",
    }
    resp = _asgi_request(working_server.app, "POST", "/api/plugins/install", json_body=install_body)
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "success"
    plugin = data["plugin"]
    assert plugin["name"] == "WorldEdit"
    assert plugin["type"] == "bukkit"
    assert plugin["version"] == "7.3.6"
    assert plugin["enabled"] is True

    list_resp = _asgi_request(simple_main.app, "GET", "/api/plugins/list")
    assert list_resp.status_code == 200
    listed = list_resp.json()["plugins"]
    assert len(listed) == 1
    assert listed[0]["name"] == "WorldEdit"
    assert listed[0]["type"] == "bukkit"
    assert listed[0]["version"] == "7.3.6"
    assert listed[0]["enabled"] is True

    yml_path = reset_wizard_state / "plugin_data" / "WorldEdit.yml"
    jar_path = reset_wizard_state / "plugins" / "WorldEdit.jar"
    assert yml_path.is_file()
    assert jar_path.is_file()

    persisted_meta = yaml.safe_load(yml_path.read_text(encoding="utf-8"))
    assert persisted_meta["name"] == "WorldEdit"
    assert persisted_meta["type"] == "bukkit"
    assert persisted_meta["version"] == "7.3.6"

    with zipfile.ZipFile(jar_path, "r") as zf:
        manifest_text = zf.read("META-INF/MANIFEST.MF").decode("utf-8")
    assert "Implementation-Version: 7.3.6" in manifest_text


def test_plugin_install_persists_through_mc_server_handler() -> None:
    req_bytes = json.dumps(
        {"plugin_name": "WorldEdit", "type": "bukkit", "version": "7.3.6"}
    ).encode("utf-8")
    status, headers, raw_body = _invoke_mc_handler(
        "POST",
        "/api/plugins/install",
        body=req_bytes,
        headers={"Content-Type": "application/json"},
    )
    assert status == 200
    assert headers.get("content-type", "").startswith("application/json")
    installed = json.loads(raw_body.decode("utf-8"))["plugin"]
    assert installed["type"] == "bukkit"
    assert installed["version"] == "7.3.6"

    l_status, _, l_body = _invoke_mc_handler("GET", "/api/plugins/list")
    assert l_status == 200
    plugins = json.loads(l_body.decode("utf-8"))["plugins"]
    assert len(plugins) == 1
    assert plugins[0]["name"] == "WorldEdit"
    assert plugins[0]["type"] == "bukkit"
    assert plugins[0]["version"] == "7.3.6"


def test_stdlib_handlers_reject_encoded_tokens_and_serve_26_4() -> None:
    import api.health_check as hc_mod
    import api.simple_server as ss_mod

    for bad_target in (
        "/api\\health",
        "/api/%5chealth",
        "/api/%252e%252e/etc/passwd",
        "/api/health%2500",
        "/api/%25252e%25252e/etc/passwd",
        "/api/health?x=%00",
    ):
        status, headers, _ = _invoke_mc_handler("GET", bad_target)
        assert status == 400
        assert headers.get("x-content-type-options") == "nosniff"
        assert ss_mod._has_unsafe_path_tokens(bad_target) is True
        assert hc_mod._has_unsafe_path_tokens(bad_target) is True

    for handler_cls in (ss_mod.MCServerHandler, hc_mod.APIHandler):
        raw_404 = b"GET /secret_probe HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
        sock_404 = _InMemorySocket(raw_404)
        handler_cls(sock_404, ("127.0.0.1", 51234), _StubServer())  # type: ignore[arg-type]
        head_404, _, body_404 = sock_404.getvalue().partition(b"\r\n\r\n")
        assert b"404" in head_404.splitlines()[0]
        assert b"x-content-type-options: nosniff" in head_404.lower()
        parsed_404 = json.loads(body_404.decode("utf-8"))
        assert parsed_404 == {"error": "Not found"}

        raw_ver = b"GET /api/versions HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
        sock_ver = _InMemorySocket(raw_ver)
        handler_cls(sock_ver, ("127.0.0.1", 51234), _StubServer())  # type: ignore[arg-type]
        _, _, body_ver = sock_ver.getvalue().partition(b"\r\n\r\n")
        ver_json = json.loads(body_ver.decode("utf-8"))
        assert "26.4" in ver_json["versions"]
        assert "1.21.11" in ver_json["versions"]

    for mod in (ss_mod, hc_mod):
        with pytest.raises(api_main.ValidationError):
            mod.main(["--port", "4321"])


def test_unmounted_and_mounted_asgi_nosniff_and_dual_syspath_identity(tmp_path: Path) -> None:
    import subprocess

    for app_obj in (working_server.app, simple_main.app):
        ok_resp = _asgi_request(app_obj, "GET", "/api/health")
        assert ok_resp.status_code == 200
        assert ok_resp.headers.get("x-content-type-options") == "nosniff"

        nf_resp = _asgi_request(app_obj, "GET", "/nonexistent_probe_xyz")
        assert nf_resp.status_code == 404
        assert nf_resp.headers.get("x-content-type-options") == "nosniff"

        for bad_req in (
            "/api/health?x=%00",
            "/static/index.html%00",
            "/api/%5chealth",
            "/api/%25252e%25252e/etc/passwd",
            "/api/health:stream",
            "/api/health%3astream",
            "/api/health%25253astream",
        ):
            bad_resp = _asgi_request(app_obj, "GET", bad_req)
            assert bad_resp.status_code == 400
            assert bad_resp.headers.get("x-content-type-options") == "nosniff"

    for colon_target in ("/api/health:stream", "/api/health%3astream", "/api/health%25253astream"):
        mc_status, mc_headers, _ = _invoke_mc_handler("GET", colon_target)
        assert mc_status == 400
        assert mc_headers.get("x-content-type-options") == "nosniff"

    fake_repo = tmp_path / "mounted_repo"
    (fake_repo / "frontend" / "build").mkdir(parents=True)
    (fake_repo / "frontend" / "build" / "index.html").write_text("<html>OK</html>", encoding="utf-8")
    for mounted_app in (
        working_server.create_working_app(frontend_asset="frontend/build", repo_root=fake_repo),
        simple_main.create_wrapper_app(frontend_asset="frontend/build", repo_root=fake_repo),
    ):
        nf_mounted = _asgi_request(mounted_app, "GET", "/nonexistent_probe_xyz")
        assert nf_mounted.status_code == 404
        assert nf_mounted.headers.get("x-content-type-options") == "nosniff"
        for bad_mounted in (
            "/api/health?x=%252500",
            "/static/index.html:secret",
            "/static/index.html%3asecret",
            "/static/index.html::$DATA",
        ):
            q3_mounted = _asgi_request(mounted_app, "GET", bad_mounted)
            assert q3_mounted.status_code == 400
            assert q3_mounted.headers.get("x-content-type-options") == "nosniff"
        for bad_opt in ("/api/plugins/foo%25253abar", "/api/%25252e%25252e/etc/passwd"):
            opt_bad = _asgi_request(
                mounted_app,
                "OPTIONS",
                bad_opt,
                headers={
                    "Origin": "http://localhost:3000",
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert opt_bad.status_code == 400
            assert opt_bad.headers.get("x-content-type-options") == "nosniff"
        opt_ok = _asgi_request(
            mounted_app,
            "OPTIONS",
            "/api/health",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert opt_ok.status_code == 200
        assert opt_ok.headers.get("x-content-type-options") == "nosniff"

    ws_dir = api_main.get_server_dir()
    ws_dir.mkdir(parents=True, exist_ok=True)
    (ws_dir / "server.properties").write_text("server-port=\u00b25565\n", encoding="utf-8")
    sup_resp = _asgi_request(api_main.app, "GET", "/api/server/status")
    assert sup_resp.status_code == 400
    assert sup_resp.headers.get("x-content-type-options") == "nosniff"

    repo_s = str(REPO_ROOT)
    src_s = str(SRC_DIR)
    for paths, first_mod in (
        ([src_s, repo_s], "src.main"),
        ([repo_s, src_s], "src.main"),
        ([src_s, repo_s], "main"),
        ([repo_s, src_s], "src.install_server"),
    ):
        code = (
            f"import importlib, sys; sys.path[:0] = {paths!r}; "
            f"importlib.import_module({first_mod!r}); "
            "import downloads, fetch_versions, install_server, main, plugin_manager, utils; "
            "assert downloads.SecurityError is main.SecurityError; "
            "assert downloads.PathTraversalError is install_server.PathTraversalError; "
            "assert plugin_manager.SecurityError is main.SecurityError; "
            "assert utils.fetch_link is fetch_versions.fetch_link"
        )
        proc = subprocess.run([sys.executable, "-I", "-B", "-c", code], capture_output=True, text=True)
        assert proc.returncode == 0, f"Failed for {paths} / {first_mod}: {proc.stderr}"
