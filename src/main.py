"""Interactive CLI entry point for mc-server-wizard."""

from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Callable, Mapping

from colorama import Fore, Style
from prompt_toolkit import prompt
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.formatted_text import FormattedText

_SHARED_SRC_MODULES = (
    "security",
    "validation",
    "backup_manager",
    "downloads",
    "fetch_versions",
    "utils",
    "plugin_manager",
    "install_server",
    "main",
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
    from src import install_server, plugin_manager
    from src.backup_manager import BackupError
    from src.security import SecurityError, _ensure_src_pkg
    from src.utils import choice
    from src.validation import ValidationError
except ImportError:
    import install_server
    import plugin_manager
    from backup_manager import BackupError
    from security import SecurityError, _ensure_src_pkg
    from utils import choice
    from validation import ValidationError

_src_pkg_post = _ensure_src_pkg(__file__)
sys.modules["main"] = sys.modules[__name__]
sys.modules["src.main"] = sys.modules[__name__]
setattr(_src_pkg_post, "main", sys.modules[__name__])
for _mod_name in _SHARED_SRC_MODULES:
    _pkg_key = f"src.{_mod_name}"
    _mod_obj = sys.modules.get(_pkg_key) or sys.modules.get(_mod_name)
    if _mod_obj is not None:
        sys.modules[_mod_name] = _mod_obj
        sys.modules[_pkg_key] = _mod_obj
        setattr(_src_pkg_post, _mod_name, _mod_obj)

_SERVER_MARKER_NAMES: tuple[str, ...] = ("plugins", "server.jar", "eula.txt", "start.cmd", "start.sh")

COMMAND_HIERARCHY: dict[str, Command] = {}
command_list: dict[str, Command] = {}


def quit_program() -> None:
    sys.exit()


def chelp(commands: Mapping[str, Command] | None = None) -> None:
    active_commands = commands if commands is not None else COMMAND_HIERARCHY
    print(Fore.WHITE + Style.BRIGHT + "Commands:" + Style.RESET_ALL)
    for cmd in active_commands.values():
        print(
            Fore.GREEN + str(cmd.name),
            Fore.WHITE + "-",
            Fore.YELLOW + str(cmd.description),
        )


class Command:
    """CLI command descriptor supporting aliases and optional user arguments."""

    def __init__(
        self,
        name: str,
        bind: Callable[..., object] | None,
        description: str,
        args: object = None,
        alias: list[str] | None = None,
        *,
        requires_arg: bool = False,
        accepts_arg: bool = False,
        missing_arg_message: str | None = None,
    ) -> None:
        self.name = name
        self.action = bind
        self.description = description
        self.args = args
        self.alias = list(alias) if alias is not None else None
        self.requires_arg = requires_arg
        self.accepts_arg = accepts_arg or requires_arg
        self.missing_arg_message = missing_arg_message

    def execute(self, ref: str | None = None) -> object:
        if self.action is None:
            print(Fore.RED + "Command not set" + Style.RESET_ALL)
            return None
        cleaned_ref = ref.strip() if isinstance(ref, str) else ref
        if self.requires_arg and not cleaned_ref:
            msg = self.missing_arg_message or f"Please specify an argument for {self.name}"
            print(f"{Fore.RED}{msg}{Style.RESET_ALL}")
            return None
        if not self.accepts_arg and cleaned_ref is not None and cleaned_ref != "":
            print(f"{Fore.RED}Command '{self.name}' does not accept arguments.{Style.RESET_ALL}")
            return None
        if self.accepts_arg:
            if cleaned_ref is not None and cleaned_ref != "":
                return self.action(cleaned_ref)
            if self.args is not None:
                return self.action(self.args)
            return self.action()
        if self.args is None:
            return self.action()
        return self.action(self.args)


def completer(text: str, state: int) -> str | None:
    options = [name for name in command_list if name.startswith(text)]
    if state < len(options):
        return options[state]
    return None


def _strip_matching_quotes(value: str) -> str:
    stripped = value.strip()
    if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in ('"', "'"):
        return stripped[1:-1].strip()
    return stripped


def parse_command_input(
    raw_input: str,
    commands: Mapping[str, Command],
) -> tuple[str | None, str | None]:
    """Parse a CLI line into ``(command_key, arg)`` using longest word-boundary prefix matching."""
    if not isinstance(raw_input, str):
        return None, None
    stripped = raw_input.strip()
    if not stripped:
        return None, None
    lowered = stripped.lower()
    for key in sorted(commands.keys(), key=len, reverse=True):
        key_lower = key.lower()
        if lowered == key_lower:
            return key, None
        if lowered.startswith(key_lower) and len(stripped) > len(key_lower) and stripped[len(key_lower)].isspace():
            arg = _strip_matching_quotes(stripped[len(key_lower):])
            return key, (arg if arg else None)
    return lowered, None


def build_command_hierarchy(root_dir: str) -> tuple[dict[str, Command], dict[str, Command]]:
    """Construct the primary command hierarchy and alias lookup table for ``root_dir``."""
    start_script_name = "start.cmd" if os.name == "nt" else "start.sh"
    plugins_dir = os.path.join(root_dir, "plugins")

    def _plugin_action(attr_name: str, *default_args: object) -> Callable[..., object]:
        def _runner(*call_args: object) -> object:
            plugin_manager.set_root(root_dir)
            fn = getattr(plugin_manager, attr_name)
            return fn(*(call_args if call_args else default_args))

        return _runner

    hierarchy: dict[str, Command] = {}
    hierarchy.update(
        {
            "help": Command(name="help", description="Shows this help message", bind=lambda: chelp(hierarchy)),
            "start": Command(
                name="start",
                description="Starts the server",
                bind=lambda: install_server.run_server(start_script_name, server_dir=root_dir),
            ),
            "update plugins": Command(
                name="update plugins",
                description="Updates all plugins",
                bind=_plugin_action("update_plugin_yml", plugins_dir),
                alias=["update plugin", "plugin update", "plugins update"],
            ),
            "install plugin": Command(
                name="install plugin",
                description="Installs a plugin",
                bind=_plugin_action("plugin_install_process"),
                requires_arg=True,
                missing_arg_message="Please specify a plugin name",
            ),
            "list plugins": Command(
                name="list plugins",
                description="Lists all plugins",
                bind=_plugin_action("list_plugins"),
                alias=["plugins list", "list plugin", "plugin list"],
            ),
        "create backup": Command(
            name="create backup",
            description="Creates a backup of your server files",
            bind=lambda label=None: install_server.create_backup(server_dir=root_dir, label=label),
            accepts_arg=True,
            alias=["backup create", "make backup", "backup make", "backup"],
        ),
        "restore backup": Command(
            name="restore backup",
            description="Restores server files from a backup archive",
            bind=lambda backup_ref=None: install_server.restore_backup(backup_ref, server_dir=root_dir),
            accepts_arg=True,
            alias=["backup restore", "restore"],
            missing_arg_message="Please specify a backup name",
        ),
        "clear": Command(
            name="clear",
            description="Clears the console",
            bind=install_server.cls,
            alias=["cls"],
        ),
            "delete plugin": Command(
                name="delete plugin",
                description="Deletes selected plugins",
                bind=_plugin_action("delete_plugin"),
                alias=["plugin delete", "delete plugins", "plugins delete"],
                requires_arg=True,
                missing_arg_message="Please specify a plugin name",
            ),
            "exit": Command(
                name="exit",
                description="Exits the program",
                bind=quit_program,
                alias=["quit"],
            ),
            "disable plugin": Command(
                name="disable plugin",
                description="Disables/enables a plugin",
                bind=_plugin_action("disable_plugin"),
                alias=[
                    "plugin disable",
                    "disable plugins",
                    "plugins disable",
                    "plugin enable",
                    "enable plugin",
                    "enable plugins",
                    "plugins enable",
                ],
                requires_arg=True,
                missing_arg_message="Please specify a plugin name",
            ),
        }
    )
    lookup: dict[str, Command] = {}
    for command in hierarchy.values():
        lookup[command.name] = command
        if command.alias is not None:
            for alias_name in command.alias:
                lookup[alias_name] = command
    return hierarchy, lookup


def _is_server_installed(root_dir: str | os.PathLike[str]) -> bool:
    """Return True when ``root_dir`` already contains a provisioned server workspace."""
    root = Path(root_dir)
    return any((root / marker).exists() for marker in _SERVER_MARKER_NAMES)


def main() -> None:
    global COMMAND_HIERARCHY, command_list
    if getattr(sys, "frozen", False):
        os.chdir(os.path.abspath(os.path.dirname(sys.executable)))

    if not _is_server_installed(os.getcwd()):
        files = os.listdir()
        if len(files) > 1:
            print(f"{Fore.RED}Directory must be empty!{Style.RESET_ALL}")
            try:
                input("Press enter to exit...")
            except (EOFError, KeyboardInterrupt):
                pass
            sys.exit()
        try:
            create_choice = choice(f"Do you want to create the server in this directory? ({os.getcwd()})", ["Yes", "No"])
        except (EOFError, KeyboardInterrupt):
            return
        if create_choice == "Yes":
            installed_dir = install_server.install_server()
            if installed_dir is None:
                print(f"{Fore.YELLOW}Server installation cancelled.{Style.RESET_ALL}")
                return
        else:
            print("Please put this program in the directory you want to create the server in")
            sys.exit()

    root_dir = os.getcwd()
    plugin_manager.set_root(root_dir)
    COMMAND_HIERARCHY, command_list = build_command_hierarchy(root_dir)
    word_completer = WordCompleter(list(COMMAND_HIERARCHY.keys()), ignore_case=True)

    while True:
        try:
            user_input = prompt(FormattedText([("fg:ansiblue", ">>> ")]), completer=word_completer)
        except (EOFError, KeyboardInterrupt):
            print()
            break
        cmd_key, query = parse_command_input(user_input, command_list)
        if cmd_key is None:
            continue
        if cmd_key in command_list:
            try:
                command_list[cmd_key].execute(query)
            except (EOFError, KeyboardInterrupt):
                print()
                break
            except (SecurityError, ValidationError, BackupError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
                print(f"{Fore.RED}Error: {exc}{Style.RESET_ALL}")
        else:
            print(Fore.RED + "Command not found" + Style.RESET_ALL)


if __name__ == "__main__":
    main()
