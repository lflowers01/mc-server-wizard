"""Minecraft server installer, programmatic provisioning, start scripts, and backup hooks."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path, PureWindowsPath
from time import sleep
from typing import Any, Mapping

from colorama import Fore, Style

_SHARED_SRC_MODULES = (
    "security",
    "validation",
    "backup_manager",
    "downloads",
    "fetch_versions",
    "utils",
    "plugin_manager",
    "install_server",
)
try:
    import src as _src_pkg
except ImportError:
    _src_pkg = sys.modules.get("src")
for _mod_name in _SHARED_SRC_MODULES:
    _pkg_key = f"src.{_mod_name}"
    _mod_obj = sys.modules.get(_pkg_key) or sys.modules.get(_mod_name)
    if _mod_obj is not None:
        sys.modules[_mod_name] = _mod_obj
        if _src_pkg is not None:
            sys.modules[_pkg_key] = _mod_obj
            setattr(_src_pkg, _mod_name, _mod_obj)

try:
    from src.security import (
        ArchiveLimitError,
        PathTraversalError,
        SecurityError,
        ZipSlipError,
        _ensure_src_pkg,
        _has_invalid_path_colon,
        _is_windows_reserved_name,
        is_symlink_or_junction,
        resolve_within_root,
        safe_extract_zip,
    )
    sys.modules["security"] = sys.modules["src.security"]
    from src.validation import (
        ValidationError,
        parse_java_major,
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
    sys.modules["validation"] = sys.modules["src.validation"]
    from src.backup_manager import (
        BackupError,
        create_backup_atomic,
        list_backups,
        restore_backup_atomic,
    )
    sys.modules["backup_manager"] = sys.modules["src.backup_manager"]
    from src import fetch_versions as fetch_ver
    sys.modules["fetch_versions"] = fetch_ver
    from src.downloads import download_file
    from src.utils import choice, text
except ImportError:
    from security import (
        ArchiveLimitError,
        PathTraversalError,
        SecurityError,
        ZipSlipError,
        _ensure_src_pkg,
        _has_invalid_path_colon,
        _is_windows_reserved_name,
        is_symlink_or_junction,
        resolve_within_root,
        safe_extract_zip,
    )
    sys.modules["src.security"] = sys.modules["security"]
    from validation import (
        ValidationError,
        parse_java_major,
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
    sys.modules["src.validation"] = sys.modules["validation"]
    from backup_manager import (
        BackupError,
        create_backup_atomic,
        list_backups,
        restore_backup_atomic,
    )
    sys.modules["src.backup_manager"] = sys.modules["backup_manager"]
    import fetch_versions as fetch_ver
    sys.modules["src.fetch_versions"] = fetch_ver
    from downloads import download_file
    from utils import choice, text

_src_pkg_post = _ensure_src_pkg(__file__)
sys.modules["install_server"] = sys.modules[__name__]
sys.modules["src.install_server"] = sys.modules[__name__]
setattr(_src_pkg_post, "install_server", sys.modules[__name__])
for _mod_name in _SHARED_SRC_MODULES:
    _pkg_key = f"src.{_mod_name}"
    _mod_obj = sys.modules.get(_pkg_key) or sys.modules.get(_mod_name)
    if _mod_obj is not None:
        sys.modules[_mod_name] = _mod_obj
        sys.modules[_pkg_key] = _mod_obj
        setattr(_src_pkg_post, _mod_name, _mod_obj)

main_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.getcwd()

_JAVA_PATH_FORBIDDEN_RE = re.compile(r"[;&|`$><\r\n\x00*?{}\[\]!#'\"%^]")
_AIKAR_FLAGS = (
    "-XX:+UseG1GC",
    "-XX:+ParallelRefProcEnabled",
    "-XX:MaxGCPauseMillis=200",
    "-XX:+UnlockExperimentalVMOptions",
    "-XX:+DisableExplicitGC",
    "-XX:+AlwaysPreTouch",
    "-XX:G1NewSizePercent=30",
    "-XX:G1MaxNewSizePercent=40",
    "-XX:G1HeapRegionSize=8M",
    "-XX:G1ReservePercent=20",
    "-XX:G1HeapWastePercent=5",
    "-XX:G1MixedGCCountTarget=4",
    "-XX:InitiatingHeapOccupancyPercent=15",
    "-XX:G1MixedGCLiveThresholdPercent=90",
    "-XX:G1RSetUpdatingPauseTimePercent=5",
    "-XX:SurvivorRatio=32",
    "-XX:+PerfDisableSharedMem",
    "-XX:MaxTenuringThreshold=1",
    "-Dusing.aikars.flags=https://mcflags.emc.gs",
    "-Daikars.new.flags=true",
)


def _validate_java_path(java_path: str) -> str:
    if not isinstance(java_path, str) or not java_path.strip():
        raise ValidationError("java_path must be a non-empty string")
    cleaned = java_path.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    if not cleaned:
        raise ValidationError("java_path must not be empty")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned) or _JAVA_PATH_FORBIDDEN_RE.search(cleaned):
        raise ValidationError(f"java_path contains forbidden characters: {java_path!r}")
    if _has_invalid_path_colon(cleaned):
        raise ValidationError(
            f"java_path must not contain alternate data stream or drive-relative colons: {java_path!r}"
        )
    raw_java_segs = [s for s in cleaned.replace("\\", "/").split("/") if s and s not in {".", "..", "?"}]
    win_java = PureWindowsPath(cleaned)
    for seg in (*raw_java_segs, *(s for s in win_java.parts if s != win_java.anchor and s not in {".", ".."})):
        if len(seg) == 2 and seg[0].isascii() and seg[0].isalpha() and seg[1] == ":":
            continue
        if _is_windows_reserved_name(seg):
            raise ValidationError(f"java_path uses a Windows reserved device name: {java_path!r}")
    return cleaned


def _normalize_gui_flag(gui: str | bool) -> str:
    if isinstance(gui, bool):
        return "" if gui else "nogui"
    if isinstance(gui, str):
        cleaned = gui.strip()
        if cleaned in ("", "nogui", "--nogui"):
            return "" if cleaned == "" else "nogui"
    raise ValidationError(f"Invalid gui option: {gui!r}; expected bool or '', 'nogui', '--nogui'")


def _copy_file_atomic(src: Path, dest: Path) -> Path:
    if not src.is_file():
        raise FileNotFoundError(f"Source JAR file does not exist: {src}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(dest) and is_symlink_or_junction(dest):
        raise PathTraversalError(f"Refusing to overwrite symlink or junction: {dest}")
    tmp_path: Path | None = None
    tmp_handle = None
    try:
        tmp_handle = tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(dest.parent),
            prefix=f".{dest.name}.",
            suffix=".part",
            delete=False,
        )
        tmp_path = Path(tmp_handle.name)
        with open(src, "rb") as src_handle:
            shutil.copyfileobj(src_handle, tmp_handle, length=65536)
        tmp_handle.flush()
        os.fsync(tmp_handle.fileno())
        tmp_handle.close()
        tmp_handle = None
        os.replace(tmp_path, dest)
        tmp_path = None
        return dest
    except Exception:
        if tmp_handle is not None:
            tmp_handle.close()
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def provision_server(
    server_dir: str | os.PathLike[str],
    *,
    version: str = "1.20.1",
    jar_type: str = "Paper",
    memory_gb: int = 4,
    gui: bool = False,
    port: int = 25565,
    eula_accepted: bool = False,
    server_properties: Mapping[str, Any] | None = None,
    jar_source_path: str | os.PathLike[str] | None = None,
    offline: bool = True,
) -> dict[str, Any]:
    """Programmatically validate and provision a Minecraft server directory."""
    validated_version = validate_mc_version(version)
    canonical_jar_type = validate_jar_type(jar_type, validated_version)
    java_major = required_java_major(validated_version)

    if isinstance(memory_gb, bool) or not isinstance(memory_gb, int):
        raise ValidationError(f"memory_gb must be an integer, got {type(memory_gb).__name__}")
    jvm_cfg = validate_jvm_config(memory_gb, memory_gb)

    if not isinstance(gui, bool):
        raise ValidationError(f"gui must be a bool, got {type(gui).__name__}")
    if not isinstance(offline, bool):
        raise ValidationError(f"offline must be a bool, got {type(offline).__name__}")

    validated_port = validate_port(port)
    validate_eula_acceptance(eula_accepted)

    if server_properties is not None and not isinstance(server_properties, Mapping):
        raise ValidationError("server_properties must be a mapping")
    props: dict[str, Any] = dict(server_properties) if server_properties is not None else {}
    if "server-port" not in props:
        props["server-port"] = validated_port
    validated_props = validate_server_properties(props)
    effective_port = int(validated_props["server-port"])

    root = _resolve_validated_dir(server_dir, "server_dir", ValidationError)
    root.mkdir(parents=True, exist_ok=True)

    jar_dest = resolve_within_root(root, "server.jar")
    if jar_source_path is not None:
        try:
            raw_jar_src = os.fspath(jar_source_path)
        except TypeError as exc:
            raise ValidationError("jar_source_path must be a string or PathLike") from exc
        if not isinstance(raw_jar_src, str) or not raw_jar_src.strip() or _has_invalid_path_colon(raw_jar_src):
            raise ValidationError("jar_source_path must be a valid path without alternate data stream colons")
        raw_jar_path = Path(raw_jar_src)
        abs_jar_path = Path(os.path.abspath(raw_jar_src))
        for anc in (raw_jar_path, *raw_jar_path.parents, abs_jar_path, *abs_jar_path.parents):
            if os.path.lexists(anc) and is_symlink_or_junction(anc):
                raise ValidationError(f"jar_source_path must not traverse symlinks or junctions: {anc}")
        _copy_file_atomic(abs_jar_path.resolve(), jar_dest)
        jar_status = "copied"
    elif offline:
        jar_status = "existing" if jar_dest.is_file() else "skipped_offline"
    else:
        link = fetch_ver.fetch_link(validated_version, canonical_jar_type)
        download_file(link, "server.jar", base_dir=root)
        jar_status = "downloaded"

    eula_path = write_eula_atomic(server_dir, eula_accepted)
    props_path = write_server_properties_atomic(server_dir, validated_props)
    start_script_path = create_start_script(
        memory=memory_gb,
        target_dir=root,
        java_path="java",
        gui="" if gui else "nogui",
    )

    plugins_dir: Path | None = None
    if canonical_jar_type != "Vanilla":
        plugins_dir = resolve_within_root(root, "plugins")
        plugins_dir.mkdir(parents=True, exist_ok=True)

    return {
        "server_dir": str(root),
        "version": validated_version,
        "jar_type": canonical_jar_type,
        "required_java_major": java_major,
        "memory_gb": memory_gb,
        "jvm": jvm_cfg,
        "gui": gui,
        "port": effective_port,
        "eula_path": str(eula_path),
        "properties_path": str(props_path),
        "start_script": str(start_script_path),
        "jar_path": str(jar_dest),
        "jar_status": jar_status,
        "plugins_dir": str(plugins_dir) if plugins_dir is not None else None,
        "offline": offline,
    }


def _find_extracted_jdk_java(base_dir: str | os.PathLike[str], target_java: int) -> str | None:
    """Locate an extracted JDK's java.exe in ``base_dir``, preferring folders matching ``target_java``."""
    root = Path(base_dir)
    candidates: list[str] = []
    for item in sorted(os.listdir(root)):
        if not item.lower().startswith("jdk"):
            continue
        entry = root / item
        if entry.is_dir() and not is_symlink_or_junction(entry):
            candidates.append(item)
    if not candidates:
        return None
    pattern = re.compile(rf"^jdk[-_]?{target_java}(?:[^0-9]|$)", re.IGNORECASE)
    preferred = [name for name in candidates if pattern.match(name)]
    chosen = preferred[0] if preferred else candidates[0]
    return str(resolve_within_root(root, chosen, "bin", "java.exe"))


def install_server() -> str | None:
    cls()
    print(Fore.YELLOW + Style.BRIGHT + "Minecraft Server Installer Wizard ~" + Style.RESET_ALL)
    print("This installer will guide you through the process of installing a Minecraft server.")

    next_step("Version Selection", 1, 5, False)
    version: str | None = None
    while version is None:
        candidate = text("Enter the version of the server you want to install (1.XX.XX or 26.X)")
        if candidate is None:
            return None
        try:
            validate_mc_version(candidate)
            if not fetch_ver.check_valid_version(candidate):
                raise ValidationError("Version not found in Mojang manifest")
            version = candidate
        except ValidationError:
            print(Fore.RED + f"Invalid version! {Fore.WHITE}(1.XX.XX or 26.X)" + Style.RESET_ALL)

    major_ver = int(version.split(".")[0])
    inter_version = fetch_ver.get_intermidiate_version(version)
    legacy = major_ver == 1 and inter_version < 13
    if legacy:
        print(Fore.RED + Style.BRIGHT + f"WARNING: Version {version} may not work with this tool! Proceed with caution!" + Style.RESET_ALL)

    target_java = required_java_major(version)
    jar_select: str | None = None
    print(Fore.GREEN + f"Version: {Fore.WHITE}{version}{Fore.GREEN} selected" + Style.RESET_ALL)
    next_step("JAR Download", 2, 5)
    while jar_select is None:
        if legacy:
            print(Fore.RED + Style.BRIGHT + "WARNING: Manual install is recommended with older versions." + Style.RESET_ALL)
        install_mode = choice(
            "Do you want to install your JAR manually or automatically?",
            ["Automatic", "Manual"],
            "Automatic",
        )
        if install_mode is None:
            return None
        if install_mode == "Automatic":
            jar_select = choice("Select server JAR to install:", fetch_ver.supported_types, "Paper")
            if jar_select is None:
                return None
            print(Fore.CYAN + f"Downloading {jar_select}..." + Style.RESET_ALL)
            try:
                link = fetch_ver.fetch_link(version, jar_select)
                download_file(link, "server.jar", base_dir=main_dir)
            except (FileNotFoundError, ValueError, OSError) as exc:
                print(Fore.RED + f"No {jar_select} JAR found for version {version}!{Style.RESET_ALL}")
                print(Fore.YELLOW + f"Try downloading the server JAR yourself; some legacy JARs may be too old!\n{exc}" + Style.RESET_ALL)
                jar_select = None
        else:
            jar_select = "Manual"
            while jar_select == "Manual":
                confirm = choice(
                    f"Download the server JAR you want to install and place it in the server directory ({main_dir}). "
                    "Press enter to continue",
                    ["OK"],
                )
                if confirm is None:
                    return None
                found_jar: str | None = None
                for item in os.listdir(main_dir):
                    if item.endswith(".jar"):
                        found_jar = item
                        print(Fore.GREEN + f"Found {found_jar}!" + Style.RESET_ALL)
                        break
                if found_jar is not None:
                    src_path = resolve_within_root(main_dir, found_jar)
                    dst_path = resolve_within_root(main_dir, "server.jar")
                    os.replace(src_path, dst_path)
                    jar_select = "server.jar"

    next_step("Java Setup", 3, 5)
    install_java = False
    try:
        output = subprocess.check_output(["java", "-version"], stderr=subprocess.STDOUT)
        output_text = output.decode("utf-8", errors="replace")
        java_major = parse_java_major(output_text)
        print(f"Java version: {java_major}")
        if java_major < target_java:
            install_java = True
    except (subprocess.CalledProcessError, FileNotFoundError, ValidationError, OSError):
        install_java = True

    java_path = "java"
    if install_java:
        install_java_choice = choice("Java is not installed or is outdated! Do you want to install it now?", ["Yes", "No"], "Yes")
        if install_java_choice is None:
            return None
        if install_java_choice == "Yes":
            if platform.system() == "Linux":
                try:
                    print(Fore.CYAN + "Downloading Java..." + Style.RESET_ALL)
                    subprocess.run(["sudo", "apt", "install", "-y", f"openjdk-{target_java}-jdk"], check=True)
                except subprocess.CalledProcessError as exc:
                    print(Fore.RED + f"ERROR: While trying to install Java {target_java}:\n{Style.RESET_ALL}{exc}")
                    print(Fore.YELLOW + f"Try installing Java {target_java} JDK yourself" + Style.RESET_ALL)
                    return None
            elif platform.system() == "Windows":
                architecture = platform.architecture()[0]
                try:
                    link = fetch_ver.get_java_link(target_java, architecture)
                except ValueError as exc:
                    print(Fore.RED + f"ERROR: Unable to download Java {target_java} for {architecture} Windows:\n{Style.RESET_ALL}{exc}")
                    print(Fore.YELLOW + f"Try installing Java {target_java} JDK yourself" + Style.RESET_ALL)
                    return None
                print(link)
                zip_path = download_file(link, "java.zip", headers={"accept": "*/*"}, base_dir=main_dir)
                print(Fore.CYAN + f"Extracting Java...{Style.RESET_ALL} {zip_path}")
                safe_extract_zip(zip_path, main_dir)
                os.remove(zip_path)
                extracted_java = _find_extracted_jdk_java(main_dir, target_java)
                if extracted_java is not None:
                    java_path = extracted_java
                print(Fore.GREEN + f"Java installed! {Fore.WHITE}{java_path}" + Style.RESET_ALL)

    memory: int | None = None
    next_step("Startup Settings", 4, 5)
    while memory is None:
        raw_memory = text("Enter the amount of memory you want to allocate to the server (in GB)")
        if raw_memory is None:
            return None
        try:
            if isinstance(raw_memory, bool):
                raise ValueError("Memory must be an integer, not bool")
            parsed_mem = int(str(raw_memory).strip())
            validate_jvm_config(parsed_mem, parsed_mem)
            memory = parsed_mem
        except (ValueError, TypeError, ValidationError) as exc:
            print(Fore.RED + f"Invalid amount of memory! {exc}" + Style.RESET_ALL)
            memory = None

    gui_choice = choice("Do you want to enable the GUI?", ["Yes", "No"], "No")
    if gui_choice is None:
        return None
    gui = "" if gui_choice == "Yes" else "nogui"
    start_script = create_start_script(memory, main_dir, java_path, gui)
    if not start_script:
        return None

    print(Fore.GREEN + "Server installation complete!" + Style.RESET_ALL)
    next_step("EULA and final steps", 5, 5)
    skip_eula = major_ver == 1 and inter_version <= 7 and version != "1.7.10"
    if skip_eula:
        print(Fore.RED + Style.BRIGHT + f"WARNING: EULA is not required for this version! {Fore.WHITE}(skipping process)" + Style.RESET_ALL)
    else:
        eula_choice = choice("Do you accept the Minecraft EULA (https://aka.ms/MinecraftEULA)?", ["Yes", "No"], "Yes")
        if eula_choice is None:
            return None
        if eula_choice == "Yes":
            write_eula_atomic(main_dir, True)
            print(Fore.GREEN + "EULA accepted!" + Style.RESET_ALL)
        else:
            print(Fore.YELLOW + "EULA not accepted; server will not start until eula=true is set." + Style.RESET_ALL)

    plugins_path = resolve_within_root(main_dir, "plugins")
    if not plugins_path.exists() and jar_select != "Vanilla":
        plugins_path.mkdir(parents=True, exist_ok=True)

    if platform.system() == "Windows":
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        server_basename = os.path.basename(os.path.normpath(main_dir)) or "minecraft-server"
        shortcut_path = os.path.join(desktop, f"{server_basename}.lnk")
        shortcut_choice = choice("Do you want to create a desktop shortcut?", ["Yes", "No"], "Yes")
        if shortcut_choice is None:
            return None
        if shortcut_choice == "Yes":
            print(Fore.CYAN + "Creating shortcut on your desktop..." + Style.RESET_ALL)
            create_shortcut(target=start_script, path=shortcut_path, arguments="")
            print(Fore.GREEN + "Shortcut created!" + Style.RESET_ALL)

    cls()
    print(Fore.GREEN + Style.BRIGHT + "Server installation complete!" + Style.RESET_ALL)
    start_choice = choice("Do you want to start the server now?", ["Yes", "No"], "Yes")
    if start_choice is None:
        return None
    if start_choice == "Yes":
        run_server(start_script, server_dir=main_dir)
    return main_dir


def next_step(title: str = "", step: int = 1, total_steps: int = 1, clear: bool = True) -> None:
    sleep(1)
    print(f"{Fore.YELLOW + Style.BRIGHT}Press enter to continue...{Style.RESET_ALL}")
    input()
    if clear:
        cls()
    print(f"{Fore.BLACK + Fore.WHITE}({step}/{total_steps}) " + Fore.MAGENTA + Style.BRIGHT + title + Style.RESET_ALL)


def _resolve_validated_dir(
    raw_dir: str | os.PathLike[str],
    label: str = "server_dir",
    error_cls: type[Exception] = ValidationError,
) -> Path:
    try:
        raw_str = os.fspath(raw_dir)
    except TypeError as exc:
        raise error_cls(f"{label} must be a string or PathLike") from exc
    if (
        not isinstance(raw_str, str)
        or not raw_str.strip()
        or any(ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F or c in ("\u2028", "\u2029") for c in raw_str)
    ):
        raise error_cls(f"{label} must be a valid non-empty path without control characters")
    if _has_invalid_path_colon(raw_str):
        raise error_cls(f"{label} must not contain alternate data stream or drive-relative colons")
    raw_path = Path(raw_str)
    abs_path = Path(os.path.abspath(raw_str))
    for ancestor in (raw_path, *raw_path.parents, abs_path, *abs_path.parents):
        if os.path.lexists(ancestor) and is_symlink_or_junction(ancestor):
            raise error_cls(f"Refusing to operate through symlink or junction ({label}): {ancestor}")
    resolved = abs_path.resolve()
    for ancestor in (resolved, *resolved.parents):
        if os.path.lexists(ancestor) and is_symlink_or_junction(ancestor):
            raise error_cls(f"Refusing to operate through symlink or junction ({label}): {ancestor}")
    return resolved


def run_server(
    start_script: str | os.PathLike[str] = "start.cmd",
    server_dir: str | os.PathLike[str] | None = None,
) -> subprocess.CompletedProcess[bytes] | subprocess.CompletedProcess[str]:
    """Resolve ``start_script`` inside ``server_dir`` and execute it with ``shell=False``."""
    base_dir = _resolve_validated_dir(
        server_dir if server_dir is not None else os.getcwd(),
        "server_dir",
        PathTraversalError,
    )
    raw_script = os.fspath(start_script)
    if not isinstance(raw_script, str) or not raw_script.strip():
        raise PathTraversalError("start_script must be a non-empty path")
    script_candidate = Path(raw_script)
    if script_candidate.is_absolute():
        if _has_invalid_path_colon(raw_script):
            raise PathTraversalError("start_script must not contain alternate data stream colons")
        for anc in (script_candidate, *script_candidate.parents):
            if os.path.lexists(anc) and is_symlink_or_junction(anc):
                raise PathTraversalError(f"Start script must not traverse symlinks or junctions: {anc}")
        resolved = script_candidate.resolve(strict=False)
        if not resolved.is_relative_to(base_dir):
            raise PathTraversalError(f"Start script escapes server directory: {resolved}")
    else:
        resolved = resolve_within_root(base_dir, script_candidate)

    if os.path.lexists(resolved) and is_symlink_or_junction(resolved):
        raise PathTraversalError(f"Start script must not be a symlink or junction: {resolved}")
    if not resolved.is_file():
        raise FileNotFoundError(f"Start script not found: {resolved}")
    suffix = resolved.suffix.lower()
    if suffix not in {".cmd", ".bat", ".sh"}:
        raise SecurityError(f"Unsupported start script extension: {resolved.name!r}")

    is_windows = platform.system() == "Windows"
    if suffix == ".sh":
        if is_windows:
            raise ValidationError(f"Cannot execute POSIX shell script on Windows: {resolved.name!r}")
        cmd = ["/bin/sh", str(resolved)]
    else:
        if not is_windows:
            raise ValidationError(f"Cannot execute Windows batch script on {platform.system()}: {resolved.name!r}")
        cmd = ["cmd.exe", "/c", str(resolved)]

    print("Starting server...")
    return subprocess.run(cmd, cwd=str(base_dir), shell=False, check=False)


def create_start_script(
    memory: int = 1,
    target_dir: str | os.PathLike[str] | None = None,
    java_path: str = "java",
    gui: str | bool = "--nogui",
) -> str:
    """Generate a validated start script in ``target_dir`` and return its absolute path."""
    if isinstance(memory, bool) or not isinstance(memory, int):
        raise ValidationError(f"memory must be an integer, got {type(memory).__name__}")
    jvm_cfg = validate_jvm_config(memory, memory)
    clean_java = _validate_java_path(java_path)
    gui_flag = _normalize_gui_flag(gui)

    root = _resolve_validated_dir(
        target_dir if target_dir is not None else os.getcwd(),
        "target_dir",
        ValidationError,
    )
    root.mkdir(parents=True, exist_ok=True)

    java_token = f'"{clean_java}"' if any(ch in clean_java for ch in (" ", "(", ")")) else clean_java
    flags = [
        java_token,
        f"-Xms{jvm_cfg['xms']}",
        f"-Xmx{jvm_cfg['xmx']}",
        *_AIKAR_FLAGS,
        "-jar",
        "server.jar",
    ]
    if gui_flag:
        flags.append(gui_flag)
    command_line = " ".join(flags)

    system = platform.system()
    if system == "Windows":
        script_path = resolve_within_root(root, "start.cmd")
        content = f"@echo off\n{command_line}\npause\n"
    elif system in ("Linux", "Darwin"):
        script_path = resolve_within_root(root, "start.sh")
        content = f"#!/usr/bin/env bash\nset -euo pipefail\nexec {command_line}\n"
    else:
        raise RuntimeError(f"Unsupported OS: {system}")

    tmp_path: Path | None = None
    tmp_handle = None
    try:
        tmp_handle = tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=str(script_path.parent),
            prefix=f".{script_path.name}.",
            suffix=".tmp",
            delete=False,
        )
        tmp_path = Path(tmp_handle.name)
        tmp_handle.write(content)
        tmp_handle.flush()
        os.fsync(tmp_handle.fileno())
        tmp_handle.close()
        tmp_handle = None
        os.replace(tmp_path, script_path)
        tmp_path = None
    except Exception:
        if tmp_handle is not None:
            tmp_handle.close()
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise

    if system in ("Linux", "Darwin"):
        os.chmod(script_path, 0o755)
    return str(script_path)


def cls() -> None:
    if platform.system() == "Windows":
        subprocess.run(["cmd.exe", "/c", "cls"], shell=False, check=False)
    else:
        subprocess.run(["clear"], shell=False, check=False)


def create_shortcut(path: str, target: str, arguments: str = "") -> None:
    if platform.system() != "Windows":
        raise RuntimeError("Desktop shortcuts are only supported on Windows")
    import win32com.client

    resolved_target = os.path.abspath(target)
    wd = os.path.dirname(resolved_target)
    shell = win32com.client.Dispatch("WScript.Shell")
    shortcut = shell.CreateShortCut(path)
    shortcut.Targetpath = resolved_target
    shortcut.Arguments = arguments
    shortcut.WorkingDirectory = wd
    shortcut.save()


def create_backup(
    server_dir: str | os.PathLike[str] | None = None,
    backup_dir: str | os.PathLike[str] | None = None,
    *,
    label: str | None = None,
) -> dict[str, Any]:
    """Create an atomic, verified backup archive using ``backup_manager``."""
    target_dir: str | os.PathLike[str] = server_dir if server_dir is not None else os.getcwd()
    print(Fore.CYAN + "Creating backup..." + Style.RESET_ALL)
    result = create_backup_atomic(target_dir, backup_dir=backup_dir, label=label)
    print(Fore.GREEN + f"Backup created: {result['name']}" + Style.RESET_ALL)
    return result


def restore_backup(
    backup_ref: str | os.PathLike[str] | None = None,
    server_dir: str | os.PathLike[str] | None = None,
    backup_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any] | None:
    """Restore a server directory atomically from ``backup_ref`` via ``backup_manager``."""
    target_dir: str | os.PathLike[str] = server_dir if server_dir is not None else os.getcwd()
    if backup_ref is None or (isinstance(backup_ref, str) and not backup_ref.strip()):
        available = list_backups(target_dir, backup_dir=backup_dir)
        if not available:
            print(Fore.YELLOW + "No backups found." + Style.RESET_ALL)
            return None
        print(Fore.CYAN + "Available backups:" + Style.RESET_ALL)
        for item in available:
            print(f"  - {item['name']} ({item['size_bytes']} bytes)")
        return None
    print(Fore.CYAN + f"Restoring backup {backup_ref}..." + Style.RESET_ALL)
    result = restore_backup_atomic(target_dir, backup_ref, backup_dir=backup_dir)
    print(Fore.GREEN + f"Backup restored: {result['backup_name']}" + Style.RESET_ALL)
    return result
