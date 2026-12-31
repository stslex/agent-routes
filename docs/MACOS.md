# macOS

Requires **Apple Silicon and macOS 26 or later**. Upgrading from 0.x? Read the [migration guide](MIGRATION.md) before replacing the old app.

[Install](#install) · [Connect](#connect-your-chat) · [Routes](#routes) · [Workflows](#workflows) · [Workflow sets](#workflow-sets) · [Activity](#activity) · [Usage](#usage)

## Install

1. In the newest [Agent Routes for macOS release](https://github.com/stslex/agent-routes/releases), choose **Download the DMG**. The filename ends in `-macos26-arm64.dmg`.
2. Double-click the DMG. In the window that opens, drag **Agent Routes.app** onto **Applications**.
3. Eject **Agent Routes** in Finder and open the app from **Applications**.

The app includes the MCP server. The ZIP is for automatic updates. You only need the DMG for installation. The release notes list the signing and notarization status. If macOS blocks the app, check those notes and your Mac’s security policy.

## Connect your chat

Set your MCP client to launch `agent-routes mcp` over **stdio**. In Agent Routes, open **Settings → MCP clients** and copy the path under **Other client · executable and argument**. For the standard installation, use these values.

| Field | Value |
| --- | --- |
| Executable | `/Applications/Agent Routes.app/Contents/Resources/engine/agent-routes` |
| Arguments | `mcp` |

Keep the full path, including the space in the app name, in the executable field. Restart the client in your working folder. You can also use [optional client registration](GUIDE.md#optional-client-registration) from Settings.

Install and sign in to the CLI for each worker you choose, then [run your first team](../README.md#run-your-first-team).

## Routes

The screenshots in this guide use fictional projects and sample data. Create your own IDs before using the example commands.

In **Integrations**, create a connection for each client or profile. Open **Routes → Create**, enter an ID such as `team`, then use **+** under **Participants** to add a worker. Choose its integration and describe its specialty. Save the route and try `$team Review the changes to trip search` in your chat.

![The team route on macOS has two participants. The UI reviewer focuses on accessibility and the test reviewer on test coverage.](screenshots/macos/en/routes.png)

Use the same integration twice if you want two perspectives from one account. Each participant can have its own instructions, model and effort. Clear a model to let the lead choose again.

## Workflows

Select a workflow to see its summary. Choose **Edit** to open the graph, or **Create → Workflow** to start a new one. Select a step to edit its outcome, acceptance criteria and dependencies on the left. Click the step again or click the canvas to return to workflow settings.

![Trip search on macOS. The selected implementation step depends on the plan. Implementation and tests can run in parallel before review.](screenshots/macos/en/workflow.png)

- Drag the **+** below a step to its successor to create a dependency. Select a connected step and click the cross on the line to remove the link.
- Drag a card to move it. Pinch or use the mouse wheel to zoom. Scroll with two fingers to pan. Use the controls at the bottom right to fit or arrange the graph.
- Use **Validate** to check the graph. Enable **Install command** before saving if you want a chat shortcut such as `$android`.
- Use ⌘Z to undo a step deletion. To restore a deleted workflow, route or integration, open the archive beside **Create** in that section. Restore any dependencies first.

## Workflow sets

Choose **Workflows → Create → Workflow set** and select the workflows the lead may use. In this example, `$release` gives the lead access to trip search and accessibility review. It can start a review while work is in progress, return to the original workflow and request a fresh review after the fixes.

![Release preparation on macOS. Trip search and Accessibility review are both enabled for the lead.](screenshots/macos/en/set.png)

The order in the list does not schedule the work. [See how the lead selects and resumes workflows over MCP](GUIDE.md#switching-workflows-during-a-task).

## Activity

Select a task, then a step in its history. **Resume android** returns to the original pass. **review · 2** starts another pass. Click a worker to inspect its status and any available result. You can stop a queued or running worker.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/macos/en/activity-dark.png">
  <img src="screenshots/macos/en/activity-light.png" alt="The lead returns to trip search after an audit and requests a second review. Three workers are shown with their current states.">
</picture>

## Usage

Choose **Today**, **7 days**, **30 days** or **All time**. The report counts worker calls by the local date each run started. It excludes the lead’s own work.

![Usage on macOS. Of 77 worker calls, 14 reported partial data. The table shows input and output tokens for each command.](screenshots/macos/en/usage.png)

Use the menu beside **Breakdown** to group by command, model, integration, workflow, step, participant, lead, provider, funding source or project. Expand a row to see its share of input and output tokens. ⌘F filters the rows without changing the totals.

Check reporting coverage before comparing totals. A partial report can omit counters. Cache and context figures appear separately when reported. **Unavailable** means the engine has no cost estimate. It does not imply a free call.

## Updates and the menu bar

Finish active workers before replacing the app. The updater selects the macOS 26 arm64 ZIP and verifies the asset URL, GitHub digest, bundle identifier, version, signature and any existing Developer ID requirement.

The updater reopens the app automatically. When your chat uses the bundled executable at the same path, [live MCP updates](GUIDE.md#updating-a-running-connection) keep the chat connection open. Agent Routes waits for active work before switching engines and running a full sync. Reconnect servers started by 1.0.86 once after finishing their work.

With **Settings → Appearance → Show in menu bar** enabled, ⌘Q, ⌘W and the red close button close just the window. Agent Routes leaves the Dock and app switcher. Activity monitoring continues in the menu bar. Click the status icon or open the app again to return to the same session. To exit completely, right-click the icon and choose **Quit**, or use **Quit Agent Routes** in the application menu. With the icon disabled, ⌘Q and closing the last window quit the app.

Unsaved drafts survive a window close in menu bar mode and a local engine restart. An interrupted save is never sent twice. After an uncertain reply, inspect the saved catalog before retrying. Reset discards a draft. Explicit Quit asks about unsaved edits.

## If a worker fails to start

Agent Routes looks for worker CLIs on the launch path, in `~/.local/bin` and in Homebrew locations. The sandbox must be able to start the selected executable. A wrapper that depends on a separate interpreter or a private package tree outside the sandbox can fail. The engine never falls back to running that worker unrestricted.

[Verify the download](DEVELOPMENT.md#verify-a-downloaded-macos-release) · [Build and test from source](DEVELOPMENT.md#build-and-test-the-app)
