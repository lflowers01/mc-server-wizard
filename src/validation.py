"""Input validation, JVM command construction, and atomic config writers for mc-server-wizard."""

from __future__ import annotations

import ipaddress
import os
import re
import sys
import tempfile
from pathlib import Path, PureWindowsPath
from typing import Any, Collection, Iterable, Mapping, Sequence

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
        SecurityError,
        _ensure_src_pkg,
        _is_windows_reserved_name,
        resolve_within_root,
        validate_safe_identifier,
    )
except ImportError:  # pragma: no cover - direct src-on-sys.path import
    from security import (
        SecurityError,
        _ensure_src_pkg,
        _is_windows_reserved_name,
        resolve_within_root,
        validate_safe_identifier,
    )

__all__ = [
    "ValidationError",
    "ensure_strict_int",
    "validate_mc_version",
    "validate_jar_type",
    "parse_java_major",
    "required_java_major",
    "validate_jvm_config",
    "build_jvm_command",
    "validate_port",
    "validate_eula_acceptance",
    "write_eula_atomic",
    "parse_server_properties",
    "validate_server_properties",
    "write_server_properties_atomic",
]

_MC_VERSION_RE = re.compile(r"^(?:(1)\.(0|[1-9][0-9]?)|(2[6-9]|[3-9][0-9])\.([1-9][0-9]?))(?:\.(0|[1-9][0-9]?))?$")
_JAVA_QUOTED_VERSION_RE = re.compile(r'version\s+"([^"]+)"')
_JAVA_VERSION_RE = re.compile(r"^([0-9]+)(?:\.([0-9]+))?(?:\.([0-9]+))?(?:[_+\-.][A-Za-z0-9._+-]+)?$")
_HEAP_RE = re.compile(r"^([0-9]+)([GMgm][Bb]?)$")
_PROP_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_INT_STR_RE = re.compile(r"^-?[0-9]+$")
_LINE_SPLIT_RE = re.compile(r"\r\n|\n|\r")
_DISALLOWED_LINE_SEPS = ("\u2028", "\u2029", "\x85", "\v", "\f")
_SHELL_META_RE = re.compile(r"[;&|`$><\r\n\x00*?~{}()\[\]!#'\"\\]")
_PATH_SHELL_META_RE = re.compile(r"[;&|`$><\r\n\x00*?~{}()\[\]!#'\"]")
_KNOWN_MINECRAFT_KEYS = frozenset(
    {
        "server-port",
        "rcon.port",
        "query.port",
        "enable-rcon",
        "enable-query",
        "rcon.password",
        "gamemode",
        "difficulty",
        "view-distance",
        "simulation-distance",
        "max-players",
        "server-ip",
        "motd",
        "level-name",
        "online-mode",
    }
)

_CANONICAL_JAR_TYPES: dict[str, str] = {
    "vanilla": "Vanilla",
    "craftbukkit": "CraftBukkit",
    "spigot": "Spigot",
    "paper": "Paper",
    "purpur": "Purpur",
    "pufferfish": "Pufferfish",
}
_FORBIDDEN_JVM_FLAG_PREFIXES = (
    "-javaagent",
    "-agentlib",
    "-agentpath",
    "-xx:onoutofmemoryerror",
    "-xx:onerror",
    "-xrun",
)
_NUMERIC_KNOWN_KEYS = frozenset(
    {
        "server-port",
        "rcon.port",
        "query.port",
        "view-distance",
        "simulation-distance",
        "max-players",
    }
)
_VALID_GAMEMODES = frozenset({"survival", "creative", "adventure", "spectator"})
_VALID_DIFFICULTIES = frozenset({"peaceful", "easy", "normal", "hard"})
_DEFAULT_FORBIDDEN_PORTS = frozenset({4321})


class ValidationError(ValueError):
    """Raised when configuration or user input fails validation."""


def _safe_int_repr(value: int) -> str:
    try:
        rendered = str(value)
    except ValueError:
        return f"<int with {value.bit_length()} bits>"
    return rendered if len(rendered) <= 64 else f"{rendered[:32]}...<{value.bit_length()} bits>"


def _truncate_err(message: str, limit: int = 256) -> str:
    return message if len(message) <= limit else f"{message[:limit - 3]}..."


def _safe_repr(value: Any) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return _safe_int_repr(value)
    try:
        rendered = repr(value)
    except ValueError:
        return f"<{type(value).__name__}>"
    return rendered if len(rendered) <= 256 else f"{rendered[:253]}..."


def ensure_strict_int(
    value: Any,
    field_name: str = "value",
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    """Validate that ``value`` is a strict ``int`` (never ``bool``) within optional bounds."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field_name} must be an integer, got {type(value).__name__}")
    if min_value is not None:
        if isinstance(min_value, bool) or not isinstance(min_value, int):
            raise ValidationError(f"{field_name} min_value must be an integer, got {type(min_value).__name__}")
        if value < min_value:
            raise ValidationError(
                f"{field_name} must be >= {_safe_int_repr(min_value)}, got {_safe_int_repr(value)}"
            )
    if max_value is not None:
        if isinstance(max_value, bool) or not isinstance(max_value, int):
            raise ValidationError(f"{field_name} max_value must be an integer, got {type(max_value).__name__}")
        if value > max_value:
            raise ValidationError(
                f"{field_name} must be <= {_safe_int_repr(max_value)}, got {_safe_int_repr(value)}"
            )
    return value


def _parse_mc_version_tuple(version: str) -> tuple[int, int, int]:
    if not isinstance(version, str):
        raise ValidationError("Minecraft version must be a string")
    match = _MC_VERSION_RE.fullmatch(version)
    if not match:
        raise ValidationError(f"Invalid Minecraft version: {_safe_repr(version)}")
    if match.group(1) is not None:
        major, minor = int(match.group(1)), int(match.group(2))
    else:
        major, minor = int(match.group(3)), int(match.group(4))
    patch = int(match.group(5)) if match.group(5) is not None else 0
    return (major, minor, patch)


def validate_mc_version(version: str) -> str:
    """Validate a Minecraft release version string such as ``1.21.11`` or ``26.1.2``."""
    _parse_mc_version_tuple(version)
    return version


def validate_jar_type(jar_type: str, mc_version: str | None = None) -> str:
    """Validate server JAR type and optional Minecraft version compatibility."""
    if not isinstance(jar_type, str) or not jar_type.strip():
        raise ValidationError("jar_type must be a non-empty string")
    canonical = _CANONICAL_JAR_TYPES.get(jar_type.strip().lower())
    if canonical is None:
        allowed = ", ".join(_CANONICAL_JAR_TYPES.values())
        raise ValidationError(f"Unsupported jar_type {_safe_repr(jar_type)}; expected one of: {allowed}")
    if mc_version is not None:
        ver = _parse_mc_version_tuple(mc_version)
        if canonical == "Pufferfish" and (ver < (1, 17, 0) or ver > (1, 21, 11)):
            raise ValidationError(f"Pufferfish requires Minecraft 1.17 through 1.21.11, got {mc_version}")
        if canonical == "Purpur" and ver < (1, 14, 0):
            raise ValidationError(f"Purpur requires Minecraft >= 1.14, got {mc_version}")
    return canonical


def parse_java_major(version_str: str) -> int:
    """Parse the major Java version from strings like ``1.8.0_392``, ``17.0.9``, or ``21.0.2+13``."""
    if not isinstance(version_str, str) or not version_str.strip():
        raise ValidationError("Java version string must be non-empty")
    quoted = _JAVA_QUOTED_VERSION_RE.search(version_str)
    token = quoted.group(1).strip() if quoted else version_str.strip()
    match = _JAVA_VERSION_RE.fullmatch(token)
    if not match:
        raise ValidationError(f"Unable to parse Java version: {_safe_repr(version_str)}")
    try:
        first = int(match.group(1))
        second = int(match.group(2)) if match.group(2) is not None else None
        if match.group(3) is not None:
            int(match.group(3))
    except ValueError as exc:
        raise ValidationError(f"Java version component exceeds integer limit: {_safe_repr(version_str)}") from exc
    if first == 1:
        if second is None or second < 1:
            raise ValidationError(f"Invalid legacy Java version: {_safe_repr(version_str)}")
        return second
    if first < 2:
        raise ValidationError(f"Invalid Java major version: {_safe_repr(version_str)}")
    return first


def required_java_major(mc_version: str) -> int:
    """Return the minimum required Java major version for a Minecraft release."""
    ver = _parse_mc_version_tuple(mc_version)
    if ver >= (26, 1, 0):
        return 25
    if ver >= (1, 20, 5):
        return 21
    if ver >= (1, 18, 0):
        return 17
    if ver >= (1, 17, 0):
        return 16
    return 8


def _parse_heap_spec(value: str | int, field_name: str) -> tuple[int, str]:
    if isinstance(value, bool):
        raise ValidationError(f"{field_name} must not be a bool")
    if isinstance(value, int):
        if 512 <= value <= 65536:
            return value, f"{value}M"
        if 1 <= value <= 64:
            return value * 1024, f"{value}G"
        raise ValidationError(f"{field_name} integer must be 1..64 (GB) or 512..65536 (MB), got {_safe_int_repr(value)}")
    if not isinstance(value, str):
        raise ValidationError(f"{field_name} must be a string or integer")
    cleaned = value.strip()
    match = _HEAP_RE.fullmatch(cleaned)
    if not match:
        raise ValidationError(f"Invalid {field_name} heap specification: {_safe_repr(value)}")
    try:
        amount = int(match.group(1))
    except ValueError as exc:
        raise ValidationError(f"Invalid {field_name} heap specification: {_safe_repr(value)}") from exc
    unit = match.group(2)[0].upper()
    if unit == "G":
        if not (1 <= amount <= 64):
            raise ValidationError(f"{field_name} in GB must be between 1 and 64, got {_safe_int_repr(amount)}G")
        return amount * 1024, f"{amount}G"
    if not (512 <= amount <= 65536):
        raise ValidationError(f"{field_name} in MB must be between 512 and 65536, got {_safe_int_repr(amount)}M")
    return amount, f"{amount}M"


def _validate_jvm_extra_arg(arg: Any) -> str:
    if not isinstance(arg, str) or not arg:
        raise ValidationError("Each JVM extra argument must be a non-empty string")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in arg):
        raise ValidationError(f"JVM argument must not contain whitespace or control characters: {_safe_repr(arg)}")
    if _SHELL_META_RE.search(arg):
        raise ValidationError(f"JVM argument contains forbidden shell metacharacters: {_safe_repr(arg)}")
    if not arg.startswith("-"):
        raise ValidationError(f"JVM extra argument must start with '-': {_safe_repr(arg)}")
    lower = arg.lower()
    if any(lower.startswith(prefix) for prefix in _FORBIDDEN_JVM_FLAG_PREFIXES):
        raise ValidationError(f"Forbidden JVM flag: {_safe_repr(arg)}")
    return arg


def validate_jvm_config(
    xms: str | int,
    xmx: str | int,
    extra_args: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Validate JVM heap bounds (1..64 GB or 512..65536 MB, xms <= xmx) and extra flags."""
    xms_mb, xms_norm = _parse_heap_spec(xms, "xms")
    xmx_mb, xmx_norm = _parse_heap_spec(xmx, "xmx")
    if xms_mb > xmx_mb:
        raise ValidationError(f"xms ({xms_norm}) must not exceed xmx ({xmx_norm})")

    validated_extra: list[str] = []
    if extra_args is not None:
        if isinstance(extra_args, (str, bytes, bytearray, memoryview)) or not isinstance(extra_args, Sequence):
            raise ValidationError("extra_args must be a sequence of flag strings")
        validated_extra = [_validate_jvm_extra_arg(arg) for arg in extra_args]

    return {
        "xms": xms_norm,
        "xmx": xmx_norm,
        "xms_mb": xms_mb,
        "xmx_mb": xmx_mb,
        "extra_args": validated_extra,
    }


def build_jvm_command(
    jar_path: str | os.PathLike[str],
    xms: str | int = "1G",
    xmx: str | int = "2G",
    *,
    java_executable: str = "java",
    extra_args: Sequence[str] | None = None,
    nogui: bool = True,
) -> list[str]:
    """Build a safe ``subprocess`` argv list for launching a Minecraft server JAR."""
    if not isinstance(java_executable, str) or not java_executable.strip():
        raise ValidationError("java_executable must be a non-empty string")
    if _PATH_SHELL_META_RE.search(java_executable) or any(ord(c) < 0x20 or ord(c) == 0x7F for c in java_executable):
        raise ValidationError(f"java_executable contains forbidden characters: {_safe_repr(java_executable)}")
    if _has_invalid_path_colon(java_executable):
        raise ValidationError(
            f"java_executable must not contain alternate data stream or drive-relative colons: {_safe_repr(java_executable)}"
        )
    raw_java_segs = [
        s for s in java_executable.strip().replace("\\", "/").split("/") if s and s not in {".", "..", "?"}
    ]
    win_java = PureWindowsPath(java_executable.strip())
    for seg in (*raw_java_segs, *(s for s in win_java.parts if s != win_java.anchor and s not in {".", ".."})):
        if len(seg) == 2 and seg[0].isascii() and seg[0].isalpha() and seg[1] == ":":
            continue
        if seg.endswith((".", " ")) or _is_windows_reserved_name(seg):
            raise ValidationError(
                f"java_executable uses a reserved or invalid Windows path segment: {_safe_repr(java_executable)}"
            )

    try:
        jar_str = os.fspath(jar_path)
    except TypeError as exc:
        raise ValidationError("jar_path must be a string or PathLike") from exc
    if not isinstance(jar_str, str) or not jar_str.strip():
        raise ValidationError("jar_path must be a non-empty path")
    if _PATH_SHELL_META_RE.search(jar_str) or any(ord(c) < 0x20 or ord(c) == 0x7F for c in jar_str):
        raise ValidationError(f"jar_path contains forbidden characters: {_safe_repr(jar_str)}")
    if _has_invalid_path_colon(jar_str):
        raise ValidationError(
            f"jar_path must not contain alternate data stream or drive-relative colons: {_safe_repr(jar_str)}"
        )
    raw_jar_segs = [s for s in jar_str.strip().replace("\\", "/").split("/") if s and s not in {".", "..", "?"}]
    win_jar = PureWindowsPath(jar_str.strip())
    for seg in (*raw_jar_segs, *(s for s in win_jar.parts if s != win_jar.anchor and s not in {".", ".."})):
        if len(seg) == 2 and seg[0].isascii() and seg[0].isalpha() and seg[1] == ":":
            continue
        if seg.endswith((".", " ")) or _is_windows_reserved_name(seg):
            raise ValidationError(
                f"jar_path uses a reserved or invalid Windows path segment: {_safe_repr(jar_str)}"
            )
    if not jar_str.lower().endswith(".jar"):
        raise ValidationError(f"jar_path must end with '.jar': {_safe_repr(jar_str)}")

    cfg = validate_jvm_config(xms, xmx, extra_args=extra_args)
    cmd = [java_executable, f"-Xms{cfg['xms']}", f"-Xmx{cfg['xmx']}", *cfg["extra_args"], "-jar", jar_str]
    if nogui:
        cmd.append("nogui")
    return cmd


def _normalize_forbidden_ports(forbidden_ports: Any) -> frozenset[int]:
    if forbidden_ports is _DEFAULT_FORBIDDEN_PORTS:
        return _DEFAULT_FORBIDDEN_PORTS
    if isinstance(forbidden_ports, (str, bytes, bytearray, memoryview)) or not isinstance(forbidden_ports, Iterable):
        raise ValidationError("forbidden_ports must be an iterable of integer ports")
    validated_items = {
        ensure_strict_int(item, "forbidden_ports[]", min_value=1, max_value=65535)
        for item in forbidden_ports
    }
    return frozenset(validated_items) | _DEFAULT_FORBIDDEN_PORTS


def validate_port(
    port: Any,
    *,
    allow_privileged: bool = False,
    forbidden_ports: Iterable[int] = _DEFAULT_FORBIDDEN_PORTS,
) -> int:
    """Validate a TCP/UDP port number (1024..65535 unless ``allow_privileged``)."""
    min_port = 1 if allow_privileged else 1024
    validated = ensure_strict_int(port, "port", min_value=min_port, max_value=65535)
    effective = _normalize_forbidden_ports(forbidden_ports)
    if validated in effective:
        raise ValidationError(f"Port {validated} is forbidden")
    return validated


def validate_eula_acceptance(accepted: Any) -> bool:
    """Require explicit boolean ``True`` acceptance of the Minecraft EULA."""
    if accepted is not True:
        raise ValidationError("Minecraft EULA must be explicitly accepted with accepted=True")
    return True


def _has_forbidden_prop_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in ("\u2028", "\u2029") for ch in value)


def _is_symlink_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            return bool(isjunction(path))
        except OSError:
            return False
    return False


def _assert_not_symlink_or_junction(path: Path, label: str = "path") -> None:
    if _is_symlink_or_junction(path):
        raise ValidationError(f"Refusing to write through symlink or junction ({label}): {_safe_repr(str(path))}")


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


def _check_unresolved_server_target(server_dir: str | os.PathLike[str], filename: str) -> None:
    try:
        raw_dir = os.fspath(server_dir)
    except TypeError as exc:
        raise ValidationError("server_dir must be a string or PathLike") from exc
    if not isinstance(raw_dir, str) or not raw_dir.strip() or _has_forbidden_prop_chars(raw_dir):
        raise ValidationError("server_dir must be a non-empty path without control characters")
    if _has_invalid_path_colon(raw_dir):
        raise ValidationError(
            f"server_dir must not contain alternate data stream or drive-relative colons: {_safe_repr(raw_dir)}"
        )
    unresolved_dir = Path(raw_dir)
    abs_dir = Path(os.path.abspath(raw_dir))
    for ancestor in (unresolved_dir, *unresolved_dir.parents, abs_dir, *abs_dir.parents):
        _assert_not_symlink_or_junction(ancestor, "server_dir")
    _assert_not_symlink_or_junction(unresolved_dir / filename, filename)
    _assert_not_symlink_or_junction(abs_dir / filename, filename)


def _atomic_write_text(target_path: Path, content: str) -> Path:
    for ancestor in (target_path.parent, *target_path.parent.parents):
        _assert_not_symlink_or_junction(ancestor, "parent directory")
    _assert_not_symlink_or_junction(target_path, "target file")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=target_path.parent,
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target_path)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return target_path


def write_eula_atomic(server_dir: str | os.PathLike[str], accepted: bool) -> Path:
    """Atomically write ``eula.txt`` inside ``server_dir`` after verifying explicit acceptance."""
    validate_eula_acceptance(accepted)
    _check_unresolved_server_target(server_dir, "eula.txt")
    try:
        eula_path = resolve_within_root(server_dir, "eula.txt")
    except SecurityError as exc:
        raise ValidationError(_truncate_err(str(exc))) from exc
    content = (
        "# By changing the setting below to TRUE you are indicating your agreement to our EULA "
        "(https://aka.ms/MinecraftEULA).\n"
        "eula=true\n"
    )
    return _atomic_write_text(eula_path, content)


def parse_server_properties(text: str) -> dict[str, str]:
    """Parse ``server.properties`` text into a key-value dict, rejecting control chars and duplicate keys."""
    if not isinstance(text, str):
        raise ValidationError("server.properties content must be a string")
    if "\x00" in text:
        raise ValidationError("server.properties must not contain NUL bytes")
    if any(sep in text for sep in _DISALLOWED_LINE_SEPS):
        raise ValidationError("server.properties must not contain Unicode line separators or vertical/form feed characters")
    parsed: dict[str, str] = {}
    seen_lower: dict[str, str] = {}
    for lineno, raw_line in enumerate(_LINE_SPLIT_RE.split(text), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(("#", "!")):
            continue
        if "=" not in raw_line:
            raise ValidationError(f"Malformed server.properties line {lineno}: missing '='")
        key, value = raw_line.split("=", 1)
        key = key.strip()
        if not key or not _PROP_KEY_RE.fullmatch(key):
            raise ValidationError(f"Invalid property key at line {lineno}: {_safe_repr(key)}")
        if _has_forbidden_prop_chars(key) or _has_forbidden_prop_chars(value):
            raise ValidationError(f"Property at line {lineno} contains forbidden control characters")
        if value.endswith("\\"):
            raise ValidationError(f"Property at line {lineno} must not end with a trailing backslash")
        lower_key = key.lower()
        if lower_key in seen_lower:
            raise ValidationError(
                f"Duplicate property key at line {lineno}: {_safe_repr(key)} conflicts with {_safe_repr(seen_lower[lower_key])}"
            )
        if lower_key in _NUMERIC_KNOWN_KEYS:
            val_stripped = value.strip()
            if not _INT_STR_RE.fullmatch(val_stripped) or len(val_stripped.lstrip("-")) > 18:
                raise ValidationError(
                    f"Numeric property {_safe_repr(key)} at line {lineno} must be an ASCII integer, got {_safe_repr(value)}"
                )
        seen_lower[lower_key] = key
        parsed[key] = value
    return parsed


def _parse_bool_prop(raw: Any, key: str) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
    raise ValidationError(f"{key} must be a boolean ('true' or 'false'), got {_safe_repr(raw)}")


def _parse_int_prop(raw: Any, key: str, min_value: int, max_value: int) -> int:
    if isinstance(raw, bool):
        raise ValidationError(f"{key} must be an integer, got bool")
    if isinstance(raw, int):
        return ensure_strict_int(raw, key, min_value=min_value, max_value=max_value)
    if isinstance(raw, str) and _INT_STR_RE.fullmatch(raw.strip()):
        try:
            parsed_int = int(raw.strip())
        except ValueError as exc:
            raise ValidationError(f"{key} integer value exceeds maximum digit length") from exc
        return ensure_strict_int(parsed_int, key, min_value=min_value, max_value=max_value)
    raise ValidationError(f"{key} must be an integer, got {_safe_repr(raw)}")


def validate_server_properties(
    props: Mapping[str, Any],
    *,
    forbidden_ports: Iterable[int] = _DEFAULT_FORBIDDEN_PORTS,
    allow_privileged_ports: bool = False,
) -> dict[str, str]:
    """Validate and normalize ``server.properties`` entries."""
    if not isinstance(props, Mapping):
        raise ValidationError("props must be a mapping")
    effective_forbidden = _normalize_forbidden_ports(forbidden_ports)

    normalized: dict[str, str] = {}
    canonical_raw: dict[str, Any] = {}
    seen_keys_lower: dict[str, str] = {}
    for key, raw_val in props.items():
        if not isinstance(key, str) or not _PROP_KEY_RE.fullmatch(key):
            raise ValidationError(f"Invalid server.properties key: {_safe_repr(key)}")
        lower_key = key.lower()
        if lower_key in seen_keys_lower:
            raise ValidationError(
                f"Duplicate or case-colliding server.properties key: {_safe_repr(key)} conflicts with {_safe_repr(seen_keys_lower[lower_key])}"
            )
        seen_keys_lower[lower_key] = key
        canon_key = lower_key if lower_key in _KNOWN_MINECRAFT_KEYS else key
        if isinstance(raw_val, bool):
            if canon_key in _NUMERIC_KNOWN_KEYS:
                raise ValidationError(f"{canon_key} must be an integer, got bool")
            str_val = "true" if raw_val else "false"
        elif isinstance(raw_val, int):
            try:
                str_val = str(raw_val)
            except ValueError as exc:
                raise ValidationError(f"Integer value for {_safe_repr(canon_key)} exceeds maximum digit length") from exc
        elif isinstance(raw_val, str):
            if _has_forbidden_prop_chars(raw_val):
                raise ValidationError(f"Property {_safe_repr(canon_key)} must not contain control or line-separator characters")
            if raw_val.endswith("\\"):
                raise ValidationError(f"Property {_safe_repr(canon_key)} must not end with a trailing backslash")
            str_val = raw_val
        else:
            raise ValidationError(f"Unsupported value type for {_safe_repr(canon_key)}: {type(raw_val).__name__}")
        normalized[canon_key] = str_val
        canonical_raw[canon_key] = raw_val

    assigned_ports: dict[int, str] = {}
    for port_key in ("server-port", "rcon.port", "query.port"):
        if port_key in canonical_raw:
            port_num = _parse_int_prop(canonical_raw[port_key], port_key, 1 if allow_privileged_ports else 1024, 65535)
            port_num = validate_port(
                port_num,
                allow_privileged=allow_privileged_ports,
                forbidden_ports=effective_forbidden,
            )
            if port_num in assigned_ports:
                raise ValidationError(f"Port collision between {assigned_ports[port_num]} and {port_key} on port {port_num}")
            assigned_ports[port_num] = port_key
            normalized[port_key] = str(port_num)

    rcon_enabled = False
    if "enable-rcon" in canonical_raw:
        rcon_enabled = _parse_bool_prop(canonical_raw["enable-rcon"], "enable-rcon")
        normalized["enable-rcon"] = "true" if rcon_enabled else "false"
    if "enable-query" in canonical_raw:
        normalized["enable-query"] = "true" if _parse_bool_prop(canonical_raw["enable-query"], "enable-query") else "false"
    if "online-mode" in canonical_raw:
        normalized["online-mode"] = "true" if _parse_bool_prop(canonical_raw["online-mode"], "online-mode") else "false"

    if rcon_enabled:
        pw = normalized.get("rcon.password", "")
        if len(pw.strip()) < 8:
            raise ValidationError("rcon.password must be at least 8 non-whitespace characters when enable-rcon is true")

    if "gamemode" in normalized:
        gm = normalized["gamemode"].strip().lower()
        if gm not in _VALID_GAMEMODES:
            raise ValidationError(f"Invalid gamemode: {_safe_repr(normalized['gamemode'])}")
        normalized["gamemode"] = gm

    if "difficulty" in normalized:
        diff = normalized["difficulty"].strip().lower()
        if diff not in _VALID_DIFFICULTIES:
            raise ValidationError(f"Invalid difficulty: {_safe_repr(normalized['difficulty'])}")
        normalized["difficulty"] = diff

    if "view-distance" in canonical_raw:
        normalized["view-distance"] = str(_parse_int_prop(canonical_raw["view-distance"], "view-distance", 2, 32))
    if "simulation-distance" in canonical_raw:
        normalized["simulation-distance"] = str(
            _parse_int_prop(canonical_raw["simulation-distance"], "simulation-distance", 2, 32)
        )
    if "max-players" in canonical_raw:
        normalized["max-players"] = str(_parse_int_prop(canonical_raw["max-players"], "max-players", 1, 100000))

    if "server-ip" in normalized:
        ip_val = normalized["server-ip"].strip()
        if ip_val:
            try:
                ipaddress.ip_address(ip_val)
            except ValueError as exc:
                raise ValidationError(f"Invalid server-ip: {_safe_repr(ip_val)}") from exc
        normalized["server-ip"] = ip_val

    if "motd" in normalized and len(normalized["motd"]) > 512:
        raise ValidationError(f"motd exceeds 512 characters (got {len(normalized['motd'])})")

    if "level-name" in normalized:
        try:
            normalized["level-name"] = validate_safe_identifier(normalized["level-name"], field_name="level-name")
        except SecurityError as exc:
            raise ValidationError(_truncate_err(str(exc))) from exc

    return normalized


def write_server_properties_atomic(
    server_dir: str | os.PathLike[str],
    props: Mapping[str, Any],
    *,
    forbidden_ports: Iterable[int] = _DEFAULT_FORBIDDEN_PORTS,
    allow_privileged_ports: bool = False,
) -> Path:
    """Validate and atomically write ``server.properties`` inside ``server_dir``."""
    validated = validate_server_properties(
        props,
        forbidden_ports=forbidden_ports,
        allow_privileged_ports=allow_privileged_ports,
    )
    _check_unresolved_server_target(server_dir, "server.properties")
    try:
        props_path = resolve_within_root(server_dir, "server.properties")
    except SecurityError as exc:
        raise ValidationError(_truncate_err(str(exc))) from exc
    lines = ["# Minecraft server properties"] + [f"{k}={validated[k]}" for k in sorted(validated)]
    return _atomic_write_text(props_path, "\n".join(lines) + "\n")


_src_pkg_tail = _ensure_src_pkg(__file__)
sys.modules["validation"] = sys.modules[__name__]
sys.modules["src.validation"] = sys.modules[__name__]
setattr(_src_pkg_tail, "validation", sys.modules[__name__])
