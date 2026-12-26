# Agent Routes

Give your coding chat a team of workers or a workflow to run. The agent in your chat plans the work, compares results and integrates changes. Workers get filtered copies of your files. Use the desktop app to configure the team and follow its progress.

[Linux](docs/NIX.md) · [macOS](docs/MACOS.md) · [Upgrade from 0.x](docs/MIGRATION.md) · [MCP guide](docs/GUIDE.md) · [По-русски](docs/RU.md)

## Connect your chat

- **[macOS](docs/MACOS.md)** · Open the [release DMG](https://github.com/stslex/agent-routes/releases) and drag **Agent Routes.app** onto **Applications**.
- **[Linux](docs/NIX.md)** · Install with Nix and open the panel.

In your MCP client, add a local **stdio** server with this launch command.

~~~sh
agent-routes mcp
~~~

If your client has separate fields, use `agent-routes` as the executable and `mcp` as the only argument. On macOS, copy the [bundled executable path](docs/MACOS.md#connect-your-chat) from Settings. Restart the client in your working folder. The client starts the server for you.

Any compatible stdio client works without Codex or registration. [Optional client registration](docs/GUIDE.md#optional-client-registration) lets Agent Routes fill in these settings for you.

## Run your first team

1. Install and sign in to the worker CLI you want to use. In **Integrations**, select that worker (for example, Hermes with its own profile) and save the connection.
2. In **Routes**, create `team`, add the connection as a participant and save. You can add it again with a different role. Leave model or effort blank to let the chat agent choose.
3. In your chat, type `$team Investigate the intermittent build failure`. If the client cannot discover commands, ask it to call `routes_open` with `command_id` set to `team` and your task as the goal. The agent should supply its active model as `lead_model`.
4. Open **Activity** to follow the run, inspect a result or stop a worker.

![Activity in the Linux client with synthetic data](docs/activity-light.png)

[Build and test from source](docs/DEVELOPMENT.md) · [Engine internals](docs/ENGINE.md)
