# macOS

Requires **Apple Silicon and macOS 26 or later**. Upgrading from 0.x? Read the [migration guide](MIGRATION.md) before replacing the old app.

## Install

1. In the newest [Agent Routes for macOS release](https://github.com/stslex/agent-routes/releases), choose **Download the DMG**. The filename ends in `-macos26-arm64.dmg`.
2. Double-click the DMG. In the window that opens, drag **Agent Routes.app** onto **Applications**.
3. Eject **Agent Routes** in Finder and open the app from **Applications**.

The app includes the MCP server. The ZIP is for automatic updates. You only need the DMG for installation. The release notes list the signing and notarization status. If macOS blocks the app, check those notes and your Mac’s security policy.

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

[Verify the download](DEVELOPMENT.md#verify-a-downloaded-macos-release) · [Build and test from source](DEVELOPMENT.md#build-and-test-the-app)
