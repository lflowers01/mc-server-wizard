#!/usr/bin/env python3
"""Hardened HTTP and Uvicorn server entrypoint for MC Server Wizard."""

from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple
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

from api.main import (
    ALLOWED_ORIGINS,
    PathTraversalError,
    SecurityError,
    ValidationError,
    app,
    ensure_strict_int,
    get_server_dir,
    get_supported_versions,
    resolve_within_root,
    validate_port,
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
MAX_REQUEST_BODY_BYTES = 1_048_576
_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "content-length",
    }
)


def _has_unsafe_path_tokens(raw_target: str) -> bool:
    if not isinstance(raw_target, str) or not raw_target or not raw_target.startswith("/"):
        return True
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_target):
        return True

    split = urllib.parse.urlsplit(raw_target)
    q1 = urllib.parse.unquote(split.query)
    q2 = urllib.parse.unquote(q1)
    q3 = urllib.parse.unquote(q2)
    for q_candidate in (split.query, q1, q2, q3):
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in q_candidate):
            return True

    p0 = split.path
    p1 = urllib.parse.unquote(p0)
    p2 = urllib.parse.unquote(p1)
    p3 = urllib.parse.unquote(p2)
    for candidate in (raw_target.split("?", 1)[0], p0, p1, p2, p3):
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in candidate):
            return True
        if "\\" in candidate or ":" in candidate:
            return True
        segments = [seg for seg in candidate.split("/") if seg != ""]
        if any(seg in {".", ".."} for seg in segments):
            return True
    return False


def _is_allowed_api_route(clean_path: str) -> bool:
    return clean_path == "/" or clean_path == "/api" or clean_path.startswith("/api/")


async def _invoke_asgi_app(
    *,
    method: str,
    path: str,
    query_string: str,
    headers: List[Tuple[str, str]],
    body: bytes,
    client_addr: Tuple[str, int],
    server_addr: Tuple[str, int],
) -> Tuple[int, List[Tuple[str, str]], bytes]:
    raw_headers = [
        (name.lower().encode("latin-1", errors="ignore"), value.encode("latin-1", errors="ignore"))
        for name, value in headers
    ]
    scope: Dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": query_string.encode("latin-1", errors="ignore"),
        "root_path": "",
        "headers": raw_headers,
        "client": client_addr,
        "server": server_addr,
    }

    request_delivered = False
    response_status = 500
    response_headers: List[Tuple[str, str]] = []
    response_chunks: List[bytes] = []

    async def receive() -> Dict[str, Any]:
        nonlocal request_delivered
        if not request_delivered:
            request_delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: Dict[str, Any]) -> None:
        nonlocal response_status, response_headers
        msg_type = message.get("type")
        if msg_type == "http.response.start":
            response_status = int(message.get("status", 500))
            raw_resp_headers = message.get("headers", [])
            response_headers = [
                (k.decode("latin-1"), v.decode("latin-1"))
                for k, v in raw_resp_headers
            ]
        elif msg_type == "http.response.body":
            chunk = message.get("body", b"")
            if chunk:
                response_chunks.append(bytes(chunk))

    await app(scope, receive, send)
    return response_status, response_headers, b"".join(response_chunks)


def _dispatch_asgi_sync(
    *,
    method: str,
    path: str,
    query_string: str,
    headers: List[Tuple[str, str]],
    body: bytes,
    client_addr: Tuple[str, int],
    server_addr: Tuple[str, int],
) -> Tuple[int, List[Tuple[str, str]], bytes]:
    coro = _invoke_asgi_app(
        method=method,
        path=path,
        query_string=query_string,
        headers=headers,
        body=body,
        client_addr=client_addr,
        server_addr=server_addr,
    )
    try:
        asyncio.get_running_loop()
        has_loop = True
    except RuntimeError:
        has_loop = False

    if not has_loop:
        return asyncio.run(coro)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(asyncio.run, coro)
        return future.result(timeout=30.0)


class MCServerHandler(BaseHTTPRequestHandler):
    """Request handler backed by api.main.app that never serves arbitrary filesystem paths."""

    server_version = "MCServerWizard/2.0"

    def _send_json_bytes(
        self,
        status_code: int,
        payload: Dict[str, Any],
        *,
        extra_headers: Optional[List[Tuple[str, str]]] = None,
        head_only: bool = False,
    ) -> None:
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        origin = self.headers.get("Origin", "").strip()
        if origin and origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Vary", "Origin")
        if extra_headers is not None:
            for header_name, header_val in extra_headers:
                self.send_header(header_name, header_val)
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        if not head_only:
            self.wfile.write(encoded)

    def _read_bounded_body(self) -> Optional[bytes]:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return b""
        stripped = raw_length.strip()
        if not stripped:
            return b""
        try:
            content_length = int(stripped)
        except ValueError:
            self._send_json_bytes(400, {"detail": "Invalid Content-Length header"})
            return None
        if content_length < 0:
            self._send_json_bytes(400, {"detail": "Negative Content-Length header"})
            return None
        if content_length > MAX_REQUEST_BODY_BYTES:
            self._send_json_bytes(413, {"detail": "Request payload exceeds maximum size"})
            return None
        if content_length == 0:
            return b""
        return self.rfile.read(content_length)

    def _handle_http_method(self, method: str, *, head_only: bool = False) -> None:
        raw_target = self.path
        if _has_unsafe_path_tokens(raw_target):
            self._send_json_bytes(
                400,
                {"detail": "Invalid request path: traversal and control characters are forbidden"},
                head_only=head_only,
            )
            return

        split_target = urllib.parse.urlsplit(raw_target)
        clean_path = urllib.parse.unquote(split_target.path)
        if not _is_allowed_api_route(clean_path):
            self._send_json_bytes(
                404,
                {"detail": "Not Found"},
                head_only=head_only,
            )
            return

        body = b"" if method in ("GET", "HEAD", "OPTIONS") else self._read_bounded_body()
        if body is None:
            return

        header_items = [(k, v) for k, v in self.headers.items()]
        client_host = str(self.client_address[0]) if self.client_address else "127.0.0.1"
        client_port = int(self.client_address[1]) if self.client_address and len(self.client_address) > 1 else 0
        srv_addr = getattr(self.server, "server_address", (DEFAULT_HOST, DEFAULT_PORT))
        server_host = str(srv_addr[0]) if srv_addr else DEFAULT_HOST
        server_port = int(srv_addr[1]) if srv_addr and len(srv_addr) > 1 else DEFAULT_PORT

        asgi_method = "GET" if head_only else method
        status_code, resp_headers, resp_body = _dispatch_asgi_sync(
            method=asgi_method,
            path=clean_path,
            query_string=split_target.query,
            headers=header_items,
            body=body,
            client_addr=(client_host, client_port),
            server_addr=(server_host, server_port),
        )

        self.send_response(status_code)
        has_nosniff = False
        for h_name, h_val in resp_headers:
            low = h_name.lower()
            if low in _HOP_BY_HOP_HEADERS:
                continue
            if low == "x-content-type-options":
                has_nosniff = True
            self.send_header(h_name, h_val)
        if not has_nosniff:
            self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        if not head_only and resp_body:
            self.wfile.write(resp_body)

    def do_GET(self) -> None:
        self._handle_http_method("GET")

    def do_HEAD(self) -> None:
        self._handle_http_method("HEAD", head_only=True)

    def do_POST(self) -> None:
        self._handle_http_method("POST")

    def do_PUT(self) -> None:
        self._handle_http_method("PUT")

    def do_DELETE(self) -> None:
        self._handle_http_method("DELETE")

    def do_OPTIONS(self) -> None:
        self._handle_http_method("OPTIONS")


def create_http_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """Create a loopback-bound ThreadingHTTPServer using MCServerHandler."""
    if host not in ALLOWED_LOOPBACK_HOSTS:
        raise SecurityError(f"HTTP server must bind to loopback host only, got: {host!r}")
    checked_port = ensure_strict_int(port, "port", min_value=0, max_value=65535)
    if checked_port != 0:
        checked_port = validate_port(checked_port)
    return ThreadingHTTPServer((host, checked_port), MCServerHandler)


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Run MC Server Wizard server.")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--stdlib",
        action="store_true",
        help="Serve via stdlib ThreadingHTTPServer instead of uvicorn.",
    )
    args = parser.parse_args(argv)

    if args.host not in ALLOWED_LOOPBACK_HOSTS:
        raise SecurityError(f"Server must bind to loopback host only, got: {args.host!r}")
    checked_port = validate_port(args.port)

    if not args.stdlib:
        try:
            import uvicorn
        except ImportError:
            uvicorn = None
        if uvicorn is not None:
            uvicorn.run(app, host=args.host, port=checked_port)
            return

    try:
        with create_http_server(host=args.host, port=checked_port) as httpd:
            print(f"MC Server Wizard API server running at http://{args.host}:{checked_port}")
            httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")


__all__ = [
    "ALLOWED_LOOPBACK_HOSTS",
    "ALLOWED_ORIGINS",
    "API_DIR",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "HTTPServer",
    "MCServerHandler",
    "PathTraversalError",
    "REPO_ROOT",
    "SRC_DIR",
    "SecurityError",
    "ThreadingHTTPServer",
    "ValidationError",
    "app",
    "create_http_server",
    "get_server_dir",
    "get_supported_versions",
    "main",
    "resolve_within_root",
    "validate_port",
]

if __name__ == "__main__":
    main()
