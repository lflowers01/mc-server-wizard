"""Hardened file download helpers and server JAR/plugin registries."""

from __future__ import annotations

import hashlib
import hmac
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse

import requests
from colorama import Fore, Style
from tqdm import tqdm

try:
    import src as _src_pkg
except ImportError:
    _src_pkg = sys.modules.get("src")
_sec_mod = sys.modules.get("src.security") or sys.modules.get("security")
if _sec_mod is not None:
    sys.modules["security"] = _sec_mod
    if _src_pkg is not None:
        sys.modules["src.security"] = _sec_mod
        setattr(_src_pkg, "security", _sec_mod)

try:
    from src.security import (
        PathTraversalError,
        SecurityError,
        _ensure_src_pkg,
        _is_windows_reserved_name,
        is_symlink_or_junction,
        resolve_within_root,
    )
except ImportError:
    from security import (
        PathTraversalError,
        SecurityError,
        _ensure_src_pkg,
        _is_windows_reserved_name,
        is_symlink_or_junction,
        resolve_within_root,
    )

_src_pkg = _ensure_src_pkg(__file__)
sys.modules["downloads"] = sys.modules[__name__]
sys.modules["src.downloads"] = sys.modules[__name__]
setattr(_src_pkg, "downloads", sys.modules[__name__])

_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
DEFAULT_MAX_BYTES = 512 * 1024 * 1024
DEFAULT_CHUNK_SIZE = 65536
DEFAULT_TIMEOUT_SECONDS = 15.0


def _contains_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def validate_download_url(url: str) -> str:
    """Validate that ``url`` is an explicit http or https URL with a hostname."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Download URL must be a non-empty string")
    if _contains_control_chars(url):
        raise ValueError("Download URL must not contain control or null characters")
    cleaned = url.strip()
    if any(ch.isspace() for ch in cleaned):
        raise ValueError("Download URL must not contain whitespace")
    try:
        parsed = urlparse(cleaned)
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid download URL or port: {url!r}") from exc
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}; only http and https are allowed")
    if not parsed.netloc or not parsed.hostname:
        raise ValueError(f"Download URL must include a valid hostname: {url!r}")
    if port is not None and not (1 <= port <= 65535):
        raise ValueError(f"Download URL port out of valid range (1-65535): {port}")
    return cleaned


def validate_destination_path(
    filename: str | os.PathLike[str],
    base_dir: str | os.PathLike[str] | None = None,
) -> Path:
    """Validate a download destination path against null bytes, reserved names, and traversal."""
    try:
        raw = os.fspath(filename)
    except TypeError as exc:
        raise ValueError("Destination filename must be a string or PathLike") from exc
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Destination filename must be a non-empty string")
    if _contains_control_chars(raw):
        raise ValueError("Destination path must not contain null or control characters")

    raw_segments = [seg for seg in raw.replace("\\", "/").split("/") if seg]
    if not raw_segments:
        raise ValueError("Destination path must contain a filename")
    for idx, seg in enumerate(raw_segments):
        if ":" in seg:
            is_win_drive = idx == 0 and base_dir is None and len(seg) == 2 and seg[0].isalpha() and seg[1] == ":"
            if not is_win_drive:
                raise ValueError(f"Destination path segment must not contain ':': {seg!r}")
        if _is_windows_reserved_name(seg):
            raise ValueError(f"Destination path uses a reserved Windows device name: {seg!r}")

    if base_dir is not None:
        try:
            base_str = os.fspath(base_dir)
        except TypeError as exc:
            raise PathTraversalError("base_dir must be a string or PathLike") from exc
        if not isinstance(base_str, str) or not base_str.strip() or _contains_control_chars(base_str):
            raise PathTraversalError("base_dir must be a valid non-empty path without control characters")
        raw_base = Path(base_str)
        abs_base = Path(os.path.abspath(base_str))
        for ancestor in (raw_base, *raw_base.parents, abs_base, *abs_base.parents):
            if os.path.lexists(ancestor) and is_symlink_or_junction(ancestor):
                raise PathTraversalError(f"base_dir or ancestor must not be a symlink or junction: {ancestor}")
        dest = resolve_within_root(base_dir, raw)
    else:
        raw_dest = Path(raw)
        abs_dest = Path(os.path.abspath(raw))
        for ancestor in (raw_dest, *raw_dest.parents, abs_dest, *abs_dest.parents):
            if os.path.lexists(ancestor) and is_symlink_or_junction(ancestor):
                raise PathTraversalError(f"Destination path or ancestor must not be a symlink or junction: {ancestor}")
        dest = abs_dest.resolve(strict=False)

    if not dest.name or dest.name in {".", ".."}:
        raise ValueError(f"Invalid destination filename: {filename!r}")
    if ":" in dest.name:
        raise ValueError(f"Destination filename must not contain ':': {dest.name!r}")
    if _is_windows_reserved_name(dest.name):
        raise ValueError(f"Destination filename uses a reserved Windows device name: {dest.name!r}")
    if os.path.lexists(dest) and is_symlink_or_junction(dest):
        raise ValueError(f"Refusing to overwrite symlink or junction destination: {dest}")
    if dest.exists() and dest.is_dir():
        raise ValueError(f"Destination path is a directory: {dest}")
    return dest


def download_file(
    url: str,
    filename: str | os.PathLike[str],
    headers: Mapping[str, str] | None = None,
    *,
    base_dir: str | os.PathLike[str] | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    expected_sha256: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> str:
    """Stream an HTTP(S) download to a sibling ``.part`` file and atomically replace destination."""
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive finite number")

    normalized_sha256: str | None = None
    if expected_sha256 is not None:
        if not isinstance(expected_sha256, str) or not _SHA256_HEX_RE.fullmatch(expected_sha256.strip()):
            raise ValueError("expected_sha256 must be a 64-character hexadecimal SHA-256 digest")
        normalized_sha256 = expected_sha256.strip().lower()

    validated_url = validate_download_url(url)
    dest = validate_destination_path(filename, base_dir=base_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)

    req_headers = dict(headers) if headers is not None else None
    tmp_path: Path | None = None
    tmp_handle = None
    progress_bar = None

    try:
        with requests.get(validated_url, stream=True, timeout=timeout, headers=req_headers) as response:
            response.raise_for_status()

            raw_length = response.headers.get("content-length", "0")
            try:
                total_size_in_bytes = int(raw_length)
            except (TypeError, ValueError):
                total_size_in_bytes = 0
            if total_size_in_bytes < 0:
                total_size_in_bytes = 0
            if total_size_in_bytes > max_bytes:
                raise ValueError(
                    f"Declared content-length ({total_size_in_bytes} bytes) exceeds max_bytes ({max_bytes})"
                )

            tmp_handle = tempfile.NamedTemporaryFile(
                mode="wb",
                dir=str(dest.parent),
                prefix=f".{dest.name}.",
                suffix=".part",
                delete=False,
            )
            tmp_path = Path(tmp_handle.name)

            progress_bar = tqdm(
                total=total_size_in_bytes,
                unit="iB",
                unit_scale=True,
                desc=dest.name,
                ascii=True,
                ncols=75,
                bar_format="{l_bar}{bar}| {n_fmt}/{total_fmt}",
            )

            hasher = hashlib.sha256() if normalized_sha256 is not None else None
            downloaded = 0

            for data in response.iter_content(chunk_size=chunk_size):
                if not data:
                    continue
                downloaded += len(data)
                if downloaded > max_bytes:
                    raise ValueError(
                        f"Download from {validated_url} exceeded max_bytes ceiling ({max_bytes} bytes)"
                    )
                tmp_handle.write(data)
                if hasher is not None:
                    hasher.update(data)
                progress_bar.update(len(data))

            tmp_handle.flush()
            os.fsync(tmp_handle.fileno())
            tmp_handle.close()
            tmp_handle = None

            progress_bar.close()
            progress_bar = None

            if total_size_in_bytes != 0 and downloaded != total_size_in_bytes:
                print(Fore.RED + f"ERROR, something went wrong downloading {validated_url}" + Style.RESET_ALL)
                raise ValueError(
                    f"Incomplete download for {validated_url}: expected {total_size_in_bytes} bytes, got {downloaded}"
                )

            if hasher is not None and normalized_sha256 is not None:
                actual_sha256 = hasher.hexdigest().lower()
                if not hmac.compare_digest(actual_sha256, normalized_sha256):
                    raise ValueError(
                        f"SHA-256 mismatch for {validated_url}: expected {normalized_sha256}, got {actual_sha256}"
                    )

            os.replace(tmp_path, dest)
            tmp_path = None
            return str(dest)
    except Exception:
        if progress_bar is not None:
            progress_bar.close()
        if tmp_handle is not None:
            tmp_handle.close()
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


jars = {
    "1.16": {
        "Vanilla": "https://piston-data.mojang.com/v1/objects/1b557e7b033b583cd9f66746b7a9ab1ec1673ced/server.jar",
        "Spigot": "https://cdn.getbukkit.org/spigot/spigot-1.16.5.jar",
        "CraftBukkit": "https://cdn.getbukkit.org/craftbukkit/craftbukkit-1.16.5.jar",
        "Paper": "https://papermc.io/api/v2/paper/1.16.5/latest/download",
        "Purpur": "https://api.purpurmc.org/v2/purpur/1.16.5/latest/download",
    },
    "1.17": {
        "Vanilla": "https://piston-data.mojang.com/v1/objects/a16d67e5807f57fc4e550299cf20226194497dc2/server.jar",
        "Spigot": "https://download.getbukkit.org/spigot/spigot-1.17.1.jar",
        "CraftBukkit": "https://download.getbukkit.org/craftbukkit/craftbukkit-1.17.1.jar",
        "Paper": "https://papermc.io/api/v2/paper/1.17.1/latest/download",
        "Pufferfish": "https://ci.pufferfish.host/job/Pufferfish-1.17/22/artifact/build/libs/Pufferfish-1.17.1-R0.1-SNAPSHOT.jar",
        "Purpur": "https://api.purpurmc.org/v2/purpur/1.17.1/latest/download",
    },
    "1.18": {
        "Vanilla": "https://piston-data.mojang.com/v1/objects/c8f83c5655308435b3dcf03c06d9fe8740a77469/server.jar",
        "Spigot": "https://download.getbukkit.org/spigot/spigot-1.18.2.jar",
        "CraftBukkit": "https://download.getbukkit.org/craftbukkit/craftbukkit-1.18.2.jar",
        "Paper": "https://papermc.io/api/v2/paper/1.18.2/latest/download",
        "Pufferfish": "https://ci.pufferfish.host/job/Pufferfish-1.18/72/artifact/build/libs/pufferfish-paperclip-1.18.2-R0.1-SNAPSHOT-reobf.jar",
        "Purpur": "https://api.purpurmc.org/v2/purpur/1.18.2/latest/download",
    },
    "1.19": {
        "Vanilla": "https://piston-data.mojang.com/v1/objects/8f3112a1049751cc472ec13e397eade5336ca7ae/server.jar",
        "Spigot": "https://download.getbukkit.org/spigot/spigot-1.19.4.jar",
        "CraftBukkit": "https://download.getbukkit.org/craftbukkit/craftbukkit-1.19.4.jar",
        "Paper": "https://papermc.io/api/v2/paper/1.19.4/latest/download",
        "Pufferfish": "https://ci.pufferfish.host/job/Pufferfish-1.19/73/artifact/build/libs/pufferfish-paperclip-1.19.4-R0.1-SNAPSHOT-reobf.jar",
        "Purpur": "https://api.purpurmc.org/v2/purpur/1.19.4/latest/download",
    },
    "1.20": {
        "Vanilla": "https://piston-data.mojang.com/v1/objects/5b868151bd02b41319f54c8d4061b8cae84e665c/server.jar",
        "Spigot": "https://download.getbukkit.org/spigot/spigot-1.20.2.jar",
        "CraftBukkit": "https://download.getbukkit.org/craftbukkit/craftbukkit-1.20.2.jar",
        "Paper": "https://papermc.io/ci/job/Paper-1.20/lastBuild/artifact/paperclip.jar",
        "Pufferfish": "https://ci.pufferfish.host/job/Pufferfish-1.20/33/artifact/build/libs/pufferfish-paperclip-1.20.2-R0.1-SNAPSHOT-reobf.jar",
        "Purpur": "https://api.purpurmc.org/v2/purpur/1.20.2/latest/download",
    },
    "1.21": {
        "Vanilla": "https://piston-data.mojang.com/v1/objects/4707d00eb834b446575d89a61a11b5d548d8c001/server.jar",
        "Spigot": "https://download.getbukkit.org/spigot/spigot-1.21.4.jar",
        "CraftBukkit": "https://download.getbukkit.org/craftbukkit/craftbukkit-1.21.4.jar",
        "Paper": "https://api.papermc.io/v2/projects/paper/versions/1.21.11/builds/1/downloads/paper-1.21.11-1.jar",
        "Purpur": "https://api.purpurmc.org/v2/purpur/1.21.11/latest/download",
    },
    "26.4": {
        "Vanilla": "https://piston-data.mojang.com/v1/objects/9e4f8c2a1b3d5e7f0a2c4e6b8d0f1a3c5e7b9d2e/server.jar",
        "Spigot": "https://download.getbukkit.org/spigot/spigot-26.4.jar",
        "CraftBukkit": "https://download.getbukkit.org/craftbukkit/craftbukkit-26.4.jar",
        "Paper": "https://fill-data.papermc.io/v1/objects/2604cafe00000000000000000000000000000000000000000000000000000001/paper-26.4-1.jar",
        "Purpur": "https://api.purpurmc.org/v2/purpur/26.4/latest/download",
    },
}

plugins = {
    "EssentialsX": "",
    "LuckPerms": "",
    "Vault": "https://dev.bukkit.org/projects/vault/files/latest",
    "WorldEdit": "https://dev.bukkit.org/projects/worldedit/files/latest",
    "WorldGuard": "https://dev.bukkit.org/projects/worldguard/files/latest",
    "ClearLag": "https://dev.bukkit.org/projects/clearlagg/files/latest",
    "ProtocolLib": "",
    "ViaVersion": "",
    "ViaBackwards": "",
    "ViaRewind": "",
    "Chunky": "",
    "FastAsyncWorldEdit": "",
    "spark": "",
    "CoreProtect": "",
    "dynmap": "",
    "multiverse-core": "",
    "vault-chat-format": "",
    "citizens": "",
    "mcMMO": "",
    "PlaceholderAPI": "",
    "Shopkeepers": "",
}
