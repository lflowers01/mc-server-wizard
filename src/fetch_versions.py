from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
import platform
import re
import sys
import requests

CURATED_MC_VERSIONS: list[str] = [
    "26.4",
    "26.3",
    "26.2",
    "26.1.2",
    "26.1",
    "1.21.11",
    "1.21.10",
    "1.21.9",
    "1.21.8",
    "1.21.7",
    "1.21.6",
    "1.21.5",
    "1.21.4",
    "1.21.3",
    "1.21.1",
    "1.20.6",
    "1.20.4",
    "1.20.2",
    "1.20.1",
    "1.19.4",
    "1.18.2",
    "1.17.1",
    "1.16.5",
]

_VERSION_RE = re.compile(
    r"^(?:1\.(?:0|[1-9]\d?)(?:\.(?:0|[1-9]\d?))?|(?:2[6-9]|[3-9]\d)\.[1-9]\d?(?:\.(?:0|[1-9]\d?))?)$"
)
_MOJANG_MANIFEST_URL = "https://launchermeta.mojang.com/mc/game/version_manifest.json"

supported_types: list[str] = ["Vanilla", "Craftbukkit", "Spigot", "Paper", "Pufferfish", "Purpur"]
_SUPPORTED_TYPES_LOWER: frozenset[str] = frozenset(t.lower() for t in supported_types)

java_install: dict[int, dict[str, dict[str, dict[str, str]]]] = {
    8: {
        "portable": {
            "Windows": {
                "64bit": "https://github.com/adoptium/temurin8-binaries/releases/download/jdk8u412-b08/OpenJDK8U-jdk_x64_windows_hotspot_8u412b08.zip",
                "32bit": "https://github.com/adoptium/temurin8-binaries/releases/download/jdk8u412-b08/OpenJDK8U-jdk_x86-32_windows_hotspot_8u412b08.zip",
            }
        },
        "installer": {
            "Windows": {
                "64bit": "https://github.com/adoptium/temurin8-binaries/releases/download/jdk8u412-b08/OpenJDK8U-jdk_x64_windows_hotspot_8u412b08.msi",
                "32bit": "https://github.com/adoptium/temurin8-binaries/releases/download/jdk8u412-b08/OpenJDK8U-jdk_x86-32_windows_hotspot_8u412b08.msi",
            }
        },
    },
    16: {
        "portable": {
            "Windows": {
                "64bit": "https://github.com/adoptium/temurin16-binaries/releases/download/jdk-16.0.2%2B7/OpenJDK16U-jdk_x64_windows_hotspot_16.0.2_7.zip",
                "32bit": "https://github.com/adoptium/temurin16-binaries/releases/download/jdk-16.0.2%2B7/OpenJDK16U-jdk_x86-32_windows_hotspot_16.0.2_7.zip",
            }
        },
        "installer": {
            "Windows": {
                "64bit": "https://github.com/adoptium/temurin16-binaries/releases/download/jdk-16.0.2%2B7/OpenJDK16U-jdk_x64_windows_hotspot_16.0.2_7.msi",
                "32bit": "https://github.com/adoptium/temurin16-binaries/releases/download/jdk-16.0.2%2B7/OpenJDK16U-jdk_x86-32_windows_hotspot_16.0.2_7.msi",
            }
        },
    },
    17: {
        "portable": {
            "Windows": {
                "64bit": "https://github.com/adoptium/temurin17-binaries/releases/download/jdk-17.0.9%2B9.1/OpenJDK17U-jdk_x64_windows_hotspot_17.0.9_9.zip",
                "32bit": "https://github.com/adoptium/temurin17-binaries/releases/download/jdk-17.0.9%2B9.1/OpenJDK17U-jdk_x86-32_windows_hotspot_17.0.9_9.zip",
            }
        },
        "installer": {
            "Windows": {
                "64bit": "https://github.com/adoptium/temurin17-binaries/releases/download/jdk-17.0.9%2B9.1/OpenJDK17U-jdk_x64_windows_hotspot_17.0.9_9.msi",
                "32bit": "https://github.com/adoptium/temurin17-binaries/releases/download/jdk-17.0.9%2B9.1/OpenJDK17U-jdk_x86-32_windows_hotspot_17.0.9_9.msi",
            }
        },
    },
    21: {
        "portable": {
            "Windows": {
                "64bit": "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.3%2B9/OpenJDK21U-jdk_x64_windows_hotspot_21.0.3_9.zip",
            }
        },
        "installer": {
            "Windows": {
                "64bit": "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.3%2B9/OpenJDK21U-jdk_x64_windows_hotspot_21.0.3_9.msi",
            }
        },
    },
    25: {
        "portable": {
            "Windows": {
                "64bit": "https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.5.1%2B2/OpenJDK25U-jdk_x64_windows_hotspot_25.0.5.1_2.zip",
            }
        },
        "installer": {
            "Windows": {
                "64bit": "https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.5.1%2B2/OpenJDK25U-jdk_x64_windows_hotspot_25.0.5.1_2.msi",
            }
        },
    },
}


def _validate_mc_version(version: str) -> str:
    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
        raise ValueError(f"Invalid Minecraft version: {version!r}")
    return version


def latest_mc_version(*, offline: bool = True) -> str:
    if offline:
        return CURATED_MC_VERSIONS[0]
    resp = requests.get(_MOJANG_MANIFEST_URL, timeout=15)
    resp.raise_for_status()
    return str(resp.json()["latest"]["release"])


def get_supported_versions(offline: bool = True) -> list[str]:
    if offline:
        return list(CURATED_MC_VERSIONS)
    resp = requests.get(_MOJANG_MANIFEST_URL, timeout=15)
    resp.raise_for_status()
    versions = resp.json().get("versions", [])
    return [str(v["id"]) for v in versions if v.get("type") == "release" and _VERSION_RE.fullmatch(str(v.get("id", "")))]


def get_supported_versions_spigot(offline: bool = True) -> list[str]:
    if offline:
        return list(CURATED_MC_VERSIONS)
    return get_supported_versions(offline=False)


def get_intermidiate_version(version: str) -> int:
    validated = _validate_mc_version(version)
    parts = validated.split(".")
    if parts[0] == "1":
        return int(parts[1])
    return int(parts[0])


_PAPER_HEADERS = {
    "User-Agent": "mc-server-wizard/2.0.0 (+https://github.com/lflowers01/mc-server-wizard)",
    "Accept": "application/json",
}


class Paper:
    def __init__(self, version: str) -> None:
        self.version = _validate_mc_version(version)
        self._build, self.url = self._fetch_latest()

    def _fetch_latest(self) -> tuple[int, str]:
        resp = requests.get(
            f"https://fill.papermc.io/v3/projects/paper/versions/{self.version}/builds/latest",
            headers=dict(_PAPER_HEADERS),
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict) and isinstance(data.get("downloads"), dict) and "server:default" in data["downloads"]:
            server_dl = data["downloads"]["server:default"]
            if not isinstance(server_dl, dict) or not server_dl.get("url") or "id" not in data:
                raise ValueError(f"Malformed PaperMC v3 response for {self.version}")
            return int(data["id"]), str(server_dl["url"])
        if isinstance(data, dict) and "builds" in data:
            builds = data.get("builds", [])
            if not builds:
                raise ValueError(f"No Paper builds found for {self.version}")
            build = int(builds[-1])
            return (
                build,
                f"https://papermc.io/api/v2/projects/paper/versions/{self.version}/builds/{build}/downloads/paper-{self.version}-{build}.jar",
            )
        raise ValueError(f"No Paper builds found for {self.version}")

    def latest_build(self) -> int:
        return self._build


class Vanilla:
    def __init__(self, version: str) -> None:
        self.version = _validate_mc_version(version)
        self.url = self.get_url()

    def get_url(self) -> str:
        resp = requests.get(_MOJANG_MANIFEST_URL, timeout=15)
        resp.raise_for_status()
        version_list = resp.json().get("versions", [])
        for entry in version_list:
            if isinstance(entry, dict) and entry.get("id") == self.version:
                if not entry.get("url"):
                    raise ValueError(f"Missing version metadata URL for {self.version}")
                meta_resp = requests.get(entry["url"], timeout=15)
                meta_resp.raise_for_status()
                meta = meta_resp.json()
                try:
                    server_url = meta["downloads"]["server"]["url"]
                except (KeyError, TypeError) as exc:
                    raise ValueError(f"Missing server download URL in Mojang metadata for {self.version}") from exc
                if not server_url:
                    raise ValueError(f"Empty server download URL in Mojang metadata for {self.version}")
                return str(server_url)
        raise ValueError(f"Minecraft version not found in Mojang manifest: {self.version}")


class Spigot:
    def __init__(self, version: str) -> None:
        self.version = _validate_mc_version(version)
        self.url = f"https://download.getbukkit.org/spigot/spigot-{self.version}.jar"


class CraftBukkit:
    def __init__(self, version: str) -> None:
        self.version = _validate_mc_version(version)
        self.url = f"https://download.getbukkit.org/craftbukkit/craftbukkit-{self.version}.jar"


class Purpur:
    def __init__(self, version: str) -> None:
        self.version = _validate_mc_version(version)
        if get_intermidiate_version(self.version) < 14:
            raise ValueError("Purpur is only available for 1.14.X and above.")
        self.url = f"https://api.purpurmc.org/v2/purpur/{self.version}/latest/download"


class Pufferfish:
    def __init__(self, version: str) -> None:
        self.version = _validate_mc_version(version)
        self.intermidiate_version = get_intermidiate_version(self.version)
        if not self.version.startswith("1."):
            raise ValueError(f"Pufferfish is not supported for Minecraft {self.version}")
        if self.intermidiate_version < 17:
            raise ValueError("Pufferfish is only available for 1.17.X and above.")
        raw_parts = [int(p) for p in self.version.split(".")]
        ver_tuple = (raw_parts[0], raw_parts[1], raw_parts[2] if len(raw_parts) > 2 else 0)
        if ver_tuple > (1, 21, 11):
            raise ValueError(f"Pufferfish is not supported for Minecraft {self.version}")
        self.url = self.get_file()

    def get_file(self) -> str:
        resp = requests.get(f"https://ci.pufferfish.host/job/Pufferfish-1.{self.intermidiate_version}/api/json", timeout=15)
        resp.raise_for_status()
        builds = resp.json().get("builds", [])
        if not isinstance(builds, list):
            raise ValueError(f"Invalid Pufferfish builds payload for {self.version}")
        for build in builds:
            try:
                build_url = build["url"]
                build_number = build["number"]
            except (KeyError, TypeError) as exc:
                raise ValueError(f"Malformed Pufferfish build entry for {self.version}") from exc
            build_resp = requests.get(f"{build_url}/api/json", timeout=15)
            build_resp.raise_for_status()
            artifacts = build_resp.json().get("artifacts", [])
            if not artifacts or not isinstance(artifacts, list):
                continue
            try:
                display_path = str(artifacts[0]["displayPath"])
            except (KeyError, TypeError) as exc:
                raise ValueError(f"Malformed Pufferfish artifact entry for {self.version}") from exc
            if "/" in display_path or "\\" in display_path or ".." in display_path:
                raise ValueError(f"Unsafe Pufferfish artifact path: {display_path!r}")
            parts = display_path.split("-")
            matched = (
                (len(parts) >= 2 and parts[1] == self.version)
                or (len(parts) >= 3 and parts[2] == self.version)
            )
            if matched:
                return f"https://ci.pufferfish.host/job/Pufferfish-1.{self.intermidiate_version}/{build_number}/artifact/build/libs/{display_path}"
        raise ValueError(f"No Pufferfish build found for {self.version}")


def fetch_link(version: str, server_type: str) -> str:
    validated_version = _validate_mc_version(version)
    if not isinstance(server_type, str):
        raise ValueError(f"Invalid server type: {server_type!r}")
    normalized_type = server_type.strip().lower()
    if normalized_type not in _SUPPORTED_TYPES_LOWER:
        raise ValueError(f"Invalid server type: {server_type!r}")

    if normalized_type == "vanilla":
        return Vanilla(validated_version).url
    if normalized_type == "spigot":
        return Spigot(validated_version).url
    if normalized_type == "craftbukkit":
        return CraftBukkit(validated_version).url
    if normalized_type == "paper":
        return Paper(validated_version).url
    if normalized_type == "purpur":
        return Purpur(validated_version).url
    return Pufferfish(validated_version).url


def check_valid_version(version: str, *, offline: bool = True) -> bool:
    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
        return False
    if offline:
        return version in CURATED_MC_VERSIONS
    resp = requests.get(_MOJANG_MANIFEST_URL, timeout=15)
    resp.raise_for_status()
    return any(v.get("id") == version for v in resp.json().get("versions", []))


def get_java_link(version: int, architecture: str = "64bit") -> str:
    if isinstance(version, bool) or not isinstance(version, int):
        raise ValueError(f"Java version must be an integer, got {version!r}")
    if version not in java_install:
        raise ValueError(f"Unsupported Java version: {version}")
    if not isinstance(architecture, str) or architecture not in ("64bit", "32bit"):
        raise ValueError(f"Unsupported architecture: {architecture!r}")
    system_name = platform.system()
    portable_map = java_install[version].get("portable", {})
    if system_name not in portable_map:
        raise ValueError(f"Unsupported OS for Java {version}: {system_name}")
    arch_map = portable_map[system_name]
    if architecture not in arch_map:
        raise ValueError(f"Architecture {architecture!r} is not available for Java {version} on {system_name}")
    return arch_map[architecture]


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
sys.modules["fetch_versions"] = sys.modules[__name__]
sys.modules["src.fetch_versions"] = sys.modules[__name__]
setattr(_src_pkg, "fetch_versions", sys.modules[__name__])
