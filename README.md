# Agent Routes

The host you approve plans the work, integrates patches and verifies the result. [Coordination v1](docs/COORDINATION.md) starts off. Choose one supported host (`codex`, `agy`, `opencode`, or `zcode`). Changing that host requires local approval. Ordinary routes still require explicit selection. Try the offline Android graph under **Routes → Workflows**. For an [installed workflow command](docs/COORDINATION.md#call-a-workflow-by-name), choose **Policy → Project access → Any project** to approve it once for use by name in Git checkouts and standalone code folders. Project restrictions still apply. You can also limit coordination to registered repositories. [Verify a delivery](docs/DELIVERY.md) against the integrated tree and inspect cached account limits before starting workers.

Ask Hermes, Codex and Antigravity to review the same Git diff. Run two at a time, watch the third wait in the queue, then compare their findings in your chat.

Agent Routes connects your coding assistant to local worker CLIs through a stdio MCP server. Your **host** (Codex, Antigravity, OpenCode 2 or ZCode) plans the work, checks reports, applies patches and runs tests. Each **integration** describes a worker, its account and an optional default model. [Choose a different model](docs/GUIDE.md#choose-a-model) for an individual route, project policy or workflow node without duplicating the integration. A **route** gives a group of integrations a command, an assignment order and a concurrency limit.

[Install](#install) · [First review](#run-your-first-review) · [Three reviewers, two slots](#run-three-reviewers-in-two-slots) · [Other workflows](#choose-how-the-agents-work) · [Troubleshooting](#troubleshooting)

![macOS Activity showing Hermes and Codex reviewing Atlas while Antigravity waits in the queue](docs/macos-activity.png)

## Install

You need Git and a signed-in CLI for each worker you choose. Start with one. **Route queues are available in the 0.5 releases.** Update the panel and the host’s MCP command together.

### macOS 14 or later

Download the matching **macos-v** build from [Releases](https://github.com/stslex/agent-routes/releases) and follow [verification and setup](docs/MACOS.md#set-up). To build this checkout with Xcode and Python 3.13, run these commands from the repository root.

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install . 'pyinstaller>=6.15,<7'
macOS/scripts/build.sh
```

Move the extracted app or `dist/Agent Routes.app` to a stable location such as `/Applications` and open it **before** installing MCP. The bundled engine runs without a separate Python or Qt installation.

### Linux

With Nix flakes on x86_64 Linux, launch the [Linux release](https://github.com/stslex/agent-routes/releases/tag/nix-v0.5.2) with `nix run github:stslex/agent-routes/nix-v0.5.2 -- panel`. That tag predates **Allow all** and the **Installed commands** policy. To try these features, build the current checkout from the repository root.

```sh
nix build .#agent-routes
./result/bin/agent-routes init
./result/bin/agent-routes doctor
./result/bin/agent-routes panel
```

For system prerequisites, a Python installation or a persistent launcher, see [Linux setup](docs/GUIDE.md#run-locally-on-linux) and [Nix packaging](docs/NIX.md).

## Run your first review

Want help choosing a host or setting up a route? The [setup assistant](docs/GUIDE.md#setup-assistant) opens the first time you bring up the panel. You can reopen it from **Preferences** on Linux or **Settings** on macOS. Pick a task, edit the suggested prompt and paste it into your AI chat.

This example uses Codex as both the chat host and a separate worker. The route IDs below are examples you create. Existing users can edit a saved route instead.

**Working across projects?** [Allow all](docs/GUIDE.md#run-without-registering-a-project) in Settings (Linux Preferences) lets you skip step 3. Use a Git checkout, a folder without Git or a snippet from chat. While enabled, every connected host can send code to any configured worker on an enabled route, including for previously restricted projects.

1. **Integrations** — Add a Codex worker. Check `codex login status`. [Choose a default model](docs/GUIDE.md#choose-a-model), leave it blank until you edit a route or workflow, or check **Let the host choose model and effort**.
2. **Routes** — Create `work-solo`, add your Codex integration, set the concurrent worker limit to **1**, enable and save. Use **Sync Route Skills** on macOS or `agent-routes sync` on Linux to refresh commands in `~/.agents/skills`.
3. **Projects** — Add the exact Git root you want to review. The default policy allows the Codex host. Enable **Codex · OpenAI** for the worker. Save, reopen the project and use **Check route** with `work-solo` and the review phase. [Restricted projects](docs/GUIDE.md#preview-and-restrict-a-project) need individual host and integration grants.
4. **MCP Hosts** — Choose **Install MCP** for Codex. Start a fresh chat. The new host follows the current access mode, including **Allow all**.
5. With uncommitted changes, ask the host to preview the review. For committed changes on a branch, replace `HEAD` with the intended base, such as `origin/main`.

```text
$work-solo Review my changes against HEAD for regressions.
Show me the recipient, account, model and scope before starting.
```

**Check before approving.** Workers run locally and can send code to their model providers. Each reviewer can read the filtered repository snapshot and the entire filtered diff. This can include non-ignored untracked files and embedded secrets. [Inspect the boundary](docs/GUIDE.md#boundaries) and check account billing. A preview makes no model call and reserves no quota.

## Run three reviewers in two slots

In **Integrations**, configure the following workers. The project grants below apply when **Allow all** is off.

| Worker | Account and project access |
| --- | --- |
| Hermes | For a paid API, select the configured Hermes profile (`default` for the main profile). On macOS, **Use Codex CLI login** shares ChatGPT quota with Codex. Both OpenAI modes require **Codex · OpenAI**. [Compare logins](docs/MACOS.md#run-codex-and-hermes-together) |
| Codex | Reuse the worker from the first review. The host can keep coordinating while the worker runs. |
| Antigravity | Install `agy` and enable **Antigravity** for this project. Linux uses the desktop keyring. On Mac choose **Google login (agy)** for `agy acp` with your Google account. In restricted projects, Mac Google login requires a [verified workflow](docs/COORDINATION.md#worker-access-in-workflow-policy). The separate Gemini API key option also uses ACP. [Login and project restrictions](docs/MACOS.md#antigravity-with-google-sign-in) |

In **Routes**, create `review-trio`. Add Hermes, Codex and Antigravity in that order. Set **Concurrent worker limit** (Linux **Max concurrent workers**) to **2** and review mode to **Independent**. Enable, save, sync and open a fresh chat.

![Routes showing the review-trio command, ordered members, two slots and independent review mode](docs/macos-routes.png)

```text
$review-trio Review this branch against origin/main. Check queue ordering,
cancellation and the menu bar count. Verify each finding and combine duplicates.
```

Hermes and Codex start first when both slots are free. Antigravity waits until either finishes. All runs of the same route on this machine share slots. Other routes run independently. Add as many distinct integrations as you need. Raising the limit opens slots for waiting workers. Lowering it lets running workers finish.

Open **Activity** to inspect a worker or cancel a queued task. The menu bar badge counts running workers. Open it for the queue and click a row for details. Review reports unlock together. **Incomplete review** means at least one reviewer did not finish successfully.

<img src="docs/macos-menu.png" width="376" alt="Menu showing two running reviewers and Antigravity queued">

<details>
<summary>See the same run in the Linux Qt panel</summary>

![Qt Activity with two running reviewers, one queued worker and the selected worker timeline](docs/monitor.png)

</details>

## Choose how the agents work

| Ask the host to… | What happens |
| --- | --- |
| Split a feature | Workers edit separate copies with disjoint assigned paths. The host checks, combines and tests patches. |
| Compare implementations | The host passes `competing=true` to MCP for one task. Each selected worker returns a candidate for the same paths. This option is per call. |
| Investigate a question | Selected workers explore a read-only copy. They can share a question or get separate assignments. |
| Double-check a fix | The host selects one reviewer or asks several for independent reports. Specialized roles focus attention while preserving the full diff. |

The host can [select members per call](docs/GUIDE.md#let-the-host-choose-workers-for-one-call). **Always** calls for a separate full-team review after implementation. **Manual** leaves that review to an explicit request. [Review policy and examples](docs/GUIDE.md#choose-a-review-workflow)

## Troubleshooting

| Symptom | First check |
| --- | --- |
| Command missing in chat | Enable the route, sync skills and start a fresh chat. Check `agent-routes hosts` for a stale or conflicting registration. |
| MCP stopped after moving the Mac app | Check the [installed command](docs/MACOS.md#window-and-background-behavior). For a system install it is `/Applications/Agent Routes.app/Contents/Resources/engine/agent-routes` with argument `mcp` for Codex. Restart the host. |
| Preview blocked | Check the selected folder, login and effort. With **Allow all** off, check the exact Git root and project grants too. Use `agent-routes doctor` and the route preview. |
| A worker is waiting | Check other runs of the same route. Waiting time is excluded from execution timeout. Avoid submitting a duplicate. |
| One reviewer failed | Inspect the unlocked reports and [retry the eligible worker](docs/GUIDE.md#retry-one-worker) after checking possible charges. |

[User guide](docs/GUIDE.md) · [Worker accounts including OpenCode and Z.ai](docs/GUIDE.md#add-a-worker) · [Portable routes](docs/GUIDE.md#move-a-route-between-linux-and-macos) · [Usage and findings](docs/GUIDE.md#inspect-local-usage-and-review-quality) · [MCP reference](docs/PORTING.md#mcp-contract)

## Development

```sh
python -m unittest discover -s tests
ruff check agent_routes tests macOS/scripts
```

Tests use temporary repositories and require no model calls. Install the desktop extra for offscreen Qt tests. See [macOS build and verification](docs/MACOS.md#build-and-verify) and [Linux package checks](docs/NIX.md#check-a-checkout).
