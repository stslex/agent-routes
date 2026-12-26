# Linux

Use **x86_64 Linux with Nix flakes enabled**. Upgrading from 0.x? Read the [migration guide](MIGRATION.md) before replacing the old version.

## Install and open

Install the current version from `main` in your user profile and open the desktop app.

~~~sh
nix profile add github:stslex/agent-routes/main
agent-routes panel
~~~

Nix provides the app, MCP server and command-line helpers. The first install can take a few minutes while Nix builds the package. To try the panel without installing it, run `nix run github:stslex/agent-routes/main -- panel`.

## Connect your chat

In your MCP client, choose **stdio** and set this launch command for your working folder.

~~~sh
agent-routes mcp
~~~

If the client needs an absolute path, use the output of `command -v agent-routes` as the executable and `mcp` as the only argument. A profile path stays stable across upgrades. If your client points directly into `/nix/store`, check the path after updating. Restart the client after any change.

[Optional client registration](GUIDE.md#optional-client-registration) can fill in the settings for you. Install and sign in to the CLI for each worker you choose, then [run your first team](../README.md#run-your-first-team).

## If a worker fails to start

Workers need Bubblewrap with working user namespaces. Run `agent-routes doctor` to check your environment. The `sandbox_installed` field reports whether Bubblewrap is present. A successful test launch sets `sandbox` to `true`. Only check the CLI entries for workers you use.

- **Hermes** uses a profile on Linux. For a connection imported with Codex login, choose **Use Hermes profile** and save. New Hermes connections using Codex login require macOS.
- **Codex** workers also need a private writable directory on `/dev/shm`. The `codex_sandbox` check applies only to these workers.

## Desktop shortcuts

`agent-routes tray` opens the background panel on desktops with a system tray. `agent-routes panel --routes` opens the route editor. `agent-routes bar --watch --details` prints activity for status-bar integrations.

[Build and test from source](DEVELOPMENT.md#linux)
