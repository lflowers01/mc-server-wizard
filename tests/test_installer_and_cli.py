"""Offline tests for downloads.py, install_server.py, and main.py."""

from __future__ import annotations

import hashlib
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src import downloads, install_server, main

PathTraversalError = install_server.PathTraversalError
SecurityError = install_server.SecurityError
ValidationError = install_server.ValidationError


class _FakeResponse:
    def __init__(
        self,
        chunks: list[bytes] | None = None,
        *,
        headers: dict[str, str] | None = None,
        status_error: Exception | None = None,
        stream_error_after: int | None = None,
    ) -> None:
        self._chunks = list(chunks or [])
        self.headers = dict(headers or {})
        self._status_error = status_error
        self._stream_error_after = stream_error_after

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False

    def raise_for_status(self) -> None:
        if self._status_error is not None:
            raise self._status_error

    def iter_content(self, chunk_size: int = 65536):
        for idx, chunk in enumerate(self._chunks):
            if self._stream_error_after is not None and idx == self._stream_error_after:
                raise requests.ConnectionError("Simulated stream interruption")
            yield chunk


# ---------------------------------------------------------------------------
# downloads.py tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "file://C:/Windows/System32/cmd.exe",
        "javascript:alert(1)",
        "ftp://example.com/server.jar",
        "",
        "   ",
        "https://example.com/bad url.jar",
    ],
)
def test_download_file_rejects_non_http_schemes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bad_url: str,
) -> None:
    called = False

    def _fail_get(*args: Any, **kwargs: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("requests.get should not be called for invalid URLs")

    monkeypatch.setattr(downloads.requests, "get", _fail_get)
    with pytest.raises(ValueError):
        downloads.download_file(bad_url, "server.jar", base_dir=tmp_path)
    assert not called


@pytest.mark.parametrize(
    "bad_name",
    [
        "../escape.jar",
        "nested/../../escape.jar",
        "CON",
        "NUL.jar",
        "COM1.txt",
        "sub/PRN.jar",
        "bad\x00name.jar",
    ],
)
def test_download_file_rejects_traversal_and_reserved_names(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bad_name: str,
) -> None:
    def _fail_get(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("requests.get should not be called for invalid destinations")

    monkeypatch.setattr(downloads.requests, "get", _fail_get)
    with pytest.raises((ValueError, PathTraversalError)):
        downloads.download_file(
            "https://example.com/server.jar",
            bad_name,
            base_dir=tmp_path,
        )


def test_download_file_error_cleans_up_part_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        downloads.requests,
        "get",
        lambda *a, **kw: _FakeResponse(
            status_error=requests.HTTPError("404 Not Found")
        ),
    )
    with pytest.raises(requests.HTTPError):
        downloads.download_file(
            "https://example.com/missing.jar",
            "server.jar",
            base_dir=tmp_path,
        )
    assert not (tmp_path / "server.jar").exists()
    assert list(tmp_path.glob("*.part")) == []

    monkeypatch.setattr(
        downloads.requests,
        "get",
        lambda *a, **kw: _FakeResponse(
            chunks=[b"chunk-1", b"chunk-2"],
            headers={"content-length": "14"},
            stream_error_after=1,
        ),
    )
    with pytest.raises(requests.ConnectionError):
        downloads.download_file(
            "https://example.com/interrupted.jar",
            "server.jar",
            base_dir=tmp_path,
        )
    assert not (tmp_path / "server.jar").exists()
    assert list(tmp_path.glob("*.part")) == []


def test_download_file_sha256_match_and_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    payload = b"PK\x03\x04fake-minecraft-jar-bytes"
    digest = hashlib.sha256(payload).hexdigest()

    monkeypatch.setattr(
        downloads.requests,
        "get",
        lambda *a, **kw: _FakeResponse(
            chunks=[payload[:10], payload[10:]],
            headers={"content-length": str(len(payload))},
        ),
    )
    out_path = downloads.download_file(
        "https://example.com/server.jar",
        "server.jar",
        base_dir=tmp_path,
        expected_sha256=digest.upper(),
    )
    dest = Path(out_path)
    assert dest == (tmp_path / "server.jar").resolve()
    assert dest.read_bytes() == payload
    assert list(tmp_path.glob("*.part")) == []

    wrong_digest = "0" * 64
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        downloads.download_file(
            "https://example.com/server.jar",
            "mismatch.jar",
            base_dir=tmp_path,
            expected_sha256=wrong_digest,
        )
    assert not (tmp_path / "mismatch.jar").exists()
    assert list(tmp_path.glob("*.part")) == []


def test_download_file_max_bytes_enforcement(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        downloads.requests,
        "get",
        lambda *a, **kw: _FakeResponse(
            chunks=[b"1234567890"],
            headers={"content-length": "100"},
        ),
    )
    with pytest.raises(ValueError, match="exceeds max_bytes"):
        downloads.download_file(
            "https://example.com/big.jar",
            "big_header.jar",
            base_dir=tmp_path,
            max_bytes=50,
        )
    assert not (tmp_path / "big_header.jar").exists()
    assert list(tmp_path.glob("*.part")) == []

    monkeypatch.setattr(
        downloads.requests,
        "get",
        lambda *a, **kw: _FakeResponse(
            chunks=[b"a" * 8, b"b" * 8],
            headers={},
        ),
    )
    with pytest.raises(ValueError, match="exceeded max_bytes"):
        downloads.download_file(
            "https://example.com/stream.jar",
            "big_stream.jar",
            base_dir=tmp_path,
            max_bytes=12,
        )
    assert not (tmp_path / "big_stream.jar").exists()
    assert list(tmp_path.glob("*.part")) == []


def test_jars_1_17_purpur_points_to_1_17_1() -> None:
    url = downloads.jars["1.17"]["Purpur"]
    assert "/1.17.1/" in url
    assert url == "https://api.purpurmc.org/v2/purpur/1.17.1/latest/download"


def test_java_path_ads_reserved_and_downloads_symlink_base_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for bad_java in (
        "C:/jdk/java.exe:ads",
        "NUL",
        "C:/jdk/CON.exe",
        "COM1",
        r"\\.\NUL",
        "//./PRN",
        r"\\.\CON\java.exe",
    ):
        with pytest.raises(ValidationError):
            install_server._validate_java_path(bad_java)

    fake_link = tmp_path / "linked_srv"
    fake_link.mkdir()
    monkeypatch.setattr(downloads, "is_symlink_or_junction", lambda p: Path(p) == fake_link)
    with pytest.raises(downloads.PathTraversalError):
        downloads.validate_destination_path("server.jar", base_dir=fake_link)


# ---------------------------------------------------------------------------
# install_server.py tests
# ---------------------------------------------------------------------------


def test_provision_server_offline_writes_expected_files(tmp_path: Path) -> None:
    src_jar = tmp_path / "fixture.jar"
    src_jar.write_bytes(b"PK\x03\x04offline-jar")
    server_dir = tmp_path / "mc_server"

    result = install_server.provision_server(
        server_dir,
        version="1.20.4",
        jar_type="paper",
        memory_gb=4,
        gui=False,
        port=25565,
        eula_accepted=True,
        server_properties={"motd": "Offline Test", "level-name": "world_test"},
        jar_source_path=src_jar,
        offline=True,
    )

    assert result["jar_type"] == "Paper"
    assert result["jar_status"] == "copied"
    assert result["port"] == 25565
    assert result["required_java_major"] == 17

    eula_file = Path(result["eula_path"])
    props_file = Path(result["properties_path"])
    start_script = Path(result["start_script"])
    jar_file = Path(result["jar_path"])

    assert "eula=true" in eula_file.read_text(encoding="utf-8").splitlines()
    props_text = props_file.read_text(encoding="utf-8")
    assert "server-port=25565" in props_text
    assert "motd=Offline Test" in props_text
    assert "level-name=world_test" in props_text
    assert jar_file.read_bytes() == b"PK\x03\x04offline-jar"
    assert start_script.is_file()
    assert start_script.parent == server_dir.resolve()
    assert (server_dir / "plugins").is_dir()


def test_provision_server_rejects_invalid_inputs(tmp_path: Path) -> None:
    server_dir = tmp_path / "bad_server"

    with pytest.raises(ValidationError):
        install_server.provision_server(server_dir, eula_accepted=False)

    with pytest.raises(ValidationError):
        install_server.provision_server(server_dir, eula_accepted=True, port=4321)

    with pytest.raises(ValidationError):
        install_server.provision_server(
            server_dir,
            eula_accepted=True,
            server_properties={"server-port": 4321},
        )

    with pytest.raises(ValidationError):
        install_server.provision_server(server_dir, eula_accepted=True, memory_gb=True)

    with pytest.raises(ValidationError):
        install_server.provision_server(server_dir, eula_accepted=True, memory_gb=False)

    with pytest.raises(ValidationError):
        install_server.provision_server(
            server_dir,
            eula_accepted=True,
            server_properties={"level-name": "../escape_world"},
        )


def test_create_start_script_safe_without_double_path(tmp_path: Path) -> None:
    server_dir = tmp_path / "unique_srv_root"
    script_str = install_server.create_start_script(
        memory=4,
        target_dir=server_dir,
        java_path="C:/Program Files/Java/bin/java.exe",
        gui=False,
    )
    script_path = Path(script_str)
    expected_name = "start.cmd" if platform.system() == "Windows" else "start.sh"
    assert script_path == server_dir.resolve() / expected_name
    assert script_str.count("unique_srv_root") == 1

    content = script_path.read_text(encoding="utf-8")
    assert '"C:/Program Files/Java/bin/java.exe"' in content
    assert "-Xms4G -Xmx4G" in content
    assert "-jar server.jar nogui" in content

    gui_script = Path(
        install_server.create_start_script(memory=2, target_dir=server_dir, gui=True)
    )
    assert "nogui" not in gui_script.read_text(encoding="utf-8")

    with pytest.raises(ValidationError):
        install_server.create_start_script(memory=True, target_dir=server_dir)
    with pytest.raises(ValidationError):
        install_server.create_start_script(
            memory=2,
            target_dir=server_dir,
            java_path="java; whoami",
        )


def test_run_server_uses_shell_false_and_rejects_escape(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    server_dir = tmp_path / "srv"
    server_dir.mkdir()
    script = server_dir / "start.cmd"
    script.write_text("@echo off\n", encoding="utf-8")

    captured: dict[str, Any] = {}

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(install_server.subprocess, "run", _fake_run)
    proc = install_server.run_server("start.cmd", server_dir=server_dir)
    assert proc.returncode == 0
    assert captured["kwargs"]["shell"] is False
    assert captured["kwargs"]["cwd"] == str(server_dir.resolve())
    assert str(script.resolve()) in captured["cmd"]

    outside = tmp_path / "outside.cmd"
    outside.write_text("@echo off\n", encoding="utf-8")
    with pytest.raises(PathTraversalError):
        install_server.run_server("../outside.cmd", server_dir=server_dir)
    with pytest.raises(PathTraversalError):
        install_server.run_server(str(outside), server_dir=server_dir)

    bad_ext = server_dir / "runner.exe"
    bad_ext.write_bytes(b"MZ")
    with pytest.raises(SecurityError):
        install_server.run_server("runner.exe", server_dir=server_dir)


def test_create_and_restore_backup_round_trip(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    server_dir = tmp_path / "server"
    backup_dir = tmp_path / "backups"
    (server_dir / "world").mkdir(parents=True)
    (server_dir / "eula.txt").write_text("eula=true\n", encoding="utf-8")
    (server_dir / "server.properties").write_text("motd=Original\n", encoding="utf-8")
    (server_dir / "world" / "level.dat").write_bytes(b"original-world-data")

    created = install_server.create_backup(
        server_dir=server_dir,
        backup_dir=backup_dir,
        label="pre-edit",
    )
    assert Path(created["path"]).is_file()

    (server_dir / "server.properties").write_text("motd=Mutated\n", encoding="utf-8")
    (server_dir / "world" / "level.dat").unlink()

    listed = install_server.restore_backup(None, server_dir=server_dir, backup_dir=backup_dir)
    assert listed is None
    assert created["name"] in capsys.readouterr().out

    restored = install_server.restore_backup(
        created["name"],
        server_dir=server_dir,
        backup_dir=backup_dir,
    )
    assert restored is not None
    assert restored["backup_name"] == created["name"]
    assert (server_dir / "server.properties").read_text(encoding="utf-8") == "motd=Original\n"
    assert (server_dir / "world" / "level.dat").read_bytes() == b"original-world-data"


# ---------------------------------------------------------------------------
# main.py tests
# ---------------------------------------------------------------------------


def test_import_main_has_zero_side_effects(tmp_path: Path) -> None:
    probe = (
        f"import os, sys; "
        f"sys.path.insert(0, {str(REPO_ROOT)!r}); "
        f"before = os.getcwd(); "
        f"import src.main; "
        f"assert os.getcwd() == before"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout == ""
    assert proc.stderr == ""


def test_parse_command_input_single_and_multi_word(tmp_path: Path) -> None:
    _, lookup = main.build_command_hierarchy(str(tmp_path))

    assert main.parse_command_input("install plugin WorldEdit", lookup) == (
        "install plugin",
        "WorldEdit",
    )
    assert main.parse_command_input(
        "install plugin 'Fast Async WorldEdit'", lookup
    ) == ("install plugin", "Fast Async WorldEdit")
    assert main.parse_command_input(
        'restore backup "backup 2026-01-01.zip"', lookup
    ) == ("restore backup", "backup 2026-01-01.zip")
    assert main.parse_command_input("backup restore snap_01.zip", lookup) == (
        "backup restore",
        "snap_01.zip",
    )
    assert main.parse_command_input("restore", lookup) == ("restore", None)
    assert main.parse_command_input("   ", lookup) == (None, None)
    assert main.parse_command_input("unknown command", lookup) == (
        "unknown command",
        None,
    )


def test_command_execute_dispatches_restore_and_plugin_actions(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    monkeypatch.setattr(
        main.install_server,
        "run_server",
        lambda *a, **kw: calls.append(("run_server", a, kw)) or "started",
    )
    monkeypatch.setattr(
        main.install_server,
        "create_backup",
        lambda *a, **kw: calls.append(("create_backup", a, kw)) or "backed_up",
    )
    monkeypatch.setattr(
        main.install_server,
        "restore_backup",
        lambda *a, **kw: calls.append(("restore_backup", a, kw)) or "restored",
    )
    monkeypatch.setattr(
        main.plugin_manager,
        "plugin_install_process",
        lambda *a, **kw: calls.append(("install_plugin", a, kw)) or "installed",
    )
    monkeypatch.setattr(
        main.plugin_manager,
        "delete_plugin",
        lambda *a, **kw: calls.append(("delete_plugin", a, kw)) or "deleted",
    )
    monkeypatch.setattr(
        main.plugin_manager,
        "disable_plugin",
        lambda *a, **kw: calls.append(("disable_plugin", a, kw)) or "toggled",
    )
    monkeypatch.setattr(
        main.plugin_manager,
        "list_plugins",
        lambda *a, **kw: calls.append(("list_plugins", a, kw)) or "listed",
    )
    monkeypatch.setattr(
        main.plugin_manager,
        "update_plugin_yml",
        lambda *a, **kw: calls.append(("update_plugins", a, kw)) or "updated",
    )

    _, lookup = main.build_command_hierarchy(str(tmp_path))
    expected_script = "start.cmd" if os.name == "nt" else "start.sh"

    assert lookup["start"].execute() == "started"
    assert lookup["create backup"].execute("pre-upgrade") == "backed_up"
    assert lookup["restore backup"].execute("snap.zip") == "restored"
    assert lookup["restore"].execute(None) == "restored"
    assert lookup["install plugin"].execute("Vault") == "installed"
    assert lookup["install plugin"].execute("   ") is None
    assert "Please specify a plugin name" in capsys.readouterr().out
    assert lookup["delete plugin"].execute("WorldEdit") == "deleted"
    assert lookup["plugin enable"].execute("LuckPerms") == "toggled"
    assert lookup["list plugins"].execute() == "listed"
    assert lookup["update plugins"].execute() == "updated"

    # Zero-arg commands reject unexpected extra arguments cleanly
    assert lookup["start"].execute("unexpected") is None
    assert "does not accept arguments" in capsys.readouterr().out
    assert lookup["list plugins"].execute("extra") is None
    assert "does not accept arguments" in capsys.readouterr().out

    assert calls == [
        ("run_server", (expected_script,), {"server_dir": str(tmp_path)}),
        ("create_backup", (), {"server_dir": str(tmp_path), "label": "pre-upgrade"}),
        ("restore_backup", ("snap.zip",), {"server_dir": str(tmp_path)}),
        ("restore_backup", (None,), {"server_dir": str(tmp_path)}),
        ("install_plugin", ("Vault",), {}),
        ("delete_plugin", ("WorldEdit",), {}),
        ("disable_plugin", ("LuckPerms",), {}),
        ("list_plugins", (), {}),
        ("update_plugins", (os.path.join(str(tmp_path), "plugins"),), {}),
    ]


def test_validate_java_path_d15_allows_parens_tilde_and_rejects_cmd_meta(
    tmp_path: Path,
) -> None:
    x86_path = r"C:\Program Files (x86)\Java\jdk-25\bin\java.exe"
    short_path = r"C:\Users\RUNNER~1\jdk\bin\java.exe"
    assert install_server._validate_java_path(x86_path) == x86_path
    assert install_server._validate_java_path(short_path) == short_path

    script = Path(
        install_server.create_start_script(
            memory=2,
            target_dir=tmp_path / "srv_d15",
            java_path=x86_path,
            gui=False,
        )
    )
    assert f'"{x86_path}"' in script.read_text(encoding="utf-8")

    for bad_path in (
        r"C:\%TEMP%\java.exe",
        r"C:\Java\bin\java^calc.exe",
        "java; whoami",
        "java & calc",
        "java|sh",
    ):
        with pytest.raises(ValidationError):
            install_server._validate_java_path(bad_path)


def test_provision_server_26_4_and_1_21_11_and_non_mapping_properties(
    tmp_path: Path,
) -> None:
    res_26 = install_server.provision_server(
        tmp_path / "srv_26_4",
        version="26.4",
        jar_type="Paper",
        memory_gb=4,
        eula_accepted=True,
        offline=True,
    )
    assert res_26["version"] == "26.4"
    assert res_26["required_java_major"] == 25

    res_21 = install_server.provision_server(
        tmp_path / "srv_1_21_11",
        version="1.21.11",
        jar_type="Vanilla",
        memory_gb=2,
        eula_accepted=True,
        offline=True,
    )
    assert res_21["version"] == "1.21.11"
    assert res_21["required_java_major"] == 21
    assert res_21["plugins_dir"] is None

    for bad_props in (["motd", "x"], "motd=x", 123):
        with pytest.raises(ValidationError, match="mapping"):
            install_server.provision_server(
                tmp_path / "srv_bad_props",
                eula_accepted=True,
                server_properties=bad_props,  # type: ignore[arg-type]
            )


def test_install_server_d16_eof_java_link_error_and_jdk_preference(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # EOF/Ctrl+C from text() returns None cleanly
    monkeypatch.setattr(install_server, "cls", lambda: None)
    monkeypatch.setattr(install_server, "next_step", lambda *a, **kw: None)
    monkeypatch.setattr(install_server, "text", lambda *a, **kw: None)
    assert install_server.install_server() is None

    # 32-bit Windows ValueError from get_java_link returns None cleanly
    monkeypatch.setattr(install_server, "main_dir", str(tmp_path))
    (tmp_path / "existing.jar").write_bytes(b"PK\x03\x04jar")
    monkeypatch.setattr(install_server, "text", lambda *a, **kw: "26.4")
    choice_answers = iter(["Manual", "OK", "Yes"])
    monkeypatch.setattr(install_server, "choice", lambda *a, **kw: next(choice_answers))
    monkeypatch.setattr(
        install_server.subprocess,
        "check_output",
        lambda *a, **kw: (_ for _ in ()).throw(FileNotFoundError("no java")),
    )
    monkeypatch.setattr(install_server.platform, "system", lambda: "Windows")
    monkeypatch.setattr(install_server.platform, "architecture", lambda: ("32bit", "WindowsPE"))
    assert install_server.install_server() is None

    # _find_extracted_jdk_java prefers folder matching target_java
    jdk_root = tmp_path / "jdks"
    (jdk_root / "jdk-17.0.9+9" / "bin").mkdir(parents=True)
    (jdk_root / "jdk-25.0.1+8" / "bin").mkdir(parents=True)
    chosen = install_server._find_extracted_jdk_java(jdk_root, 25)
    assert chosen is not None
    assert "jdk-25.0.1+8" in chosen


def test_run_server_d16_rejects_symlink_and_cross_os_script(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    server_dir = tmp_path / "srv_os"
    server_dir.mkdir()
    sh_script = server_dir / "start.sh"
    sh_script.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    cmd_script = server_dir / "start.cmd"
    cmd_script.write_text("@echo off\n", encoding="utf-8")

    monkeypatch.setattr(install_server.platform, "system", lambda: "Windows")
    with pytest.raises(ValidationError, match="POSIX"):
        install_server.run_server("start.sh", server_dir=server_dir)

    monkeypatch.setattr(install_server.platform, "system", lambda: "Linux")
    with pytest.raises(ValidationError, match="Windows"):
        install_server.run_server("start.cmd", server_dir=server_dir)

    monkeypatch.setattr(install_server, "is_symlink_or_junction", lambda p: True)
    with pytest.raises(PathTraversalError, match="symlink"):
        install_server.run_server(str(sh_script), server_dir=server_dir)


def test_main_d18_workspace_detection_cancel_and_repl_error_handling(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Vanilla workspace detection without plugins/
    vanilla_dir = tmp_path / "vanilla"
    vanilla_dir.mkdir()
    assert not main._is_server_installed(vanilla_dir)
    (vanilla_dir / "eula.txt").write_text("eula=true\n", encoding="utf-8")
    assert main._is_server_installed(vanilla_dir)

    # Cancelled install_server() returns cleanly without entering REPL
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    monkeypatch.chdir(empty_dir)
    monkeypatch.setattr(main, "choice", lambda *a, **kw: "Yes")
    monkeypatch.setattr(main.install_server, "install_server", lambda: None)
    monkeypatch.setattr(
        main,
        "prompt",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("REPL should not run")),
    )
    main.main()
    assert "cancelled" in capsys.readouterr().out.lower()

    # REPL catches command errors without crashing and exits cleanly on EOFError
    monkeypatch.chdir(vanilla_dir)
    inputs = iter(["start", "help"])

    def _fake_prompt(*a: Any, **kw: Any) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    monkeypatch.setattr(main, "prompt", _fake_prompt)
    monkeypatch.setattr(
        main.install_server,
        "run_server",
        lambda *a, **kw: (_ for _ in ()).throw(ValidationError("simulated error")),
    )
    main.main()
    out = capsys.readouterr().out
    assert "simulated error" in out
    assert "Commands:" in out
