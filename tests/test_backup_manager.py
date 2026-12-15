"""Tests for src/backup_manager.py atomic backup, listing, deletion, and restore."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import os
import time
import zipfile
from pathlib import Path

import pytest

import backup_manager
import security
from backup_manager import (
    BackupError,
    _resolve_backup_ref,
    create_backup_atomic,
    delete_backup,
    list_backups,
    restore_backup_atomic,
)


def _populate_server(server_dir: Path) -> None:
    (server_dir / "server.properties").write_text("server-port=25565\n", encoding="utf-8")
    (server_dir / "eula.txt").write_text("eula=true\n", encoding="utf-8")
    world_dir = server_dir / "world"
    world_dir.mkdir(parents=True, exist_ok=True)
    (world_dir / "level.dat").write_bytes(b"\x1f\x8bworld-data")


def test_canonical_security_imports() -> None:
    assert backup_manager.SecurityError is security.SecurityError
    assert backup_manager.PathTraversalError is security.PathTraversalError
    assert backup_manager.ZipSlipError is security.ZipSlipError
    assert backup_manager.ArchiveLimitError is security.ArchiveLimitError
    assert backup_manager.is_symlink_or_junction is security.is_symlink_or_junction
    assert backup_manager.resolve_within_root is security.resolve_within_root
    assert backup_manager.safe_extract_zip is security.safe_extract_zip
    assert backup_manager.validate_safe_filename is security.validate_safe_filename
    assert backup_manager.validate_safe_identifier is security.validate_safe_identifier


def test_create_backup_atomic_prunes_skips_and_hashes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server_dir = tmp_path / "srv"
    server_dir.mkdir()
    _populate_server(server_dir)

    # Directories that must be pruned (mixed case)
    for pruned in (
        "Backups",
        "JDK-21",
        "jdk-25",
        ".GIT",
        "Node_Modules",
        "__PYCACHE__",
        ".restore_staging_old",
        ".rollback_old",
    ):
        d = server_dir / pruned
        d.mkdir(parents=True, exist_ok=True)
        (d / "ignored.txt").write_text("skip", encoding="utf-8")

    # .exe files must be skipped (case-insensitive)
    (server_dir / "helper.exe").write_bytes(b"MZ")
    (server_dir / "world" / "TOOL.EXE").write_bytes(b"MZ")

    # Junction/symlink file & dir skipping
    fake_junction_file = server_dir / "linked_file.txt"
    fake_junction_file.write_text("secret", encoding="utf-8")
    fake_junction_dir = server_dir / "linked_dir"
    fake_junction_dir.mkdir()
    (fake_junction_dir / "inside.txt").write_text("secret", encoding="utf-8")

    real_check = backup_manager.is_symlink_or_junction

    def _fake_is_junction(p) -> bool:
        if Path(p) in {fake_junction_file, fake_junction_dir}:
            return True
        return real_check(p)

    monkeypatch.setattr(backup_manager, "is_symlink_or_junction", _fake_is_junction)

    meta = create_backup_atomic(server_dir, label="pre_upgrade")
    backup_path = Path(meta["path"])

    assert backup_path.is_file()
    assert backup_path.name.endswith("-pre_upgrade.zip")
    assert meta["size_bytes"] == backup_path.stat().st_size
    assert meta["sha256"] == hashlib.sha256(backup_path.read_bytes()).hexdigest()
    assert meta["entry_count"] == 3

    with zipfile.ZipFile(backup_path, "r") as zf:
        assert zf.testzip() is None
        names = set(zf.namelist())

    assert names == {"eula.txt", "server.properties", "world/level.dat"}
    assert not list((server_dir / "Backups").glob("*.tmp"))


def test_create_backup_atomic_same_second_collision_suffix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server_dir = tmp_path / "srv"
    server_dir.mkdir()
    _populate_server(server_dir)

    fixed_now = datetime(2026, 12, 15, 10, 20, 30, tzinfo=timezone.utc)

    class _FixedDateTime:
        @classmethod
        def now(cls, tz=None):
            return fixed_now

    monkeypatch.setattr(backup_manager, "datetime", _FixedDateTime)

    m1 = create_backup_atomic(server_dir, label="snap")
    m2 = create_backup_atomic(server_dir, label="snap")
    m3 = create_backup_atomic(server_dir, label="snap")

    assert m1["name"] == "backups-2026-12-15-10-20-30-snap.zip"
    assert m2["name"] == "backups-2026-12-15-10-20-30-snap-2.zip"
    assert m3["name"] == "backups-2026-12-15-10-20-30-snap-3.zip"
    assert Path(m1["path"]).is_file()
    assert Path(m2["path"]).is_file()
    assert Path(m3["path"]).is_file()


def test_create_backup_atomic_invalid_label_missing_dir_and_junction_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(BackupError):
        create_backup_atomic(tmp_path / "does_not_exist")

    server_dir = tmp_path / "srv"
    server_dir.mkdir()
    with pytest.raises(BackupError):
        create_backup_atomic(server_dir, label="../escape")

    real_check = backup_manager.is_symlink_or_junction
    junc_srv = tmp_path / "junc_srv"
    junc_srv.mkdir()
    monkeypatch.setattr(
        backup_manager,
        "is_symlink_or_junction",
        lambda p: Path(p) == junc_srv or real_check(p),
    )
    with pytest.raises(BackupError, match="symlink or junction"):
        create_backup_atomic(junc_srv)

    junc_bdir = tmp_path / "junc_bdir"
    junc_bdir.mkdir()
    monkeypatch.setattr(
        backup_manager,
        "is_symlink_or_junction",
        lambda p: Path(p) == junc_bdir or real_check(p),
    )
    with pytest.raises(BackupError, match="symlink or junction"):
        create_backup_atomic(server_dir, backup_dir=junc_bdir)


def test_create_backup_atomic_cleans_temp_on_testzip_or_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server_dir = tmp_path / "srv"
    server_dir.mkdir()
    _populate_server(server_dir)

    monkeypatch.setattr(zipfile.ZipFile, "testzip", lambda self: "corrupt.dat")
    with pytest.raises(BackupError, match="integrity check failed"):
        create_backup_atomic(server_dir)
    assert not list((server_dir / "backups").glob("*.tmp"))
    assert not list((server_dir / "backups").glob("*.zip"))

    monkeypatch.undo()

    def _boom(src, dst):
        raise OSError("simulated disk full")

    monkeypatch.setattr(backup_manager.os, "replace", _boom)
    with pytest.raises(BackupError, match="simulated disk full"):
        create_backup_atomic(server_dir)
    assert not list((server_dir / "backups").glob("*.tmp"))
    assert not list((server_dir / "backups").glob("*.zip"))


def test_list_backups_sorting_filtering_and_junctions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server_dir = tmp_path / "srv"
    server_dir.mkdir()
    assert list_backups(server_dir) == []

    bdir = server_dir / "backups"
    bdir.mkdir()
    older = bdir / "backups-2026-01-01-00-00-00.zip"
    newer = bdir / "backups-2026-01-02-00-00-00.zip"
    junc_zip = bdir / "backups-2026-01-03-00-00-00.zip"
    older.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    newer.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    junc_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    (bdir / "notes.txt").write_text("not a zip", encoding="utf-8")
    (bdir / "subdir.zip").mkdir()

    now = time.time()
    os.utime(older, (now - 120, now - 120))
    os.utime(newer, (now - 10, now - 10))

    real_check = backup_manager.is_symlink_or_junction
    monkeypatch.setattr(
        backup_manager,
        "is_symlink_or_junction",
        lambda p: Path(p) == junc_zip or real_check(p),
    )

    items = list_backups(server_dir)
    assert [item["name"] for item in items] == [newer.name, older.name]
    assert all(
        "size_bytes" in item
        and "sha256" in item
        and len(item["sha256"]) == 64
        and "created_at" in item
        for item in items
    )


def test_delete_backup_valid_missing_traversal_junction_and_non_zip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server_dir = tmp_path / "srv"
    server_dir.mkdir()
    bdir = server_dir / "backups"
    bdir.mkdir()

    valid_zip = bdir / "good.zip"
    valid_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    txt_file = bdir / "keep.txt"
    txt_file.write_text("keep", encoding="utf-8")
    junc_zip = bdir / "junc.zip"
    junc_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)

    assert delete_backup(server_dir, "good.zip") is True
    assert not valid_zip.exists()
    assert delete_backup(server_dir, "good.zip") is False

    for bad_name in (
        "../outside.zip",
        "sub/good.zip",
        "sub\\good.zip",
        "CON.zip",
        "C:good.zip",
        str(valid_zip),
        "\\\\server\\share\\good.zip",
    ):
        with pytest.raises(BackupError):
            delete_backup(server_dir, bad_name)

    with pytest.raises(BackupError, match="non-zip"):
        delete_backup(server_dir, "keep.txt")
    assert txt_file.exists()

    real_check = backup_manager.is_symlink_or_junction
    monkeypatch.setattr(
        backup_manager,
        "is_symlink_or_junction",
        lambda p: Path(p) == junc_zip or real_check(p),
    )
    assert delete_backup(server_dir, "junc.zip") is False
    assert junc_zip.exists()


def test_resolve_backup_ref_containment_and_junctions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bdir = (tmp_path / "srv" / "backups").resolve()
    bdir.mkdir(parents=True)
    inside = bdir / "ok.zip"
    inside.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    sub_inside = bdir / "sub" / "nested.zip"
    sub_inside.parent.mkdir()
    sub_inside.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    outside = tmp_path / "outside.zip"
    outside.write_bytes(b"PK\x05\x06" + b"\x00" * 18)

    assert _resolve_backup_ref(bdir, "ok.zip") == inside
    assert _resolve_backup_ref(bdir, "sub/nested.zip") == sub_inside
    assert _resolve_backup_ref(bdir, inside) == inside
    assert _resolve_backup_ref(bdir, str(inside)) == inside

    for bad_ref in (
        "",
        "   ",
        "bad\x00.zip",
        "C:ok.zip",
        "/ok.zip",
        "\\ok.zip",
        "\\\\server\\share\\ok.zip",
        "//server/share/ok.zip",
        "../outside.zip",
        outside,
        str(outside),
        bdir,
        str(bdir / "sub" / ".." / "ok.zip"),
    ):
        with pytest.raises(backup_manager.PathTraversalError):
            _resolve_backup_ref(bdir, bad_ref)

    real_check = backup_manager.is_symlink_or_junction
    junc_dir = bdir / "junc"
    junc_dir.mkdir()
    junc_target = junc_dir / "a.zip"
    junc_target.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    monkeypatch.setattr(
        backup_manager,
        "is_symlink_or_junction",
        lambda p: Path(p) == junc_dir or real_check(p),
    )
    with pytest.raises(backup_manager.PathTraversalError):
        _resolve_backup_ref(bdir, junc_target)


def test_restore_backup_atomic_preserves_case_insensitive_custom_dir_exe_and_junctions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server_dir = tmp_path / "srv"
    server_dir.mkdir()
    _populate_server(server_dir)

    custom_bdir = server_dir / "my_backups"
    jdk_java = server_dir / "JDK-21" / "bin" / "java"
    jdk_java.parent.mkdir(parents=True)
    jdk_java.write_text("jdk-binary", encoding="utf-8")
    git_head = server_dir / ".GIT" / "HEAD"
    git_head.parent.mkdir()
    git_head.write_text("ref: main", encoding="utf-8")
    exe_file = server_dir / "Launcher.EXE"
    exe_file.write_bytes(b"MZ")
    junc_dir = server_dir / "shared_mods"
    junc_dir.mkdir()
    (junc_dir / "mod.jar").write_bytes(b"jar")

    real_check = backup_manager.is_symlink_or_junction
    monkeypatch.setattr(
        backup_manager,
        "is_symlink_or_junction",
        lambda p: Path(p) == junc_dir or real_check(p),
    )

    meta = create_backup_atomic(server_dir, backup_dir=custom_bdir)

    # Mutate server state after backup
    (server_dir / "server.properties").write_text("server-port=29999\n", encoding="utf-8")
    (server_dir / "extra_junk.txt").write_text("junk", encoding="utf-8")
    (server_dir / "world" / "level.dat").write_bytes(b"corrupted")

    res = restore_backup_atomic(server_dir, Path(meta["path"]), backup_dir=custom_bdir)
    assert res["backup_name"] == meta["name"]
    assert res["restored_entries"] == 3
    assert (server_dir / "server.properties").read_text(encoding="utf-8") == "server-port=25565\n"
    assert (server_dir / "world" / "level.dat").read_bytes() == b"\x1f\x8bworld-data"
    assert not (server_dir / "extra_junk.txt").exists()
    assert jdk_java.read_text(encoding="utf-8") == "jdk-binary"
    assert git_head.read_text(encoding="utf-8") == "ref: main"
    assert exe_file.read_bytes() == b"MZ"
    assert (junc_dir / "mod.jar").read_bytes() == b"jar"
    assert Path(meta["path"]).is_file()
    assert not list(server_dir.glob(".restore_staging_*"))
    assert not list(server_dir.glob(".rollback_*"))


def test_restore_backup_atomic_rejects_zip_slip_and_bad_refs(tmp_path: Path) -> None:
    server_dir = tmp_path / "srv"
    server_dir.mkdir()
    _populate_server(server_dir)
    bdir = server_dir / "backups"
    bdir.mkdir()

    evil_zip = bdir / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escaped.txt", "pwned")

    with pytest.raises(BackupError, match="Failed to stage backup"):
        restore_backup_atomic(server_dir, "evil.zip")

    assert not (tmp_path / "escaped.txt").exists()
    assert (server_dir / "server.properties").read_text(encoding="utf-8") == "server-port=25565\n"
    assert not list(server_dir.glob(".restore_staging_*"))

    outside_zip = tmp_path / "outside.zip"
    outside_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    with pytest.raises(BackupError, match="Invalid backup reference"):
        restore_backup_atomic(server_dir, outside_zip)


def test_restore_backup_atomic_rolls_back_on_swap_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server_dir = tmp_path / "srv"
    server_dir.mkdir()
    _populate_server(server_dir)

    jdk_marker = server_dir / "jdk-17" / "release"
    jdk_marker.parent.mkdir(parents=True)
    jdk_marker.write_text("JAVA_VERSION=17", encoding="utf-8")

    meta = create_backup_atomic(server_dir)

    (server_dir / "server.properties").write_text("server-port=26000\n", encoding="utf-8")
    (server_dir / "eula.txt").write_text("eula=true-v2\n", encoding="utf-8")
    (server_dir / "world" / "level.dat").write_bytes(b"v2-world")

    real_replace = os.replace
    staging_moves = 0
    saw_rollback_dir = False

    def _failing_replace(src, dst):
        nonlocal staging_moves, saw_rollback_dir
        src_p = Path(src)
        dst_p = Path(dst)
        if ".rollback_" in str(dst_p):
            saw_rollback_dir = True
        if ".restore_staging_" in str(src_p) and dst_p.parent == server_dir.resolve():
            staging_moves += 1
            if staging_moves == 2:
                raise OSError("simulated swap crash")
        return real_replace(src, dst)

    monkeypatch.setattr(backup_manager.os, "replace", _failing_replace)

    with pytest.raises(BackupError, match="rolled back"):
        restore_backup_atomic(server_dir, meta["name"])

    assert saw_rollback_dir is True
    assert (server_dir / "server.properties").read_text(encoding="utf-8") == "server-port=26000\n"
    assert (server_dir / "eula.txt").read_text(encoding="utf-8") == "eula=true-v2\n"
    assert (server_dir / "world" / "level.dat").read_bytes() == b"v2-world"
    assert jdk_marker.read_text(encoding="utf-8") == "JAVA_VERSION=17"
    assert Path(meta["path"]).is_file()
    assert not list(server_dir.glob(".restore_staging_*"))
    assert not list(server_dir.glob(".rollback_*"))


def test_restore_backup_atomic_resilient_rollback_continues_on_cleanup_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server_dir = tmp_path / "srv"
    server_dir.mkdir()
    _populate_server(server_dir)

    meta = create_backup_atomic(server_dir)

    (server_dir / "eula.txt").write_text("eula=v2\n", encoding="utf-8")
    (server_dir / "server.properties").write_text("server-port=27000\n", encoding="utf-8")
    (server_dir / "world" / "level.dat").write_bytes(b"v2-world")

    real_replace = os.replace
    real_unlink = Path.unlink
    staging_moves = 0

    def _failing_replace(src, dst):
        nonlocal staging_moves
        if ".restore_staging_" in str(src) and Path(dst).parent == server_dir.resolve():
            staging_moves += 1
            if staging_moves == 2:
                raise OSError("swap crash")
        return real_replace(src, dst)

    def _failing_unlink(self, *args, **kwargs):
        if self.name == "eula.txt" and self.parent == server_dir.resolve():
            raise PermissionError("locked eula")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(backup_manager.os, "replace", _failing_replace)
    monkeypatch.setattr(Path, "unlink", _failing_unlink)

    with pytest.raises(BackupError, match="rolled back with errors"):
        restore_backup_atomic(server_dir, meta["name"])

    # Remaining entries must still be restored despite eula.txt cleanup failure
    assert (server_dir / "server.properties").read_text(encoding="utf-8") == "server-port=27000\n"
    assert (server_dir / "world" / "level.dat").read_bytes() == b"v2-world"
    # eula.txt rollback copy is preserved in .rollback_* instead of being deleted
    rollback_dirs = list(server_dir.glob(".rollback_*"))
    assert len(rollback_dirs) == 1
    assert (rollback_dirs[0] / "eula.txt").read_text(encoding="utf-8") == "eula=v2\n"


def test_restore_backup_rejects_ads_colon_on_absolute_ref(tmp_path: Path) -> None:
    server_dir = tmp_path / "srv_ads"
    server_dir.mkdir()
    _populate_server(server_dir)
    meta = create_backup_atomic(server_dir)
    ads_ref = f"{meta['path']}::$DATA"
    with pytest.raises(backup_manager.PathTraversalError):
        backup_manager._resolve_backup_ref((server_dir / "backups").resolve(), ads_ref)
    with pytest.raises(BackupError):
        restore_backup_atomic(server_dir, ads_ref)
