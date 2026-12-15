"""Tests for src/security.py and src/validation.py."""

from __future__ import annotations

import os
import stat
import struct
import zipfile
from pathlib import Path

import pytest

import security
from security import (
    ArchiveLimitError,
    PathTraversalError,
    SecurityError,
    ZipSlipError,
    resolve_within_root,
    safe_extract_zip,
    validate_safe_filename,
    validate_safe_identifier,
)
from validation import (
    ValidationError,
    build_jvm_command,
    ensure_strict_int,
    parse_java_major,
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

WINDOWS_RESERVED = (
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
)


# ---------------------------------------------------------------------------
# security.resolve_within_root
# ---------------------------------------------------------------------------


def test_resolve_within_root_valid(tmp_path: Path) -> None:
    res = resolve_within_root(tmp_path, "world", Path("region/r.0.0.mca"))
    assert res == (tmp_path / "world" / "region" / "r.0.0.mca").resolve()
    assert res.is_relative_to(tmp_path.resolve())


@pytest.mark.parametrize(
    "bad_part",
    [
        "",
        "   ",
        "a\x00b",
        "a\nb",
        "a\rb",
        "a\x1fb",
        "a\x7fb",
        "C:\\Windows\\win.ini",
        "C:relative",
        "file.txt:ads",
        "\\\\server\\share\\file.txt",
        "/etc/passwd",
        "\\Windows\\System32",
        "../outside.txt",
        "sub/../../outside.txt",
        "sub\\..\\..\\outside.txt",
    ],
)
def test_resolve_within_root_rejects_malicious_parts(tmp_path: Path, bad_part: str) -> None:
    with pytest.raises(PathTraversalError):
        resolve_within_root(tmp_path, bad_part)


def test_resolve_within_root_rejects_bad_base_or_missing_parts(tmp_path: Path) -> None:
    with pytest.raises(PathTraversalError):
        resolve_within_root(tmp_path)
    with pytest.raises(PathTraversalError):
        resolve_within_root("   ", "ok.txt")
    with pytest.raises(PathTraversalError):
        resolve_within_root(f"{tmp_path}\x00", "ok.txt")
    with pytest.raises(PathTraversalError):
        resolve_within_root(tmp_path, 123)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# security.validate_safe_identifier & validate_safe_filename
# ---------------------------------------------------------------------------


def test_validate_safe_identifier_and_filename_valid() -> None:
    assert validate_safe_identifier("my_world-1.20") == "my_world-1.20"
    assert validate_safe_filename("backups-2026-01-01.zip", allowed_extensions=["zip"]) == "backups-2026-01-01.zip"
    assert validate_safe_filename("Paper-1.20.4.JAR", allowed_extensions=[".jar"]) == "Paper-1.20.4.JAR"


@pytest.mark.parametrize("reserved", WINDOWS_RESERVED)
def test_reserved_windows_names_rejected_with_and_without_extensions(reserved: str) -> None:
    for candidate in (reserved, reserved.lower(), f"{reserved}.txt", f"{reserved.lower()}.zip"):
        with pytest.raises(SecurityError):
            validate_safe_identifier(candidate)
        with pytest.raises(SecurityError):
            validate_safe_filename(candidate)


@pytest.mark.parametrize(
    "bad_value",
    [
        "",
        ".",
        "..",
        "a/b",
        "a\\b",
        "a:b",
        "bad\x00name",
        "bad\nname",
        "-leading-dash",
        "space name",
    ],
)
def test_identifier_and_filename_reject_separators_and_disallowed(bad_value: str) -> None:
    with pytest.raises(SecurityError):
        validate_safe_identifier(bad_value)
    with pytest.raises(SecurityError):
        validate_safe_filename(bad_value)


def test_identifier_extra_rules_and_filename_extension_allowlist() -> None:
    with pytest.raises(SecurityError):
        validate_safe_identifier("world..2")
    with pytest.raises(SecurityError):
        validate_safe_identifier("world.")
    with pytest.raises(SecurityError):
        validate_safe_identifier("a" * 65)
    with pytest.raises(SecurityError):
        validate_safe_filename("a" * 129)
    with pytest.raises(SecurityError):
        validate_safe_filename("server.exe", allowed_extensions=[".jar", ".zip"])
    with pytest.raises(SecurityError):
        validate_safe_filename("server.jar", allowed_extensions=[])
    with pytest.raises(SecurityError):
        validate_safe_filename("server.jar", allowed_extensions=["   "])


# ---------------------------------------------------------------------------
# security.safe_extract_zip
# ---------------------------------------------------------------------------


def _make_zip_with_info(zip_path: Path, info: zipfile.ZipInfo, payload: bytes = b"x") -> None:
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(info, payload)


def test_safe_extract_zip_valid(tmp_path: Path) -> None:
    archive = tmp_path / "ok.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("world/level.dat", b"hello")
        zf.writestr("server.properties", "server-port=25565\n")
    dest = tmp_path / "out"
    extracted = safe_extract_zip(archive, dest)
    assert len(extracted) == 2
    assert (dest / "world" / "level.dat").read_bytes() == b"hello"


@pytest.mark.parametrize(
    "bad_member",
    [
        "../escape.txt",
        "nested/../../escape.txt",
        "/etc/passwd",
        "\\Windows\\win.ini",
        "C:/evil.txt",
        "C:\\evil.txt",
        "\\\\server\\share\\evil.txt",
        "sub/CON.txt",
    ],
)
def test_safe_extract_zip_rejects_traversal_abs_drive_and_reserved(tmp_path: Path, bad_member: str) -> None:
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(bad_member, "boom")
    with pytest.raises(ZipSlipError):
        safe_extract_zip(archive, tmp_path / "out")


def test_safe_extract_zip_rejects_posix_symlink_windows_reparse_and_special_files(tmp_path: Path) -> None:
    # POSIX symlink
    z1 = tmp_path / "posix_sym.zip"
    info = zipfile.ZipInfo("link.txt")
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    _make_zip_with_info(z1, info, b"/etc/passwd")
    with pytest.raises(ZipSlipError, match="POSIX symlink"):
        safe_extract_zip(z1, tmp_path / "out1")

    # Windows reparse point (0x0400)
    z2 = tmp_path / "win_sym.zip"
    info2 = zipfile.ZipInfo("reparse.txt")
    info2.external_attr = 0x0400
    _make_zip_with_info(z2, info2, b"target")
    with pytest.raises(ZipSlipError, match="Windows symlink"):
        safe_extract_zip(z2, tmp_path / "out2")

    # Special files (FIFO, char device, block device)
    for mode in (stat.S_IFIFO, stat.S_IFCHR, stat.S_IFBLK):
        z_sp = tmp_path / f"special_{mode}.zip"
        sp_info = zipfile.ZipInfo("devnode")
        sp_info.external_attr = (mode | 0o600) << 16
        _make_zip_with_info(z_sp, sp_info, b"")
        with pytest.raises(ZipSlipError, match="special file"):
            safe_extract_zip(z_sp, tmp_path / f"out_{mode}")


def test_safe_extract_zip_rejects_preexisting_symlink_parent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = tmp_path / "nested.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("sub/file.txt", "data")

    dest = tmp_path / "dest"
    sub = dest / "sub"
    sub.mkdir(parents=True)

    real_check = security._is_symlink_or_junction
    monkeypatch.setattr(
        security,
        "_is_symlink_or_junction",
        lambda p: True if Path(p) == sub.resolve() else real_check(p),
    )
    with pytest.raises(ZipSlipError, match="Pre-existing symlink"):
        safe_extract_zip(archive, dest)


def test_safe_extract_zip_enforces_zip_bomb_limits(tmp_path: Path) -> None:
    # File count limit
    z_count = tmp_path / "count.zip"
    with zipfile.ZipFile(z_count, "w") as zf:
        for i in range(4):
            zf.writestr(f"f{i}.txt", "ok")
    with pytest.raises(ArchiveLimitError, match="max_files"):
        safe_extract_zip(z_count, tmp_path / "out_count", max_files=3)

    # Compression ratio limit
    z_ratio = tmp_path / "ratio.zip"
    with zipfile.ZipFile(z_ratio, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("zeros.bin", b"\x00" * 50_000)
    with pytest.raises(ArchiveLimitError, match="max_ratio"):
        safe_extract_zip(z_ratio, tmp_path / "out_ratio", max_ratio=5.0)

    # Total-byte limit
    z_total = tmp_path / "total.zip"
    with zipfile.ZipFile(z_total, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("a.bin", b"a" * 600)
        zf.writestr("b.bin", b"b" * 600)
    with pytest.raises(ArchiveLimitError, match="total size"):
        safe_extract_zip(z_total, tmp_path / "out_total", max_total_bytes=1000)

    # Reject bool and non-finite (NaN / inf) limits
    with pytest.raises(ArchiveLimitError):
        safe_extract_zip(z_total, tmp_path / "out_bool", max_files=True)  # type: ignore[arg-type]
    for bad_ratio in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ArchiveLimitError):
            safe_extract_zip(z_total, tmp_path / "out_nonfinite", max_ratio=bad_ratio)


def test_safe_extract_zip_detects_spoofed_header_stream_expansion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io

    archive = tmp_path / "spoofed.zip"
    payload = b"A" * 8000
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bomb.txt", payload)

    # Patch uncompressed file_size (8000 -> 16) in both Local File Header and Central Directory
    raw = bytearray(archive.read_bytes())
    lfh_idx = raw.index(b"PK\x03\x04")
    cdh_idx = raw.index(b"PK\x01\x02")
    raw[lfh_idx + 22 : lfh_idx + 26] = struct.pack("<I", 16)
    raw[cdh_idx + 24 : cdh_idx + 28] = struct.pack("<I", 16)
    archive.write_bytes(bytes(raw))

    # Real archive must be rejected (BadZipFile on Python 3.14+ CRC cap or ArchiveLimitError)
    dest_raw = tmp_path / "out_spoof_raw"
    with pytest.raises((ArchiveLimitError, zipfile.BadZipFile)):
        safe_extract_zip(archive, dest_raw, max_ratio=1000.0)
    assert not (dest_raw / "bomb.txt").exists()

    # Deterministic streaming expansion check: stream yields 8000 bytes while header declares 16
    monkeypatch.setattr(zipfile.ZipFile, "open", lambda self, info, mode="r": io.BytesIO(payload))
    dest = tmp_path / "out_spoof"
    with pytest.raises(ArchiveLimitError, match="expanded beyond declared size"):
        safe_extract_zip(archive, dest, max_ratio=1000.0)
    assert not (dest / "bomb.txt").exists()


# ---------------------------------------------------------------------------
# validation.ensure_strict_int, MC versions, JAR types, and Java versions
# ---------------------------------------------------------------------------


def test_ensure_strict_int_rejects_bool_and_enforces_bounds() -> None:
    assert ensure_strict_int(10, min_value=1, max_value=20) == 10
    for bad in (True, False, 1.5, "10", None):
        with pytest.raises(ValidationError):
            ensure_strict_int(bad)
    with pytest.raises(ValidationError):
        ensure_strict_int(0, min_value=1)
    with pytest.raises(ValidationError):
        ensure_strict_int(21, max_value=20)


def test_validate_mc_version_and_jar_type() -> None:
    for v in ("1.8.8", "1.14", "1.17.1", "1.20.4", "1.21", "1.21.11", "26.1", "26.1.0", "26.1.2", "26.2", "26.3", "26.4"):
        assert validate_mc_version(v) == v
    for bad in (
        "",
        "0.1",
        "2.0",
        "25.1",
        "25.9",
        "26.0",
        "26.0.1",
        "1.00.01",
        "01.20.1",
        "1.20.01",
        "26.01",
        "26.1.02",
        "1.20.4-rc1",
        "1.20.4.1",
        "1.100",
        120,
    ):  # type: ignore[list-item]
        with pytest.raises(ValidationError):
            validate_mc_version(bad)  # type: ignore[arg-type]

    assert validate_jar_type("paper", "1.20.4") == "Paper"
    assert validate_jar_type("paper", "26.1") == "Paper"
    assert validate_jar_type("pufferfish", "1.17") == "Pufferfish"
    assert validate_jar_type("purpur", "1.14") == "Purpur"
    assert validate_jar_type("vanilla", "1.8.8") == "Vanilla"

    with pytest.raises(ValidationError, match="Pufferfish requires"):
        validate_jar_type("pufferfish", "1.16.5")
    with pytest.raises(ValidationError, match="Purpur requires"):
        validate_jar_type("purpur", "1.13.2")
    with pytest.raises(ValidationError):
        validate_jar_type("fabric", "1.20.4")


def test_parse_java_major_and_required_java_major() -> None:
    assert parse_java_major("1.1.0") == 1
    assert parse_java_major("2.0.0") == 2
    assert parse_java_major("1.8.0_392") == 8
    assert parse_java_major("16.0.2") == 16
    assert parse_java_major("17.0.9") == 17
    assert parse_java_major("21.0.2+13") == 21
    assert parse_java_major('openjdk version "17.0.9" 2023-10-17') == 17

    for bad in ("", "   ", "java", "1", "1.0", "0.9"):
        with pytest.raises(ValidationError):
            parse_java_major(bad)

    assert required_java_major("1.12.2") == 8
    assert required_java_major("1.16.5") == 8
    assert required_java_major("1.17") == 16
    assert required_java_major("1.17.1") == 16
    assert required_java_major("1.18") == 17
    assert required_java_major("1.20.4") == 17
    assert required_java_major("1.20.5") == 21
    assert required_java_major("1.21") == 21
    assert required_java_major("1.21.11") == 21
    assert required_java_major("26.1") == 25
    assert required_java_major("26.1.2") == 25
    assert required_java_major("26.4") == 25


# ---------------------------------------------------------------------------
# validation.validate_jvm_config & build_jvm_command
# ---------------------------------------------------------------------------


def test_validate_jvm_config_bounds_and_ordering() -> None:
    cfg = validate_jvm_config("1G", "4G", extra_args=["-XX:+UseG1GC"])
    assert cfg == {"xms": "1G", "xmx": "4G", "xms_mb": 1024, "xmx_mb": 4096, "extra_args": ["-XX:+UseG1GC"]}
    cfg_mb = validate_jvm_config(512, 65536)
    assert cfg_mb["xms"] == "512M" and cfg_mb["xmx"] == "65536M"
    cfg_gb = validate_jvm_config(2, 64)
    assert cfg_gb["xms"] == "2G" and cfg_gb["xmx"] == "64G"

    cfg_eq_gb = validate_jvm_config("2G", "2G")
    assert cfg_eq_gb["xms_mb"] == 2048 and cfg_eq_gb["xmx_mb"] == 2048
    cfg_eq_mixed = validate_jvm_config("1024M", "1G")
    assert cfg_eq_mixed["xms_mb"] == 1024 and cfg_eq_mixed["xmx_mb"] == 1024
    cfg_eq_max = validate_jvm_config("65536M", "64G")
    assert cfg_eq_max["xms_mb"] == 65536 and cfg_eq_max["xmx_mb"] == 65536

    # Out-of-bounds & bool & xms > xmx
    for bad_xms, bad_xmx in (
        ("256M", "1G"),
        ("511M", "1G"),
        ("1G", "65G"),
        ("0G", "2G"),
        ("1G", "65537M"),
        ("1G", "70000M"),
        (True, "2G"),
        ("4G", "2G"),
        ("2048M", "1G"),
        ("1025M", "1G"),
        (100, "2G"),
    ):
        with pytest.raises(ValidationError):
            validate_jvm_config(bad_xms, bad_xmx)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad_flag",
    [
        "-javaagent:evil.jar",
        "-JAVAAGENT:/tmp/x.jar",
        "-agentlib:jdwp=transport=dt_socket",
        "-agentpath:/tmp/lib.so",
        "-XX:OnOutOfMemoryError=calc",
        "-xx:onerror=whoami",
        "-Xrunhprof",
        "-Dfoo=bar;whoami",
        "-Dfoo=bar&whoami",
        "-Dfoo=$(id)",
        "-Dfoo=`id`",
        "-Dfoo=bar|cat",
        "-Dfoo=bar\nbaz",
        "-Dfoo=bar\x00baz",
        "not-a-flag",
    ],
)
def test_validate_jvm_config_blocks_dangerous_flags_and_metacharacters(bad_flag: str) -> None:
    with pytest.raises(ValidationError):
        validate_jvm_config("1G", "2G", extra_args=[bad_flag])


def test_build_jvm_command_valid_and_rejects_bad_paths() -> None:
    cmd = build_jvm_command(
        "server.jar",
        "1G",
        "2G",
        java_executable="java",
        extra_args=["-XX:+UseG1GC"],
        nogui=True,
    )
    assert cmd == ["java", "-Xms1G", "-Xmx2G", "-XX:+UseG1GC", "-jar", "server.jar", "nogui"]

    cmd_gui = build_jvm_command("server.jar", nogui=False)
    assert cmd_gui[-1] == "server.jar"

    cmd_spaces = build_jvm_command(
        "C:/MC Server/server.jar",
        java_executable=r"C:\Program Files\Java\jdk-21\bin\java.exe",
    )
    assert cmd_spaces[0] == r"C:\Program Files\Java\jdk-21\bin\java.exe"
    assert cmd_spaces[-2] == "C:/MC Server/server.jar"

    with pytest.raises(ValidationError):
        build_jvm_command("server.exe")
    with pytest.raises(ValidationError):
        build_jvm_command("server.jar;whoami")
    with pytest.raises(ValidationError):
        build_jvm_command("server.jar", java_executable="java;id")
    with pytest.raises(ValidationError):
        build_jvm_command("server.jar", java_executable="   ")


# ---------------------------------------------------------------------------
# validation.validate_port, EULA, and server.properties
# ---------------------------------------------------------------------------


def test_validate_port_bounds_bool_and_forbidden_4321() -> None:
    assert validate_port(1024) == 1024
    assert validate_port(25565) == 25565
    assert validate_port(65535) == 65535
    assert validate_port(1, allow_privileged=True) == 1
    assert validate_port(80, allow_privileged=True) == 80
    assert validate_port(1023, allow_privileged=True) == 1023

    for bad in (0, 80, 1023, 65536, -1, True, False, 4321):
        with pytest.raises(ValidationError):
            validate_port(bad)
    with pytest.raises(ValidationError):
        validate_port(0, allow_privileged=True)

    # Port 4321 cannot be overridden via custom forbidden_ports
    with pytest.raises(ValidationError, match="forbidden"):
        validate_port(4321, forbidden_ports=set())
    with pytest.raises(ValidationError, match="forbidden"):
        validate_port(4321, forbidden_ports={8080})
    with pytest.raises(ValidationError, match="forbidden"):
        validate_port(8080, forbidden_ports={8080})
    assert validate_port(8081, forbidden_ports={8080}) == 8081


def test_validate_and_write_eula_atomic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert validate_eula_acceptance(True) is True
    for bad in (False, "true", 1, None):
        with pytest.raises(ValidationError):
            validate_eula_acceptance(bad)

    with pytest.raises(ValidationError):
        write_eula_atomic(tmp_path, False)
    assert not (tmp_path / "eula.txt").exists()

    eula_path = write_eula_atomic(tmp_path, True)
    assert eula_path == (tmp_path / "eula.txt").resolve()
    assert "eula=true\n" in eula_path.read_text(encoding="utf-8")
    assert not list(tmp_path.glob(".eula.txt.*.tmp"))

    monkeypatch.setattr(Path, "is_symlink", lambda self: self == eula_path)
    with pytest.raises(ValidationError, match="symlink"):
        write_eula_atomic(tmp_path, True)


def test_parse_server_properties_valid_and_malformed() -> None:
    parsed = parse_server_properties("# header\n! alt comment\n\nserver-port=25565\nmotd=a=b\n")
    assert parsed == {"server-port": "25565", "motd": "a=b"}

    with pytest.raises(ValidationError, match="NUL"):
        parse_server_properties("motd=hi\x00there")
    with pytest.raises(ValidationError, match="missing '='"):
        parse_server_properties("broken-line")
    with pytest.raises(ValidationError, match="Invalid property key"):
        parse_server_properties("bad key=1")


def test_validate_server_properties_comprehensive() -> None:
    valid = validate_server_properties(
        {
            "server-port": 25565,
            "rcon.port": 25575,
            "query.port": 25566,
            "enable-rcon": True,
            "rcon.password": "StrongPass123!",
            "enable-query": "true",
            "gamemode": "Survival",
            "difficulty": "Hard",
            "view-distance": 10,
            "simulation-distance": "8",
            "max-players": 20,
            "server-ip": "127.0.0.1",
            "motd": "Welcome",
            "level-name": "world_main",
        }
    )
    assert valid["gamemode"] == "survival"
    assert valid["difficulty"] == "hard"
    assert valid["enable-rcon"] == "true"
    assert valid["server-port"] == "25565"

    # Empty server-ip and IPv6 are allowed
    assert validate_server_properties({"server-ip": ""})["server-ip"] == ""
    assert validate_server_properties({"server-ip": "::1"})["server-ip"] == "::1"

    # CRLF / LF / NUL injection
    for bad_val in ("ok\r\nevil=1", "ok\nevil=1", "ok\x00evil"):
        with pytest.raises(ValidationError):
            validate_server_properties({"motd": bad_val})

    # Port collisions and forbidden port 4321 (including non-overridable guard)
    with pytest.raises(ValidationError, match="collision"):
        validate_server_properties({"server-port": 25565, "rcon.port": 25565})
    with pytest.raises(ValidationError, match="collision"):
        validate_server_properties({"server-port": 25565, "query.port": 25565})
    with pytest.raises(ValidationError):
        validate_server_properties({"server-port": 4321})
    with pytest.raises(ValidationError, match="forbidden"):
        validate_server_properties({"server-port": 4321}, forbidden_ports=set())

    # Trailing backslash line-continuation rejected; interior backslash allowed
    assert validate_server_properties({"motd": "a\\b"})["motd"] == "a\\b"
    for bad_bs in ("hello\\", "\\", "path\\\\"):
        with pytest.raises(ValidationError, match="trailing backslash"):
            validate_server_properties({"motd": bad_bs})

    # Weak rcon.password when enable-rcon=true
    for weak_pw in ("", "short", "        "):
        with pytest.raises(ValidationError, match="rcon.password"):
            validate_server_properties({"enable-rcon": True, "rcon.password": weak_pw})

    # Invalid gamemode, difficulty, distances, max-players, IP, motd, level-name traversal
    invalid_cases = [
        {"gamemode": "hardcore"},
        {"difficulty": "insane"},
        {"view-distance": 1},
        {"view-distance": 33},
        {"view-distance": True},
        {"view-distance": False},
        {"View-Distance": True},
        {"simulation-distance": 1},
        {"simulation-distance": 33},
        {"simulation-distance": True},
        {"simulation-distance": False},
        {"max-players": 0},
        {"max-players": 100001},
        {"max-players": True},
        {"max-players": False},
        {"server-ip": "not-an-ip"},
        {"motd": "x" * 513},
        {"level-name": "../escape"},
        {"level-name": "sub/world"},
        {"level-name": "CON"},
    ]
    for props in invalid_cases:
        with pytest.raises(ValidationError):
            validate_server_properties(props)


def test_write_server_properties_atomic_roundtrip(tmp_path: Path) -> None:
    props_path = write_server_properties_atomic(
        tmp_path,
        {"server-port": 25565, "gamemode": "creative", "level-name": "my_world"},
    )
    assert props_path == (tmp_path / "server.properties").resolve()
    text = props_path.read_text(encoding="utf-8")
    assert text.startswith("# Minecraft server properties\n")
    assert parse_server_properties(text) == {
        "gamemode": "creative",
        "level-name": "my_world",
        "server-port": "25565",
    }
    assert not list(tmp_path.glob(".server.properties.*.tmp"))


def test_parse_and_validate_reject_unicode_line_seps_and_control_chars() -> None:
    parsed_crlf = parse_server_properties("server-port=25565\r\nmotd=hi\rlevel-name=world")
    assert parsed_crlf == {"server-port": "25565", "motd": "hi", "level-name": "world"}

    for bad_char in ("\u2028", "\u2029", "\x85", "\v", "\f", "\x00", "\t", "\x1f", "\x7f", "\x9f"):
        with pytest.raises(ValidationError):
            parse_server_properties(f"motd=hello{bad_char}evil=1")
        with pytest.raises(ValidationError):
            validate_server_properties({"motd": f"hello{bad_char}world"})

    for bad_nl in ("\r", "\n"):
        with pytest.raises(ValidationError):
            validate_server_properties({"motd": f"hello{bad_nl}evil=1"})


def test_duplicate_keys_and_case_bypass_protection() -> None:
    with pytest.raises(ValidationError, match="Duplicate"):
        parse_server_properties("server-port=25565\nserver-port=25566")
    with pytest.raises(ValidationError, match="Duplicate"):
        parse_server_properties("server-port=25565\nServer-Port=25566")

    with pytest.raises(ValidationError, match="colliding"):
        validate_server_properties({"server-port": 25565, "Server-Port": 25566})

    with pytest.raises(ValidationError, match="forbidden"):
        validate_server_properties({"Server-Port": 4321})
    with pytest.raises(ValidationError):
        validate_server_properties({"Level-Name": "../escape"})
    with pytest.raises(ValidationError, match="rcon.password"):
        validate_server_properties({"Enable-Rcon": True, "RCON.Password": "short"})
    with pytest.raises(ValidationError):
        validate_server_properties({"Online-Mode": "maybe"})

    canon = validate_server_properties(
        {
            "Server-Port": 25565,
            "RCON.Port": 25575,
            "Query.Port": 25566,
            "Enable-Rcon": True,
            "RCON.Password": "12345678",
            "Enable-Query": False,
            "Online-Mode": True,
            "Gamemode": "Adventure",
            "Difficulty": "Peaceful",
            "View-Distance": 2,
            "Simulation-Distance": 32,
            "Max-Players": 1,
            "Server-IP": "127.0.0.1",
            "MOTD": "m" * 512,
            "Level-Name": "world_1",
        }
    )
    assert canon["server-port"] == "25565"
    assert canon["online-mode"] == "true"
    assert canon["view-distance"] == "2"
    assert canon["simulation-distance"] == "32"
    assert canon["max-players"] == "1"
    assert len(canon["motd"]) == 512

    # Spaces (ord 32) are valid in property values; non-numeric strings fail with ValidationError
    spaced = parse_server_properties("motd=Welcome to Minecraft\n")
    assert spaced["motd"] == "Welcome to Minecraft"
    assert validate_server_properties({"motd": "Welcome to Minecraft"})["motd"] == "Welcome to Minecraft"
    with pytest.raises(ValidationError):
        validate_server_properties({"server-port": "not-a-port"})

    max_boundary = validate_server_properties(
        {"view-distance": 32, "simulation-distance": 2, "max-players": 100000}
    )
    assert max_boundary == {"view-distance": "32", "simulation-distance": "2", "max-players": "100000"}

    with pytest.raises(ValidationError, match="rcon.password"):
        validate_server_properties({"enable-rcon": True, "rcon.password": "1234567"})


def test_pre_resolve_symlink_and_junction_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sym_dir = tmp_path / "sym_dir"
    sym_dir.mkdir()
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == sym_dir)
    with pytest.raises(ValidationError, match="symlink or junction"):
        write_eula_atomic(sym_dir, True)
    with pytest.raises(ValidationError, match="symlink or junction"):
        write_server_properties_atomic(sym_dir, {"server-port": 25565})

    monkeypatch.undo()
    junc_target = tmp_path / "props_dir" / "server.properties"
    (tmp_path / "props_dir").mkdir()
    monkeypatch.setattr(os.path, "isjunction", lambda p: Path(p) == junc_target, raising=False)
    with pytest.raises(ValidationError, match="symlink or junction"):
        write_server_properties_atomic(tmp_path / "props_dir", {"server-port": 25565})

    monkeypatch.undo()
    with pytest.raises(ValidationError):
        write_eula_atomic("   ", True)
    with pytest.raises(ValidationError):
        write_server_properties_atomic("   ", {"server-port": 25565})
    with pytest.raises(ValidationError):
        write_server_properties_atomic(tmp_path / "priv_dir", {"server-port": 80})

    junc_ancestor = tmp_path / "junc_parent"
    nested_srv = junc_ancestor / "nested_srv"
    junc_ancestor.mkdir()
    monkeypatch.setattr(os.path, "isjunction", lambda p: Path(p) == junc_ancestor, raising=False)
    with pytest.raises(ValidationError, match="symlink or junction"):
        write_eula_atomic(nested_srv, True)
    with pytest.raises(ValidationError, match="symlink or junction"):
        write_server_properties_atomic(nested_srv, {"server-port": 25565})


def test_l5_validation_regressions_ascii_digits_backslash_rcon_ports_pufferfish() -> None:
    with pytest.raises(ValidationError):
        validate_mc_version("1.2\u0661")
    with pytest.raises(ValidationError):
        parse_java_major("\u0662\u0661.0.2")
    with pytest.raises(ValidationError):
        validate_jvm_config("4\u0660G", "4\u0660G")
    with pytest.raises(ValidationError):
        validate_server_properties({"server-port": "\u0662\u0665\u0665\u0666\u0665"})

    with pytest.raises(ValidationError, match="trailing backslash"):
        parse_server_properties("motd=hello\\\nonline-mode=true")

    with pytest.raises(ValidationError, match="rcon.password"):
        validate_server_properties({"enable-rcon": True, "rcon.password": "       a"})

    with pytest.raises(ValidationError, match="forbidden"):
        validate_server_properties(
            {"server-port": 25565, "rcon.port": 25575},
            forbidden_ports=(p for p in [25575]),
        )
    for bad_forbidden in (["8080"], [None], [True], "8080"):
        with pytest.raises(ValidationError):
            validate_port(25565, forbidden_ports=bad_forbidden)  # type: ignore[arg-type]

    assert validate_jar_type("Pufferfish", "1.21.11") == "Pufferfish"
    assert validate_jar_type("Paper", "26.4") == "Paper"
    for unsupported_pf in ("1.21.12", "1.22", "1.99.99", "26.4"):
        with pytest.raises(ValidationError, match="Pufferfish"):
            validate_jar_type("Pufferfish", unsupported_pf)


def test_wave13_ads_colons_huge_int_keys_and_dual_sys_path_identity() -> None:
    import subprocess
    import sys

    for bad_jar in (
        r"\\server\share:ads\server.jar",
        r"C:\mc\note.txt:evil.jar",
        "C:server.jar",
        "CON.jar",
        "C:/mc/COM\u00b9/server.jar",
    ):
        with pytest.raises(ValidationError):
            build_jvm_command(bad_jar, "1G", "2G")
    for bad_java in (
        r"\\server\share:ads\java.exe",
        r"C:\jdk\java.exe:ads",
        "C:java.exe",
        "NUL",
        "C:/jdk/CON.exe",
    ):
        with pytest.raises(ValidationError):
            build_jvm_command("server.jar", "1G", "2G", java_executable=bad_java)
    for bad_base in ("C:/srv/CON", "C:/srv/NUL.txt", "C:/srv/COM\u00b9", r"\\.\NUL", r"\\.\CON\srv"):
        with pytest.raises(PathTraversalError):
            resolve_within_root(bad_base, "eula.txt")
    for bad_unc_java in (r"\\.\NUL", "//./PRN", r"\\.\CON\java.exe"):
        with pytest.raises(ValidationError):
            build_jvm_command("server.jar", "1G", "2G", java_executable=bad_unc_java)
    with pytest.raises(ValidationError):
        build_jvm_command(r"\\.\CON\server.jar", "1G", "2G")
    with pytest.raises(ValidationError):
        parse_server_properties("server-port=\u00b25565\n")

    huge_int = 10**4500
    with pytest.raises(ValidationError):
        ensure_strict_int(5, min_value=huge_int)
    with pytest.raises(ValidationError):
        ensure_strict_int(huge_int, max_value=10**4499)
    with pytest.raises(ValidationError):
        validate_server_properties({huge_int: "true"})  # type: ignore[dict-item]
    with pytest.raises(ValidationError):
        validate_server_properties({"a" * 129: "true"})
    with pytest.raises(ValidationError):
        parse_server_properties("a" * 129 + "=true\n")
    with pytest.raises(ValidationError):
        validate_server_properties({"server-port": huge_int})
    with pytest.raises(ValidationError):
        validate_server_properties({"online-mode": [huge_int]})
    with pytest.raises(PathTraversalError):
        resolve_within_root(r"\\server\share:ads\root", "world")
    with pytest.raises(ValidationError):
        write_eula_atomic(r"\\server\share:ads\root", True)

    repo_root = Path(__file__).resolve().parents[1]
    probe = (
        "import sys; "
        f"sys.path[:] = [{str(repo_root / 'src')!r}] + [p for p in sys.path if p != {str(repo_root)!r}]; "
        "mods = ('security','validation','backup_manager','fetch_versions','downloads','utils','plugin_manager','install_server','main'); "
        "bare = [__import__(m) for m in mods]; "
        f"sys.path.insert(0, {str(repo_root)!r}); "
        "ns = {}; "
        "exec('import ' + ', '.join(f'src.{m}' for m in mods), ns); "
        "assert all(getattr(ns['src'], m) is b and sys.modules[f'src.{m}'] is b for m, b in zip(mods, bare)); "
        "assert ns['src'].validation.ValidationError is bare[1].ValidationError"
    )
    res = subprocess.run([sys.executable, "-I", "-B", "-c", probe], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
