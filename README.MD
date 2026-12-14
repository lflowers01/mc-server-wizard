# MC Server Wizard

*CS50 Final Project*

A Windows command-line tool that installs and manages a local Minecraft server, handles plugins, and creates server backups without manual folder setup.

[Watch the video demo](https://youtu.be/qC2HDNDb-4Y)

## Features

- Guided local Minecraft server setup on Windows
- Built-in commands to start the server and clear the console
- Plugin installation, updates, listing, enabling/disabling, and removal
- Single-command backup creation for server files

## Compatibility

Windows only.

## Installation

1. Download the `.exe` from [Releases](https://github.com/lflowers01/mc-server-wizard/releases).
2. Place the executable in an empty folder and run it.
3. Follow the prompts in the console to finish setup.

## Troubleshooting

- Make sure the install folder is completely empty (including hidden files).
- Run the executable as Administrator.
- Don't place the install folder directly at the root of a drive (such as `C:\`).
- On older Windows builds, try Compatibility Mode for your OS version.

## Usage

Once the server is installed, run `help` to list all commands:

```plaintext
help - Shows this help message
start - Starts the server
update plugins - Updates all plugins
install plugin - Installs a plugin
list plugins - Lists all plugins
create backup - Creates a backup of your server files
clear - Clears the console
delete plugin - Deletes selected plugins
exit - Exits the program
disable plugin - Disables/enables a plugin
```

## Building from source

Clone the repository and run `./build.ps1` in PowerShell:

- `./build.ps1` builds the `.exe` into `/dist`.
- `./build.ps1 -clean` clears `/dist` before building.
- `./build.ps1 -test` launches the `.exe` right after the build finishes.
