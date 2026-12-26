# macOS

Requires **Apple Silicon and macOS 26 or later**. Upgrading from 0.x? Read the [migration guide](MIGRATION.md) before replacing the old app.

## Install

1. Open [Agent Routes releases](https://github.com/stslex/agent-routes/releases) and find the newest **Agent Routes for macOS** release. Download the file ending in `-macos26-arm64.zip` under **Assets**.
2. In Finder, double-click the ZIP to extract **Agent Routes.app**.
3. Drag **Agent Routes.app** to **Applications** and open it there.

The app includes the MCP server. Installation needs no Terminal commands or build scripts. The release notes list the signing and notarization status. [Archive verification](DEVELOPMENT.md#verify-a-downloaded-macos-release) is optional. If macOS blocks the app, check those notes and your Mac’s security policy.

## Connect your chat

Set your MCP client to launch `agent-routes mcp` over **stdio**. In Agent Routes, open **Settings → MCP clients** and copy the executable path shown under **Custom client**. For the standard installation, use these values.

| Field | Value |
| --- | --- |
| Executable | `/Applications/Agent Routes.app/Contents/Resources/engine/agent-routes` |
| Arguments | `mcp` |

Keep the full path, including the space in the app name, in the executable field. Restart the client in your working folder. You can also use [optional client registration](GUIDE.md#optional-client-registration) from Settings.

Install and sign in to the CLI for each worker you choose, then [run your first team](../README.md#run-your-first-team).

## Updates and the menu bar

Finish active workers before replacing the app. The updater selects the macOS 26 arm64 ZIP and verifies the asset URL, GitHub digest, bundle identifier, version, signature and any existing Developer ID requirement.

With **Menu bar** enabled, closing the window leaves the panel running. Click the status item to reopen it. Secondary click opens the menu. A second launch brings the existing window forward. Unsaved drafts survive a window close and a local engine restart. After an interrupted save, inspect the saved catalog before retrying. Reset discards a draft. Quit asks about unsaved edits.

## If a worker fails to start

Agent Routes looks for worker CLIs on the launch path, in `~/.local/bin` and in Homebrew locations. The sandbox must be able to start the selected executable. A wrapper that depends on a separate interpreter or a private package tree outside the sandbox can fail. The engine never falls back to running that worker unrestricted.

[Build and test from source](DEVELOPMENT.md#macos)
