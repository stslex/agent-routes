# Linux

Use **x86_64 Linux with Nix flakes enabled**. Upgrading from 0.x? Read the [migration guide](MIGRATION.md) before replacing the old version.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/linux/en/activity-dark.png">
  <img src="screenshots/linux/en/activity-light.png" alt="Linux Activity view for a sample release. The second accessibility review is selected and three agents have finished.">
</picture>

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

If the client needs an absolute path, use the output of `command -v agent-routes` as the executable and `mcp` as the only argument. Keep the profile symlink so [live MCP updates](GUIDE.md#updating-a-running-connection) can follow a profile switch. An absolute `/nix/store` path pins a specific generation. To switch from a pinned path, set the profile path and reconnect the client once.

[Optional client registration](GUIDE.md#optional-client-registration) can fill in the settings for you. Install and sign in to the CLI for each worker you choose, then [run your first team](../README.md#run-your-first-team).

## View Antigravity models

Open **Integrations** and select your Antigravity connection. The first visit loads model IDs over ACP in an empty sandbox without sending a prompt. Click an ID to check the configuration. To assign it to a worker, choose the model in **Routes** or **Workflows**.

The list persists across restarts. Use **Refresh models** after switching accounts or to check for new models. If the refresh fails, the last successful list remains available. In a terminal, `agent-routes models <integration-id>` reads the saved list and `--refresh` requests a new one.

## If a worker fails to start

Workers need Bubblewrap with working user namespaces. Run `agent-routes doctor` to check your environment. The `sandbox_installed` field reports whether Bubblewrap is present. A successful test launch sets `sandbox` to `true`. Only check the CLI entries for workers you use.

- **Hermes** uses a profile on Linux. For a connection imported with Codex login, choose **Use Hermes profile** and save. New Hermes connections using Codex login require macOS.
- **Codex** workers also need a private writable directory on `/dev/shm`. The `codex_sandbox` check applies only to these workers.
- **Antigravity** checks the system trust store and loads its model list over ACP. If the event log says the catalog was unavailable, Agent Routes stopped before sending a prompt. Check the connection and the command’s call limit before retrying.

## Desktop shortcuts

`agent-routes tray` opens the background panel on desktops with a system tray. `agent-routes panel --routes` opens the route editor. `agent-routes bar --watch --details` prints activity for status-bar integrations.

The bar reports `active` as `running` plus `queued`, with cancelling workers counted as running. With `--details`, the first `active` entries of `workers` are live. Recent results fill any remaining slots up to six rows. The display uses the project basename and step or command label. It excludes prompts, model IDs and provider errors.

Press **Ctrl+F** to search the current list. In **Activity**, select a step and an agent to inspect the result. In **Usage**, choose a period and grouping, then expand a row for individual counters. Search filters the breakdown while the totals cover the entire period.

Open **Workflows → Edit** to move steps or drag the plus below one step to its successor. Select a step to edit its properties or remove a link. Use **Ctrl+scroll** to zoom, **Ctrl+Z** to undo and **Ctrl+Shift+Z** to redo on the canvas. Choose **Create → Workflow set** to combine workflows. The archive button next to **Create** restores deleted entries.

In the step inspector, use **Add path** for each file or folder. Paths are relative to the project root. A comma in a filename stays part of that path. Set a task or call limit to zero to remove it. To remove a group limit, click the minus button beside the group.

[Build and test from source](DEVELOPMENT.md#linux)
