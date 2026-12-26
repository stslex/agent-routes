# Agent Routes

Run a team of coding agents from your existing chat. Agent Routes connects your chat to local worker CLIs over MCP. The agent in the chat leads the work, compares results and integrates changes. Each worker gets a filtered copy of the files it needs.

[macOS](docs/MACOS.md) · [Linux](docs/NIX.md) · [Upgrade from 0.x](docs/MIGRATION.md) · [MCP guide](docs/GUIDE.md) · [По-русски](docs/RU.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/macos/en/activity-dark.png">
  <img src="docs/screenshots/macos/en/activity-light.png" alt="Activity on macOS. The lead has resumed trip search and requested a second accessibility review. One worker has finished, one is running and one is queued.">
</picture>

*Activity on macOS with sample data. Select a step to see why the lead switched workflows, then select a worker to inspect its progress.*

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

1. Install a worker CLI and sign in. In **Integrations**, create a connection, give it an ID such as `hermes`, select the client and save.
2. In **Routes**, create a route with ID `team`, add the connection as a participant and save. You can give the same connection [different roles](docs/MACOS.md#routes). Leave model or effort blank to let the lead choose.
3. In your chat, type `$team Investigate the intermittent build failure`. If the client cannot discover commands, ask it to call `routes_open` with `command_id` set to `team` and your task as the goal. The agent should supply its active model as `lead_model`.
4. Open **Activity** to follow the run, inspect a result or stop a queued or running worker.

## From a team to a workflow

A **route** defines who can work on a task. A **workflow** adds steps, dependencies and acceptance criteria. For example, once the lead finishes planning, one worker can implement trip search while another writes tests. Review waits for both.

![The macOS workflow editor shows implementation and tests branching from the plan and joining at review. The inspector shows the selected step’s outcome and acceptance criteria.](docs/screenshots/macos/en/workflow.png)

A [workflow set](docs/MACOS.md#workflow-sets) lets you choose which workflows the lead may use. It can start an accessibility review midway through implementation, resume the original work and request another review after the fixes.

[Explore the macOS app](docs/MACOS.md#routes) · [Inspect worker usage](docs/MACOS.md#usage) · [See the MCP calls](docs/GUIDE.md#switching-workflows-during-a-task)

[Build and test from source](docs/DEVELOPMENT.md) · [Engine internals](docs/ENGINE.md)
