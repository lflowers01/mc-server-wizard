"""Pytest configuration: import paths, workspace isolation, and outbound network guard."""

from __future__ import annotations

import http.client
import socket
import sys
import urllib.request
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
for _entry in (REPO_ROOT, REPO_ROOT / "src", REPO_ROOT / "api"):
    _entry_str = str(_entry)
    if _entry_str not in sys.path:
        sys.path.insert(0, _entry_str)


@pytest.fixture(autouse=True)
def isolated_workspace_and_no_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate MC_WIZARD_SERVER_DIR per test and block live outbound network calls."""
    workspace = tmp_path / "server_workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("MC_WIZARD_SERVER_DIR", str(workspace))

    def _block_network(*args, **kwargs):
        raise RuntimeError("Live outbound network calls are blocked in tests")

    monkeypatch.setattr(socket, "create_connection", _block_network)
    monkeypatch.setattr(urllib.request, "urlopen", _block_network)
    monkeypatch.setattr(http.client.HTTPConnection, "connect", _block_network)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", _block_network)

    try:
        import requests.sessions

        monkeypatch.setattr(requests.sessions.Session, "request", _block_network)
    except ImportError:
        pass

    return workspace
