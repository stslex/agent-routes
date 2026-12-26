# Agent Routes user guide

[Coordination v1](COORDINATION.md) is optional. Its host choice, manual and persistent permissions, workflow editor, recovery and removal are separate from the ordinary explicit route examples below.

See the [quick start](../README.md) for your first review or the [macOS guide](MACOS.md) for the native app. The examples below use the `agent-routes` command. On macOS, substitute the [CLI inside the installed bundle](MACOS.md#window-and-background-behavior). On Linux, use the installed command or `./result/bin/agent-routes` after a Nix build.

- [Linux setup](#run-locally-on-linux) · [Host registration](#connect-a-host) · [Project access](#preview-and-restrict-a-project) · [Allow all](#run-without-registering-a-project)
- [Worker accounts](#add-a-worker) · [Proxy settings](#choose-a-connection-for-each-integration) · [Model IDs](#choose-a-model) · [One-off worker selection](#let-the-host-choose-workers-for-one-call)
- [Review workflows](#choose-a-review-workflow) · [Move presets](#move-a-route-between-linux-and-macos) · [Rename commands](#rename-a-route-or-integration)
- [Activity and MCP tools](#monitor-and-control) · [Retry a worker](#retry-one-worker) · [Usage and findings](#inspect-local-usage-and-review-quality) · [Privacy](#boundaries)

## Setup assistant

The assistant opens once when you first show the dashboard. Starting the tray in the background leaves it for later. Choose **Not now** to dismiss it. Reopen it from **Preferences → Setup assistant** on Linux or **Settings → Open setup assistant** on macOS.

Choose the client that will lead the work, or leave **Help me choose** selected. The host list shows local Agent Routes MCP registration. Verify live tools in a new chat after registering a client.

| Choose | What the prompt asks your AI to do |
|---|---|
| Set up Agent Routes | Check the installation and access, suggest a minimal setup and walk through a first preview. |
| Add routes and integrations | Recommend models, roles, review rules and budgets based on your accounts and tasks. |
| Check a workflow | Draft a workflow or inspect an existing one. Check dependencies, permissions and review steps without starting it. |
| Connect MCP hosts | Compare local registration with tools available in chat and recommend servers from your allowed list. |

**Include local summary** adds host states, configuration counts and access settings. Select a saved project to include its grant status for the chosen host and its saved coordination mode. Its path stays in the picker. Workflow prompts also include counts of drafts and installed commands. Turn the summary off for a generic prompt with just your chosen task and host.

If Agent Routes cannot read the settings file, the assistant still offers generic prompts with the summary disabled. Choose **Set up Agent Routes** and describe the problem in your own words. After repairing the settings, reload them on macOS or restart the Linux panel.

Edit the text before copying. For example, add “I want a read-only review of a Python project. I can use one work account and up to two parallel workers.” For an MCP check you can add a list of approved server names. Keep credentials and private files out of the chat.

**Copy prompt** copies the edited text to the clipboard. Paste it into the chat you trust. Generating a prompt makes no provider request, installs no software and changes no project permissions. Review proposed changes and confirm any paid or external action separately.

## Starter routes

A fresh configuration contains the following editable examples. Check your saved members and model settings before using a command.

| Skill | Implementation | Review |
|---|---|---|
| `$work-glm` | Hermes at high, up to three at a time | Hermes at max |
| `$work-neon` | Antigravity at xhigh, up to two at a time | Antigravity at xhigh |
| `$work-mixed` | One task per integration | Two independent reviews of the same snapshot |

These presets are editable. A review starts fresh sessions with a read-only filesystem. The coordinator receives their reports after all sessions finish. ACP clients confirm model and effort. JSON workers display the requested values. A gateway may have different routing or limits.

In **Routes**, add as many distinct integrations as you need and set the concurrent worker limit separately. With eight reviewers and a limit of two, two start and six wait. Each free slot goes to the next queued worker. All launches of that route share the slots on this machine. Other routes run independently. You can cancel waiting workers in **Activity** or through MCP.

Existing routes keep their saved `limit` as the parallelism setting. Adding members leaves it unchanged. Raising the limit lets waiting workers use the new slots. Lowering it lets running workers finish before the queue admits more. Update the panel and restart the host's MCP server together before saving a larger route.

## Run locally on Linux

Target platform is Linux with Git, Bubblewrap, user namespaces, Bash, socat, xdg-dbus-proxy and a native client for each selected integration. The desktop uses Qt 6 and a StatusNotifierItem-compatible tray. The Qt Quick interface supports English and Russian, follows the system palette and can use local Ryoku colors.

On x86_64 Linux with flakes enabled, use the locked checkout.

```sh
nix build .#agent-routes
./result/bin/agent-routes init
./result/bin/agent-routes doctor
./result/bin/agent-routes sync
./result/bin/agent-routes panel
```

Alternatively use Python 3.12+ in a virtual environment and `pip install '.[desktop]'`. Keep your client executables on PATH. The Linux sandbox needs binaries and their dependencies under standard system directories or the Nix store. This version was exercised on NixOS with Hermes 1.0.2, Antigravity 1.5.33, OpenCode 2.5.1 and Codex CLI 0.178.0.

1. In **Integrations**, edit the Hermes target to match a profile and its actual model ID. Use `default` for `~/.hermes` or the name under `~/.hermes/profiles/` for a named profile. Antigravity uses the native client login through the desktop keyring. Run the native login beforehand.
2. Choose [Allow all](#run-without-registering-a-project) to skip project registration, or select an exact Git root in **Projects**. With project rules enabled, Codex can coordinate and Hermes can use custom providers by default. Enable **Codex · OpenAI** for Hermes with the OpenAI API, or pin the specific integration in a strict policy. The Antigravity switch permits sending project files and review diffs to Google and starting routes from Antigravity. OpenCode and ZCode have separate host switches. Additional workers require their own grants. Enabling OpenCode workers trusts the selected global provider, including later changes to its endpoint.
3. In **Routes**, choose the integrations, order, label and parallelism. Active routes use explicit skills in `~/.agents/skills`. The `sync` step above creates or refreshes these commands.
4. Open **MCP hosts** and click **Install MCP** beside a detected app. Reopen the chat. New hosts follow the current access mode, including **Allow all**. The list shows local configuration status. Check live connections in your client.

### Move a route between Linux and macOS

1. In **Routes**, export a saved preset and review the JSON before copying. Check the ID and public instructions for private information. The [example preset](../tests/fixtures/portable-route.json) shows exactly which fields travel.
2. On the other machine, open the preset import in **Routes**, paste the JSON and preview it. If a route or skill already uses the ID, edit `id` in the JSON and preview again. Existing routes stay intact.
3. Choose a different local integration for each position. Check the phase effort overrides and the local provider account before creating the route. An incompatible effort blocks import. Adjust the preset or select another integration.
4. Open the disabled route and enable it when ready. Check **Projects** before running it. The preset carries no project grants, provider profiles or account credentials. Existing local grants still apply.

The imported effort levels apply only to this route. Other routes keep their own settings. Public instructions are notes for the person importing the preset. See the [portable route contract](PORTING.md#portable-routes) for validation and compatibility details.

### Rename a route or integration

Open **Routes** or **Integrations** and edit the existing entry. **Display name** changes the label. **Route ID** changes the command, for example from `$work-neon` to `$work-neon-astra`. Save and refresh the host's skills. Update any scripts that refer to the old ID. **Integration ID** updates all route memberships, including disabled routes. Existing runs retain their recorded names. Neither change grants additional project access.

## Inspect local usage and review quality

Open **Activity → Analytics** or run `agent-routes analytics` for a summary of finished runs by route, integration, model and budget. Use `agent-routes analytics --json` for per-counter coverage, review counts and dated API estimates. Missing readings stay unknown. Analytics reads local history on demand without contacting providers.

**Complete workers** prices successful workers with complete usage and a suitable flat rate. **Observed requests** prices each usable journal reading, including readings from failed, cancelled and partial attempts. The figures overlap. Never add them together. A gap means an ordinal was missing. A worker without readings has unknown request coverage. Neither estimate tells you how many credits were applied or what you paid.

After a review unlocks, open its report in Activity to label findings or use `agent-routes findings RUN_ID WORKER` to list them with their IDs. Mark one confirmed occurrence of a defect and label other occurrences as duplicates.

```sh
agent-routes findings "$run" 1 --set "$id" confirmed
agent-routes findings "$run" 2 --set "$other_id" duplicate
```

Use `false_positive` for a rejected finding or `unchecked` to clear a decision. Decisions stay separate from the original reports. [Accounting and evidence](PORTING.md#accounting-and-evidence) explains optional rate cards, coordinator readings and the limits of these numbers.

## Connect a host

| Host | User configuration | CLI alternative |
|---|---|---|
| Codex | `$CODEX_HOME/config.toml` or `~/.codex/config.toml` | `agent-routes register` |
| [Antigravity](https://antigravity.google/docs/mcp/) | `~/.gemini/config/mcp_config.json` | `agent-routes register --host agy` |
| [OpenCode 2](https://opencode.ai/docs/mcp-servers) | `$XDG_CONFIG_HOME/opencode/opencode.jsonc` or existing JSON file | `agent-routes register --host opencode` |
| [ZCode](https://zcode.z.ai/en/docs/mcp-services) | `~/.zcode/cli/config.json` | `agent-routes register --host zcode` |

Use `agent-routes hosts` to inspect detection. The installer preserves unrelated entries and comments. It stops for disabled, customized, managed or ambiguous files. If ZCode would stop loading shared servers from `~/.agents/mcp.json`, import them in ZCode first. The CLI accepts `--command /absolute/path/to/agent-routes` for a stable launcher and also synchronizes skills. For a manual registration use the same host flag on `agent-routes mcp`. The unqualified command selects the Codex host. On default projects Codex sees every host’s runs. Restricted projects limit each permitted host to its own runs. Removing a project also hides its past runs from MCP. The local panel still shows history. Processes running as the same OS user can access local files.

## Add a worker

- **[Antigravity](https://antigravity.google/docs/ide/extensions/acp/)** runs through `agy acp`. On macOS choose [Google login (agy) or Gemini API key](MACOS.md#antigravity-with-google-sign-in). On Linux use the native login with the desktop keyring. Check the model and effort available to that specific account.
- **[Hermes](https://hermesagent.com/docs/user-guide/features/acp) with Codex login** on macOS uses the [Codex account relay](MACOS.md#run-codex-and-hermes-together). This shares ChatGPT quota with Codex. For API billing, turn off **Use Codex CLI login** and select the intended profile.
- **Hermes with a profile** supports a named custom HTTPS Chat Completions provider with a key variable. For OpenAI Responses, select the profile whose `model` uses `provider: openai-api`, `api_mode: codex_responses` and `base_url: https://api.openai.com/v1`. You can use the profile’s `model.default` as a default for the integration. Provide `OPENAI_API_KEY` in the profile's `.env` or the MCP environment. This spends OpenAI API credit. Choose effort levels supported by your model for both implementation and review. For example, [GPT-5.2](https://developers.openai.com/api/docs/models/gpt-5.2) accepts `high` and `xhigh` and rejects `max`. A missing named profile blocks the launch. The OpenAI API relay respects `NO_PROXY` and supports a loopback HTTP CONNECT proxy via `HTTPS_PROXY`.

- **[Codex](https://developers.openai.com/codex/noninteractive/)** uses `codex exec --json`, a file-backed Codex login, the selected model ID and explicit effort through xhigh. The isolated client mounts the login file read-only. Its shell is denied access to that directory and the network. Refresh your login in Codex if needed.
- **OpenCode 2** uses `opencode run --standalone --format json`. Choose `provider/model` from a global OpenAI-compatible provider with an HTTPS base URL. The worker uses one Chat Completions endpoint. Provider plugins, aliases, OAuth and arbitrary request overrides are unsupported. Use default effort unless your endpoint accepts `reasoning_effort`. An extra CA bundle can be supplied with `AGENT_ROUTES_OPENCODE_CA`.
- **[Z.ai](https://docs.z.ai/devpack/tool/opencode)** runs in OpenCode 2. Use `zai-coding-plan/model` for a Coding Plan or `zai/model` for the general API. Both use model defaults. Use the corresponding OpenCode API login or `ZAI_API_KEY`. With OpenCode 2, the relay reads the active key for that single integration using the local CLI. ZCode desktop login is separate.

OpenCode workers have a generated minimal configuration. A local relay holds the real API key outside the worker. Only the selected provider and model are used. OpenCode and Codex workers start without your usual MCP servers.

For an Antigravity chat, try “Use Agent Routes to run work-neon on this repository for a read-only investigation.” The same route names work across connected hosts.

Try `$work-mixed review my current changes against HEAD` on a permitted project. For a feature, specify the behavior and constraints. For competing implementations ask Codex to compare two isolated candidates with identical acceptance tests.

### Choose a connection for each integration

Open **Integrations → Edit integration → Model connection** for Hermes, OpenCode or Z.ai. The setting follows the integration across projects and routes. To use the same model with two different network paths, create two integrations. Native Codex and Antigravity manage their own model traffic.

| Mode | How the relay reaches the configured HTTPS endpoint |
|---|---|
| Default | Hermes OpenAI API profiles follow the launcher's `HTTPS_PROXY` and `NO_PROXY`. Other relayed integrations connect directly. |
| Direct | Connect to the API or company gateway directly, ignoring proxy variables. |
| Proxy | Use an explicit local HTTP CONNECT proxy such as `http://127.0.0.1:8080` or a name such as `@work`. This takes precedence over `NO_PROXY`. A missing name or failed tunnel stops the request. |

Keep the corporate **API base URL** and CA in the provider configuration. For example, two OpenCode integrations can use GLM and Qwen at the same corporate gateway with **Direct**, while a separate Hermes integration uses **Proxy**. The proxy setting only changes the path to the configured endpoint. Enter a loopback host (`127.0.0.1`, `localhost` or `[::1]`) and port 1–65535. Proxy credentials, remote proxy servers and SOCKS are unsupported.

To keep ports in Home Manager, add names to the package override. Use the actual listening ports of your local proxies. This example starts no services and sets no session-wide proxy.

```nix
inputs.agent-routes.packages.${pkgs.stdenv.hostPlatform.system}.default.override {
  openCodeCA = "${config.home.homeDirectory}/.config/certs/corp-ca.pem";
  proxyPorts.work = 3128;
  proxyPorts.personal = 8080;
}
```

Select **Proxy** and enter `@work` or `@personal` for the relevant integration. Other launchers can set `AGENT_ROUTES_PROXY_WORK=http://127.0.0.1:3128` for both the panel and MCP server. Names use lowercase letters, digits and hyphens, start with a letter and have at most 40 characters. A name such as `@work-lab` maps to `AGENT_ROUTES_PROXY_WORK_LAB`.

Update the panel and MCP server together before saving a non-default mode. Restart both after changing launcher variables. Check the effective connection in the host's preview. A preview checks the configuration offline. The actual request tests connectivity. After changing a connection or named address, review any restricted project grants in **Projects**. Older Hermes OpenAI API grants and retries lack a record of the network path. Renew those grants and request a new run for any old failed attempt.

### Let the host choose workers for one call

Once you select a route, the host can pick one or more of its members per call. For example, ask `$work-mixed Check the parser fix. Choose one reviewer for a small change or get two independent opinions if the compatibility risk is unclear.` The host checks the integration IDs in `routes_list` and passes the same ordered `members` list to `routes_preview` and `routes_start`. Omitting the list uses the whole route.

| Goal | MCP arguments |
|---|---|
| Get a second opinion from one agent | `phase="review"`, one member, one goal and a Git base |
| Investigate the same question independently | `phase="investigate"`, several explicit members and one goal |
| Compare alternative patches | `phase="implement"`, several members, `competing=true` and one task with paths |
| Split the work | `phase="implement"`, distinct tasks with disjoint paths in member order |

This [per-call choice](PORTING.md#mcp-contract) leaves saved routes and project permissions unchanged. A targeted check is additional to any required full-team review.

## Choose a review workflow

For an editable graph, open **Routes → Workflows**. [Save a reusable workflow and install its named command](COORDINATION.md#call-a-workflow-by-name). The library is shared across projects on this device. Each project keeps its own permission checks and history.

In **Routes**, set when to review and how to divide attention. Existing routes keep **always** and **independent**.

| Workflow | After implementation | Review mode |
|---|---|---|
| Small fix with focused tests | Manual, using a single-member route | Review only on request |
| Feature spanning several concerns | Always | Specialized, for example correctness for one member and architecture for another |
| High-risk migration | Always | Independent, with the same goal for everyone |

The host integrates the patches and runs checks in either policy. With **always**, it then previews and starts a separate review by the full route. With **manual**, an explicit review request still works. A review starts fresh sessions for the requested reviewers. Each receives the same inputs. File reviews include the full filtered diff and Activity shows its size in bytes. For a [text-only review](#run-without-registering-a-project), include the resulting code in the task.

Specialized roles are optional. They follow the integration ID when members move. A member without a role performs a general review. Switching back to independent review keeps the saved roles inactive.

In **Integrations**, choose effort separately for implementation, investigation and review. For example, use high for investigation and xhigh for review on a model that supports both. These settings apply to workers. The coordinating host chooses its own effort.

## Choose a model

Open **Integrations** and choose the client and login method. You can save immediately with an empty model, then select one in a route or workflow. Available IDs appear directly in the editor. Choose a row to set the default or paste an exact ID into **Model ID**. The overview lists other known IDs under the integration. Long lists in the editor scroll. In Qt, focus the list and use the arrow keys, Home or End.

In **Routes**, add integrations with the search field. Select a member to open its model, phase efforts and specialized review role together. Use the arrows to change assignment order. The other members stay collapsed.

Use **+** beside a selected member to add another copy for a different model. Choose a model, effort and review role for each row. Saving the route creates separate integrations such as `worker` and `worker-2` with the same initial connection settings. Canceling the edit discards pending copies. Once saved, a copy can be reused in other routes and workflow steps. Removing a member from a route leaves its saved integration in the library.

In **Workflow → Graph → Agents**, select both integration IDs or choose **Save a copy and add it to this step** on an existing candidate. This saves the new integration immediately, even if you later undo the node edit. Include it in an approved route and check project permissions before running. Copies do not inherit per-integration grants. An ordinary step still runs one candidate. A full review uses all members of the selected route.

- **Leave the model blank** when the route or workflow will supply it. An unresolved assignment stops before a worker can run.
- **Let the host choose model and effort** on an integration lets the invoking assistant decide for each task. A model pinned on a route overrides this integration setting.
- **Let the host choose agents, models and effort** on a route applies to the whole team. The host can divide work among the listed members. Previous model and effort settings return when you uncheck the box. Required full-team reviews still apply.

The host uses local model choices and project grants. Use **Refresh models** if no suitable IDs appear. Review the actual workers, accounts, models and effort before launch. The settings editor can show candidates in advance. It cannot predict how the host will split a particular request.

| Where you choose | What changes |
| --- | --- |
| **Integrations** | The default model for this client and login. |
| **Routes → Edit route** | This member in this route. Review the phase efforts below the model. **From integration** follows the integration setting. |
| **Workflow → Policy** | This project's managed assignments for the integration across permitted routes. **Auto · From route** follows the selected route. |
| **Workflow → Graph → Agents** | This node's choice for the integration. **Auto · From policy** or **Auto · From route** restores the inherited setting. Save the graph and install its command. The model must be among the destinations approved under **Policy**. |

For a managed run the most specific setting wins, starting with the node, then policy, route and integration. Ordinary explicit routes use only the last two. For instance, a quick investigation and a full review can share one integration and login while using distinct models. One member has one model in a given assignment. Separate integration IDs remain useful for parallel reviewers with different accounts, models or roles.

In **Projects** grant the exact destination for each restricted project. An alternate model appears as `integration@model`. Changing a selector grants no access. Check the recipient, account, budget and effort in the preview. Renew affected workflow approvals after editing. Model pins are local and stay out of portable presets and templates.

An example is a starting point. A saved default comes from local configuration. A listing tells you what the client advertises. Only a successful selector check confirms the requested model and effort for that session. None of these guarantees remaining quota. Check all three phase efforts and any route overrides before saving.

| Worker | Where to get the ID |
| --- | --- |
| Codex or Hermes with Codex login | Use the saved Codex model or choose **Refresh models** to query [App Server model/list](https://developers.openai.com/codex/app-server/). Copy the ID alongside the display name. |
| Antigravity | Check `agy models --help` for CLI support. Refresh reads ACP selectors using the selected login in an empty workspace. The IDs can differ between logins. |
| Hermes profile | Use `default` for the main profile. Copy `model.default` from its config.yaml for Responses. Custom providers also allow compatible model IDs from their provider configuration. |
| OpenCode | Use a compatible global `provider/model` entry. Keep all segments in nested IDs. |
| Z.ai | Paste `zai-coding-plan/<id>` for the Coding Plan or `zai/<id>` for separate API billing. |

Opening a list reads local settings and cached choices only. Adding an integration to a route or workflow step also refreshes models in the background for that client, profile and login. The current choices remain usable during discovery. This can contact the provider and consume quota. The refresh keeps any model you already selected. Before the first explicit listing, Codex can also show visible IDs from a compatible local `models_cache.json` as unverified hints. These hints provide no verified effort levels. If there are no other local IDs, use **Refresh models** in Integrations to request a listing where supported. After one successful **Refresh models**, both desktop editors reuse the list for an hour. Closing the form or restarting the panel does not discard it. Expired entries and the last successful IDs after a failed refresh remain selectable as hints without verified effort levels. A successful response removes obsolete listings. A saved or manually entered ID stays in the field.

The private cache lives beside the catalog in `model-cache-v1`. Its lookup includes the client, platform, applicable profile, login mode, executable and local login markers. A Codex refresh runs App Server with a disposable home and the CLI's file-backed login so a custom provider in the host configuration cannot supply the worker listing. Antigravity keyring markers cannot establish the active account. Those choices are hints only. Named Hermes and OpenCode choices reflect their current local configuration.

Refresh may contact the account provider and consume quota. Manual IDs remain editable offline. For CLI output use `agent-routes models codex` or `agent-routes models hermes --profile default`. Add `--refresh` only when you intend to query the client. Discovery never sends the project or an inference prompt.

## Retry one worker

When an ACP prompt fails, Activity and the retry preview can show the last observed provider status and a recovery hint. Check access on 401/403, rate limits and balance on 429, and provider health on 5xx. A missing HTTP status leaves the provider cause unknown. A failed request may still consume quota. Checking diagnostics never launches a retry.

For Hermes using the OpenAI API, a small JSON error can identify a credit, spending or rate limit, a model access problem or a rejected parameter. The relay maps known codes to fixed hints and discards the body. Unknown responses keep the HTTP status. DNS failures, refused connections and certificate errors have separate network hints.

Select a failed worker in **Activity** after its run finishes. **Retry worker** shows the original recipient and the next step. The previous request may already have incurred charges. Ask the original coordinating host to call `routes_retry_preview` with run ID, worker number and the exact original task (goal, title and ordered paths). The application retains a digest of those inputs. If the task is unavailable, request a new plan for separate approval.

Review the billing source, recipient, model, effort and scope. On explicit approval only, call `routes_retry` with the same arguments, preview ID and `confirmed=true`. The preview expires after ten minutes. Reuse the same confirmation after a lost reply or a supervisor launch failure. A change to the concurrent worker limit alone preserves retry eligibility. The retry uses the current route queue. A single child runs in a fresh workspace and links to the original. No successful sibling is called again. The old review remains incomplete. Check each attempt separately in Activity. Legacy attempts without a verified identity and changed inputs require a fresh plan.

The supervisor compares the Git tree, a digest of worker-visible file bytes, paths and executable bits, and for review the resolved base tree and exact filtered diff digest. It checks grants again before dispatch. Credentials, prompts and repositories are excluded from the retry record. The current Antigravity keyring account cannot be reliably identified, so that sign-in mode requires a new separately approved run. API credentials are never fingerprinted. A recipient fingerprint identifies the configured destination, model and login mode, and can include a stable account ID when the client supplies one.

## Run without registering a project

On macOS open **Settings → General → Allow all** and choose **Save Settings** at the top right or press **⌘S**. On Linux open **Preferences → Edit preferences → Allow all** and save. Update the panel and MCP server together. Open a new chat after upgrading so the host sees the updated commands.

This switch starts off. While on, every connected host can use any configured worker on an enabled route, including integrations added later. It overrides project rules and account pins, even on restricted projects. **Workers can send task text and code to their providers.** Check the account, quota and file scope in the preview. Use a narrow folder or paste just the code you want to share.

| What to ask in chat | What reviewers receive |
|---|---|
| `$work-mixed Review the snippet below without reading local files.` | The text supplied in the task and an empty workspace. |
| `$work-mixed Review all the code in /path/to/sample.` | A filtered copy of the selected folder. The review shows all included files as additions. |
| `$work-mixed Review changes in /path/to/repo against HEAD.` | The filtered Git checkout and its changes, even when the repo has never been added to Projects. |

Investigations and implementation also work in these locations. With no files, implementation starts from an empty tree. Workers return patches and the host decides where to apply them. A folder can sit inside a larger checkout. Only its subtree is copied. A plain folder needs no Git initialization. The engine still uses the Git executable for its private index and honors `.gitignore` and [snapshot filters](#boundaries). Choose a specific code folder. The home directory, known sign-in stores, worker directories and bare Git repositories are excluded.

Turn the switch off and save to restore the saved rules. Editing project permissions while the switch is on updates those rules. Turning it off invalidates Allow all previews and queued launches, even if you enable it again. Running workers can finish. Each host sees its own Allow all runs while it has access. The local Activity panel keeps the history. Managed workflows still require their own project grants and approval.

When you enable the switch, Agent Routes updates generated route skills and leaves customized skills intact. If your own instructions still require a Git root, use `project=""` for pasted code or an absolute folder for local files when `routes_list` reports `allow_all=true`.

## Preview and restrict a project

Open **Projects**, edit a saved repository and choose a route, host and phase under **Route preview**. **Check route** shows a typical assignment using saved permissions. The MCP tool `routes_preview` checks the exact tasks, including patch paths and competing assignments. Neither preview creates a snapshot, invokes a model or reserves quota. A client login or provider quota can still fail at launch.

From a saved repository, run `agent-routes preview ROUTE --member INTEGRATION` to illustrate a single implementation assignment. Omit `--member` for the whole route. Use `--project`, `--phase` and `--host` for a different root, phase or host. The exit code reflects the current phase. A required follow-up can have its own blockers even if implementation is allowed. Check the additional reviewers, budgets and recovery instructions before starting. After integration, the host still needs a fresh review preview for the full team and actual diff.

Turn on **Strict recipient policy** (Mac **Restrict hosts and integrations**) to replace the default permissions. Select coordinating hosts and individual worker integrations separately. Empty selections deny access. Review the displayed destination before granting access. Gateway paths appear as short fingerprints because they can contain secrets. Changes to the integration ID, model, profile, login method, configured endpoint or custom CA bundle require approval again. Disabling restrictions restores the default switches. Existing projects keep their settings until edited.

The desktop can grant a known destination even if its key is only available to the MCP process. Local checks can read login and provider files. Keys and raw endpoint URLs stay out of MCP results. The actual launch needs valid credentials.

### Change access for several projects

For a single selection use **Select everything** to select all listed projects, hosts and workers together. Exceptions and unverified account settings stay as you chose them. Always review the list before applying.

1. Open **Projects → Bulk access**. **Scan folder** looks for nested Git roots under a folder you choose. It skips directory links and Git metadata. Scanning adds no permissions. Use **All current projects** and deselect any exceptions.
2. Select the coordinating hosts separately. Choose worker integrations individually, use **All current destinations**, or pick a whole route including its reviewers. A route selects the current IDs once. Future members and projects get no access from this batch.
3. Keep existing restricted projects excluded unless you want to add access to them. To remove access, select **Revoke selected access**. Revocation includes restricted projects. A changed pin requires revocation before a new grant.
4. Review the model, destination, authentication, budget and effective grants for each project. A file-backed ChatGPT login can pin an account ID. Keys, gateway profiles and Linux Antigravity sign-in can only pin the configured destination. To add these workers, explicitly allow destination pins with unverified account IDs. A later account or key change at the same destination can use the grant. On macOS a Google login grant in a restricted project only applies to [verified workflows](COORDINATION.md#worker-access-in-workflow-policy). Managed Antigravity system sign-in on both platforms requires a separate account check. Missing clients or unresolved providers are skipped.
5. **Apply batch** writes all reviewed changes together. **Undo last batch** restores the previous settings while the panel remains open and the settings, roots and destinations still match. No workers start. Host tool approvals, MCP installation and paid retries remain separate.

Every changed project uses a strict list after the batch. Existing legacy permissions become individual entries, including the implicit Codex host and available ordinary Hermes profiles. Hermes using OpenAI still needs the old OpenAI grant or explicit selection. Unresolved implicit permissions can be lost when converting. Review the before and after lists carefully. Restricted hosts see only their own history.

Use **Save selection** to remember a **Work** or **Personal** set on this machine. It contains only the host IDs and worker pins. These labels are yours to assign. Selecting a saved set grants nothing until you review and apply. Use the same engine version in all local clients before saving sets, since older engines reject the new settings field.

Refresh generated skills with `agent-routes sync` and restart the MCP client after upgrading. Pass the returned `preview_id` with the same arguments to `routes_start`. Restricted projects require it. If the plan changes, preview again and inspect the differences. The supervisor rechecks the entire group after building the snapshot and before launching workers.

## Check a workflow result and account limits

Use [Delivery](DELIVERY.md) to record the original requirements and verify the actual integrated code. In **Routes → Workflows → Runs**, enter the workflow ID and click **Open delivery**. Expand a criterion for the result, check time, source, variant, stale reason and next action. Run the explicit CLI verification in your checkout, then reopen Delivery. Confirm only after inspecting the current evidence. Keep the corresponding run directories while you need to verify report and worker identities.

For approved ChatGPT logins, Graph and Policy display cached limits and an explicit **Refresh quota** action. Check the observation time and reset before approving work. **Check project plan** includes the selected team and required review. A shared login has one set of windows. The local group limit still controls concurrent workers independently. A preview recommendation is advisory. Preview again after changing effort.

## Monitor and control

- `agent-routes panel` opens the activity list and settings. Activity keeps every running worker visible alongside the 25 most recent runs. Select a worker to inspect its project, task, up to 100 recent tool events, context use when reported by the client, final report and patch path. You can stop an individual worker. A proposed Hermes skill is a local draft until approved in the panel. Existing skills cannot be overwritten.
- Activity shows input and output tokens reported by Codex CLI or returned through the Hermes, OpenCode and Z.ai relays. A dash means the count is unknown. A zero is a reported value. Partial counts can survive a failed or cancelled run. Context shows how much of the context window is occupied and can decrease after compaction. Worker counts exclude the coordinating host and stay out of both bar feeds.
- Review reports unlock together when all reviewers have stopped. If any reviewer failed, was cancelled or was interrupted, the Qt and macOS panels show **Incomplete review** with the number of successful reviewers. Check `review_incomplete`, `completed` and `count` in `routes_status` and each unlocked `routes_result` before interpreting an empty report.
- For a quieter MCP feed, use `routes_events(compact=true)`. Keep its cursor even when the page is empty. For a review use `routes_result(compact=true)` per worker, then request the original report with `compact=false` for evidence or unrecognized output. Only a valid empty list means the reviewer reported no findings.
- `agent-routes tray` starts the indicator without showing a window. Its badge counts running workers. The tooltip lists queued workers separately. A clock indicates that all live workers are waiting. Disable the separate tray icon in **Preferences** when using a desktop bar plugin.
- `agent-routes bar` prints a compact JSON snapshot. Add `--watch` for line-delimited updates. The JSON field `active` includes queued workers. Count entries with `state` equal to `queued` separately to reproduce the tray count. The feed includes live workers first, then recent results. It includes route and integration labels and file basenames. Treat those as local data. Project paths, prompts, model IDs, full reports and raw errors stay out of this feed.
- `agent-routes bar --watch --details` additionally includes project basenames, short task titles, context use and the five latest tool events per worker. Only use this feed with a trusted local display. MCP calls are identified when the client marks them. No tool arguments are shown.
- Each task can include a single-line `title` of up to 80 characters. Choose a safe public-facing label. If omitted, the worker uses a phase or an assigned filename. Older entries show the phase and a short run ID. The monitor never uses the goal as a title.
- `agent-routes panel --routes` opens route settings directly.
- `agent-routes status [RUN_ID]` returns JSON. `agent-routes cancel RUN_ID [WORKER]` requests cancellation.
### MCP tools

| Step | Tools | What to keep |
| --- | --- | --- |
| Plan | `routes_list`, `routes_diagnose`, `routes_preview` | Integration IDs, scope, recipients and the exact plan’s preview ID |
| Run | `routes_start`, `routes_status`, `routes_events`, `routes_cancel` | Run ID, worker numbers and event cursor |
| Inspect | `routes_result`, `routes_propose_skill` | Full reports, reviewed patches and optional local Hermes skill drafts |
| Verify a managed workflow | `routes_workflow`, `routes_delivery` | Historical decisions, current obligations, status and per-criterion evidence |
| Recover | `routes_retry_preview`, `routes_retry` | Original task and fresh confirmation for one eligible failed worker |

See the [MCP contract](PORTING.md#mcp-contract) for arguments, examples and result pagination.

## Boundaries

The settings file lives at `$XDG_CONFIG_HOME/agent-routes/config.json`. Reports, patches and metadata live under `$XDG_STATE_HOME/agent-routes/runs`. Defaults follow XDG. Keep these private. Delete finished run directories when no longer needed. Running jobs also have temporary working copies. Abrupt termination may leave copies behind. Native clients and model providers have their own retention policies.

A worker sees a copy of tracked and non-ignored untracked material, including eligible files under `.codex-attachments/`. Common secret paths, symlinks, generated folders and files over 16 MiB are skipped. This filter cannot detect every embedded secret. Review the project before granting access. The original checkout stays outside the worker mount. Implementation workers can edit their whole copy. Patches are rejected if changes exceed assigned paths. The coordinator applies reviewed changes and runs project checks.

Hermes uses a per-run profile and a local relay restricted to the configured model and API endpoint. Managed workflows require a [separate opt-in](COORDINATION.md#worker-access-in-workflow-policy) for the read-only profile skills directory. Profile history and external MCP integrations are excluded. On Linux, Antigravity uses an isolated home, native login, a filtered keyring bus and network access. Read the separate [macOS worker boundary](MACOS.md#worker-boundary) for Keychain access and API login. The adapters request native file edits for implementation and decline extra approval requests. Do not treat this as a sandbox for hostile code.
