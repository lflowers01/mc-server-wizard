from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path, PureWindowsPath
import shutil
import sys
import tempfile
import uuid
import zipfile

try:
    import src as _src_pkg
except ImportError:
    _src_pkg = sys.modules.get("src")
for _m in ("security",):
    _pk = f"src.{_m}"
    _mod_obj = sys.modules.get(_pk) or sys.modules.get(_m)
    if _mod_obj is not None:
        sys.modules[_m] = _mod_obj
        if _src_pkg is not None:
            sys.modules[_pk] = _mod_obj
            setattr(_src_pkg, _m, _mod_obj)

try:
    from .security import (
        ArchiveLimitError,
        _ensure_src_pkg,
        PathTraversalError,
        SecurityError,
        ZipSlipError,
        is_symlink_or_junction,
        resolve_within_root,
        safe_extract_zip,
        validate_safe_filename,
        validate_safe_identifier,
    )
except ImportError:
    from security import (
        ArchiveLimitError,
        _ensure_src_pkg,
        PathTraversalError,
        SecurityError,
        ZipSlipError,
        is_symlink_or_junction,
        resolve_within_root,
        safe_extract_zip,
        validate_safe_filename,
        validate_safe_identifier,
    )


class BackupError(RuntimeError):
    """Raised when a backup, restore, or delete operation fails."""


_PRUNE_EXACT = frozenset({"backups", ".git", "node_modules", "__pycache__"})
_PRUNE_PREFIXES = ("jdk", ".restore_staging", ".rollback_")


def _has_invalid_path_colon(raw_path: str) -> bool:
    if (
        len(raw_path) >= 3
        and raw_path[0].isascii()
        and raw_path[0].isalpha()
        and raw_path[1] == ":"
        and raw_path[2] in ("\\", "/")
    ):
        return ":" in raw_path[2:]
    if (
        len(raw_path) >= 7
        and raw_path[:4] in ("\\\\?\\", "//?/")
        and raw_path[4].isascii()
        and raw_path[4].isalpha()
        and raw_path[5] == ":"
        and raw_path[6] in ("\\", "/")
    ):
        return ":" in raw_path[6:]
    return ":" in raw_path


def _resolve_safe_dir(raw_dir: str | Path, label: str) -> Path:
    try:
        raw_str = os.fspath(raw_dir)
    except TypeError as exc:
        raise BackupError(f"{label} must be a string or PathLike") from exc
    if not isinstance(raw_str, str) or not raw_str.strip() or any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw_str):
        raise BackupError(f"{label} must be a valid non-empty path")
    if _has_invalid_path_colon(raw_str):
        raise BackupError(f"{label} must not contain alternate data stream or drive-relative colons: {raw_str!r}")
    raw_path = Path(raw_str)
    abs_path = Path(os.path.abspath(raw_str))
    for ancestor in (raw_path, *raw_path.parents, abs_path, *abs_path.parents):
        if os.path.lexists(ancestor) and is_symlink_or_junction(ancestor):
            raise BackupError(f"{label} or ancestor must not be a symlink or junction: {ancestor}")
    resolved = abs_path.resolve()
    for ancestor in (resolved, *resolved.parents):
        if os.path.lexists(ancestor) and is_symlink_or_junction(ancestor):
            raise BackupError(f"{label} or ancestor must not be a symlink or junction: {ancestor}")
    return resolved


def _resolve_server_root(server_dir: str | Path) -> Path:
    return _resolve_safe_dir(server_dir, "Server directory")


def _resolve_backup_dir(server_root: Path, backup_dir: str | Path | None) -> Path:
    candidate = (server_root / "backups") if backup_dir is None else backup_dir
    return _resolve_safe_dir(candidate, "Backup directory")


def _is_preserved_entry(name: str) -> bool:
    lowered = name.lower()
    return lowered in _PRUNE_EXACT or lowered.startswith(_PRUNE_PREFIXES)


def _custom_backup_top_entry(server_root: Path, backups_root: Path) -> str | None:
    if backups_root != server_root and backups_root.is_relative_to(server_root):
        return backups_root.relative_to(server_root).parts[0]
    return None


def _should_preserve_on_restore(
    entry: Path,
    custom_backup_top: str | None = None,
) -> bool:
    if _is_preserved_entry(entry.name):
        return True
    if custom_backup_top is not None and (
        os.path.normcase(entry.name) == os.path.normcase(custom_backup_top)
    ):
        return True
    if is_symlink_or_junction(entry):
        return True
    if entry.name.lower().endswith(".exe") and not entry.is_dir():
        return True
    return False


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _next_available_backup_path(backups_root: Path, base_stem: str) -> Path:
    candidate = resolve_within_root(backups_root, f"{base_stem}.zip")
    counter = 2
    while os.path.lexists(candidate) or is_symlink_or_junction(candidate):
        candidate = resolve_within_root(backups_root, f"{base_stem}-{counter}.zip")
        counter += 1
    return candidate


def create_backup_atomic(
    server_dir: str | Path,
    backup_dir: str | Path | None = None,
    *,
    label: str | None = None,
) -> dict:
    server_root = _resolve_server_root(server_dir)
    if not server_root.is_dir():
        raise BackupError(f"Server directory does not exist: {server_root}")

    backups_root = _resolve_backup_dir(server_root, backup_dir)
    backups_root.mkdir(parents=True, exist_ok=True)

    label_suffix = ""
    if label is not None and label != "":
        try:
            safe_label = validate_safe_identifier(label)
        except (SecurityError, ValueError) as exc:
            raise BackupError(f"Invalid backup label: {exc}") from exc
        label_suffix = f"-{safe_label}"

    now = datetime.now(timezone.utc)
    base_stem = f"backups-{now:%Y-%m-%d-%H-%M-%S}{label_suffix}"
    target_path = _next_available_backup_path(backups_root, base_stem)

    tmp_path: Path | None = None
    tmp_file = None
    entry_count = 0

    try:
        tmp_file = tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(backups_root),
            prefix=".backup_",
            suffix=".zip.tmp",
            delete=False,
        )
        tmp_path = Path(tmp_file.name)

        with zipfile.ZipFile(tmp_file, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for dirpath, dirs, filenames in os.walk(
                server_root, topdown=True, followlinks=False
            ):
                kept_dirs: list[str] = []
                for d in sorted(dirs):
                    dir_full = Path(dirpath) / d
                    if _is_preserved_entry(d):
                        continue
                    if is_symlink_or_junction(dir_full):
                        continue
                    if dir_full.resolve() == backups_root:
                        continue
                    kept_dirs.append(d)
                dirs[:] = kept_dirs

                for filename in sorted(filenames):
                    full_path = Path(dirpath) / filename
                    if is_symlink_or_junction(full_path):
                        continue
                    if filename.lower().endswith(".exe"):
                        continue
                    if full_path == tmp_path:
                        continue
                    arcname = full_path.relative_to(server_root).as_posix()
                    zf.write(full_path, arcname=arcname)
                    entry_count += 1

        tmp_file.flush()
        os.fsync(tmp_file.fileno())
        tmp_file.close()
        tmp_file = None

        with zipfile.ZipFile(tmp_path, "r") as zf_check:
            bad_member = zf_check.testzip()
            if bad_member is not None:
                raise BackupError(f"Zip integrity check failed on member: {bad_member}")

        size_bytes = tmp_path.stat().st_size
        sha256_hex = _sha256_file(tmp_path)
        target_path = _next_available_backup_path(backups_root, base_stem)
        os.replace(tmp_path, target_path)
        tmp_path = None
    except Exception as exc:
        if tmp_file is not None:
            try:
                tmp_file.close()
            except OSError:
                pass
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        if isinstance(exc, BackupError):
            raise
        raise BackupError(f"Failed to create backup: {exc}") from exc

    return {
        "name": target_path.name,
        "path": str(target_path),
        "size_bytes": size_bytes,
        "sha256": sha256_hex,
        "entry_count": entry_count,
        "created_at": now.isoformat(),
    }


def list_backups(
    server_dir: str | Path,
    backup_dir: str | Path | None = None,
) -> list[dict]:
    server_root = _resolve_server_root(server_dir)
    backups_root = _resolve_backup_dir(server_root, backup_dir)
    if not backups_root.is_dir():
        return []

    items: list[dict] = []
    for entry in backups_root.iterdir():
        if is_symlink_or_junction(entry) or not entry.is_file():
            continue
        if not entry.name.lower().endswith(".zip"):
            continue
        try:
            validate_safe_filename(entry.name)
            resolved = resolve_within_root(backups_root, entry.name)
        except (SecurityError, ValueError):
            continue
        if is_symlink_or_junction(resolved):
            continue
        stat_info = resolved.stat()
        items.append(
            {
                "name": resolved.name,
                "path": str(resolved),
                "size_bytes": stat_info.st_size,
                "sha256": _sha256_file(resolved),
                "created_at": datetime.fromtimestamp(
                    stat_info.st_mtime, tz=timezone.utc
                ).isoformat(),
                "_mtime": stat_info.st_mtime,
            }
        )

    items.sort(key=lambda item: (item["_mtime"], item["name"]), reverse=True)
    for item in items:
        item.pop("_mtime", None)
    return items


def _assert_no_symlink_or_junction_between(root: Path, target: Path) -> None:
    root_norm = os.path.normcase(str(root))
    current = target
    while True:
        if os.path.lexists(current) and is_symlink_or_junction(current):
            raise PathTraversalError(f"Symlink or junction is not allowed in path: {current}")
        if os.path.normcase(str(current)) == root_norm:
            break
        parent = current.parent
        if parent == current:
            break
        current = parent


def _resolve_backup_ref(backups_root: Path, backup_ref: str | Path) -> Path:
    try:
        ref_str = os.fspath(backup_ref)
    except TypeError as exc:
        raise PathTraversalError("Backup reference must be a string or PathLike") from exc
    if not isinstance(ref_str, str) or not ref_str.strip():
        raise PathTraversalError("Backup reference must not be empty")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in ref_str):
        raise PathTraversalError("Backup reference contains control characters")
    if ref_str.startswith(("\\\\", "//")):
        raise PathTraversalError(f"UNC paths are not allowed: {ref_str!r}")
    if _has_invalid_path_colon(ref_str):
        raise PathTraversalError(
            f"Backup reference must not contain alternate data stream or drive-relative colons: {ref_str!r}"
        )

    win_path = PureWindowsPath(ref_str)
    if win_path.drive.startswith("\\\\"):
        raise PathTraversalError(f"UNC paths are not allowed: {ref_str!r}")

    ref_path = Path(ref_str)
    if not ref_path.is_absolute():
        if win_path.drive or win_path.root or ref_str.startswith(("/", "\\")):
            raise PathTraversalError(f"Drive-relative or rooted path is not allowed: {ref_str!r}")
        if "/" not in ref_str and "\\" not in ref_str:
            validate_safe_filename(ref_str)
        return resolve_within_root(backups_root, ref_str)

    if ".." in ref_path.parts:
        raise PathTraversalError(f"Parent traversal '..' is not allowed: {ref_str!r}")
    if os.path.lexists(ref_path) and is_symlink_or_junction(ref_path):
        raise PathTraversalError(f"Backup reference must not be a symlink or junction: {ref_path}")

    resolved = ref_path.resolve(strict=False)
    if resolved == backups_root or not resolved.is_relative_to(backups_root):
        raise PathTraversalError(f"Backup path escapes backup directory: {ref_str!r}")

    _assert_no_symlink_or_junction_between(backups_root, ref_path)
    rel = resolved.relative_to(backups_root)
    return resolve_within_root(backups_root, *rel.parts)


def restore_backup_atomic(
    server_dir: str | Path,
    backup_ref: str | Path,
    backup_dir: str | Path | None = None,
) -> dict:
    server_root = _resolve_server_root(server_dir)
    if not server_root.is_dir():
        raise BackupError(f"Server directory does not exist: {server_root}")

    backups_root = _resolve_backup_dir(server_root, backup_dir)
    try:
        backup_path = _resolve_backup_ref(backups_root, backup_ref)
    except (SecurityError, ValueError) as exc:
        raise BackupError(f"Invalid backup reference: {exc}") from exc

    if is_symlink_or_junction(backup_path) or not backup_path.is_file():
        raise BackupError(f"Backup file does not exist: {backup_path}")

    custom_backup_top = _custom_backup_top_entry(server_root, backups_root)
    uid = uuid.uuid4().hex[:12]
    staging_dir = server_root / f".restore_staging_{uid}"
    rollback_dir = server_root / f".rollback_{uid}"

    try:
        staging_dir.mkdir(parents=True, exist_ok=False)
        safe_extract_zip(backup_path, staging_dir)
    except (ZipSlipError, ArchiveLimitError, PathTraversalError, SecurityError, zipfile.BadZipFile, OSError) as exc:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise BackupError(f"Failed to stage backup: {exc}") from exc

    moved_to_rollback: list[str] = []
    moved_from_staging: list[str] = []

    try:
        rollback_dir.mkdir(parents=True, exist_ok=False)

        for entry in list(server_root.iterdir()):
            if _should_preserve_on_restore(entry, custom_backup_top):
                continue
            dest = rollback_dir / entry.name
            os.replace(entry, dest)
            moved_to_rollback.append(entry.name)

        for entry in list(staging_dir.iterdir()):
            dest = server_root / entry.name
            if _should_preserve_on_restore(entry, custom_backup_top) or (
                os.path.lexists(dest)
                and _should_preserve_on_restore(dest, custom_backup_top)
            ):
                continue
            os.replace(entry, dest)
            moved_from_staging.append(entry.name)
    except Exception as exc:
        rollback_errors: list[str] = []
        failed_removals: set[str] = set()

        for name in moved_from_staging:
            placed = server_root / name
            try:
                if is_symlink_or_junction(placed) or placed.is_file():
                    placed.unlink(missing_ok=True)
                elif placed.is_dir():
                    shutil.rmtree(placed)
            except OSError as cleanup_exc:
                failed_removals.add(name)
                rollback_errors.append(f"cleanup {name}: {cleanup_exc}")

        for name in reversed(moved_to_rollback):
            if name in failed_removals:
                rollback_errors.append(f"skip restore {name}: target removal failed")
                continue
            saved = rollback_dir / name
            target = server_root / name
            try:
                if os.path.lexists(saved):
                    os.replace(saved, target)
            except OSError as restore_exc:
                rollback_errors.append(f"restore {name}: {restore_exc}")

        shutil.rmtree(staging_dir, ignore_errors=True)
        if not rollback_errors:
            shutil.rmtree(rollback_dir, ignore_errors=True)
            raise BackupError(f"Failed to restore backup (rolled back): {exc}") from exc
        raise BackupError(
            f"Failed to restore backup (rolled back with errors: {'; '.join(rollback_errors)}): {exc}"
        ) from exc

    shutil.rmtree(staging_dir, ignore_errors=True)
    shutil.rmtree(rollback_dir, ignore_errors=True)

    return {
        "restored_from": str(backup_path),
        "backup_name": backup_path.name,
        "server_dir": str(server_root),
        "restored_entries": len(moved_from_staging),
        "rolled_back_entries": len(moved_to_rollback),
        "restored_at": datetime.now(timezone.utc).isoformat(),
    }


def delete_backup(
    server_dir: str | Path,
    backup_name: str,
    backup_dir: str | Path | None = None,
) -> bool:
    server_root = _resolve_server_root(server_dir)
    backups_root = _resolve_backup_dir(server_root, backup_dir)
    try:
        validate_safe_filename(backup_name)
        target = resolve_within_root(backups_root, backup_name)
    except (SecurityError, ValueError) as exc:
        raise BackupError(f"Invalid backup name: {exc}") from exc

    if target.suffix.lower() != ".zip":
        raise BackupError(f"Refusing to delete non-zip file: {backup_name}")
    if is_symlink_or_junction(target) or not target.is_file():
        return False
    target.unlink()
    return True


_src_pkg_tail = _ensure_src_pkg(__file__)
sys.modules["backup_manager"] = sys.modules[__name__]
sys.modules["src.backup_manager"] = sys.modules[__name__]
setattr(_src_pkg_tail, "backup_manager", sys.modules[__name__])
