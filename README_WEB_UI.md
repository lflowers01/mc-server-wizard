# MC Server Wizard web UI

MC Server Wizard includes a local React interface and FastAPI backend for setting up and running Minecraft servers on Windows, macOS, and Linux. You can install server JARs, edit `server.properties`, manage plugins, and restore backups from your browser.

## Running the app

You need Python 3.10+ and Node.js 16+ with npm 8+.

Install Python dependencies and start the FastAPI backend from the repository root:

```bash
pip install -r requirements.txt
uvicorn api.main:app --host 127.0.0.1 --port 8000
```

In a second terminal, install frontend packages once (`cd frontend && npm install`), then start the React app:

```bash
cd frontend && npm start
```

The backend listens on `http://127.0.0.1:8000` and the React dev server opens at `http://localhost:3000`. CORS allows both `localhost` and `127.0.0.1` on ports `3000` and `8000`.

If you want to inspect the browser interface without starting a dev server, open `frontend/demo.html` directly in your browser. It loads a standalone preview of all 4 views with sample server telemetry, install controls, plugin cards, and backup modals.

## Supported Minecraft tracks and Java runtimes

`src/validation.py` and `src/fetch_versions.py` check the target Minecraft release against the required Java runtime before provisioning a server JAR or writing launch scripts.

| Minecraft track | Required Java runtime | Engine notes |
| --- | --- | --- |
| `26.1` through `26.4` (2026 drops) | Java 25 LTS | Uses PaperMC v3 and Purpur v2 download APIs; supports Paper, Purpur, Spigot, CraftBukkit, and Vanilla (Pufferfish supports `1.17` through `1.21.11`) |
| `1.20.5` through `1.21.11` | Java 21 LTS | Supports Paper, Purpur, Pufferfish, Spigot, CraftBukkit, and Vanilla |
| `1.18.2` through `1.20.4` | Java 17 LTS | Supports all 6 server engines |
| `1.17.1` | Java 16 | Earliest release track with Pufferfish support |
| `1.16.5` | Java 8 | Supports Paper, Purpur, Spigot, CraftBukkit, and Vanilla (Pufferfish requires `1.17+`) |

## Web UI views

The interface has 4 views in the top navigation bar:

### Dashboard

Displays live telemetry tiles for run state, engine and version, memory allocation, TCP port, world folder, and installed plugin count. Includes a readiness checklist for JAR and EULA state, start/stop/EULA lifecycle actions, and a preset-assisted `server.properties` dialog.

### Install Wizard

Filters releases by version track (`All Versions`, `2026 Drops (26.x)`, `1.21 Series`, and `1.20 & Older`) and provides engine cards for Paper, Purpur, Pufferfish, Spigot, CraftBukkit, and Vanilla. Includes RAM presets (`2`, `4`, `8`, `16`, `32`, and `64` GB plus a `1` to `64` GB slider) and a live JVM command preview before installing.

### Plugin Manager

Searches the built-in Bukkit and Spigot catalog and filters plugins by source (`spigot` or `bukkit`) and enabled state. From the installed list, you can toggle plugins between `.jar` and `.jar.disabled`, run update checks, or delete a plugin and its metadata.

### Backup Manager

Creates atomic `.zip` snapshots with optional quick labels (such as `pre-26.4-upgrade`), shows archive sizes and copyable SHA-256 digests, and runs restores through a rollback-safe restore modal.

## Workspace isolation and validation

Server files default to `server_workspace/` inside the repository. Set `MC_WIZARD_SERVER_DIR` to store worlds, JARs, plugins, and backups in an external folder. To protect repository files, the backend blocks `MC_WIZARD_SERVER_DIR` when it points to the repository root or to repository source subdirectories (such as `api/`, `src/`, `frontend/`, or `tests/`).

Every path, config write, and archive goes through `src/security.py` and `src/validation.py`:

- `resolve_within_root` rejects `..` traversal, symlinks, and NTFS junctions that escape `MC_WIZARD_SERVER_DIR`.
- `validate_safe_identifier` and `validate_safe_filename` block path separators, colons, Windows reserved device names, and unexpected file extensions.
- `safe_extract_zip` enforces file-count, byte-size, and compression-ratio limits while blocking zip-slip paths and symlink entries.
- `validate_port` enforces unprivileged port bounds (`1024` to `65535`) and blocks reserved port `4321`; `validate_jvm_config` rejects unsafe JVM agent flags.
- `write_eula_atomic` and `write_server_properties_atomic` write via temp files with `fsync` and atomic `os.replace` swaps so interrupted writes don't corrupt configs.

Backups use the same atomic pattern. `POST /api/backup/create` writes a verified zip snapshot with a SHA-256 digest, and `POST /api/backup/restore` stages a rollback copy before extracting so a failed restore leaves the server directory intact.

## Accessibility

Both the React app (`frontend/src/`) and standalone preview (`frontend/demo.html`) enforce `WCAG >= 4.5:1` text contrast across light cards, dark navigation bars, warning cards, and status badges.

Every page supports full keyboard control:

- `Tab` moves through the skip-to-content link (`#main-content`), primary navigation, labeled form controls, and action buttons with visible `:focus-visible` outlines.
- `Tab` and `Shift+Tab` stay trapped inside open modal dialogs, `ArrowLeft`/`ArrowRight`/`Home`/`End` navigate preview tabs, and `Esc` closes the `server.properties` dialog and backup confirmation modal while returning focus to the trigger button.
- Polite and assertive ARIA live regions (`role="status"` and `role="alert"`) announce install progress, config saves, plugin updates, and backup results, and range inputs expose `aria-valuetext`.

## API endpoints

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Check API health, version, and active `server_dir` |
| `GET` | `/api/versions` | List supported Minecraft versions and server JAR engines |
| `GET` | `/api/server/status` | Read run state, engine, version, port, memory, EULA state, and plugin count |
| `POST` | `/api/server/install` | Provision `server.jar`, `eula.txt`, `server.properties`, and OS start script |
| `GET` / `PUT` | `/api/server/properties` | Read or atomically update `server.properties` |
| `POST` | `/api/server/eula` | Record explicit `eula=true` acceptance |
| `POST` | `/api/server/start` / `/api/server/stop` | Start or stop the server lifecycle state |
| `POST` | `/api/plugins/search` | Search the Bukkit and Spigot plugin catalog |
| `GET` / `POST` | `/api/plugins/list` / `/api/plugins/install` | List installed plugins or install a plugin |
| `POST` | `/api/plugins/toggle` | Enable or disable an installed plugin (`.jar` / `.jar.disabled`) |
| `POST` | `/api/plugins/update` | Check installed plugins for available updates |
| `DELETE` | `/api/plugins/{plugin_name}` | Delete a plugin JAR and its metadata |
| `GET` / `POST` | `/api/backup/list` / `/api/backup/create` | List archives with SHA-256 digests or create an atomic zip backup |
| `POST` / `DELETE` | `/api/backup/restore` / `/api/backup/{backup_name}` | Restore a backup with rollback staging or delete an archive |

## Offline test suite

Run the backend security, validation, API, backup, WCAG contrast, DOM, and prose tests offline:

```bash
python -m pytest -q
```

All tests run against temporary directories and local fixtures, so you don't need a network connection or a running Minecraft server.
