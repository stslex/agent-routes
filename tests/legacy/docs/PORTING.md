# Agent Routes platform contract and original porting checklist

For optional Coordination v1 see [coordination and recovery](COORDINATION.md). The explicit MCP contract below still applies to requests without a node.

For the shipped SwiftUI and AppKit interface, worker differences, and build instructions see [macOS](MACOS.md). This document records the original porting plan and the shared contract. Qt is the Linux interface. The Mac app uses the same operations through `panel.py` and a dedicated `mac_sandbox.py` backend.

## Keeping both desktop clients in sync

Ship desktop features and fixes in both the Linux Qt panel and the native macOS app. Keep behavior in the shared Python engine and translations in `ui/interface.json`. Check the Qt interaction, the corresponding SwiftUI interaction and the packaged Mac engine. Document any platform-specific steps in the relevant setup guide.

For example, `setup_guide.py` defines the setup tasks and builds the prompts. Qt calls it through `desktop.py`. SwiftUI uses the same data through `setupOptions` and `setupPrompt` on the local panel pipe. Both clients offer setup on the first visible dashboard and keep the dismissal in local appearance preferences.

## Original porting plan

1. Install the checkout in a Python 3.12+ virtual environment with `python -m pip install -e '.[desktop]'`. Use a disposable home and test projects. Avoid installing MCP entries into live clients during development.
2. Run `agent-routes doctor`, `agent-routes hosts`, `agent-routes panel --routes` and `agent-routes bar --details`. These cover discovery, the settings editor and the menu bar data source without a model call.
3. Reuse the [existing interface](GUIDE.md#monitor-and-control) and Python backend. Wire up desktop launching, client discovery and local state first. Verify the permissions screen before connecting a host.
4. Add a worker backend only after testing filesystem, network, credential and process isolation. Until then `routes_start` raises a platform error before creating a run. Keep inspection and settings available.
5. Package and sign the macOS app independently. The [Linux flake](NIX.md) and its release job can stay unchanged.

## Code map

All paths in this table are under [agent_routes/](../agent_routes).

| Component | Responsibility | Porting work |
|---|---|---|
| `__main__.py`, `server.py` | CLI and stdio MCP. One host identity per server process. | Provide a stable CLI executable accessible to apps started from Finder. Keep stdout clean for MCP. |
| `discovery.py` | Standard-library path resolution and executable lookup. No client execution, credential reads or writes. | Check GUI and terminal search paths, client overrides and app bundles. |
| `hosts.py`, `jsonc.py` | Detect and install local MCP entries. Compare configuration before writing. | Verify actual file locations, alternate files, permissions and symlinks. |
| `config.py` | Settings validation, project access, ID edits and explicit route skills. | Retain schema, stable IDs and safe file replacement. |
| `jobs.py`, `workspace.py` | Plan tasks, launch the supervisor, snapshot a Git root, check patch scope. | Verify bundled child launch, Git commands and filesystem behavior. |
| `clients.py`, `proxy.py`, `relay.py` | Client arguments, generated settings, API key selection and the local model relay. | Adapt authentication and relay transport to the backend. |
| `acp.py`, `cli_events.py` | ACP sessions and JSON-lines event decoding. | Keep model confirmation, redaction and path normalization. |
| `history.py`, `activity.py`, `bar.py` | Persistent status, event history and local JSON feeds. | Verify file locking, interruption detection and the menu bar reader. |
| `desktop.py`, `ui/` | Qt Quick views, Python bridge, system tray and single-instance handling. | Bundle QML, Qt plugins and a working tray. Keep the current layout and interactions. |
| `sandbox.py`, `linux_sandbox.py` | Select isolation backend and start a bounded worker process. | Implement a separate backend. Linux uses Bubblewrap and Linux-specific helpers. |
| `nix_runtime.py`, `ryoku.py` | Stable generation link, protected store paths and optional Linux shell palette. | No macOS dependency on a Nix installation or Ryoku configuration. |

## Discovery without Nix

Start with `discovery.host_files(host_id, home)`. It returns the selected config path and any sibling that could change the decision during installation. `OPENCODE_CONFIG` overrides the global OpenCode files. Otherwise prefer the existing file, default to JSONC and reject two competing files. `CODEX_HOME` selects both Codex config and file-backed login. OpenCode account files follow `XDG_DATA_HOME`, defaulting to `~/.local/share`. These are current Linux conventions. Check each Mac client against a clean installation before adding platform defaults.

`discovery.which` is the common executable search point. Commands used on the host retain symlinks. The Linux backend resolves worker binaries to the real files mounted in the sandbox. For MCP registration, `hosts.launcher` prefers the executable at `$XDG_STATE_HOME/agent-routes/current/bin/agent-routes`, then `AGENT_ROUTES_BIN`, then PATH, then the invoking entry point. The explicit `register --command` override takes precedence. Give a Mac bundle a stable CLI entry that survives upgrades.

## From a user action to a run

**Integrations** store target IDs, display names, client kinds, models and effort settings. Hermes uses `default` for the root profile or an explicit profile name. The optional `phase_effort` map accepts `implement`, `investigate` and `review`. Missing keys inherit `effort` for implementation and `deep` for investigation and review. Codex accepts explicit levels through `xhigh`. Hermes and Antigravity accept explicit levels through `max` subject to client support. OpenCode can use provider defaults. Z.ai requires provider defaults.

**Relay connection** is an optional local integration field named `proxy`. Its values are `default` (omitted on disk), `direct`, a loopback HTTP CONNECT URL or an `@name` from the [launcher environment](GUIDE.md#choose-a-connection-for-each-integration). The supervisor resolves each selection independently and keeps the configured TLS context and upstream port. Keep addresses and names out of MCP, worker specs, history and portable presets. MCP launch, follow-up and retry previews expose only `network` (`Direct`, `Local proxy` or empty when unavailable). Show the resolved proxy address in local desktop previews and the project permissions editor.

Bind the selection and resolved address to the recipient fingerprint for explicit settings and every OpenAI Responses profile. Older Responses fingerprints cannot distinguish a proxy from a direct request. Require a fresh grant or plan when they change. Other relayed clients previously always connected directly and retain their default fingerprints. Recheck the fingerprint before launch, on queue admission and at retry.

**Routes** store an ordered, nonempty list of distinct target IDs, an enabled flag and a concurrent worker limit. The `limit` field is a positive 32-bit signed integer, default 2, independent of the number of members and submitted tasks. A label can change independently of the ID. An ID is 1–40 lowercase letters, digits or hyphens, beginning with a letter.

The optional `member_models` map pins exact IDs for selected members only. Empty maps are omitted. Changing a target ID rewrites member references, model, effort and role keys in every route without changing order, including disabled routes. Removing a member clears its local settings. Keep these pins out of portable exports. The local desktop action `modelOptions` returns known choices keyed by integration without running a client.

- For ordinary assignments resolve the route model before preflight, preview, publication and retry. Preserve the member ID. For managed assignments an approved policy target's optional `model` overrides the route, then a bound step's optional `models` map overrides the policy. Local pins take precedence over managed host choices.
- The integration model can be empty. A manual assignment still needs a resolved ID. An alternate ID on a blank integration requires its own restricted grant using the same `integration@model` format.
- Both integrations and routes accept `host_choice` (default false). A route flag delegates all its members. Otherwise a member pin overrides the integration flag. Call `routes_list(project=...)` for local candidates. Pass `choices` such as `{"worker":{"model":"local-id","effort":"high"}}` for exactly the selected delegated members, plus `review_choices` for required delegated reviewers after implementation. Preview and start must agree, including ordered members and choices. For the later full review, pass the reserved review choices as `choices`. The supervisor and retry path revalidate the saved decision without changing defaults.
- Keep the integration's login, client and connection settings. Revalidate the exact ID and resolve the recipient and supported effort for that model. A changed destination or template invalidates the plan.
- Changing an enabled route ID changes the generated command, for example `$work-neon` becomes `$work-neon-astra`. Refresh the host's skill list or start a new session. Existing external scripts still using the old ID need updating. Historical run IDs and recorded names stay intact.
- Generated skills live under `~/.agents/skills/<route>/` with implicit invocation disabled. The editor checks for collisions and stale settings. A shared lock serializes saving with CLI synchronization. An edited skill that still carries the generator marker must be moved aside before renaming its route. If a settings write fails the editor attempts to roll back skill changes. `agent-routes sync` reconciles the generated files after manual edits.

**Projects** register exact canonical Git roots. No inherited permission for a parent or sibling checkout. By default, registration allows the Codex host and Hermes with custom providers. Hermes using native OpenAI Responses or a Codex login requires the `codex` worker grant. Restricted projects use an explicit integration pin instead. The Antigravity toggle allows both the host and the worker for that project. `access[root]` can additionally allow `host-opencode`, `host-zcode` and the workers `opencode`, `zai` or `codex`. The planner checks every member before starting. Never grant access as a side effect of installation, rename or retry.

**Restricted projects** have a `policies[root]` entry. Its `hosts` and `workers` replace all default grants. Worker grants use the integration ID for its default model and `integration@model` for a different model. Each value is a digest of the local recipient configuration including the exact model. A grant for one model cannot authorize a different one. Bulk revocation of an integration removes its alternate model grants too. The digest includes the resolved HTTPS endpoint including its path and any explicit CA bundle for relays, and the account ID for a file-backed ChatGPT login. Keys and access tokens are excluded. Native client routing, keyring identities, subscription status and remaining quota cannot be confirmed offline. A client or server environment different from the desktop may produce a different plan. Always check the host's own preview.

**Bulk access** uses the desktop-only `grants.Session`. The Swift pipe exposes `scanProjects` with an absolute folder, `previewGrants` with a selection and `applyGrants` or `undoGrants` with the returned single-use token. The Qt bridge runs the same operations off the GUI thread. Expand route members and project lists at selection time. Display the shared plain-text summary before applying. Reopening the engine invalidates approvals. The catalog lock protects cooperating writers and the final write uses atomic replacement. Repository identities and local recipient configurations are checked again before apply and undo. Optional `grant_groups` are local host IDs and pinned workers for Work and Personal. Omit an empty map on disk and exclude all groups from MCP and route exports.

**MCP hosts** shows installed, available, missing, managed, disabled and conflicting entries. Install only on explicit request. Preserve comments and unrelated settings, check for changes before replacing a file and stop on ambiguous, symlinked or managed destinations. See the [host paths and CLI flags](GUIDE.md#connect-a-host). The unqualified `mcp` command selects Codex. Only on currently registered default projects may Codex see other hosts' runs. For restricted projects, all hosts need a current host grant and may only inspect or act on their own runs. This is application-level filtering. Another process running as the same OS user can access local files.

## MCP contract

The user chooses a route. The invoking host plans the work and verifies the returned artifacts.

The desktop preference `allow_all` is a strict Boolean, off when absent. MCP can report this setting but cannot change it. On activation the engine records an internal `allow_all_session` to invalidate previous previews and queued work across a toggle cycle. Saving false omits both fields on disk. With `allow_all=true`, saved roots and grants in `routes_list` are informational. Every connected host may use any worker on an enabled ordinary route. The saved rules still govern managed workflows and previous per-project history. Bulk editing works on the saved grants.

| Ordinary `project` input with Allow all | Preview `source` | Review scope |
|---|---|---|
| Absolute Git root | `git` | Diff against `base` (default `HEAD`). Use `base=":snapshot"` for all filtered files. |
| Absolute folder outside Git | `folder` | Omit `base`. Compare the filtered folder to an empty tree. |
| Absolute folder within a checkout | `subfolder` | Omit `base`. Compare just the filtered subtree to an empty tree. |
| Empty string `""` | `prompt` | Omit `base`. Supply the code in `tasks[0].goal`. The workspace starts empty and has no diff. |

1. Call `routes_list` and check the current mode, scope and recipients. With Allow all off, verify the registered root and grants.
2. Call `routes_preview` with the intended launch arguments. Inspect the recipients, auth and budget source, scope and blockers. When allowed, call `routes_start` with those arguments plus the returned `preview_id`. This ID binds the plan, access mode and input type. File contents are read at snapshot creation. Allow all, restricted projects and explicit member or model selection require the ID. For a two-member route the following example assigns each worker a separate file. Substitute a registered absolute Git root.

```json
{
  "route": "work-mixed",
  "project": "/absolute/path/to/repo",
  "phase": "implement",
  "tasks": [
    {"title": "Handle empty input", "goal": "Accept an empty list.", "paths": ["src/parser.py"]},
    {"title": "Parser regression", "goal": "Test the empty list case.", "paths": ["tests/test_parser.py"]}
  ]
}
```

For a focused check, pass `members` to both tools. Use distinct integration IDs from the selected route in the desired assignment order. For example, if the route contains `glm` and `neon`, the following preview checks only `glm`.

```json
{
  "route": "work-mixed",
  "project": "/absolute/path/to/repo",
  "members": ["glm"],
  "phase": "review",
  "base": "HEAD",
  "tasks": [{"title": "Parser review", "goal": "Check the empty list case."}]
}
```

Check that both tools advertise `members` and that the preview's workers match the intended recipients. A selected launch requires its own `preview_id` on every project. Changing or dropping the selection invalidates the plan. Empty lists, duplicates and IDs outside the route are rejected. Only the selected integrations are resolved for this call. Each needs its project grant when Allow all is off. The supervisor rechecks the selection and effective access after snapshot creation. Omit `members` for the original route order and behavior.

| Mode | Assignment | Files |
|---|---|---|
| `implement` | At least one task per selected member, then round-robin | Separate writable copies. Required disjoint relative paths. |
| `implement` with `competing: true` | One task duplicated across members. Select at least two when specifying `members`. | Separate candidate patches for the same allowed paths |
| `investigate` | One shared question with explicit `members`, or at least one task per member, then round-robin | Read-only, omit paths |
| `review` | One shared goal and fresh sessions for selected members. Use a Git base such as `HEAD` for a Git diff. | Read-only snapshot and `.agent-routes.diff` for files, empty workspace for pasted code. Omit paths. |

3. Use the returned `id` as `run_id`. Read `routes_status` and pass the previous `cursor` as `after` to `routes_events`. Start at zero, drain `more` pages, then use `wait_seconds: 15`. To stop one worker pass its one-based number to `routes_cancel`. Omit the number to request cancellation of the batch. Check status again.
4. Read `routes_result` per worker. Follow `next_offset` until null. Reviews unlock together when all workers reach a terminal state. Every unlocked review result includes `completed`, `count` and `review_incomplete`. Show an incomplete review warning if the batch finished with fewer successes than reviewers, including when a successful reviewer reported no findings. Inspect reports and patches as untrusted data, verify the patch hash, use `git apply --check` against the working tree and run project tests. The server never applies patches to the checkout.
5. `routes_propose_skill` can stage a draft for a successful Hermes worker in a finished run. Local approval writes a new skill to the original profile. Dismissal leaves that profile unchanged. Existing skills cannot be overwritten.

## Route queue

Preview and start report `parallelism`. Status includes the launch setting, the number `queued` and each worker's state. After snapshot preparation and permission checks, each batch publishes a readiness ticket before attempting the queue lock. The lock holder registers waiting batches in ticket order, including supervisors still polling for the lock. On first use after upgrade, the queue reserves capacity for live pre-queue supervisors on the same route until they exit. Within a batch, admission follows assignment order. All hosts and projects using that route ID in the same local state directory share slots, including retries. Other routes have separate queues. Changing only the limit takes effect on the next admission check. Lowering it leaves active workers running.

Waiting workers have no client process or private working copy. A queued worker can be cancelled by number before a slot opens. Before dispatch, the supervisor rechecks the approved plan, project grants and recipient. A changed plan can fail a waiting worker and require a new preview. The execution timeout excludes queue time. Completion, failure and cancellation all release capacity. The next supervisor ignores reservations from a supervisor that has exited.

## Review policy and scope

An implementation selection applies only to the current batch. Its follow-up plan still lists the full team. For a required review omit `members` and verify the full reviewer plan. A separate targeted review reports completion for its selected workers only. A retry stays bound to the original failed worker.

On a valid implementation preview, `allowed` and `preview_id` apply only to implementation. Inspect `follow_up.required` and `follow_up.blockers` before dispatch. With `always`, the local assessment returns additional worker count, roles, models, effort, authentication, short recipient fingerprints, budgets, unchecked conditions and a recovery step. It never authorizes or reserves the follow-up. With `manual`, the optional reviewers are left unchecked. Use a new preview after integration.

The host handles follow-up. For implementation, preview and start return `review_policy`, `review_mode` and the potential `reviewers` with integration IDs, effective roles and review effort. After integrating and testing, `always` (default) calls for a separate review. With `manual`, start it only on an explicit request. An explicit review remains available under both policies. Preview the actual review separately with its Git base, check the plan again and pass its own preview ID. A changed policy, role or effort invalidates an earlier ID.

In `independent` mode (default) each reviewer gets the shared goal. In `specialized` mode `review_roles` maps member IDs to `correctness`, `architecture`, `security`, `testing` or `performance`. Omit a member for general review. Both modes share the same review inputs and group lock. An implementation or investigation never receives a review focus. For file reviews, `routes_status` reports `diff_bytes` per review and per reviewer once the full filtered diff is ready. This measures the shared file in bytes. Text-only and older runs can omit these fields.

## Portable routes

The [version 1 example](../tests/fixtures/portable-route.json) is the complete export format. Each position in `roles` carries a review focus (or `null` for general review) and the effective effort for all three phases. Position distinguishes reviewers with the same focus. The preset also carries the route ID, parallelism limit, review mode, review policy and public instructions. Review the ID and instructions for private information before sharing. Instructions are plain text for the operator. They never enter generated skills or worker prompts.

Both desktop bridges use the same local operations after loading the catalog.

| Operation | Input | Result |
|---|---|---|
| `exportPreset` | `key` | JSON text for inspection before copying |
| `previewPreset` | `text`, `bindings` | [Preview](../tests/fixtures/portable-preview.json) with role labels, summary and readiness |
| `importPreset` | Same text and bindings | Updated catalog in the Mac panel, or an empty error string and a catalog notification in Qt |

Start with an empty bindings array. Then supply one local integration ID per position, using an empty string for each unbound slot. Discard outdated previews when the input changes. The engine rejects duplicate JSON keys, unknown versions and fields, occupied IDs, duplicate or missing bindings and incompatible effort levels. An unfinished draft stays in the panel. Saving rechecks the input, then compares the on-disk catalog under the catalog lock. The MCP route list omits the operator's instructions.

Imported routes start disabled. Enabling one later uses the ordinary route editor and existing project permissions. The local display name initially matches the ID. Route-specific `member_effort` takes precedence over integration defaults and follows integration renames. A client editing an imported route must round-trip its overrides and `public_instructions`. The engine blocks edits that omit populated fields. Empty preset fields are omitted on disk. Once populated, they require a compatible engine in every local host sharing this catalog.

## Compact progress and reviews

The default responses stay compatible. `routes_events(compact=true)` filters routine tool, usage and token events, keeping state transitions, failed or cancelled tools and permission denials. The cursor counts complete journal lines across both modes. Keep the previous cursor if you want to replay the same interval in full. Follow `more` and always advance to the returned cursor, including on an empty page.

A review asks for a JSON array with severity, repository-relative path, line, risk, evidence and reproduction. `routes_result(compact=true)` on a successful reviewer returns its worker number and name, group completion, `report_status`, `finding_count`, `findings` and `truncated`. A valid `[]` yields zero. Invalid or missing reports have an unknown count. A worker can finish successfully and still return unusable text. Keep the authors of duplicate findings and validate individual findings. Pass `details` to `routes_result` to read the full report with `compact=false` and the usual `offset` pagination. Both modes respect the group lock. Other phases still return the report and patch metadata.

## Worker token counts

Read `workers[].tokens` from `routes_status` for the latest per-worker summary. Missing fields are unknown, including in older history. Keep zeroes. A `partial` summary contains only the counts observed so far. Live workers may still have an unfinished turn. Do not infer the host's usage, cost or remaining quota from worker counts.

The [Codex CLI JSONL adapter](https://github.com/openai/codex/blob/rust-v0.178.0/codex-rs/exec/src/event_processor_with_jsonl_output.rs#L665-L724) reports per-turn deltas in `turn.completed`. Each `tokens` event has a one-based `turn` within the worker, even when the client reports no usable counters. Use the run ID, worker number and turn together when replaying the journal. Two turns can have identical counts. The summary tracks the last ordinal in `turns`. Never add the event deltas to the summary.

The summary adds available `input_tokens` and `output_tokens` independently. Missing totals, gaps in the sequence or an unsuccessful worker make the counts partial. The optional `cached_input_tokens` and `reasoning_output_tokens` describe portions of input and output respectively. Discard a portion larger than its reported total. Include a portion in the summary only if every completed turn supplied both values.

For Antigravity and Hermes over ACP, `usage.used` and `usage.size` describe the current context window. Antigravity has no token counter in this adapter. For relayed Hermes, OpenCode and Z.ai requests the supervisor observes [Responses usage](https://developers.openai.com/api/reference/resources/responses/methods/create) or [Chat Completions usage](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/) in the provider response. It forwards the original bytes. It never requests additional usage frames or records response bodies.

Each outbound relay request contributes one ordinal in completion order. Parse the terminal reading once, including single-line SSE `response.completed`, `response.incomplete` or `response.failed` events with usage, or a terminal Chat Completions usage chunk. A missing, unsupported or oversized reading leaves a gap. The in-memory limit is 1 MiB per JSON body or SSE line. A provider may omit usage entirely. Shutdown keeps readings observed before the client disconnected. Pending requests without a reading remain unknown.

## Accounting and evidence

`agent-routes analytics` reads local history on demand. A run counts once in each represented group. Duration is wall time from creation to the last worker finish, including preparation. Missing finish times reduce the timing sample. Worker totals include available readings even for failed work. The JSON `coverage` object counts workers reporting each field. Older runs without a saved integration or budget remain in the Unknown group. Renaming a target leaves its past records unchanged. A warning indicates skipped history entries. Totals then cover only the readable runs.

Review completion measures worker outcomes. Missing and malformed reports are counted separately as unscored. Valid empty reports have zero findings. Human decisions use a digest of the original report plus the finding position, scoped to a worker's `decisions.json`. Mark one occurrence per verified defect as `confirmed` and the other occurrences as `duplicate`. The engine does not infer that two reviewers found the same defect. A changed report invalidates old decisions. Aggregation skips active groups and never includes finding text, prompts, endpoints or project paths. Analytics and decisions are local operations, unavailable over MCP.

The estimated API cost per confirmed finding divides review costs in the group by its confirmed findings. This includes reviews with no findings and excludes implementation and investigation. The value requires at least one confirmation, complete reviews, valid reports, decisions for every finding and a price for every reviewer in the group.

To supply external data, optionally create `accounting.json` next to the local Agent Routes `config.json`. The following fictional numbers illustrate the format. Replace the sample identifiers and remove any data you cannot substantiate.

```json
{
  "rates": [
    {"integration": "demo", "model": "example", "budget": "OpenAI API", "since": "2026-01-01",
     "input": "2", "cached_input": "1", "output": "4"}
  ],
  "measurements": [
    {"session": "pilot-a", "runs": ["0123456789abcdef"],
     "host_input_tokens": 1000, "host_output_tokens": 100, "host_api_usd": "0.01",
     "quota_used_pp": "0.2", "corporate_tokens": 1200}
  ]
}
```

Rates use USD per million tokens. Match integration ID, model and budget exactly. API budgets are `OpenAI API`, `Gemini API` and `Provider API`. Use the latest applicable `since` date at run creation in UTC. Omitting `cached_input` means the input rate covers all input. When cache pricing differs, a missing cached count excludes the worker from pricing. Reasoning tokens are already part of output. Estimates cover only fully measured workers with a matching rate. The priced worker count and rate dates accompany each subtotal. Editing the rate file recalculates estimates.

Each measurement represents one externally verified session, identified by a local alias and the complete list of associated run IDs. Only include readings with reliable attribution. All readings are optional, but each row needs at least one. Quota usage is a change in percentage points. Host API cost, quota change and corporate tokens remain separate observations. They can overlap worker usage, so never add them to the estimate. Duplicate sessions, overlapping run groups or invalid data disable the file with a warning. A group with unfinished, missing or mixed-host runs is skipped.

### Request pricing and failure diagnostics

The worker-only estimate above is preserved as `estimated_api_usd`. Each analytics row also has `requests`. This second estimate reads the first event for each distinct run, worker and turn, using the event's UTC day. A retry is a separate run. It includes known requests in partial attempts. The estimates overlap. Do not combine them or use them to infer actual charges.

`observed` counts unique journal entries, including empty token readings. `priced` and `unpriced` partition those readings. `unpriced_reasons`, `missing_ordinals` and `workers_without_events` identify different gaps. Missing journals never become synthetic requests. The last ordinal gives a lower bound on request count. A null estimate means no applicable reading. A measured zero is preserved.

A rate can optionally specify `service_tier` (default, priority, flex or scale) and `min_input_tokens` (inclusive, default 0). Supply the entire schedule on each effective date. If tier-specific rates exist, an exact provider-reported tier is required. The highest applicable input threshold selects the rate for that request. Per-request schedules cannot be applied to aggregated worker counters. Existing unqualified flat rates still work.

An ACP prompt failure can carry a locally generated diagnostic in the worker's `error` field. The relay uses the most recently started request and never stores the provider body or RPC exception text in that diagnostic. The retry preview exposes the safe hint as `previous_diagnostic`. No diagnostic authorizes another call.

## Data, privacy and recovery

`init` creates missing settings. `doctor` checks executable availability and Hermes profile files, without authenticating. `hosts` is read-only. `register` writes one MCP entry and refreshes route skills. The panel can install one entry independently. The CLI sets a private umask.

- Settings use `$XDG_CONFIG_HOME/agent-routes/config.json`. History uses `$XDG_STATE_HOME/agent-routes/runs/<id>/`. Defaults are `~/.config` and `~/.local/state`. Use absolute environment overrides without traversal. Keep overrides consistent between the GUI, server, CLI and supervisor.
- `run.json` records route, host, project, time, phase and snapshot. Each numbered worker has `status.json` and, on success, `result.json`. Implementations add `changes.patch`. Events append to `events.jsonl`. Treat the store as private. Completed reports and patches persist until removed.
- The supervisor takes an exclusive `running` lock. States normally progress from `queued` to `preparing`, `connecting` and `working`. Terminal states are `done`, `failed`, `cancelled` and `interrupted`. After ten seconds a read-only lock probe detects a missing supervisor. `completed` counts successes. `finished` means every worker is terminal.
- The workspace contains tracked and non-ignored untracked files from the current tree. The snapshot skips symlinks, known private paths and files over 16 MiB. Embedded secrets can still pass this filter. A private Git index builds review diffs including deletions. Implementation patches are rejected for unsafe paths or changes outside the assignment. The normal cleanup removes source copies, task specs, index and review diff. Crashes can leave temporary material behind.

## Menu bar and panel

Keep one indicator process. `panel.lock` and the `show` file let a second invocation reveal the existing window or its Routes view. `tray` starts in the background. Preferences controls the optional indicator, application name and worker timeout. The Activity inspector shows the project, task, client, current tool, context usage when available, and up to 100 recent events per worker. It supports cancellation, reading unlocked reports, copying patch paths and reviewing skill drafts.

For a separate menu bar client, consume `agent-routes bar --watch --details` as one JSON document per changed line. A one-shot `bar` without flags can return `{"active":0,"failed":0,"phase":"idle","workers":[]}`.

- The JSON field `active` counts all live workers. Subtract the number in state `queued` for the running count on the badge. Display running workers first, then queued workers, then recent entries up to six total when space remains. `failed` counts failures and interruptions in the newest run. Group by `run` and `worker`.
- The base feed includes route and worker labels, phase, state, effort, action, file basename and elapsed seconds. The trusted details feed adds project basename, short task label, tool status, usage, start time and up to five recent steps. Use the phase fallback if a title is absent. Never display the goal as the title.
- Keep prompts, raw arguments, full paths, model IDs, provider errors, reports and credentials out of the bar feed. Use the local panel for details. Keep status reading independent of Qt and provider processes.

## Backend design requirements

Use `sandbox.backend()` to select a module exposing `REQUIRED_TOOLS` and an async context manager `launch(job, target, level, editable, emit)`. It yields an asyncio subprocess with piped stdin and stdout. It must clean up the entire worker and helpers on normal completion, timeout, cancellation and parent loss.

Keep the original repository, user home, other workers and job store outside the worker boundary. Map the sanitized copy at `workspace.PROJECT_ROOT` (currently `/project`) or translate paths consistently in prompts, ACP sessions, event parsers and client permissions. Mount review inputs read-only. Reject unsupported modes before copying files or opening credentials. Never fall back to running the client directly on the host.

| Client | Existing behavior to preserve |
|---|---|
| Hermes | ACP with a temporary profile, selected HTTPS provider, read-only skills and memory disabled. The parent reads profile settings and holds the key. |
| Antigravity | Native ACP login, isolated home, no default customizations, filtered access to the Linux Secret Service and direct network. Verify scoped credential access on the Mac before enabling this client. |
| OpenCode 2 | Standalone JSON events, generated settings, one compatible provider and model. The parent reads the selected account or key and handles any custom CA bundle. |
| Z.ai | OpenCode transport, fixed general or Coding Plan endpoint, separate key. ZCode is an MCP host. |
| Codex | Ephemeral JSON execution with a read-only copy of the validated login. Linux uses a memory-backed file descriptor and Bubblewrap. macOS uses the private temporary worker home. Deny the worker shell access to the login directory and network. Check the Mac's actual credential store. |

ACP confirms model and effort and rejects extra permission requests. The JSON clients report requested settings. For relayed clients the parent accepts only the configured model through `POST /v1/chat/completions` or, for Hermes Responses profiles, `POST /v1/responses`. The latter accepts only function tools and disables response storage. Linux isolates each loopback listener on port 8123. Sharing that port on a host network would mix workers. Use private per-worker transport, verify socket path lengths and prevent access from other workers.

## Acceptance checks on the Mac

- [ ] Run `python -m unittest discover -s tests` with offscreen Qt, then verify the installed app with a real display. Check panel reopening, keyboard shortcuts, the same theme and animations, tray activation, clipboard and folder picker.
- [ ] Compare `hosts` and `doctor` in the terminal and from a GUI launch. Check all four clients in a temporary home. Verify config overrides, both OpenCode file variants, existing shared ZCode servers, manual entries and second-install idempotency.
- [ ] Test paths with spaces, Unicode, filesystem aliases, case collisions and symlinks. Verify Git snapshot scope and patch round trips in a disposable dirty checkout. No credentials or host MCP settings may appear in workers.
- [ ] Verify `jobs.launch_cli` starts the correct bundled supervisor. Restart the host during a run. Verify worker stop, batch stop, timeout, crash cleanup, interrupted status and the independent review lock.
- [ ] Exercise simultaneous relayed workers with different credentials and direct clients in separate sandboxes. Check network and filesystem denials with test accounts. Keep unsupported integrations disabled until these checks pass.
- [ ] Build and test a separate macOS artifact with a stable CLI path, Qt resources and its own signing and release process. Repeat MCP discovery after an upgrade.

## Coordination v1 platform contract

Both editors send `coordinate` requests with a project root, operation and JSON payload string. The response is a JSON string inside the existing local envelope. Both interfaces present native controls. `studio.py` projects policy, runs, drafts and local transfer choices for these controls and checks the reviewed seal again at approval. Use `structure` for fixture-only checks and `check` for validation against consent. The MCP server never exposes the local management dispatcher. Keep the fixture in `tests/fixtures/workflow.json` readable by the Python validator, Qt and Swift. Local node JSON includes model alternatives and dependency IDs. Positions live in a separate map and file. Templates are optional. A portable graph includes positional slots and edges only.

- `coordination.py` checks the approved host (`policy.host` matching the MCP server host), canonical root, local grant and policy revision. `process.py` validates the graph and simulation. The same ordered request must match at dispatch. A graph change invalidates the consent seal. A running attempt retains its original revision.
- Under the Agent Routes config root, `coordination-v1`, `templates-v1`, `model-cache-v1` and `recipes-v1` hold separate private records. Do not copy these when porting presets. The state root holds `coordination-v1/<root digest>/journal.json`. Share this root across MCP, UI and detached supervisors.
- The lock order is project publication, then a short atomic journal replacement. Receipts precede detached launch. A missing supervisor or loss in the publication window requires explicit reconciliation. No timeout redispatches work. The queue retains its route lock. Nonblocking project and group slots supplement it. Ordinary start and retry cannot race active managed reservations. They conservatively wait for all managed work in the project.
- A managed task stores its working declaration only during execution. Normal cleanup removes it along with worker specs. Review identity binds the base commit and the prepared diff. The raw tree digest includes executable bits and untracked bytes independently of Git normalization. The journal stores normalized result digests, scopes, reason codes, IDs, choices and transitions. Protect it like the existing run store. A crash can leave private staging files.
- Keep host instructions, named Hermes skill proposals and project recipes separate. Managed Hermes sessions omit profile skills by default on both platforms. Respect the per-recipient read-only opt-in and keep it out of portable templates. For Antigravity system sign-in, repeat the isolated account check before each managed launch. A successful process or ACP session is insufficient evidence of provider-side effort. Report actual adapter delivery separately.

### Local verification and quota protocol

The private state directory `coordination-v1/<root digest>/` also contains `delivery-<digest>.json` version 1. Its key binds a workflow and consent. Requirements carry content versions, graph revision and change history. Host checks record a hash of the argv, test outcomes, entry and exit input identities, extra input digests, variant, requirement versions and existing attempt references. The project lock serializes short publications. Report writers use an independent nonblocking lock. No command, quota request or worker execution holds the project lock. The private journal anchors prepared reviewer identities and report digests before worker completion. Identical request receipts retain the original handle and generation. A local renewal targets the same result and requires a fresh preview.

Keep these files out of the config export, worker snapshot, portable templates, recipes and analytics. A paused or revoked consent cannot read this workflow through MCP. Reapproval with a different stamp uses a new ledger. Historical decisions remain local. Missing older proof fails closed without rewriting the previous acceptance.

The `coordinate` envelope's `delivery-panel` operation returns display text and typed rows for one workflow. Modes include open, save, remove, accept, except and renew. Both panels use the Python status projection, with a proof checked again on decision. Qt uses a transient thread and SwiftUI awaits the engine. Large test reports are read only by explicit local CLI actions. The MCP server exposes only `routes_delivery(project, workflow, criterion?)` for this view. The host cannot submit an execution command or mark a test passed over MCP.

The private `quota-v1` cache groups confirmed provider account scopes, each with named buckets and windows. A per-scope lock and refresh nonce discard late replies. The Codex adapter shares the isolated model discovery launcher and deadline. It initializes and reads `account/rateLimits/read` with `excludeResetCreditDetails`. Prefer the multi-bucket map over the legacy single bucket. Check the installed protocol offline with `codex app-server generate-ts --out "$temporary_directory"`. A missing or mismatched account ID cannot publish new readings. The quota cache and preview recommendations stay outside all preview, worker identity, consent and receipt digests. See [Delivery](DELIVERY.md) for the full operating procedure and limitations.
