from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import yaml
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from api.health_check import APIHandler
from api.simple_server import MCServerHandler
from src import downloads, fetch_versions, plugin_manager, utils


# ---------------------------------------------------------------------------
# fetch_versions tests
# ---------------------------------------------------------------------------

def test_curated_and_supported_versions_offline() -> None:
    assert isinstance(fetch_versions.CURATED_MC_VERSIONS, list)
    assert "1.20.1" in fetch_versions.CURATED_MC_VERSIONS
    assert fetch_versions.get_supported_versions(offline=True) == fetch_versions.CURATED_MC_VERSIONS
    assert fetch_versions.get_supported_versions_spigot(offline=True) == fetch_versions.CURATED_MC_VERSIONS
    assert fetch_versions.latest_mc_version(offline=True) == fetch_versions.CURATED_MC_VERSIONS[0]


def test_check_valid_version_offline() -> None:
    assert fetch_versions.check_valid_version("1.20.1", offline=True) is True
    assert fetch_versions.check_valid_version("1.12.2", offline=True) is False
    assert fetch_versions.check_valid_version("1.20.1/../../evil", offline=True) is False
    assert fetch_versions.check_valid_version("not-a-version", offline=True) is False


def test_get_intermidiate_version() -> None:
    assert fetch_versions.get_intermidiate_version("1.20.1") == 20
    assert fetch_versions.get_intermidiate_version("1.16.5") == 16
    assert fetch_versions.get_intermidiate_version("1.8") == 8
    with pytest.raises(ValueError):
        fetch_versions.get_intermidiate_version("1.20.1/../../evil")


def test_fetch_link_validation_and_allowlist() -> None:
    assert fetch_versions.fetch_link("1.20.1", "Spigot") == (
        "https://download.getbukkit.org/spigot/spigot-1.20.1.jar"
    )
    assert fetch_versions.fetch_link("1.20.1", "CraftBukkit") == (
        "https://download.getbukkit.org/craftbukkit/craftbukkit-1.20.1.jar"
    )
    assert fetch_versions.fetch_link("1.20.1", "Purpur") == (
        "https://api.purpurmc.org/v2/purpur/1.20.1/latest/download"
    )

    with pytest.raises(ValueError):
        fetch_versions.fetch_link("1.20.1/../../evil", "Paper")
    with pytest.raises(ValueError):
        fetch_versions.fetch_link("1.20.1", "UnknownType")
    with pytest.raises(ValueError):
        fetch_versions.fetch_link("1.16.5", "Pufferfish")
    with pytest.raises(ValueError):
        fetch_versions.fetch_link("1.13.2", "Purpur")


@pytest.mark.parametrize("java_ver", [8, 16, 17, 21])
def test_get_java_link_supported_versions(monkeypatch: pytest.MonkeyPatch, java_ver: int) -> None:
    monkeypatch.setattr(fetch_versions.platform, "system", lambda: "Windows")
    link = fetch_versions.get_java_link(java_ver, "64bit")
    assert link.startswith("https://github.com/adoptium/")
    assert link.endswith(".zip")


def test_get_java_link_invalid_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch_versions.platform, "system", lambda: "Windows")
    with pytest.raises(ValueError):
        fetch_versions.get_java_link(True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        fetch_versions.get_java_link(99)
    with pytest.raises(ValueError):
        fetch_versions.get_java_link(21, "32bit")


# ---------------------------------------------------------------------------
# utils tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://api.papermc.io/v2/projects/paper",
        "https://127.0.0.1:8080/health",
    ],
)
def test_is_valid_url_accepts_http_https(url: str) -> None:
    assert utils.is_valid_url(url) is True


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "data:text/plain;base64,SGVsbG8=",
        "https://example.com/with space",
        "https://example.com/a\tb",
        "https://example.com/a\r\nb",
        "https:///missing-netloc",
        "http://",
    ],
)
def test_is_valid_url_rejects_unsafe_or_malformed(bad_url: str) -> None:
    assert utils.is_valid_url(bad_url) is False


def test_prompt_helpers_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    import inquirer

    monkeypatch.setattr(inquirer, "prompt", lambda questions: None)
    assert utils.text("Name?", default="world") is None
    assert utils.choice("Pick?", ["a", "b"], default="a") is None
    assert utils.checkbox("Many?", ["a", "b"], default=["a"]) is None

    monkeypatch.setattr(inquirer, "prompt", lambda questions: {"text": "srv"})
    assert utils.text("Name?", default="world") == "srv"

    monkeypatch.setattr(inquirer, "prompt", lambda questions: {"choice": "b"})
    assert utils.choice("Pick?", ["a", "b"], return_index=True) == 1

    monkeypatch.setattr(inquirer, "prompt", lambda questions: {"choice": ["a"]})
    assert utils.checkbox("Many?", ["a", "b"]) == ["a"]

    with pytest.raises(ValueError):
        utils.choice("Pick?", [])
    with pytest.raises(ValueError):
        utils.checkbox("Many?", [])


# ---------------------------------------------------------------------------
# plugin_manager tests
# ---------------------------------------------------------------------------

def test_search_plugins_catalog_offline() -> None:
    assert plugin_manager.search_plugins_catalog("   ", offline=True) == []
    results = plugin_manager.search_plugins_catalog("Essentials", offline=True)
    assert len(results) > 0
    assert all("name" in r and "score" in r for r in results)
    scores = [float(r["score"]) for r in results]
    assert scores == sorted(scores, reverse=True)


@pytest.mark.parametrize(
    "bad_name",
    ["../evil", "CON", "foo/bar", "foo\\bar", "foo\x00bar"],
)
def test_install_plugin_safe_rejects_unsafe_names(tmp_path: Path, bad_name: str) -> None:
    with pytest.raises(plugin_manager.SecurityError):
        plugin_manager.install_plugin_safe(tmp_path, bad_name, offline=True)


def test_plugin_lifecycle_install_list_toggle_update_delete(tmp_path: Path) -> None:
    installed = plugin_manager.install_plugin_safe(
        tmp_path,
        "Vault",
        source="spigot",
        plugin_id=34315,
        jar_bytes=b"PK\x05\x06" + b"\x00" * 18,
        offline=True,
    )
    jar_path = Path(str(installed["jar_path"]))
    yml_path = Path(str(installed["yml_path"]))
    assert jar_path.is_file()
    assert yml_path.is_file()

    listed = plugin_manager.list_plugins_detailed(tmp_path)
    assert len(listed) == 1
    assert listed[0]["name"] == "Vault"
    assert listed[0]["enabled"] is True
    assert listed[0]["metadata"]["version-id"] == "offline"

    disabled = plugin_manager.toggle_plugin_safe(tmp_path, "Vault")
    assert disabled["enabled"] is False
    assert Path(str(disabled["path"])).name.endswith(".jar.disabled")
    assert plugin_manager.list_plugins_detailed(tmp_path)[0]["enabled"] is False

    enabled = plugin_manager.toggle_plugin_safe(tmp_path, "Vault")
    assert enabled["enabled"] is True
    assert Path(str(enabled["path"])).name.endswith(".jar")

    with pytest.raises(plugin_manager.SecurityError):
        plugin_manager.toggle_plugin_safe(tmp_path, "../evil")

    # Remove yml and verify update_plugins_safe(offline=True) creates a regular file, never a dir.
    yml_path.unlink()
    assert not yml_path.exists()
    upd = plugin_manager.update_plugins_safe(tmp_path, offline=True)
    assert upd["offline"] is True
    assert upd["checked"] == 1
    assert yml_path.is_file()
    assert not yml_path.is_dir()
    meta = yaml.safe_load(yml_path.read_text(encoding="utf-8"))
    assert meta["name"] == "Vault"
    assert meta["type"] == "spigot"
    assert meta["id"] == "34315"

    with pytest.raises(plugin_manager.SecurityError):
        plugin_manager.delete_plugin_safe(tmp_path, "../evil")

    deleted = plugin_manager.delete_plugin_safe(tmp_path, "Vault")
    assert len(deleted["deleted_files"]) == 2
    assert not jar_path.exists()
    assert not yml_path.exists()


# ---------------------------------------------------------------------------
# API server handler tests
# ---------------------------------------------------------------------------

class _NonClosingBytesIO(io.BytesIO):
    def close(self) -> None:
        pass


class _FakeSocket:
    def __init__(self, raw_request: bytes) -> None:
        self._in = io.BytesIO(raw_request)
        self.out = _NonClosingBytesIO()

    def makefile(self, mode: str, *args, **kwargs):
        if "r" in mode:
            return self._in
        return self.out

    def sendall(self, data: bytes) -> None:
        self.out.write(data)

    def close(self) -> None:
        pass


def _invoke_handler(handler_cls: type, path: str) -> tuple[int, dict]:
    raw_req = f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode("ascii")
    sock = _FakeSocket(raw_req)
    handler_cls(sock, ("127.0.0.1", 0), None)
    raw_resp = sock.out.getvalue().decode("utf-8")
    head, _, body = raw_resp.partition("\r\n\r\n")
    status_line = head.splitlines()[0]
    status_code = int(status_line.split(" ")[1])
    return status_code, json.loads(body)


@pytest.mark.parametrize("handler_cls", [MCServerHandler, APIHandler])
def test_http_api_handlers_in_memory(handler_cls: type) -> None:
    status, health = _invoke_handler(handler_cls, "/api/health")
    assert status == 200
    assert health["status"] == "healthy"

    status, versions = _invoke_handler(handler_cls, "/api/versions")
    assert status == 200
    assert isinstance(versions["versions"], list)
    assert "1.20.1" in versions["versions"]

    for bad_path in ("/..%2fREADME.MD", "/%00"):
        status, err = _invoke_handler(handler_cls, bad_path)
        assert status == 400
        assert err["error"] == "Bad request"

    status, not_found = _invoke_handler(handler_cls, "/README.MD")
    assert status == 404
    assert not_found["error"] == "Not found"


# ---------------------------------------------------------------------------
# 26.4, Java 25, PaperMC v3, and D01..D14 regression tests
# ---------------------------------------------------------------------------

class _MockResponse:
    def __init__(self, payload: object = None, content: bytes = b"", status_code: int = 200) -> None:
        self._payload = payload
        self.content = content
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> object:
        return self._payload


def test_mc_26_4_and_java_25_and_d10_version_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    assert fetch_versions.CURATED_MC_VERSIONS[0] == "26.4"
    assert "1.21.11" in fetch_versions.CURATED_MC_VERSIONS
    assert fetch_versions.check_valid_version("26.4", offline=True) is True
    assert fetch_versions.check_valid_version("26.1.2", offline=True) is True
    assert fetch_versions.get_intermidiate_version("26.4") == 26
    assert fetch_versions.get_intermidiate_version("1.21.11") == 21

    for bad in ("1.01", "1.21.01", "26.0", "25.1", "026.1", "26.01", "26.1.01"):
        assert fetch_versions.check_valid_version(bad, offline=False) is False
        with pytest.raises(ValueError):
            fetch_versions.get_intermidiate_version(bad)

    monkeypatch.setattr(fetch_versions.platform, "system", lambda: "Windows")
    j25_portable = fetch_versions.get_java_link(25, "64bit")
    assert "temurin25-binaries" in j25_portable
    assert j25_portable.endswith(".zip")
    assert fetch_versions.java_install[25]["installer"]["Windows"]["64bit"].endswith(".msi")

    assert "1.21" in downloads.jars
    assert "26.4" in downloads.jars
    assert downloads.jars["1.21"]["Paper"].endswith(".jar")
    assert downloads.jars["26.4"]["Paper"].endswith(".jar")
    assert downloads.jars["26.4"]["Vanilla"].endswith(".jar")
    for ver_map in downloads.jars.values():
        for jar_url in ver_map.values():
            assert not jar_url.endswith(".json")
            assert not jar_url.endswith("/builds/latest")


def test_paper_v3_and_v2_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    def mock_v3(url: str, timeout: int = 15, headers: dict[str, str] | None = None) -> _MockResponse:
        assert url == "https://fill.papermc.io/v3/projects/paper/versions/26.4/builds/latest"
        assert headers is not None
        assert "mc-server-wizard" in headers.get("User-Agent", "")
        return _MockResponse({"id": 42, "downloads": {"server:default": {"url": "https://fill.papermc.io/dl/paper-26.4-42.jar"}}})

    monkeypatch.setattr(fetch_versions.requests, "get", mock_v3)
    paper_v3 = fetch_versions.Paper("26.4")
    assert paper_v3.latest_build() == 42
    assert paper_v3.url == "https://fill.papermc.io/dl/paper-26.4-42.jar"

    monkeypatch.setattr(
        fetch_versions.requests,
        "get",
        lambda url, timeout=15, headers=None: _MockResponse({"builds": [101, 105]}),
    )
    paper_v2 = fetch_versions.Paper("1.20.1")
    assert paper_v2.latest_build() == 105
    assert paper_v2.url == "https://papermc.io/api/v2/projects/paper/versions/1.20.1/builds/105/downloads/paper-1.20.1-105.jar"


def test_d08_pufferfish_and_d09_vanilla_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError):
        fetch_versions.Pufferfish("26.4")

    def mock_puffer_117(url: str, timeout: int = 15) -> _MockResponse:
        if url.endswith("/job/Pufferfish-1.17/api/json"):
            return _MockResponse({"builds": [{"url": "https://ci.pufferfish.host/job/Pufferfish-1.17/22", "number": 22}]})
        return _MockResponse({"artifacts": [{"displayPath": "Pufferfish-1.17.1-R0.1-SNAPSHOT.jar"}]})

    monkeypatch.setattr(fetch_versions.requests, "get", mock_puffer_117)
    assert fetch_versions.Pufferfish("1.17.1").url.endswith("Pufferfish-1.17.1-R0.1-SNAPSHOT.jar")

    def mock_puffer_traversal(url: str, timeout: int = 15) -> _MockResponse:
        if url.endswith("/job/Pufferfish-1.18/api/json"):
            return _MockResponse({"builds": [{"url": "https://ci.pufferfish.host/job/Pufferfish-1.18/1", "number": 1}]})
        return _MockResponse({"artifacts": [{"displayPath": "../evil.jar"}]})

    monkeypatch.setattr(fetch_versions.requests, "get", mock_puffer_traversal)
    with pytest.raises(ValueError):
        fetch_versions.Pufferfish("1.18.2")

    monkeypatch.setattr(
        fetch_versions.requests,
        "get",
        lambda url, timeout=15: _MockResponse({"builds": [{"number": 1}]}),
    )
    with pytest.raises(ValueError):
        fetch_versions.Pufferfish("1.18.2")

    def mock_vanilla_missing(url: str, timeout: int = 15) -> _MockResponse:
        if "version_manifest" in url:
            return _MockResponse({"versions": [{"id": "26.4", "url": "https://piston-meta.mojang.com/v1/26.4.json"}]})
        return _MockResponse({"downloads": {}})

    monkeypatch.setattr(fetch_versions.requests, "get", mock_vanilla_missing)
    with pytest.raises(ValueError):
        fetch_versions.Vanilla("26.4")


def test_d11_d12_d13_downloads_and_url_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for bad_port_url in ("https://example.com:0/a.jar", "https://example.com:99999/a.jar", "https://example.com:abc/a.jar"):
        assert utils.is_valid_url(bad_port_url) is False
        with pytest.raises(ValueError):
            downloads.validate_download_url(bad_port_url)

    for bad_timeout in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            downloads.download_file("https://example.com/a.jar", tmp_path / "a.jar", timeout=bad_timeout)

    called = False

    def fail_if_called(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("network should not be called")

    monkeypatch.setattr(downloads.requests, "get", fail_if_called)
    with pytest.raises(ValueError):
        downloads.validate_destination_path("CON:stream")
    existing_dir = tmp_path / "subdir"
    existing_dir.mkdir()
    with pytest.raises(ValueError):
        downloads.download_file("https://example.com/a.jar", existing_dir)
    assert called is False


def test_d14_choice_duplicate_options(monkeypatch: pytest.MonkeyPatch) -> None:
    import inquirer

    captured_choices: list[object] = []

    def fake_prompt(questions):
        captured_choices.append(questions[0].choices)
        return {"choice": 1}

    monkeypatch.setattr(inquirer, "prompt", fake_prompt)
    idx = utils.choice("Pick", ["Vault", "Vault"], return_index=True)
    assert idx == 1
    normalized = [(c.label, c.value) if hasattr(c, "label") else c for c in captured_choices[0]]
    assert normalized == [("Vault", 0), ("Vault", 1)]


def test_d01_to_d07_plugin_manager_fixes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # D02: curated slug derived from URL path
    clearlag = [p for p in plugin_manager.search_plugins_catalog("ClearLag", offline=True) if p["name"] == "ClearLag"][0]
    assert clearlag["slug"] == "clearlagg"

    # D01: reject None or blank slug for bukkit
    for bad_slug in (None, "", "   "):
        sr = plugin_manager.SearchResult("bukkit", "ClearLag", 1, slug=bad_slug)
        with pytest.raises(ValueError):
            plugin_manager.get_download_url(sr)
        with pytest.raises(ValueError):
            plugin_manager.get_version_id("bukkit", 1, bad_slug)
        with pytest.raises(ValueError):
            plugin_manager.install_plugin_safe(tmp_path, "ClearLag", source="bukkit", slug=bad_slug, offline=True)

    # D03: get_version_id parses /files/<id> safely
    monkeypatch.setattr(
        plugin_manager.requests,
        "get",
        lambda url, timeout=15: _MockResponse(content=b'<table><tbody><tr><td><a href="/projects/clearlagg/files/123456/">v</a></td></tr></tbody></table>'),
    )
    assert plugin_manager.get_version_id("bukkit", 1, "clearlagg") == "123456"
    monkeypatch.setattr(
        plugin_manager.requests,
        "get",
        lambda url, timeout=15: _MockResponse(content=b'<table><tbody><tr><td><a href="/projects/clearlagg/bad/">v</a></td></tr></tbody></table>'),
    )
    with pytest.raises(ValueError):
        plugin_manager.get_version_id("bukkit", 1, "clearlagg")

    # D04: dotted plugin name preserves stem in get_plugin_yml
    plugin_manager.set_root(tmp_path)
    sr_dot = plugin_manager.SearchResult("spigot", "My.Plugin", 42)
    pl_dot = plugin_manager.Plugin(sr_dot, offline=True)
    yml_data = pl_dot.get_plugin_yml(tmp_path / "plugins" / "My.Plugin~s~42.jar.disabled")
    assert yml_data["name"] == "My.Plugin"

    # D05: malformed or non-dict YAML raises ValueError
    (tmp_path / "plugins" / "My.Plugin~s~42.jar").write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    bad_yml = tmp_path / "plugin_data" / "My.Plugin~s~42.yml"
    bad_yml.write_text("- just\n- a\n- list\n", encoding="utf-8")
    with pytest.raises(ValueError):
        plugin_manager.list_plugins_detailed(tmp_path)
    bad_yml.write_text("invalid: [unclosed", encoding="utf-8")
    with pytest.raises(ValueError):
        plugin_manager.list_plugins_detailed(tmp_path)
    bad_yml.unlink()
    (tmp_path / "plugins" / "My.Plugin~s~42.jar").unlink()

    # D06: query encoding in Spigot and Bukkit search
    seen_urls: list[str] = []

    def mock_search(url: str, timeout: int = 15) -> _MockResponse:
        seen_urls.append(url)
        return _MockResponse([])

    monkeypatch.setattr(plugin_manager.requests, "get", mock_search)
    plugin_manager.Search("foo/bar?x=1&y=2")
    assert "foo%2Fbar%3Fx%3D1%26y%3D2" in seen_urls[0]
    assert "foo%2Fbar%3Fx%3D1%26y%3D2" in seen_urls[1]

    # D07: list_plugins skips directories and download_plugin validates yml_path first
    (tmp_path / "plugins" / "FakeDir.jar").mkdir()
    assert plugin_manager.list_plugins() == []
    assert plugin_manager.list_plugins_detailed(tmp_path) == []
    plugin_manager.yml_path = ""
    with pytest.raises(RuntimeError):
        plugin_manager.download_plugin(sr_dot, tmp_path / "plugins")
