from __future__ import annotations

import sys
from urllib.parse import urlparse
from colorama import Fore

try:
    import src as _src_pkg
except ImportError:
    _src_pkg = sys.modules.get("src")
_fv_mod = sys.modules.get("src.fetch_versions") or sys.modules.get("fetch_versions")
if _fv_mod is not None:
    sys.modules["fetch_versions"] = _fv_mod
    if _src_pkg is not None:
        sys.modules["src.fetch_versions"] = _fv_mod
        setattr(_src_pkg, "fetch_versions", _fv_mod)

try:
    from src.fetch_versions import _ensure_src_pkg, check_valid_version, fetch_link, get_java_link, latest_mc_version
except ImportError:
    from fetch_versions import _ensure_src_pkg, check_valid_version, fetch_link, get_java_link, latest_mc_version

_src_pkg = _ensure_src_pkg(__file__)
sys.modules["utils"] = sys.modules[__name__]
sys.modules["src.utils"] = sys.modules[__name__]
setattr(_src_pkg, "utils", sys.modules[__name__])

__all__ = [
    "is_valid_url",
    "text",
    "choice",
    "checkbox",
    "latest_mc_version",
    "check_valid_version",
    "fetch_link",
    "get_java_link",
]


def is_valid_url(url: str) -> bool:
    if not isinstance(url, str) or not url:
        return False
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return False
    try:
        result = urlparse(url)
        port = result.port
    except ValueError:
        return False
    if result.scheme.lower() not in ("http", "https"):
        return False
    if not result.netloc or not result.hostname:
        return False
    if port is not None and not (1 <= port <= 65535):
        return False
    return True


def text(q: str, default: str | None = None) -> str | None:
    import inquirer

    questions = [inquirer.Text("text", message=q + Fore.YELLOW, default=default)]
    answers = inquirer.prompt(questions)
    if answers is None:
        return None
    return answers.get("text")


def choice(
    q: str,
    options: list[str] | None = None,
    default: str | None = None,
    return_index: bool = False,
) -> str | int | None:
    import inquirer

    opts = list(options) if options is not None else []
    if not opts:
        raise ValueError("options must not be empty")
    use_indexed = return_index and len(set(opts)) != len(opts)
    choices_arg: list[str] | list[tuple[str, int]] = (
        [(label, idx) for idx, label in enumerate(opts)] if use_indexed else opts
    )
    default_arg: str | int | None = default
    if use_indexed and isinstance(default, str) and default in opts:
        default_arg = opts.index(default)
    questions = [inquirer.List("choice", message=q, choices=choices_arg, default=default_arg)]
    answers = inquirer.prompt(questions)
    if answers is None:
        return None
    selected = answers.get("choice")
    if selected is None:
        return None
    if return_index:
        if use_indexed and isinstance(selected, int) and not isinstance(selected, bool):
            return selected
        return opts.index(selected)
    return selected


def checkbox(
    q: str,
    options: list[str] | None = None,
    default: list[str] | None = None,
) -> list[str] | None:
    import inquirer

    opts = list(options) if options is not None else []
    if not opts:
        raise ValueError("options must not be empty")
    questions = [inquirer.Checkbox("choice", message=q, choices=opts, default=default)]
    answers = inquirer.prompt(questions)
    if answers is None:
        return None
    return answers.get("choice")
