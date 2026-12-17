# Agent Routes

Agent Routes gives Codex three explicit ways to delegate work to local [Hermes](https://hermesagent.com/docs/user-guide/features/acp) and [Antigravity](https://antigravity.google/docs/ide/extensions/acp/) clients over ACP. Codex plans, integrates patches and verifies the result. A local stdio MCP server runs the workers. The optional Qt panel and status tray show progress even while the coordinator is busy.

![Agent Routes showing a synthetic two-worker run](docs/monitor.png)

| Skill | Implementation | Review |
|---|---|---|
| `$work-glm` | Hermes at high, up to three tasks | Hermes at max |
| `$work-neon` | Antigravity at xhigh, up to two tasks | Antigravity at xhigh |
| `$work-mixed` | One task per integration | Two independent reviews of the same snapshot |

These presets are editable. A review starts fresh sessions with a read-only filesystem. The coordinator receives their reports after both sessions finish. The client must confirm its model and effort. A gateway may have different routing or limits.

## Run locally

Target platform is Linux with Git, Bubblewrap, user namespaces, Bash, socat, xdg-dbus-proxy and a native client for each selected integration. The desktop uses Qt 6 and a StatusNotifierItem-compatible tray. The English Qt Quick interface follows the system palette and can use local Ryoku colors.

With a recent nixpkgs that contains MCP Python SDK 2.x, run the following commands in this checkout.

```sh
nix-build --expr 'let pkgs = import <nixpkgs> {}; in import ./default.nix { inherit pkgs; }'
./result/bin/agent-routes init
./result/bin/agent-routes doctor
./result/bin/agent-routes panel
```

Alternatively use Python 3.12+ in a virtual environment and `pip install '.[desktop]'`. Keep your ACP executables on PATH. The Linux sandbox needs binaries and their dependencies under standard system directories or the Nix store. This version was exercised on NixOS with Hermes 1.0.2 and Antigravity 1.5.33.

1. In **Integrations**, edit the Hermes target to match a named profile and its actual model ID. It needs a custom HTTPS Chat Completions provider in the profile's own configuration with a named key variable. Antigravity uses the native client login through the desktop keyring. Run the native login beforehand.
2. In **Projects**, add exact Git roots. Each starts with Google processing disabled. Enabling that checkbox permits sharing project material including review diffs with Antigravity. Only add repositories approved for the selected providers.
3. In **Routes**, choose the participating integrations, ordering, label and concurrency limit. Add another route with a new lowercase ID. Editing and saving a route synchronizes explicit Codex skills.
4. Run `agent-routes register` using your installed binary. Optionally pass `--command /absolute/path/to/agent-routes` to register a stable launcher. This appends one server block to the user Codex configuration and installs explicit skills in `~/.agents/skills`. Reopen the Codex session to discover the new tools.

Try `$work-mixed review my current changes against HEAD` on a permitted project. For a feature, specify the behavior and constraints. For competing implementations ask Codex to compare two isolated candidates with identical acceptance tests.

## Monitor and control

- `agent-routes panel` opens the activity list and settings. Select a worker to inspect its project, task, up to 100 recent tool events per worker, context use when reported by the client, final report and patch path. You can stop an individual worker. A proposed Hermes skill is a local draft until approved in the panel. Existing skills cannot be overwritten.
- `agent-routes tray` starts the indicator without showing a window. Its fork icon changes to a live worker count. Disable the separate tray icon in **Preferences** when using a desktop bar plugin.
- `agent-routes bar` prints a compact JSON snapshot. Add `--watch` for line-delimited updates. The bar shows active workers first, then recent results. It includes route and integration labels and file basenames. Treat those as local data. Project paths, prompts, model IDs, full reports and raw errors stay out of this feed.
- `agent-routes bar --watch --details` additionally includes project basenames, short task titles, context use and the five latest tool events per worker. Only use this feed with a trusted local display. MCP calls are identified when the client marks them. No tool arguments are shown.
- Each task can include a single-line `title` of up to 80 characters. Choose a safe public-facing label. If omitted, the worker uses a phase or an assigned filename. Older entries show the phase and a short run ID. The monitor never uses the goal as a title.
- `agent-routes panel --routes` opens route settings directly.
- `agent-routes status [RUN_ID]` returns JSON. `agent-routes cancel RUN_ID [WORKER]` requests cancellation.
- The MCP interface exposes `routes_list`, `routes_start`, `routes_status`, `routes_events`, `routes_result`, `routes_cancel` and `routes_propose_skill`. Start returns a run ID. Read events using the returned cursor. Tool output and generated patches require review.

## Boundaries

The settings file lives at `$XDG_CONFIG_HOME/agent-routes/config.json`. Reports, patches and metadata live under `$XDG_STATE_HOME/agent-routes/runs`. Defaults follow XDG. Keep these private. Delete finished run directories when no longer needed. Running jobs also have temporary working copies. Abrupt termination may leave copies behind. Native clients and model providers have their own retention policies.

A worker sees a copy of tracked and non-ignored untracked material. Common secret paths, symlinks, generated folders and files over 16 MiB are skipped. This filter cannot detect every embedded secret. Review the project before granting access. The original checkout stays outside the worker mount. Implementation workers can edit their whole copy. Patches are rejected if changes exceed assigned paths. Only Codex applies reviewed changes and runs project checks.

Hermes uses a per-run profile with read-only skills and a local relay restricted to the configured model and chat endpoint. Profile history and external MCP integrations are excluded. Antigravity uses an isolated home, native login, a filtered keyring bus and network access. The adapters request native file edits for implementation and decline extra approval requests. Do not treat this as a sandbox for hostile code.

## Development

```sh
python -m unittest discover -s tests
ruff check agent_routes tests
```

The tests use disposable repositories and do not require model calls. The optional desktop test uses offscreen Qt. For the read-only evaluation questions use an empty state and the default settings.
