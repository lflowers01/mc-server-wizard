"""End-to-end tests for the FastAPI endpoints in api/main.py."""

from __future__ import annotations

import inspect
from pathlib import Path
import platform
import sys
import zipfile

from fastapi.testclient import TestClient
import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from api.main import app


@pytest.fixture()
def api_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    server_dir = tmp_path / "srv"
    monkeypatch.setenv("MC_WIZARD_SERVER_DIR", str(server_dir))
    if "app" not in inspect.signature(httpx.Client.__init__).parameters:
        orig_init = httpx.Client.__init__

        def _compat_init(self: httpx.Client, *args: object, app: object = None, **kwargs: object) -> None:
            orig_init(self, *args, **kwargs)

        monkeypatch.setattr(httpx.Client, "__init__", _compat_init)
    with TestClient(app) as client:
        yield client, server_dir


def _valid_install_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "version": "1.20.4",
        "jar_type": "Paper",
        "memory": 2,
        "port": 25565,
        "eula_accepted": True,
        "gui": False,
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# 1. Root, health, versions, and CORS
# ---------------------------------------------------------------------------


def test_root_health_and_versions(api_env: tuple[TestClient, Path]) -> None:
    client, server_dir = api_env

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.json()["version"] == "2.0.0"

    health_resp = client.get("/api/health")
    assert health_resp.status_code == 200
    health_data = health_resp.json()
    assert health_data["status"] == "healthy"
    assert Path(health_data["server_dir"]) == server_dir.resolve()

    versions_resp = client.get("/api/versions")
    assert versions_resp.status_code == 200
    versions_data = versions_resp.json()
    assert "1.20.4" in versions_data["versions"]
    assert "26.4" in versions_data["versions"]
    assert "1.21.11" in versions_data["versions"]
    assert versions_data["latest_version"] == "26.4"
    assert "Paper" in versions_data["jar_types"]


def test_cors_allows_trusted_and_rejects_untrusted_origins(
    api_env: tuple[TestClient, Path],
) -> None:
    client, _ = api_env

    ok_preflight = client.options(
        "/api/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert ok_preflight.status_code == 200
    assert ok_preflight.headers.get("access-control-allow-origin") == "http://localhost:3000"

    ok_get = client.get("/api/health", headers={"Origin": "http://localhost:3000"})
    assert ok_get.status_code == 200
    assert ok_get.headers.get("access-control-allow-origin") == "http://localhost:3000"

    bad_preflight = client.options(
        "/api/health",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert bad_preflight.status_code == 400
    assert "access-control-allow-origin" not in bad_preflight.headers

    bad_get = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert bad_get.status_code == 200
    assert "access-control-allow-origin" not in bad_get.headers


# ---------------------------------------------------------------------------
# 2. Server install
# ---------------------------------------------------------------------------


def test_server_install_valid_offline(api_env: tuple[TestClient, Path]) -> None:
    client, server_dir = api_env

    resp = client.post("/api/server/install", json=_valid_install_payload())
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "success"
    assert data["version"] == "1.20.4"
    assert data["jar_type"] == "Paper"
    assert data["memory_gb"] == 2
    assert data["port"] == 25565
    assert data["eula_accepted"] is True
    assert data["jar_installed"] is True

    eula_path = server_dir / "eula.txt"
    props_path = server_dir / "server.properties"
    expected_script = "start.cmd" if platform.system() == "Windows" else "start.sh"
    script_path = server_dir / expected_script

    assert eula_path.is_file()
    assert "eula=true" in eula_path.read_text(encoding="utf-8")
    assert props_path.is_file()
    assert "server-port=25565" in props_path.read_text(encoding="utf-8")
    assert script_path.is_file()
    assert "-Xmx2G" in script_path.read_text(encoding="utf-8")
    assert (server_dir / "server.jar").is_file()


@pytest.mark.parametrize(
    "payload",
    [
        _valid_install_payload(eula_accepted=False),
        {"version": "1.20.4", "jar_type": "Paper", "memory": 2, "port": 25565},
        _valid_install_payload(memory=True),
        _valid_install_payload(memory=0),
        _valid_install_payload(memory=128),
        _valid_install_payload(port=True),
        _valid_install_payload(port=80),
        _valid_install_payload(port=4321),
        _valid_install_payload(jar_type="Pufferfish", version="1.16.5"),
        _valid_install_payload(version="1.20.1/../../evil"),
        _valid_install_payload(server_properties={"level-name": "../escape"}),
    ],
)
def test_server_install_rejects_invalid_inputs(
    api_env: tuple[TestClient, Path],
    payload: dict[str, object],
) -> None:
    client, _ = api_env
    resp = client.post("/api/server/install", json=payload)
    assert resp.status_code in (400, 422)


# ---------------------------------------------------------------------------
# 3. Server status, EULA, properties, start, and stop
# ---------------------------------------------------------------------------


def test_server_status_eula_start_and_stop(api_env: tuple[TestClient, Path]) -> None:
    client, server_dir = api_env

    status_before = client.get("/api/server/status")
    assert status_before.status_code == 200
    assert status_before.json()["is_running"] is False
    assert status_before.json()["eula_accepted"] is False
    assert status_before.json()["jar_installed"] is False

    # Start blocked when EULA is not accepted
    blocked_start = client.post("/api/server/start")
    assert blocked_start.status_code == 400
    assert "eula" in blocked_start.json()["detail"].lower()

    # EULA endpoint rejects False and accepts True
    bad_eula = client.post("/api/server/eula", json={"accepted": False})
    assert bad_eula.status_code == 400
    ok_eula = client.post("/api/server/eula", json={"accepted": True})
    assert ok_eula.status_code == 200
    assert ok_eula.json()["eula_accepted"] is True
    assert (server_dir / "eula.txt").is_file()

    # Still blocked without server.jar
    no_jar_start = client.post("/api/server/start")
    assert no_jar_start.status_code == 400

    # Install server, then start and stop
    assert client.post("/api/server/install", json=_valid_install_payload()).status_code == 200

    started = client.post("/api/server/start")
    assert started.status_code == 200
    assert started.json()["is_running"] is True
    assert client.get("/api/server/status").json()["is_running"] is True

    stopped = client.post("/api/server/stop")
    assert stopped.status_code == 200
    assert stopped.json()["is_running"] is False
    assert client.get("/api/server/status").json()["is_running"] is False


def test_server_properties_validation_and_atomic_persistence(
    api_env: tuple[TestClient, Path],
) -> None:
    client, server_dir = api_env
    assert client.post("/api/server/install", json=_valid_install_payload()).status_code == 200

    get_resp = client.get("/api/server/properties")
    assert get_resp.status_code == 200
    assert get_resp.json()["properties"]["server-port"] == "25565"

    # CRLF injection rejected
    crlf_resp = client.put(
        "/api/server/properties",
        json={"motd": "Hello\r\nserver-port=25566"},
    )
    assert crlf_resp.status_code == 400

    # Port collision rejected
    collision_resp = client.put(
        "/api/server/properties",
        json={"server-port": 25565, "rcon.port": 25565},
    )
    assert collision_resp.status_code == 400

    # Weak rcon.password rejected when enable-rcon is true
    weak_pw_resp = client.put(
        "/api/server/properties",
        json={"enable-rcon": True, "rcon.password": "short"},
    )
    assert weak_pw_resp.status_code == 400

    # Valid update persists atomically without leftover .tmp files
    valid_update = client.put(
        "/api/server/properties",
        json={
            "properties": {
                "motd": "Updated Offline Server",
                "max-players": 42,
                "enable-rcon": True,
                "rcon.port": 25575,
                "rcon.password": "StrongPass1234",
            }
        },
    )
    assert valid_update.status_code == 200
    props = client.get("/api/server/properties").json()["properties"]
    assert props["motd"] == "Updated Offline Server"
    assert props["max-players"] == "42"
    assert props["rcon.port"] == "25575"
    assert not list(server_dir.glob(".server.properties.*.tmp"))


# ---------------------------------------------------------------------------
# 4. Plugins endpoints
# ---------------------------------------------------------------------------


def test_plugins_search_install_list_toggle_update_delete(
    api_env: tuple[TestClient, Path],
) -> None:
    client, server_dir = api_env

    search_resp = client.post("/api/plugins/search", json={"query": "Essentials"})
    assert search_resp.status_code == 200
    assert search_resp.json()["count"] >= 1
    assert any(p["name"] == "EssentialsX" for p in search_resp.json()["results"])

    # Traversal and reserved device names rejected on install
    for bad_name in ("../evil", "CON"):
        bad_resp = client.post("/api/plugins/install", json={"plugin_name": bad_name})
        assert bad_resp.status_code == 400

    install_resp = client.post(
        "/api/plugins/install",
        json={"plugin_name": "EssentialsX", "version": "2.20.1", "plugin_type": "spigot"},
    )
    assert install_resp.status_code == 200
    assert (server_dir / "plugins" / "EssentialsX.jar").is_file()
    assert (server_dir / "plugin_data" / "EssentialsX.yml").is_file()

    list_resp = client.get("/api/plugins/list")
    assert list_resp.status_code == 200
    assert list_resp.json()["count"] == 1
    assert list_resp.json()["plugins"][0]["enabled"] is True

    # Toggle off, then back on
    disable_resp = client.post("/api/plugins/toggle", json={"plugin_name": "EssentialsX", "enabled": False})
    assert disable_resp.status_code == 200
    assert disable_resp.json()["enabled"] is False
    assert (server_dir / "plugins" / "EssentialsX.jar.disabled").is_file()

    enable_resp = client.post("/api/plugins/toggle", json={"plugin_name": "EssentialsX"})
    assert enable_resp.status_code == 200
    assert enable_resp.json()["enabled"] is True
    assert (server_dir / "plugins" / "EssentialsX.jar").is_file()

    update_resp = client.post("/api/plugins/update")
    assert update_resp.status_code == 200
    assert update_resp.json()["checked"] == 1
    assert update_resp.json()["updated"] == 0

    # Traversal and reserved names rejected on delete
    assert client.delete("/api/plugins/%2e%2e%2fevil").status_code == 400
    assert client.delete("/api/plugins/CON").status_code == 400

    del_resp = client.delete("/api/plugins/EssentialsX")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] == "EssentialsX"
    assert client.get("/api/plugins/list").json()["count"] == 0
    assert client.delete("/api/plugins/EssentialsX").status_code == 404


# ---------------------------------------------------------------------------
# 5. Backup endpoints
# ---------------------------------------------------------------------------


def test_backup_create_list_restore_and_delete(
    api_env: tuple[TestClient, Path],
) -> None:
    client, server_dir = api_env
    assert client.post("/api/server/install", json=_valid_install_payload()).status_code == 200

    # Invalid label rejected
    bad_label = client.post("/api/backup/create", json={"label": "../bad"})
    assert bad_label.status_code == 400

    # Create without label and with label
    b1 = client.post("/api/backup/create")
    assert b1.status_code == 200
    b1_name = b1.json()["backup"]["name"]
    assert b1_name.endswith(".zip")

    b2 = client.post("/api/backup/create", json={"label": "pre_change"})
    assert b2.status_code == 200
    b2_name = b2.json()["backup"]["name"]
    assert "-pre_change.zip" in b2_name

    list_resp = client.get("/api/backup/list")
    assert list_resp.status_code == 200
    listed_names = [item["name"] for item in list_resp.json()["backups"]]
    assert b1_name in listed_names
    assert b2_name in listed_names

    # Mutate server.properties and restore b2; backups/ must be preserved
    orig_motd = client.get("/api/server/properties").json()["properties"]["motd"]
    assert client.put("/api/server/properties", json={"motd": "Mutated MOTD"}).status_code == 200
    assert client.get("/api/server/properties").json()["properties"]["motd"] == "Mutated MOTD"

    restore_resp = client.post("/api/backup/restore", json={"backup_name": b2_name})
    assert restore_resp.status_code == 200
    assert client.get("/api/server/properties").json()["properties"]["motd"] == orig_motd
    assert (server_dir / "backups" / b2_name).is_file()

    # Traversal reference rejected on restore
    outside_resp = client.post("/api/backup/restore", json={"backup_name": "../outside.zip"})
    assert outside_resp.status_code == 400

    # Zip-slip archive rejected on restore and nothing written outside server_dir
    slip_zip = server_dir / "backups" / "zipslip.zip"
    with zipfile.ZipFile(slip_zip, "w") as zf:
        zf.writestr("../escaped.txt", "pwned")
    slip_resp = client.post("/api/backup/restore", json={"backup_name": "zipslip.zip"})
    assert slip_resp.status_code == 400
    assert not (server_dir.parent / "escaped.txt").exists()

    # Non-zip and traversal rejected on delete
    assert client.delete("/api/backup/notes.txt").status_code == 400
    assert client.delete("/api/backup/%2e%2e%2foutside.zip").status_code == 400

    # Valid delete removes backup
    del_resp = client.delete(f"/api/backup/{b2_name}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] == b2_name
    assert not (server_dir / "backups" / b2_name).exists()
    assert client.delete(f"/api/backup/{b2_name}").status_code == 404


# ---------------------------------------------------------------------------
# 6. D19, Leaf 1 Defect 3, and Minecraft 26.4 / 1.21.11 provisioning
# ---------------------------------------------------------------------------


def test_server_dir_rejects_repo_root_subdirs_and_symlinks(
    api_env: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import api.main as api_main

    client, _ = api_env
    for forbidden_dir in (
        REPO_ROOT,
        REPO_ROOT / "src",
        REPO_ROOT / "api",
        REPO_ROOT / "tests",
        REPO_ROOT / "server_workspace_evil",
    ):
        monkeypatch.setenv("MC_WIZARD_SERVER_DIR", str(forbidden_dir))
        resp = client.get("/api/health")
        assert resp.status_code == 400

    # Symlink/junction server_dir is rejected
    monkeypatch.setenv("MC_WIZARD_SERVER_DIR", str(REPO_ROOT.parent / "symlink_srv"))
    monkeypatch.setattr(api_main, "is_symlink_or_junction", lambda p: True)
    resp = client.get("/api/health")
    assert resp.status_code == 400


def test_plugin_tilde_stem_and_dotted_names_toggle_delete_and_corrupt_yaml(
    api_env: tuple[TestClient, Path],
) -> None:
    client, server_dir = api_env
    plugins_dir = server_dir / "plugins"
    yml_dir = server_dir / "plugin_data"
    plugins_dir.mkdir(parents=True, exist_ok=True)
    yml_dir.mkdir(parents=True, exist_ok=True)

    # CLI-style Vault~s~34315.jar + YAML, plus dotted name + corrupt YAML
    (plugins_dir / "Vault~s~34315.jar").write_bytes(b"PK\x03\x04vault")
    (yml_dir / "Vault~s~34315.yml").write_text(
        "name: Vault\ntype: spigot\nversion: 1.7.3\n",
        encoding="utf-8",
    )
    (plugins_dir / "My.Plugin.v2.jar").write_bytes(b"PK\x03\x04dotted")
    (yml_dir / "My.Plugin.v2.yml").write_text(":::\n  [unclosed", encoding="utf-8")
    (plugins_dir / "ScalarMeta.jar").write_bytes(b"PK\x03\x04scalar")
    (yml_dir / "ScalarMeta.yml").write_text("- not\n- a\n- dict\n", encoding="utf-8")

    listed = client.get("/api/plugins/list")
    assert listed.status_code == 200
    by_file = {p["filename"]: p for p in listed.json()["plugins"]}
    assert by_file["Vault~s~34315.jar"]["name"] == "Vault"
    assert by_file["Vault~s~34315.jar"]["version"] == "1.7.3"
    assert by_file["My.Plugin.v2.jar"]["name"] == "My.Plugin.v2"
    assert by_file["ScalarMeta.jar"]["name"] == "ScalarMeta"

    # Toggle by base name disables Vault~s~34315.jar
    off_resp = client.post("/api/plugins/toggle", json={"plugin_name": "Vault", "enabled": False})
    assert off_resp.status_code == 200
    assert off_resp.json()["enabled"] is False
    assert (plugins_dir / "Vault~s~34315.jar.disabled").is_file()

    # Toggle by full stem with extension re-enables
    on_resp = client.post("/api/plugins/toggle", json={"plugin_name": "Vault~s~34315.jar.disabled"})
    assert on_resp.status_code == 200
    assert on_resp.json()["enabled"] is True
    assert (plugins_dir / "Vault~s~34315.jar").is_file()

    # Toggle dotted plugin by filename preserves dotted stem
    dot_off = client.post("/api/plugins/toggle", json={"plugin_name": "My.Plugin.v2.jar", "enabled": False})
    assert dot_off.status_code == 200
    assert (plugins_dir / "My.Plugin.v2.jar.disabled").is_file()

    # Delete by base name removes both ~s~ JAR and ~s~ YML
    del_vault = client.delete("/api/plugins/Vault")
    assert del_vault.status_code == 200
    assert not (plugins_dir / "Vault~s~34315.jar").exists()
    assert not (yml_dir / "Vault~s~34315.yml").exists()

    del_dot = client.delete("/api/plugins/My.Plugin.v2")
    assert del_dot.status_code == 200
    assert not (plugins_dir / "My.Plugin.v2.jar.disabled").exists()


def test_properties_non_dict_wrapper_and_plugin_version_crlf_rejected(
    api_env: tuple[TestClient, Path],
) -> None:
    client, server_dir = api_env

    for bad_wrapper in ("not-a-dict", ["a", "b"], 42, None):
        resp = client.put("/api/server/properties", json={"properties": bad_wrapper})
        assert resp.status_code == 400
        assert "mapping" in resp.json()["detail"].lower()

    for bad_ver in (
        "1.0.0\r\nMain-Class: Evil",
        "1.0.0\nEvil",
        "1.0.0\x00",
        "",
        "v" * 65,
        "1.0.0 bad",
    ):
        resp = client.post(
            "/api/plugins/install",
            json={"plugin_name": "SafePlugin", "version": bad_ver},
        )
        assert resp.status_code == 400
    assert not (server_dir / "plugins" / "SafePlugin.jar").exists()


def test_api_provisioning_minecraft_26_4_and_1_21_11(
    api_env: tuple[TestClient, Path],
) -> None:
    client, _ = api_env

    resp_26 = client.post(
        "/api/server/install",
        json=_valid_install_payload(version="26.4", jar_type="Paper"),
    )
    assert resp_26.status_code == 200
    assert resp_26.json()["version"] == "26.4"
    assert resp_26.json()["required_java_major"] == 25
    status_26 = client.get("/api/server/status").json()
    assert status_26["version"] == "26.4"
    assert status_26["required_java_major"] == 25

    resp_21 = client.post(
        "/api/server/install",
        json=_valid_install_payload(version="1.21.11", jar_type="Vanilla"),
    )
    assert resp_21.status_code == 200
    assert resp_21.json()["version"] == "1.21.11"
    assert resp_21.json()["required_java_major"] == 21
    status_21 = client.get("/api/server/status").json()
    assert status_21["version"] == "1.21.11"
    assert status_21["required_java_major"] == 21


def test_l5_core_api_regressions_module_identity_coexisting_plugins_and_cli_hierarchy(
    api_env: tuple[TestClient, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import api.main as api_main
    import src.install_server as pkg_install
    import src.main as pkg_main
    import src.plugin_manager as pkg_pm
    import src.validation as pkg_val

    assert pkg_val.ValidationError is api_main.ValidationError
    assert pkg_val.ValidationError is pkg_install.ValidationError
    assert pkg_main.install_server is pkg_install
    assert pkg_main.plugin_manager is pkg_pm

    client, server_dir = api_env
    plugins_dir = server_dir / "plugins"
    yml_dir = server_dir / "plugin_data"
    plugins_dir.mkdir(parents=True, exist_ok=True)
    yml_dir.mkdir(parents=True, exist_ok=True)

    (plugins_dir / "DupPlug.jar").write_bytes(b"PK\x03\x04exact")
    (yml_dir / "DupPlug.yml").write_text("name: DupPlug\ntype: spigot\nversion: 1.0.0\n", encoding="utf-8")
    (plugins_dir / "DupPlug~s~10.jar.disabled").write_bytes(b"PK\x03\x04tilde10")
    (yml_dir / "DupPlug~s~10.yml").write_text("name: DupPlug\ntype: spigot\nversion: 1.0.0\n", encoding="utf-8")

    del_tilde = client.delete("/api/plugins/DupPlug~s~10")
    assert del_tilde.status_code == 200
    assert not (plugins_dir / "DupPlug~s~10.jar.disabled").exists()
    assert not (yml_dir / "DupPlug~s~10.yml").exists()
    assert (plugins_dir / "DupPlug.jar").is_file()
    assert (yml_dir / "DupPlug.yml").is_file()

    (plugins_dir / "DupPlug~s~20.jar.disabled").write_bytes(b"PK\x03\x04tilde20")
    (yml_dir / "DupPlug~s~20.yml").write_text("name: DupPlug\ntype: spigot\nversion: 1.0.0\n", encoding="utf-8")
    del_base = client.delete("/api/plugins/DupPlug")
    assert del_base.status_code == 200
    assert not (plugins_dir / "DupPlug.jar").exists()
    assert not (plugins_dir / "DupPlug~s~20.jar.disabled").exists()
    assert not (yml_dir / "DupPlug.yml").exists()
    assert not (yml_dir / "DupPlug~s~20.yml").exists()

    dir_a = tmp_path / "cli_a"
    dir_b = tmp_path / "cli_b"
    (dir_a / "plugins").mkdir(parents=True)
    (dir_b / "plugins").mkdir(parents=True)
    (dir_a / "plugins" / "Alpha~s~1.jar").write_bytes(b"PK\x03\x04a")
    (dir_b / "plugins" / "Beta~s~2.jar").write_bytes(b"PK\x03\x04b")

    _, look_a = pkg_main.build_command_hierarchy(str(dir_a))
    _, look_b = pkg_main.build_command_hierarchy(str(dir_b))
    assert look_a["list plugins"].execute() == ["Alpha"]
    assert look_b["list plugins"].execute() == ["Beta"]
    capsys.readouterr()

    pkg_main.COMMAND_HIERARCHY = {}
    look_a["help"].execute()
    help_out = capsys.readouterr().out
    assert "install plugin" in help_out and "restore backup" in help_out
