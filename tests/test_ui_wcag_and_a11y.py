"""Offline WCAG contrast, visual-DOM, import, accessibility, and prose tests."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"
FRONTEND_SRC = FRONTEND_DIR / "src"
COOK_AUDIT = (
    Path.home()
    / ".agents"
    / "skills"
    / "relentless-goal"
    / "scripts"
    / "cook_audit.py"
)

CONTRAST_TARGETS = [
    FRONTEND_SRC / "styles" / "App.css",
    FRONTEND_DIR / "demo.html",
    FRONTEND_DIR / "index.html",
    FRONTEND_DIR / "public" / "index.html",
    FRONTEND_SRC / "pages" / "PluginManager.js",
    FRONTEND_SRC / "pages" / "BackupManager.js",
    FRONTEND_SRC / "pages" / "ServerDashboard.js",
    FRONTEND_SRC / "pages" / "ServerInstallation.js",
]

VISUAL_DOM_TARGETS = [
    FRONTEND_DIR / "demo.html",
    FRONTEND_DIR / "index.html",
    FRONTEND_DIR / "public" / "index.html",
    FRONTEND_SRC / "styles" / "App.css",
    FRONTEND_SRC / "App.js",
    FRONTEND_SRC / "components" / "Header.js",
    FRONTEND_SRC / "pages" / "ServerDashboard.js",
    FRONTEND_SRC / "pages" / "ServerInstallation.js",
    FRONTEND_SRC / "pages" / "PluginManager.js",
    FRONTEND_SRC / "pages" / "BackupManager.js",
]

PAGE_FILES = [
    FRONTEND_SRC / "pages" / "ServerDashboard.js",
    FRONTEND_SRC / "pages" / "ServerInstallation.js",
    FRONTEND_SRC / "pages" / "PluginManager.js",
    FRONTEND_SRC / "pages" / "BackupManager.js",
]

PROSE_TARGETS = [
    REPO_ROOT / "README_WEB_UI.md",
    REPO_ROOT / "README.MD",
]


def _run_cook_audit(*args: str) -> tuple[subprocess.CompletedProcess[str], dict]:
    assert COOK_AUDIT.is_file(), f"cook_audit.py not found at {COOK_AUDIT}"
    proc = subprocess.run(
        [sys.executable, "-I", "-B", str(COOK_AUDIT), "--json", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    payload = json.loads(proc.stdout)
    return proc, payload


def _read(path: Path) -> str:
    assert path.is_file(), f"Expected file does not exist: {path}"
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "target",
    CONTRAST_TARGETS,
    ids=[str(p.relative_to(REPO_ROOT)).replace("\\", "/") for p in CONTRAST_TARGETS],
)
def test_wcag_contrast_gate(target: Path) -> None:
    """Verify WCAG AA >= 4.5:1 contrast via cook_audit.py check-contrast."""
    proc, payload = _run_cook_audit("check-contrast", str(target), "--min-ratio", "4.5")
    assert proc.returncode == 0, f"check-contrast failed for {target}: {proc.stdout}\n{proc.stderr}"
    assert payload["passed"] is True
    assert payload["errors"] == []
    assert payload["pairs_checked"] >= 1
    assert payload["min_observed_ratio"] is not None
    assert payload["min_observed_ratio"] >= 4.5


@pytest.mark.parametrize(
    "target",
    VISUAL_DOM_TARGETS,
    ids=[str(p.relative_to(REPO_ROOT)).replace("\\", "/") for p in VISUAL_DOM_TARGETS],
)
def test_visual_dom_gate(target: Path) -> None:
    """Verify static visual-DOM hygiene via cook_audit.py check-visual-dom."""
    proc, payload = _run_cook_audit("check-visual-dom", str(target))
    assert proc.returncode == 0, f"check-visual-dom failed for {target}: {proc.stdout}\n{proc.stderr}"
    assert payload["passed"] is True
    assert payload["errors"] == []


def _resolve_relative_import(source_file: Path, specifier: str) -> Path | None:
    base = (source_file.parent / specifier).resolve()
    candidates = [
        base,
        base.with_suffix(".js"),
        base.with_suffix(".jsx"),
        base.with_suffix(".css"),
        base / "index.js",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _package_name(specifier: str) -> str:
    parts = specifier.split("/")
    if specifier.startswith("@") and len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return parts[0]


def test_frontend_imports_resolve_and_no_uninstalled_packages() -> None:
    """Every relative JS/CSS import resolves on disk and only declared packages are imported."""
    pkg = json.loads(_read(FRONTEND_DIR / "package.json"))
    declared = set(pkg.get("dependencies", {})) | set(pkg.get("devDependencies", {}))
    assert "react-router-bootstrap" not in declared

    js_files = sorted(FRONTEND_SRC.rglob("*.js"))
    assert len(js_files) >= 6

    import_re = re.compile(
        r"""(?:import\s+(?:[\s\S]*?\s+from\s+)?|require\s*\(\s*)['"]([^'"]+)['"]"""
    )

    for js_file in js_files:
        content = _read(js_file)
        assert "react-router-bootstrap" not in content, f"Uninstalled package referenced in {js_file}"
        for match in import_re.finditer(content):
            specifier = match.group(1)
            if specifier.startswith((".", "/")):
                resolved = _resolve_relative_import(js_file, specifier)
                assert resolved is not None, (
                    f"Broken relative import '{specifier}' in {js_file.relative_to(REPO_ROOT)}"
                )
            else:
                pkg_name = _package_name(specifier)
                assert pkg_name in declared, (
                    f"Uninstalled package '{pkg_name}' imported as '{specifier}' "
                    f"in {js_file.relative_to(REPO_ROOT)}"
                )


def test_landmarks_skip_links_and_navigation_semantics() -> None:
    """Verify skip-link, main landmark, nav aria-label, toggler aria-label, and focus-visible."""
    header_js = _read(FRONTEND_SRC / "components" / "Header.js")
    app_js = _read(FRONTEND_SRC / "App.js")
    app_css = _read(FRONTEND_SRC / "styles" / "App.css")
    demo_html = _read(FRONTEND_DIR / "demo.html")

    # Skip links to #main-content
    assert re.search(r'<a\b[^>]*href=["\']#main-content["\'][^>]*className=["\'][^"\']*skip-link', header_js)
    assert re.search(r'<a\b[^>]*href=["\']#main-content["\'][^>]*class=["\'][^"\']*skip-link', demo_html)

    # Main landmark with id='main-content' and tabIndex={-1} / tabindex='-1'
    assert re.search(r'<main\b[^>]*id=["\']main-content["\'][^>]*tabIndex=\{-1\}', app_js)
    assert re.search(r'<main\b[^>]*id=["\']main-content["\'][^>]*tabindex=["\']-1["\']', demo_html)

    # Primary navigation aria-label
    assert re.search(r'aria-label=["\']Primary navigation["\']', header_js)
    assert re.search(r'<nav\b[^>]*aria-label=["\']Primary navigation["\']', demo_html)

    # Navigation toggler aria-label
    assert re.search(r'<Navbar\.Toggle\b[^>]*aria-label=["\'][^"\']+["\']', header_js, re.DOTALL)
    assert re.search(
        r'<button\b[^>]*class=["\'][^"\']*navbar-toggler[^"\']*["\'][^>]*aria-label=["\'][^"\']+["\']',
        demo_html,
        re.DOTALL,
    )

    # :focus-visible outline on light and dark navbar surfaces in App.css and demo.html
    focus_re = re.compile(r":focus-visible\s*\{[^}]*outline\s*:", re.DOTALL)
    assert focus_re.search(app_css), "Missing :focus-visible outline in App.css"
    assert focus_re.search(demo_html), "Missing :focus-visible outline in demo.html"
    assert re.search(r"\.mc-navbar\s+:focus-visible[^{]*\{[^}]*#f8fafc", app_css, re.DOTALL)
    assert re.search(r"\.navbar\s+:focus-visible[^{]*\{[^}]*#f8fafc", demo_html, re.DOTALL)
    assert "navbar-dark" in header_js and "navbar-toggler-icon" in app_css
    assert ".mc-warning-card .card-body" in app_css
    for warn_page in ("BackupManager.js", "PluginManager.js", "ServerDashboard.js"):
        assert "mc-warning-card" in _read(FRONTEND_SRC / "pages" / warn_page)


def test_dialog_escape_handlers_and_range_aria_valuetext() -> None:
    """Verify Escape key handlers on modal dialogs and aria-valuetext on range inputs."""
    for page_name in ("ServerDashboard.js", "BackupManager.js"):
        src = _read(FRONTEND_SRC / "pages" / page_name)
        assert re.search(r'role=["\']dialog["\']', src), f"Missing role='dialog' in {page_name}"
        assert re.search(r'aria-modal=["\']true["\']', src), f"Missing aria-modal='true' in {page_name}"
        assert re.search(r"key\s*===\s*['\"]Escape['\"]", src), f"Missing Escape handler in {page_name}"
        assert "addEventListener('keydown'" in src or 'addEventListener("keydown"' in src
        assert "removeEventListener('keydown'" in src or 'removeEventListener("keydown"' in src
        assert "addEventListener('focusin'" in src, f"Missing focusin containment in {page_name}"
        assert "setAttribute('inert'" in src, f"Missing inert background isolation in {page_name}"
        assert "document.body.contains(" in src, f"Missing detached-trigger check in {page_name}"

    backups_js = _read(FRONTEND_SRC / "pages" / "BackupManager.js")
    assert "triggerType: prev?.type" in backups_js

    install_js = _read(FRONTEND_SRC / "pages" / "ServerInstallation.js")
    demo_html = _read(FRONTEND_DIR / "demo.html")
    assert "addEventListener('focusin'" in demo_html
    assert "setAttribute('inert'" in demo_html
    assert "document.body.contains(" in demo_html
    assert 'button[aria-controls="settings-panel"]:not([disabled])' in demo_html
    assert "demo-settings-panel" not in demo_html
    assert re.search(r"<Form\.Range\b[^>]*aria-valuetext=", install_js, re.DOTALL)
    assert re.search(r'<input\b[^>]*type=["\']range["\'][^>]*aria-valuetext=', demo_html, re.DOTALL)


@pytest.mark.parametrize(
    "page_file",
    PAGE_FILES,
    ids=[p.name for p in PAGE_FILES],
)
def test_live_regions_across_all_pages(page_file: Path) -> None:
    """All 4 pages expose status/alert live regions for screen readers."""
    src = _read(page_file)
    assert re.search(r'aria-live=["\']polite["\']', src), f"Missing aria-live='polite' in {page_file.name}"
    assert re.search(r'role=["\']status["\']', src), f"Missing role='status' in {page_file.name}"
    assert re.search(r'role=["\']alert["\']', src), f"Missing role='alert' in {page_file.name}"


@pytest.mark.parametrize(
    "target",
    [*PAGE_FILES, FRONTEND_DIR / "demo.html"],
    ids=[p.name for p in [*PAGE_FILES, FRONTEND_DIR / "demo.html"]],
)
def test_every_label_matches_a_form_control_id(target: Path) -> None:
    """Every <label>/<Form.Label> for/htmlFor matches an input/select/range id in the file."""
    src = _read(target)
    label_targets = re.findall(
        r"<(?:label|Form\.Label)\b[^>]*?(?:htmlFor|for)=[\"']([^\"']+)[\"']",
        src,
        re.DOTALL,
    )
    assert len(label_targets) >= 1, f"Expected at least one labeled control in {target.name}"

    control_ids = set(
        re.findall(
            r"<(?:input|select|textarea|Form\.Control|Form\.Select|Form\.Range)\b[^>]*?\bid=[\"']([^\"']+)[\"']",
            src,
            re.DOTALL,
        )
    )
    missing = [lbl_id for lbl_id in label_targets if lbl_id not in control_ids]
    assert not missing, f"Unmatched label target id(s) in {target.name}: {missing}"


@pytest.mark.parametrize(
    "doc_path",
    PROSE_TARGETS,
    ids=[p.name for p in PROSE_TARGETS],
)
def test_readme_prose_gate(doc_path: Path) -> None:
    """README_WEB_UI.md and README.MD pass cook_audit.py check-prose with 0 errors."""
    proc, payload = _run_cook_audit("check-prose", str(doc_path))
    assert proc.returncode == 0, f"check-prose failed for {doc_path}: {proc.stdout}\n{proc.stderr}"
    assert payload["passed"] is True
    assert payload["errors"] == []
    assert payload["violations"] == []


def test_control_deck_ui_and_minecraft_26_4_coverage() -> None:
    """Redesigned Control Deck UI exposes Minecraft 26.4, Java 25 LTS, and operator controls."""
    client_js = _read(FRONTEND_SRC / "api" / "client.js")
    header_js = _read(FRONTEND_SRC / "components" / "Header.js")
    dash_js = _read(FRONTEND_SRC / "pages" / "ServerDashboard.js")
    install_js = _read(FRONTEND_SRC / "pages" / "ServerInstallation.js")
    plugins_js = _read(FRONTEND_SRC / "pages" / "PluginManager.js")
    backups_js = _read(FRONTEND_SRC / "pages" / "BackupManager.js")
    app_css = _read(FRONTEND_SRC / "styles" / "App.css")
    demo_html = _read(FRONTEND_DIR / "demo.html")

    assert ":root" not in app_css
    assert "LATEST_MC_VERSIONS" in client_js
    assert "getRequiredJavaVersion" in client_js
    assert "26.4" in client_js and "1.21.11" in client_js
    assert "26.4" in header_js and "Java 25" in header_js
    assert "mc-stat-tile" in dash_js
    assert "26.4" in install_js and "mc-engine-card" in install_js and "mc-cmd-preview" in install_js
    assert "WorldEdit" in plugins_js and "LuckPerms" in plugins_js
    assert 'aria-label="Filter plugins by source"' in plugins_js
    assert 'aria-label="Filter plugins by state"' in plugins_js
    assert "<Alert" not in install_js
    assert "getEngineCompatibilityError" in install_js
    assert "event.key === 'Tab'" in dash_js and "event.key === 'Tab'" in backups_js
    assert "pre-26.4-upgrade" in backups_js
    assert "26.4" in demo_html and "Java 25" in demo_html and "1.21.11" in demo_html
    assert 'aria-label="Filter plugins by state"' in demo_html
    assert "ArrowRight" in demo_html and "ArrowLeft" in demo_html and "event.key === 'Tab'" in demo_html
