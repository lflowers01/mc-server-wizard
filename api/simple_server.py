#!/usr/bin/env python3
"""Simple HTTP API server for MC Server Wizard."""
from __future__ import annotations

import argparse
import http.server
import json
from pathlib import Path
import sys
from typing import List, Optional
import urllib.parse

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
for _p in (REPO_ROOT, SRC_DIR):
    _s = str(_p)
    if _s not in sys.path:
        sys.path.insert(0, _s)

from fetch_versions import get_supported_versions  # noqa: E402
from validation import validate_port  # noqa: E402

FALLBACK_VERSIONS: List[str] = [
    "26.4",
    "26.3",
    "26.2",
    "26.1.2",
    "26.1",
    "1.21.11",
    "1.21.10",
    "1.21.8",
    "1.21.5",
    "1.21.4",
    "1.21.1",
    "1.20.6",
    "1.20.4",
    "1.20.1",
    "1.19.4",
    "1.18.2",
    "1.17.1",
    "1.16.5",
]
ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})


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


class MCServerHandler(http.server.BaseHTTPRequestHandler):
    """Serve static JSON API routes without accessing arbitrary CWD files."""

    def _send_json(self, status_code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        raw_path = self.path
        if _has_unsafe_path_tokens(raw_path):
            self._send_json(400, {"error": "Bad request"})
            return

        route = urllib.parse.urlsplit(raw_path).path
        if route == "/api/health":
            self._send_json(
                200,
                {
                    "status": "healthy",
                    "message": "MC Server Wizard API is running",
                    "version": "2.0.0",
                },
            )
        elif route == "/api/versions":
            try:
                versions = list(get_supported_versions(offline=True))
            except Exception:
                versions = list(FALLBACK_VERSIONS)
            self._send_json(200, {"versions": versions, "latest_version": versions[0]})
        else:
            self._send_json(404, {"error": "Not found"})


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Run MC Server Wizard simple HTTP server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    if args.host not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(f"Loopback host required, got {args.host!r}")
    port = validate_port(args.port)
    try:
        with http.server.ThreadingHTTPServer((args.host, port), MCServerHandler) as httpd:
            print(f"MC Server Wizard API server running at http://{args.host}:{port}")
            httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    except OSError as exc:
        print(f"Error starting server: {exc}")


if __name__ == "__main__":
    main()
