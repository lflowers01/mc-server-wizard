"""Security primitives for path containment, identifier/filename validation, and safe ZIP extraction."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import math
import os
import re
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Iterable

__all__ = [
    "SecurityError",
    "PathTraversalError",
    "ZipSlipError",
    "ArchiveLimitError",
    "is_symlink_or_junction",
    "_is_symlink_or_junction",
    "resolve_within_root",
    "validate_safe_identifier",
    "validate_safe_filename",
    "safe_extract_zip",
]

_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~-]{0,127}$")
_SAFE_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        "CLOCK$",
        *(f"COM{i}" for i in range(0, 10)),
        *(f"LPT{i}" for i in range(0, 10)),
    }
)
_SUPERSCRIPT_DIGITS = str.maketrans({"\u00b9": "1", "\u00b2": "2", "\u00b3": "3"})
_DOS_REPARSE_POINT_ATTR = 0x0400
_STREAM_CHUNK_SIZE = 65536


class SecurityError(ValueError):
    """Base error for security policy violations."""


class PathTraversalError(SecurityError):
    """Raised when a path attempts to escape its allowed root directory."""


class ZipSlipError(SecurityError):
    """Raised when an archive member attempts path traversal or symlink abuse."""


class ArchiveLimitError(SecurityError):
    """Raised when an archive exceeds file count, size, or compression ratio limits."""


def _contains_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _is_windows_reserved_name(name: str) -> bool:
    normalized = name.translate(_SUPERSCRIPT_DIGITS).rstrip(" .")
    stem = normalized.split(":", 1)[0].split(".", 1)[0].rstrip(" .").upper()
    return stem in _WINDOWS_RESERVED_NAMES


def _is_symlink_or_junction(path: str | os.PathLike[str]) -> bool:
    target = Path(path)
    if target.is_symlink():
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            return bool(isjunction(target))
        except OSError:
            return False
    return False


def is_symlink_or_junction(path: str | os.PathLike[str]) -> bool:
    """Return True if ``path`` is a symbolic link or Windows NTFS junction."""
    return _is_symlink_or_junction(path)


def _validate_relative_part(raw: str, *, error_cls: type[SecurityError] = PathTraversalError) -> list[str]:
    if not raw or raw.strip() == "":
        raise error_cls("Path component must not be empty")
    if _contains_control_chars(raw):
        raise error_cls("Path component contains null or control characters")
    if raw.startswith(("/", "\\")):
        raise error_cls(f"Absolute or UNC path is not allowed: {raw!r}")
    if ":" in raw:
        raise error_cls(f"Windows drive or alternate data stream prefix is not allowed: {raw!r}")
    win_path = PureWindowsPath(raw)
    posix_path = PurePosixPath(raw)
    if win_path.drive or win_path.root or win_path.is_absolute() or posix_path.is_absolute():
        raise error_cls(f"Absolute path is not allowed: {raw!r}")
    normalized = raw.replace("\\", "/")
    segments = [seg for seg in normalized.split("/") if seg != ""]
    if not segments:
        raise error_cls("Path component resolves to empty segments")
    for seg in segments:
        if seg in {".", ".."}:
            raise error_cls(f"Path component must not contain '.' or '..' segments: {raw!r}")
        if seg.endswith((".", " ")):
            raise error_cls(f"Path component segment must not end with a dot or space: {raw!r}")
        if _is_windows_reserved_name(seg):
            raise error_cls(f"Path component uses a Windows reserved device name: {raw!r}")
    return segments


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


def resolve_within_root(base_dir: str | os.PathLike[str], *parts: str | os.PathLike[str]) -> Path:
    """Resolve relative path parts strictly within ``base_dir``.

    Rejects empty components, null/control characters, Windows drive or UNC
    prefixes, absolute paths, and ``..`` traversals escaping ``base_dir.resolve()``.
    """
    try:
        base_raw = os.fspath(base_dir)
    except TypeError as exc:
        raise PathTraversalError("base_dir must be a string or PathLike") from exc
    if not isinstance(base_raw, str) or not base_raw.strip() or _contains_control_chars(base_raw):
        raise PathTraversalError("base_dir must be a valid non-empty path without control characters")
    if _has_invalid_path_colon(base_raw):
        raise PathTraversalError(f"base_dir must not contain alternate data stream or drive-relative colons: {base_raw!r}")

    if not parts:
        raise PathTraversalError("At least one relative path component is required")

    raw_base_segs = [s for s in base_raw.replace("\\", "/").split("/") if s and s not in {".", "..", "?"}]
    win_base = PureWindowsPath(base_raw)
    for seg in (*raw_base_segs, *(s for s in win_base.parts if s != win_base.anchor and s not in {".", ".."})):
        if len(seg) == 2 and seg[0].isascii() and seg[0].isalpha() and seg[1] == ":":
            continue
        if _is_windows_reserved_name(seg):
            raise PathTraversalError(
                f"base_dir contains a Windows reserved device name: {_safe_err_repr(base_raw)}"
            )

    root = Path(base_raw).resolve(strict=False)
    raw_root_segs = [s for s in str(root).replace("\\", "/").split("/") if s and s not in {".", "..", "?"}]
    for seg in (*raw_root_segs, *(s for s in root.parts if s != root.anchor and s not in {".", ".."})):
        if len(seg) == 2 and seg[0].isascii() and seg[0].isalpha() and seg[1] == ":":
            continue
        if _is_windows_reserved_name(seg):
            raise PathTraversalError(
                f"base_dir resolves through a Windows reserved device name: {_safe_err_repr(str(root))}"
            )
    collected_segments: list[str] = []
    for part in parts:
        try:
            raw = os.fspath(part)
        except TypeError as exc:
            raise PathTraversalError("Path component must be a string or PathLike") from exc
        if not isinstance(raw, str):
            raise PathTraversalError("Path component must be a str")
        collected_segments.extend(_validate_relative_part(raw, error_cls=PathTraversalError))

    current = root
    for seg in collected_segments:
        current = current / seg
        if os.path.lexists(current) and _is_symlink_or_junction(current):
            raise PathTraversalError(f"Pre-existing symlink or junction in path: {current}")

    candidate = current.resolve(strict=False)
    if not candidate.is_relative_to(root):
        raise PathTraversalError(f"Resolved path escapes base directory: {candidate}")
    return candidate


def _safe_err_repr(value: object, limit: int = 160) -> str:
    try:
        rendered = repr(value)
    except ValueError:
        return f"<{type(value).__name__}>"
    return rendered if len(rendered) <= limit else f"{rendered[:limit - 3]}..."


def validate_safe_identifier(value: str, field_name: str = "identifier") -> str:
    """Validate a safe identifier (e.g. level-name, server name, plugin id)."""
    if not isinstance(value, str):
        raise SecurityError(f"{field_name} must be a string")
    if not value or _contains_control_chars(value):
        raise SecurityError(f"{field_name} must be non-empty and contain no control characters")
    if value in {".", ".."} or ".." in value:
        raise SecurityError(f"{field_name} must not contain '..' traversal segments")
    if any(ch in value for ch in ("/", "\\", ":")):
        raise SecurityError(f"{field_name} must not contain path separators or colons")
    if value.endswith((".", " ")):
        raise SecurityError(f"{field_name} must not end with a dot or space")
    if not _SAFE_IDENTIFIER_RE.fullmatch(value):
        raise SecurityError(
            f"{field_name} contains disallowed characters or exceeds 64 chars: {_safe_err_repr(value)}"
        )
    if _is_windows_reserved_name(value):
        raise SecurityError(f"{field_name} uses a Windows reserved device name: {_safe_err_repr(value)}")
    return value


def validate_safe_filename(
    filename: str,
    allowed_extensions: Iterable[str] | None = None,
) -> str:
    """Validate a single filename against a strict allowlist and Windows reserved names."""
    if not isinstance(filename, str):
        raise SecurityError("filename must be a string")
    if not filename or _contains_control_chars(filename):
        raise SecurityError("filename must be non-empty and contain no control characters")
    if filename in {".", ".."}:
        raise SecurityError(f"filename must not be '.' or '..': {_safe_err_repr(filename)}")
    if any(ch in filename for ch in ("/", "\\", ":")):
        raise SecurityError(f"filename must not contain path separators or colons: {_safe_err_repr(filename)}")
    if filename.endswith((".", " ")):
        raise SecurityError(f"filename must not end with a dot or space: {_safe_err_repr(filename)}")
    if not _SAFE_FILENAME_RE.fullmatch(filename):
        raise SecurityError(f"filename does not match allowlist: {_safe_err_repr(filename)}")
    if _is_windows_reserved_name(filename):
        raise SecurityError(f"filename uses a Windows reserved device name: {_safe_err_repr(filename)}")

    if allowed_extensions is not None:
        norm_exts: list[str] = []
        for ext in allowed_extensions:
            if not isinstance(ext, str) or not ext.strip():
                raise SecurityError("allowed_extensions entries must be non-empty strings")
            cleaned = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
            norm_exts.append(cleaned)
        if not norm_exts:
            raise SecurityError("allowed_extensions must not be empty when provided")
        lower_name = filename.lower()
        if not any(lower_name.endswith(ext) for ext in norm_exts):
            raise SecurityError(f"filename {filename!r} does not have an allowed extension ({', '.join(norm_exts)})")

    return filename


def _assert_no_symlink_components(root: Path, target: Path) -> None:
    rel = target.relative_to(root)
    current = root
    if os.path.lexists(current) and _is_symlink_or_junction(current):
        raise ZipSlipError(f"Destination root is a symlink or junction: {current}")
    for part in rel.parts:
        current = current / part
        if os.path.lexists(current) and _is_symlink_or_junction(current):
            raise ZipSlipError(f"Pre-existing symlink or junction in extraction path: {current}")


def _check_zip_member_type(info: zipfile.ZipInfo) -> None:
    posix_mode = info.external_attr >> 16
    if posix_mode:
        file_type = stat.S_IFMT(posix_mode)
        if file_type == stat.S_IFLNK:
            raise ZipSlipError(f"Archive member is a POSIX symlink: {info.filename!r}")
        if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise ZipSlipError(f"Archive member is a special file (mode {oct(posix_mode)}): {info.filename!r}")

    dos_attr = info.external_attr & 0xFFFF
    if dos_attr & _DOS_REPARSE_POINT_ATTR:
        raise ZipSlipError(f"Archive member is a Windows symlink/reparse point: {info.filename!r}")


def safe_extract_zip(
    zip_path: str | os.PathLike[str],
    dest_dir: str | os.PathLike[str],
    *,
    max_files: int = 10000,
    max_total_bytes: int = 536870912,
    max_single_file_bytes: int = 268435456,
    max_ratio: float = 100.0,
) -> list[Path]:
    """Safely extract a ZIP archive into ``dest_dir`` with Zip Slip and zip-bomb defenses."""
    if isinstance(max_files, bool) or not isinstance(max_files, int) or max_files < 1:
        raise ArchiveLimitError("max_files must be a positive integer")
    if isinstance(max_total_bytes, bool) or not isinstance(max_total_bytes, int) or max_total_bytes < 0:
        raise ArchiveLimitError("max_total_bytes must be a non-negative integer")
    if isinstance(max_single_file_bytes, bool) or not isinstance(max_single_file_bytes, int) or max_single_file_bytes < 0:
        raise ArchiveLimitError("max_single_file_bytes must be a non-negative integer")
    if (
        isinstance(max_ratio, bool)
        or not isinstance(max_ratio, (int, float))
        or not math.isfinite(max_ratio)
        or max_ratio <= 0
    ):
        raise ArchiveLimitError("max_ratio must be a finite positive number")

    try:
        dest_raw = os.fspath(dest_dir)
    except TypeError as exc:
        raise ZipSlipError("dest_dir must be a string or PathLike") from exc
    if not isinstance(dest_raw, str) or not dest_raw.strip() or _contains_control_chars(dest_raw):
        raise ZipSlipError("dest_dir must be a valid non-empty path without control characters")
    if _has_invalid_path_colon(dest_raw):
        raise ZipSlipError(f"dest_dir must not contain alternate data stream or drive-relative colons: {dest_raw!r}")
    dest_path = Path(dest_raw)
    abs_dest = Path(os.path.abspath(dest_raw))
    for ancestor in (dest_path, *dest_path.parents, abs_dest, *abs_dest.parents):
        if os.path.lexists(ancestor) and _is_symlink_or_junction(ancestor):
            raise ZipSlipError(f"Destination directory or ancestor is a symlink or junction: {ancestor}")
    dest_path.mkdir(parents=True, exist_ok=True)
    root = dest_path.resolve(strict=True)

    try:
        zf_ctx = zipfile.ZipFile(zip_path, "r")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError) as exc:
        raise SecurityError(f"Invalid or unreadable ZIP archive: {exc}") from exc

    with zf_ctx as zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise ArchiveLimitError(f"Archive contains {len(infos)} entries, exceeding max_files={max_files}")

        plan: list[tuple[zipfile.ZipInfo, Path, bool]] = []
        declared_total = 0

        for info in infos:
            raw_name = info.filename
            _check_zip_member_type(info)
            segments = _validate_relative_part(raw_name, error_cls=ZipSlipError)

            try:
                target = resolve_within_root(root, *segments)
            except PathTraversalError as exc:
                raise ZipSlipError(str(exc)) from exc

            _assert_no_symlink_components(root, target)

            is_dir = info.is_dir() or raw_name.endswith(("/", "\\"))
            if not is_dir:
                if info.file_size < 0 or info.compress_size < 0:
                    raise ArchiveLimitError(f"Archive member has negative size: {raw_name!r}")
                if info.file_size > max_single_file_bytes:
                    raise ArchiveLimitError(
                        f"Archive member {raw_name!r} declared size {info.file_size} exceeds limit {max_single_file_bytes}"
                    )
                declared_total += info.file_size
                if declared_total > max_total_bytes:
                    raise ArchiveLimitError(
                        f"Archive declared total size {declared_total} exceeds limit {max_total_bytes}"
                    )
                if info.compress_size == 0 and info.file_size > 0:
                    raise ArchiveLimitError(f"Archive member {raw_name!r} has zero compressed size with non-zero payload")
                if info.compress_size > 0 and (info.file_size / info.compress_size) > max_ratio:
                    raise ArchiveLimitError(
                        f"Archive member {raw_name!r} compression ratio exceeds max_ratio={max_ratio}"
                    )

            plan.append((info, target, is_dir))

        extracted: list[Path] = []
        actual_total_bytes = 0

        for info, target, is_dir in plan:
            _assert_no_symlink_components(root, target)
            if is_dir:
                target.mkdir(parents=True, exist_ok=True)
                continue

            target.parent.mkdir(parents=True, exist_ok=True)
            _assert_no_symlink_components(root, target)

            written_for_file = 0
            try:
                with zf.open(info, "r") as src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(_STREAM_CHUNK_SIZE)
                        if not chunk:
                            break
                        written_for_file += len(chunk)
                        actual_total_bytes += len(chunk)
                        if written_for_file > info.file_size:
                            raise ArchiveLimitError(
                                f"Archive member {info.filename!r} expanded beyond declared size {info.file_size}"
                            )
                        if written_for_file > max_single_file_bytes:
                            raise ArchiveLimitError(
                                f"Archive member {info.filename!r} exceeded max_single_file_bytes={max_single_file_bytes}"
                            )
                        if actual_total_bytes > max_total_bytes:
                            raise ArchiveLimitError(
                                f"Archive extraction exceeded max_total_bytes={max_total_bytes}"
                            )
                        if info.compress_size > 0 and (written_for_file / info.compress_size) > max_ratio:
                            raise ArchiveLimitError(
                                f"Archive member {info.filename!r} streamed ratio exceeded max_ratio={max_ratio}"
                            )
                        dst.write(chunk)
            except Exception:
                if target.exists() and not _is_symlink_or_junction(target):
                    try:
                        target.unlink()
                    except OSError:
                        pass
                raise

            extracted.append(target)

    return extracted


def _ensure_src_pkg(mod_file: str) -> object:
    pkg = sys.modules.get("src")
    if pkg is None:
        src_dir = str(Path(mod_file).resolve().parent)
        spec = importlib.machinery.ModuleSpec("src", None, is_package=True)
        spec.submodule_search_locations = [src_dir]
        pkg = importlib.util.module_from_spec(spec)
        sys.modules["src"] = pkg
    return pkg


_src_pkg = _ensure_src_pkg(__file__)
sys.modules["security"] = sys.modules[__name__]
sys.modules["src.security"] = sys.modules[__name__]
setattr(_src_pkg, "security", sys.modules[__name__])
