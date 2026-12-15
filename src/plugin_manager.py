from __future__ import annotations

from difflib import SequenceMatcher
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import quote, urlparse
import yaml
import requests
from bs4 import BeautifulSoup
from colorama import Fore, Style

try:
    import src as _src_pkg
except ImportError:
    _src_pkg = sys.modules.get("src")
for _m in ("security", "fetch_versions", "downloads", "utils"):
    _pk = f"src.{_m}"
    _mod_obj = sys.modules.get(_pk) or sys.modules.get(_m)
    if _mod_obj is not None:
        sys.modules[_m] = _mod_obj
        if _src_pkg is not None:
            sys.modules[_pk] = _mod_obj
            setattr(_src_pkg, _m, _mod_obj)

try:
    from src.security import (
        PathTraversalError,
        _ensure_src_pkg,
        SecurityError,
        is_symlink_or_junction,
        resolve_within_root,
        validate_safe_filename,
        validate_safe_identifier,
    )
    sys.modules["security"] = sys.modules["src.security"]
    from src.downloads import download_file, plugins as CURATED_PLUGIN_URLS
    from src.utils import choice, text
except ImportError:
    from security import (
        PathTraversalError,
        _ensure_src_pkg,
        SecurityError,
        is_symlink_or_junction,
        resolve_within_root,
        validate_safe_filename,
        validate_safe_identifier,
    )
    from downloads import download_file, plugins as CURATED_PLUGIN_URLS
    from utils import choice, text
    if _src_pkg is not None:
        for _m in ("security", "fetch_versions", "downloads", "utils"):
            if _m in sys.modules:
                sys.modules[f"src.{_m}"] = sys.modules[_m]
                setattr(_src_pkg, _m, sys.modules[_m])

_src_pkg = _ensure_src_pkg(__file__)
sys.modules["plugin_manager"] = sys.modules[__name__]
sys.modules["src.plugin_manager"] = sys.modules[__name__]
setattr(_src_pkg, "plugin_manager", sys.modules[__name__])

ptypes: list[str] = ["spigot", "bukkit"]
plugin_path: str = ""
yml_path: str = ""


def _slug_from_curated_url(url: str) -> str | None:
    if not url:
        return None
    parts = [part for part in urlparse(url).path.split("/") if part]
    if "projects" in parts:
        idx = parts.index("projects")
        if idx + 1 < len(parts):
            return parts[idx + 1]
    return None


_CURATED_PLUGINS: tuple[dict[str, object], ...] = tuple(
    {
        "name": name,
        "source": "bukkit" if url else "spigot",
        "id": idx + 1,
        "slug": (_slug_from_curated_url(url) or name.lower().replace(" ", "-")) if url else None,
    }
    for idx, (name, url) in enumerate(CURATED_PLUGIN_URLS.items())
)


def _atomic_write_bytes(target_path: Path, data: bytes) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target_path.parent,
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_name = tmp.name
            tmp.write(data)
        os.replace(tmp_name, target_path)
    except Exception:
        if tmp_name and os.path.exists(tmp_name):
            os.remove(tmp_name)
        raise


def _atomic_write_yaml(target_path: Path, data: dict) -> None:
    serialized = yaml.safe_dump(data, sort_keys=False).encode("utf-8")
    _atomic_write_bytes(target_path, serialized)


def _safe_load_yaml_dict(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        try:
            loaded = yaml.safe_load(fh)
        except yaml.YAMLError as exc:
            raise ValueError(f"Invalid YAML in {path.name}: {exc}") from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ValueError(f"Expected YAML mapping in {path.name}, got {type(loaded).__name__}")
    return loaded


def _require_non_empty_slug(slug: str | None) -> str:
    if not isinstance(slug, str) or not slug.strip():
        raise ValueError("Bukkit plugin slug must be a non-empty string")
    return validate_safe_identifier(slug.strip(), "slug")


def _validate_source(source: str) -> str:
    if not isinstance(source, str):
        raise ValueError(f"Invalid plugin source: {source!r}")
    normalized = source.strip().lower()
    if normalized not in ("spigot", "bukkit", "s", "b"):
        raise ValueError(f"Invalid plugin source: {source!r}")
    return "spigot" if normalized.startswith("s") else "bukkit"


def _validate_plugin_id(plugin_id: int | str) -> str:
    if isinstance(plugin_id, bool):
        raise SecurityError("plugin_id must not be a boolean")
    if isinstance(plugin_id, int):
        if plugin_id < 0:
            raise SecurityError("plugin_id must be non-negative")
        return str(plugin_id)
    return validate_safe_identifier(str(plugin_id), "plugin_id")


def _build_plugin_stem(name: str, source: str, plugin_id: int | str) -> str:
    safe_name = validate_safe_identifier(name, "plugin_name")
    norm_source = _validate_source(source)
    safe_id = _validate_plugin_id(plugin_id)
    return f"{safe_name}~{norm_source[0]}~{safe_id}"


def set_root(root: str | os.PathLike[str]) -> tuple[Path, Path]:
    global plugin_path, yml_path
    root_path = Path(root).resolve(strict=False)
    plugins_dir = resolve_within_root(root_path, "plugins")
    data_dir = resolve_within_root(root_path, "plugin_data")
    plugins_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    plugin_path = str(plugins_dir)
    yml_path = str(data_dir)
    return plugins_dir, data_dir


def get_download_url(plugin: SearchResult) -> str:
    source = _validate_source(plugin.type)
    safe_id = _validate_plugin_id(plugin.id)
    if source == "spigot":
        return f"https://api.spiget.org/v2/resources/{safe_id}/download"
    safe_slug = _require_non_empty_slug(plugin.slug)
    return f"https://dev.bukkit.org/projects/{safe_slug}/files/latest"


def get_version_id(type: str, id: int | str, slug: str | None) -> str | None:
    source = _validate_source(type)
    safe_id = _validate_plugin_id(id)
    if source == "spigot":
        resp = requests.get(f"https://api.spiget.org/v2/resources/{safe_id}", timeout=15)
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict) or "version" not in payload or payload["version"] is None:
            raise ValueError(f"Missing version in Spiget response for resource {safe_id}")
        return str(payload["version"])
    safe_slug = _require_non_empty_slug(slug)
    resp = requests.get(f"https://dev.bukkit.org/projects/{safe_slug}/files", timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.content, "html.parser")
    tbody = soup.find("tbody")
    anchor = tbody.find("a") if tbody else None
    href = anchor.get("href") if anchor else None
    if href is None:
        return None
    segments = [seg for seg in str(href).strip().rstrip("/").split("/") if seg]
    if "files" not in segments:
        raise ValueError(f"Unexpected Bukkit file link format: {href!r}")
    files_idx = segments.index("files")
    if files_idx + 1 >= len(segments):
        raise ValueError(f"Missing file ID in Bukkit link: {href!r}")
    file_id = segments[files_idx + 1]
    if not file_id or file_id in (".", ".."):
        raise ValueError(f"Invalid file ID in Bukkit link: {href!r}")
    return file_id


class Plugin:
    def __init__(self, plugin: SearchResult, *, offline: bool = False) -> None:
        self.id = plugin.id
        self.type = _validate_source(plugin.type)
        self.slug = validate_safe_identifier(plugin.slug, "slug") if plugin.slug else None
        self.name = validate_safe_identifier(plugin.name, "plugin_name")
        self.version_id = "offline" if offline else get_version_id(type=self.type, id=self.id, slug=self.slug)
        self.save_to_yml()

    def save_to_yml(self) -> Path:
        if not yml_path:
            raise RuntimeError("Plugin root is not configured; call set_root() first")
        stem = _build_plugin_stem(self.name, self.type, self.id)
        filename = validate_safe_filename(f"{stem}.yml", allowed_extensions=[".yml"])
        target = resolve_within_root(yml_path, filename)
        to_dict = {
            "name": self.name,
            "type": self.type,
            "id": self.id,
            "version-id": self.version_id,
            "slug": self.slug,
        }
        _atomic_write_yaml(target, to_dict)
        return target

    def get_plugin_yml(self, jar_path: str | os.PathLike[str]) -> dict:
        if not yml_path:
            raise RuntimeError("Plugin root is not configured; call set_root() first")
        basename = os.path.basename(os.fspath(jar_path))
        if basename.endswith(".jar.disabled"):
            yname = basename[:-len(".jar.disabled")]
        elif basename.endswith(".jar"):
            yname = basename[:-len(".jar")]
        else:
            yname = basename.rsplit(".", 1)[0]
        filename = validate_safe_filename(f"{yname}.yml", allowed_extensions=[".yml"])
        target = resolve_within_root(yml_path, filename)
        if target.exists():
            return _safe_load_yaml_dict(target)
        _atomic_write_yaml(target, {})
        return {}


def sort_results(r: list, query: str) -> list:
    for result in r:
        similarity = SequenceMatcher(None, query.lower(), result.name.lower()).ratio()
        result.search_volume = similarity
    return sorted(r, key=lambda x: x.search_volume, reverse=True)


def update_plugin_yml(path: str | os.PathLike[str]) -> int:
    if not yml_path or not plugin_path:
        raise RuntimeError("Plugin root is not configured; call set_root() first")
    target_dir = Path(path).resolve(strict=False)
    updated_count = 0
    for entry in os.listdir(target_dir):
        if not entry.endswith(".jar"):
            continue
        validate_safe_filename(entry, allowed_extensions=[".jar"])
        stem = entry[:-4]
        parts = stem.split("~")
        if len(parts) != 3:
            continue
        name = validate_safe_identifier(parts[0], "plugin_name")
        source = _validate_source(parts[1])
        plugin_id = _validate_plugin_id(parts[2])
        yml_filename = validate_safe_filename(f"{name}~{source[0]}~{plugin_id}.yml", allowed_extensions=[".yml"])
        yml_file = resolve_within_root(yml_path, yml_filename)
        if not yml_file.exists():
            _atomic_write_yaml(yml_file, {})
        data = _safe_load_yaml_dict(yml_file)
        data["name"] = name
        data["type"] = source
        data["id"] = plugin_id
        _atomic_write_yaml(yml_file, data)
        slug_val = data.get("slug")
        if source == "bukkit":
            slug_val = _require_non_empty_slug(slug_val)
        elif slug_val is not None:
            slug_val = _require_non_empty_slug(slug_val)
        remote_ver = get_version_id(source, plugin_id, slug_val)
        if data.get("version-id") != remote_ver:
            updated_count += 1
            print(f"{Fore.CYAN}Updating {name}{Style.RESET_ALL}")
            download_plugin(
                plugin=SearchResult(type=source, name=name, id=plugin_id, slug=data.get("slug")),
                target=plugin_path,
            )
            data["version-id"] = remote_ver
            _atomic_write_yaml(yml_file, data)
    if updated_count == 0:
        print(f"{Fore.GREEN}No updates available{Style.RESET_ALL}")
    else:
        print(f"{Fore.GREEN}Updated {updated_count} plugins{Style.RESET_ALL}")
    return updated_count


def get_longest(l: list) -> int:
    return max((len(i) for i in l), default=0)


class SearchResult:
    def __init__(self, type: str, name: str, id: int | str, search_volume: float = 0, slug: str | None = None) -> None:
        self.type = _validate_source(type)
        self.name = name
        self.id = id
        self.search_volume = search_volume
        self.slug = slug
        self.type_formatted = self.type.title()
        if self.type == "spigot":
            self.type_formatted = Fore.YELLOW + self.type_formatted + Style.RESET_ALL
        elif self.type == "bukkit":
            self.type_formatted = Fore.BLUE + self.type_formatted + Style.RESET_ALL


class Search:
    def __init__(self, query: str) -> None:
        self.query = query
        self.spigot = self.spigot_search()
        self.bukkit = self.bukkit_search()
        self.results = self.get_results()
        longest = get_longest([i.name for i in self.results][:9])
        self.formatted_results = [
            f"{i.name}{' ' * (longest - len(i.name)) + Fore.WHITE + Style.DIM} \u2502 {Style.RESET_ALL}{i.type_formatted}"
            for i in self.results
        ][:9]

    def spigot_search(self) -> list[dict]:
        encoded_query = quote(self.query, safe="")
        link = f"https://api.spiget.org/v2/search/resources/{encoded_query}?field=name&sort=download&size=10"
        resp = requests.get(link, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def bukkit_search(self) -> list[dict]:
        q = quote(self.query.replace(" ", "-").lower(), safe="")
        link = f"https://servermods.forgesvc.net/servermods/projects?search={q}"
        resp = requests.get(link, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def get_results(self) -> list[SearchResult]:
        results: list[SearchResult] = []
        for result in self.spigot:
            results.append(SearchResult("spigot", result["name"], result["id"]))
        for result in self.bukkit:
            results.append(
                SearchResult(
                    type="bukkit",
                    name=result["name"],
                    id=result["id"],
                    slug=result.get("slug"),
                )
            )
        return sort_results(results, self.query)


def download_plugin(plugin: SearchResult, target: str | os.PathLike[str]) -> Plugin:
    if not yml_path:
        raise RuntimeError("Plugin root is not configured; call set_root() first")
    stem = _build_plugin_stem(plugin.name, plugin.type, plugin.id)
    jar_name = validate_safe_filename(f"{stem}.jar", allowed_extensions=[".jar"])
    dest = resolve_within_root(target, jar_name)
    try:
        download_file(get_download_url(plugin), str(dest))
    except FileExistsError:
        print(f"{Fore.RED}Plugin already installed!{Style.RESET_ALL}")
    return Plugin(plugin=plugin)


def plugin_install_process(ref: str | None) -> None:
    query = ref if ref else text("Enter a plugin name")
    if not query:
        return
    search_results = Search(query)
    if not search_results.results:
        print(f"{Fore.RED}No plugins found{Style.RESET_ALL}")
        return
    selection = choice("Found plugins", search_results.formatted_results, return_index=True)
    if selection is None:
        return
    plugin = search_results.results[int(selection)]
    print(f"{Fore.CYAN}Installing {plugin.name}{Style.RESET_ALL}")
    download_plugin(plugin, plugin_path)
    print(f"{Fore.GREEN}Installed {plugin.name}{Style.RESET_ALL}")


def list_plugins() -> list[str]:
    if not plugin_path:
        raise RuntimeError("Plugin root is not configured; call set_root() first")
    found: list[str] = []
    base = Path(plugin_path)
    for entry in sorted(os.listdir(base)):
        candidate = base / entry
        if is_symlink_or_junction(candidate) or not candidate.is_file():
            continue
        if entry.endswith(".jar"):
            name = entry.split("~")[0]
            print(name)
            found.append(name)
    return found


def _matches_plugin_stem(entry: str, safe_q: str, suffixes: tuple[str, ...]) -> bool:
    lower = entry.lower()
    for suffix in suffixes:
        if lower.endswith(suffix):
            stem = entry[: len(entry) - len(suffix)]
            if stem.split("~")[0].lower() == safe_q:
                return True
    return False


def delete_plugin(q: str) -> bool:
    if not plugin_path or not yml_path:
        raise RuntimeError("Plugin root is not configured; call set_root() first")
    safe_q = validate_safe_identifier(q.strip(), "plugin_name").lower()
    deleted_any = False
    for entry in os.listdir(plugin_path):
        if _matches_plugin_stem(entry, safe_q, (".jar.disabled", ".jar")):
            target = resolve_within_root(plugin_path, entry)
            if is_symlink_or_junction(target) or not target.is_file():
                continue
            os.remove(target)
            print(f"{Fore.GREEN}Deleted {safe_q}.jar{Style.RESET_ALL}")
            deleted_any = True
    for entry in os.listdir(yml_path):
        if _matches_plugin_stem(entry, safe_q, (".yml",)):
            target = resolve_within_root(yml_path, entry)
            if is_symlink_or_junction(target) or not target.is_file():
                continue
            os.remove(target)
            print(f"{Fore.GREEN}Deleted {safe_q}.yml{Style.RESET_ALL}")
            deleted_any = True
    if not deleted_any:
        print(f"{Fore.RED}Plugin not found{Style.RESET_ALL}")
    return deleted_any


def disable_plugin(q: str) -> bool:
    if not plugin_path:
        raise RuntimeError("Plugin root is not configured; call set_root() first")
    safe_q = validate_safe_identifier(q.strip(), "plugin_name").lower()
    for entry in os.listdir(plugin_path):
        src = resolve_within_root(plugin_path, entry)
        if src.is_dir():
            continue
        if _matches_plugin_stem(entry, safe_q, (".jar.disabled",)):
            dst = resolve_within_root(plugin_path, entry[:-len(".disabled")])
            os.replace(src, dst)
            print(f"{Fore.GREEN}Enabled {safe_q}.jar{Style.RESET_ALL}")
            return True
        if _matches_plugin_stem(entry, safe_q, (".jar",)):
            dst = resolve_within_root(plugin_path, f"{entry}.disabled")
            os.replace(src, dst)
            print(f"{Fore.GREEN}Disabled {safe_q}.jar{Style.RESET_ALL}")
            return True
    return False


def search_plugins_catalog(query: str, *, offline: bool = True) -> list[dict[str, object]]:
    if not isinstance(query, str):
        raise ValueError("query must be a string")
    cleaned = query.strip()
    if not cleaned:
        return []
    if not offline:
        search = Search(cleaned)
        return [
            {
                "name": r.name,
                "source": r.type,
                "id": r.id,
                "slug": r.slug,
                "score": r.search_volume,
            }
            for r in search.results
        ]
    scored: list[dict[str, object]] = []
    q_lower = cleaned.lower()
    for item in _CURATED_PLUGINS:
        name = str(item["name"])
        ratio = SequenceMatcher(None, q_lower, name.lower()).ratio()
        if q_lower in name.lower():
            ratio = max(ratio, 0.85)
        scored.append(
            {
                "name": name,
                "source": item["source"],
                "id": item["id"],
                "slug": item["slug"],
                "score": round(ratio, 4),
            }
        )
    scored.sort(key=lambda x: float(x["score"]), reverse=True)
    return scored


def install_plugin_safe(
    root: str | os.PathLike[str],
    plugin_name: str,
    *,
    source: str = "spigot",
    plugin_id: int = 1,
    slug: str | None = None,
    jar_bytes: bytes | None = None,
    offline: bool = True,
) -> dict[str, object]:
    plugins_dir, data_dir = set_root(root)
    safe_name = validate_safe_identifier(plugin_name, "plugin_name")
    norm_source = _validate_source(source)
    safe_id = _validate_plugin_id(plugin_id)
    if norm_source == "bukkit":
        safe_slug: str | None = _require_non_empty_slug(slug)
    elif slug is not None:
        safe_slug = _require_non_empty_slug(slug)
    else:
        safe_slug = None
    stem = f"{safe_name}~{norm_source[0]}~{safe_id}"
    jar_filename = validate_safe_filename(f"{stem}.jar", allowed_extensions=[".jar"])
    yml_filename = validate_safe_filename(f"{stem}.yml", allowed_extensions=[".yml"])
    jar_dest = resolve_within_root(plugins_dir, jar_filename)
    yml_dest = resolve_within_root(data_dir, yml_filename)

    if jar_bytes is not None:
        if not isinstance(jar_bytes, (bytes, bytearray)):
            raise ValueError("jar_bytes must be bytes")
        _atomic_write_bytes(jar_dest, bytes(jar_bytes))
    elif offline:
        _atomic_write_bytes(jar_dest, b"PK\x05\x06" + b"\x00" * 18)
    else:
        sr = SearchResult(type=norm_source, name=safe_name, id=safe_id, slug=safe_slug)
        download_file(get_download_url(sr), str(jar_dest))

    version_id = "offline" if offline else get_version_id(norm_source, safe_id, safe_slug)
    _atomic_write_yaml(
        yml_dest,
        {
            "name": safe_name,
            "type": norm_source,
            "id": safe_id,
            "slug": safe_slug,
            "version-id": version_id,
        },
    )
    return {
        "name": safe_name,
        "source": norm_source,
        "id": safe_id,
        "slug": safe_slug,
        "jar_path": str(jar_dest),
        "yml_path": str(yml_dest),
    }


def list_plugins_detailed(root: str | os.PathLike[str]) -> list[dict[str, object]]:
    plugins_dir = resolve_within_root(Path(root).resolve(strict=False), "plugins")
    data_dir = resolve_within_root(Path(root).resolve(strict=False), "plugin_data")
    if not plugins_dir.exists():
        return []
    items: list[dict[str, object]] = []
    for entry in sorted(os.listdir(plugins_dir)):
        candidate = plugins_dir / entry
        if is_symlink_or_junction(candidate) or not candidate.is_file():
            continue
        if entry.endswith(".jar"):
            enabled = True
            base = entry[:-4]
        elif entry.endswith(".jar.disabled"):
            enabled = False
            base = entry[:-len(".jar.disabled")]
        else:
            continue
        parts = base.split("~")
        name = parts[0]
        source_code = parts[1] if len(parts) > 1 else "s"
        plugin_id = parts[2] if len(parts) > 2 else "0"
        meta: dict = {}
        if data_dir.exists():
            yml_candidate = resolve_within_root(data_dir, f"{base}.yml")
            if yml_candidate.exists():
                meta = _safe_load_yaml_dict(yml_candidate)
        items.append(
            {
                "name": name,
                "source": "bukkit" if source_code == "b" else "spigot",
                "id": plugin_id,
                "enabled": enabled,
                "filename": entry,
                "metadata": meta,
            }
        )
    return items


def toggle_plugin_safe(root: str | os.PathLike[str], plugin_name: str) -> dict[str, object]:
    plugins_dir, _ = set_root(root)
    safe_name = validate_safe_identifier(plugin_name, "plugin_name")
    target_lower = safe_name.lower()
    for entry in sorted(os.listdir(plugins_dir)):
        src = resolve_within_root(plugins_dir, entry)
        if src.is_dir():
            continue
        if _matches_plugin_stem(entry, target_lower, (".jar.disabled",)):
            dst = resolve_within_root(plugins_dir, entry[:-len(".disabled")])
            os.replace(src, dst)
            return {"name": safe_name, "enabled": True, "path": str(dst)}
        if _matches_plugin_stem(entry, target_lower, (".jar",)):
            dst = resolve_within_root(plugins_dir, f"{entry}.disabled")
            os.replace(src, dst)
            return {"name": safe_name, "enabled": False, "path": str(dst)}
    raise FileNotFoundError(f"Plugin not found: {safe_name}")


def delete_plugin_safe(root: str | os.PathLike[str], plugin_name: str) -> dict[str, object]:
    plugins_dir, data_dir = set_root(root)
    safe_name = validate_safe_identifier(plugin_name, "plugin_name")
    target_lower = safe_name.lower()
    deleted: list[str] = []
    for entry in sorted(os.listdir(plugins_dir)):
        if _matches_plugin_stem(entry, target_lower, (".jar.disabled", ".jar")):
            candidate = resolve_within_root(plugins_dir, entry)
            if not is_symlink_or_junction(candidate) and candidate.is_file():
                candidate.unlink()
                deleted.append(str(candidate))
    for entry in sorted(os.listdir(data_dir)):
        if _matches_plugin_stem(entry, target_lower, (".yml",)):
            candidate = resolve_within_root(data_dir, entry)
            if not is_symlink_or_junction(candidate) and candidate.is_file():
                candidate.unlink()
                deleted.append(str(candidate))
    if not deleted:
        raise FileNotFoundError(f"Plugin not found: {safe_name}")
    return {"name": safe_name, "deleted_files": deleted}


def update_plugins_safe(root: str | os.PathLike[str], *, offline: bool = True) -> dict[str, object]:
    plugins_dir, data_dir = set_root(root)
    if not offline:
        count = update_plugin_yml(plugins_dir)
        return {"updated": count, "offline": False}
    checked = 0
    for entry in sorted(os.listdir(plugins_dir)):
        if not entry.endswith(".jar"):
            continue
        validate_safe_filename(entry, allowed_extensions=[".jar"])
        parts = entry[:-4].split("~")
        if len(parts) != 3:
            continue
        checked += 1
        name = validate_safe_identifier(parts[0], "plugin_name")
        source = _validate_source(parts[1])
        plugin_id = _validate_plugin_id(parts[2])
        yml_file = resolve_within_root(data_dir, validate_safe_filename(f"{name}~{source[0]}~{plugin_id}.yml", allowed_extensions=[".yml"]))
        existing: dict = {}
        if yml_file.exists():
            existing = _safe_load_yaml_dict(yml_file)
        existing.update({"name": name, "type": source, "id": plugin_id})
        _atomic_write_yaml(yml_file, existing)
    return {"updated": [], "checked": checked, "offline": True}
