# MC Server Wizard

*CS50 Final Project*

### Table of contents

- [Introduction](#introduction)
- [Features](#features)
- [Compatibility](#compatibility)
- [Installation](#installation)
- [Troubleshooting](#troubleshooting)
- [Usage](#usage)
- [Building from source](#building-from-source)
- [Web UI](#web-ui)

### Introduction

MC Server Wizard is a CLI and browser tool that installs and manages local Minecraft servers. I originally built it for my CS50 Final Project so you don't have to wire up JAR downloads, Java checks, EULA files, start scripts, and plugins by hand, and later added a FastAPI + React web app (documented in [README_WEB_UI.md](README_WEB_UI.md)).

[Watch the original CLI video demo](https://youtu.be/qC2HDNDb-4Y)

### Features

- Guided server installation across Vanilla, Paper, Spigot, CraftBukkit, Purpur (`1.14+`), and Pufferfish (`1.17` through `1.21.11`) for Minecraft `1.16.5` through `1.21.11` and 2026 drops `26.1` through `26.4`.
- Java runtime validation from Java 8 through Java 25 LTS, live JVM command generation, and preset-assisted `server.properties` editing.
- Browser interface with a live Dashboard, Install Wizard, Plugin Manager, and Backup Manager, plus a standalone `frontend/demo.html` preview.
- Plugin catalog search, source filters, installation, enable/disable toggling, update checks, and deletion.
- Atomic `.zip` backups with SHA-256 digests and rollback-safe restore staging.

### Compatibility

The packaged CLI `.exe` targets Windows. If you run the web UI from source, the FastAPI backend and React frontend run on Windows, macOS, and Linux with Python 3.10+ and Node.js 16+.

Supported Minecraft tracks and Java runtimes:

- `26.1` through `26.4` (2026 drops): Java 25 LTS (PaperMC v3 and Purpur v2 supported)
- `1.20.5` through `1.21.11`: Java 21 LTS
- `1.18.2` through `1.20.4`: Java 17 LTS
- `1.17.1`: Java 16
- `1.16.5`: Java 8

Supported server engines: Vanilla, Paper, Spigot, CraftBukkit, Purpur (`1.14+`), and Pufferfish (`1.17` through `1.21.11`).

### Installation

1. Download the `.exe` from the [Releases](https://github.com/lflowers01/mc-server-wizard/releases) tab.
2. Put the executable in an empty directory.
3. Run it and follow the prompts.

To run the browser UI and FastAPI backend from source instead, see [README_WEB_UI.md](README_WEB_UI.md).

### Troubleshooting

If installation fails, check these items:

- Make sure the target directory is empty, including hidden files.
- Run the terminal or `.exe` as an administrator if Windows blocks file writes.
- Avoid installing directly at a drive root like `C:\` or pointing `MC_WIZARD_SERVER_DIR` at the repository root.
- Match your installed `java` version to your Minecraft release (for example, Java 25 LTS for `26.4` or Java 21 LTS for `1.21.11`).

### Usage

Once your CLI server is installed, type `help` to see all console commands:

```plaintext
help - Shows this help message
start - Starts the server
update plugins - Updates all plugins
install plugin - Installs a plugin
list plugins - Lists all plugins
create backup - Creates a backup of your server files
restore backup - Restores a server backup
clear - Clears the console
delete plugin - Deletes selected plugins
exit - Exits the program
disable plugin - Disables or enables a plugin
```

### Building from source

If you want to build the `.exe` yourself:

1. Clone the repository and install dependencies with `pip install -r requirements.txt`.
2. Run `.\build.ps1`.
3. Pass `-clean` to wipe `/dist` before building, or `-test` to launch the `.exe` right after.

The build script writes the `.exe` to `/dist`.

### Web UI

For running the FastAPI backend (`uvicorn api.main:app --host 127.0.0.1 --port 8000`), starting the React frontend (`cd frontend && npm start`), opening `frontend/demo.html`, configuring `MC_WIZARD_SERVER_DIR`, and running the offline `python -m pytest -q` test suite, see [README_WEB_UI.md](README_WEB_UI.md).
