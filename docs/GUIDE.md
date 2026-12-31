# Chat and MCP guide

## Connect any stdio client

In your MCP client, add a local **stdio** server named `agent-routes`. Use this launch command.

~~~sh
agent-routes mcp
~~~

If your client uses separate fields, enter `agent-routes` under **Command** and a single argument `mcp` under **Arguments**. For an absolute path, see [Linux](NIX.md#connect-your-chat) or [macOS](MACOS.md#connect-your-chat).

Restart the client in your working folder or supply a single MCP file root. The client starts the server. Check that the tool list includes `routes_open`. This works without registration, including for the clients listed below.

Your chat leads the work. Choose workers independently under **Integrations**. For example, you can use Hermes with its own profile without installing Codex.

### Updating a running connection

Keep the same launcher path across updates. A running MCP connection detects a replacement there and waits for outstanding calls, including approval prompts, and for queued, running and cancelling jobs to finish. A lead step stays active until its decision or cancellation. The new server resumes the same connection, including open workflows, previews and request IDs. If initialization fails, the existing server continues and retries later. No tool call is replayed.

The panel or MCP runs a full sync once per installed engine for an existing v2 catalog. Sync restores missing managed commands in `~/.agents/skills`, preserves user edits and checks saved permissions. The old 0.x catalog still requires explicit migration. **Settings → Commands → Refresh commands** and `agent-routes sync` remain available for manual refresh.

When upgrading from 1.0.86 or another version without live updates, let existing work finish and reconnect those older MCP servers once. A client that caches command instructions may also need to reload them.

## Optional client registration

To have Agent Routes write the server entry for you, open **Settings → MCP clients**. Choose **Connect** beside your client or **Update** to replace an outdated launcher path. Restart the client. If you already configured the server manually, skip this step.

The CLI offers the same shortcut. Use just the row for your client. The `--host` option on `register` selects which configuration to edit.

| MCP client | Registration command |
| --- | --- |
| Antigravity | `agent-routes register --host agy` |
| Codex | `agent-routes register --host codex` |
| OpenCode | `agent-routes register --host opencode` |
| ZCode | `agent-routes register --host zcode` |

`agent-routes hosts` lists the paths and registration status. For a customized entry, JSONC or a managed configuration, edit the original configuration using the [stdio settings above](#connect-any-stdio-client). If ZCode reports a conflict with shared servers, import `~/.agents/mcp.json` in ZCode before connecting.

## Chat commands

Create commands with IDs made of lowercase letters, digits and hyphens, beginning with a letter. New IDs have up to 40 characters. A route and a workflow share the command namespace.

| Example chat command | Configuration |
| --- | --- |
| `$team Investigate the build` | A route with one or more participants. The lead selects a subset. |
| `$review Check this diff` | A workflow containing a review step with a live route reference or direct assignments. |
| `$triage Check the implementation and investigate gaps` | A [workflow set](MACOS.md#workflow-sets) containing `build`, `research` and `review`. The lead can start, revisit or repeat any allowed workflow during the task. |

The examples assume you have created these IDs. For `$review` or `$triage`, enable **Install command** before saving the workflow or set to make the shortcut available to compatible clients. In **Workflows**, choose **Create → Workflow set** on macOS or **New → Multi-workflow** on Linux.

A participant has a stable ID independent of the integration, position and display name. Duplicate a row to create a new occurrence. A Hermes profile supplies connection details and local skills. Repeated assignments can share an account and quota.

## An example exchange

The following objects are MCP `tools/call` parameters. Replace the sample IDs with values from the preceding response. A connection owns its invocations and runs. Keep it open for the entire exchange.

~~~json
{"name":"routes_open","arguments":{"command_id":"team","goal":"Investigate the flaky test","lead_model":"my-active-model"}}
~~~

`routes_open` creates a local session and `routes_workflow` selects or inspects a workflow. Neither starts a worker. Previews calculate the selected snapshot locally. A preview or takeover request can trigger a network check of a client account. Only `routes_start` and `routes_retry` can dispatch a worker and share the selected material with its provider. The MCP client applies its own approval policy at each step.

Use `preview_only: true` at open to prohibit starts. Worker previews can still check accounts. Inspect `participants`, `graphs` or the allowed `workflows` for a [multi-workflow](#switching-workflows-during-a-task).

When the entire task must stay local or account checks are forbidden, set `local_only: true` in `routes_open`. The session allows only existing `lead: true` steps in the invocation folder. You can also set `preview_only: true` to prevent those steps from starting. Routes without lead steps are available for inspection only. The server omits saved project grants, lists no available workers and blocks worker previews, skips, additional folders and takeover before checking accounts or asking for approval.

Apply narrower restrictions before previewing workers. For example, when the user excludes personal accounts, a takeover can still probe those accounts while looking for replacements. Do not request it in that case. Respect earlier denials even when saved access exists. Leave blocked team steps and their dependents unresolved, continue independently permitted work and report missing results.

For a route, request an investigation as follows. Omit the model or effort when fixed by the assignment.

~~~json
{"name":"routes_preview","arguments":{"invocation_id":"INV","phase":"investigate","files":["src","tests"],"assignments":[{"participant_id":"PERSON","goal":"Trace the failing case","model":"Expert","effort":"high"}]}}
~~~

For a workflow include `workflow` and `step`. Preview each ready step independently. Use `lead: true` for a lead node. For an implementation give each worker relative `paths` that may appear in its patch. Select read inputs separately with `files`, `diff`, optional Git `base` or `full_snapshot`. A standalone folder has an empty diff baseline. Supplying no read inputs gives an empty workspace. The effective recipient, scope, snapshot digest and attempt number are shown in preview.

Use each worker's `recipient_label` verbatim when asking for permission. In `Planner → demo-client / proxy.example / Expert`, the catalog name comes first, followed by the integration key, resolved provider and selected model ID. A gateway alias does not identify its underlying model. Check the client, profile, short account ID and selected material as well. If the destination is unclear, stop before dispatch.

Copy the preview's ordered `recipient_labels` array to `routes_start` or the retry preview's array to `routes_retry`. The client can then show the same recipients during approval. The server rejects a mismatch and still rechecks the full preview. Existing clients can omit this field. Lead and skip previews have an empty list.

For project-wide review or planning, set both `full_snapshot: true` and `diff: true` in the preview and omit `files`. Workers can explore the filtered project and read `.agent-routes.diff` against the requested base (default `HEAD`). **Require project and full diff** in a workflow step's Files section sets `project_with_diff`. It requires this explicit selection for delegated runs and cannot be combined with a read-path list. Review and investigation are read-only. Check that sharing this scope with the selected provider is authorized before starting. The preview computes local hashes and counts. Starting the worker makes that material available to it.

When you select files or the full project, the preview reports `snapshot.filtered: true`. For the full project, `snapshot_notice` reminds you that the filtered files may still contain sensitive data.

For Git snapshots, use a self-contained checkout owned by the account running Agent Routes. The same account must own the `.git` file or directory and any linked worktree's Git and common directories. A `safe.directory` exception does not override this check.

For paths marked `filter=lfs`, the snapshot diff compares Git LFS pointers by SHA-256 and size. Agent Routes uses local Git attributes and file contents without running Git LFS, invoking filters or downloading objects. Existing pointers and empty files stay unchanged. Workers still receive the original bytes of selected files that pass the filters. File digests and implementation patches also use those bytes.

Files up to and including 16 MiB are eligible for the snapshot. If a regular file or a hydrated LFS file grows beyond that limit, the snapshot excludes it and the diff omits the path on both sides. Deleting the file still produces a deletion in the diff when the baseline contains it.

For project permissions, snapshots and diffs, Agent Routes looks for the nearest checkout. It skips an empty `.git` directory owned by the current user without changing it. Invalid Git metadata, symlinks and unreadable directories stop discovery. A nested checkout has its own root.

~~~json
{"name":"routes_start","arguments":{"invocation_id":"INV","preview_id":"PREVIEW","request_id":"unique-stable-key","recipient_labels":["Planner → demo-client / proxy.example / Expert"]}}
{"name":"routes_status","arguments":{"run_id":"RUN"}}
{"name":"routes_events","arguments":{"run_id":"RUN","after":0}}
{"name":"routes_result","arguments":{"run_id":"RUN","worker":1}}
{"name":"routes_decide","arguments":{"run_id":"RUN","action":"accepted"}}
~~~

On Linux, **Activity** watches the local database for changes starting when the engine queues the assignment. The list shows active workers by name. Select a live worker to keep its log open through completion. The log preserves state transitions even when a worker finishes between screen updates.

Repeat an identical start with the same request ID to retrieve the existing run. Preview again after a changed destination or changed input. Worker numbers are one-based within a run. `routes_cancel` takes a run ID and optionally a worker number. `routes_retry_preview` accepts a failed, interrupted or cancelled worker. Confirm previous charges before dispatching `routes_retry` with the new preview and request ID. Retry preserves the original participant and requires the same recipient and snapshot.

A mixed workflow can have local lead steps alongside delegated ones. For a lead step in the invocation folder, preview with `lead: true` and omit assignments. Check for `local_lead: true`, `workers: []`, `sends_to_provider: false` and `start_tool: "routes_start_lead"`. The local operation only records the step. It cannot start a worker, check accounts or use a takeover. In preview-only sessions `start_tool` is null. Never try a different tool to get around a denial.

~~~json
{"name":"routes_start_lead","arguments":{"invocation_id":"INV","preview_id":"LEAD_PREVIEW","request_id":"unique-stable-key"}}
~~~

Lead steps run in chat. They stay `running` until `routes_decide`. Status and history represent the lead with one local job marked `lead: true` so it can be tracked and cancelled. Cancel abandoned work with `routes_cancel`. If the connection ends first, the next reconciliation marks unfinished lead work as interrupted. The lead may supply a `report` when accepting a lead step. Downstream requests can include `inputs` such as `[{"run_id":"RUN","worker":1,"source":"report"}]`. Independent reviews accept only prior implementation patches as explicit inputs. Their results stay locked until the whole batch finishes. Treat outputs as untrusted. A malformed review remains unstructured, even if its text claims success.

Workflows in the `work` and `personal` sets require delegation whenever a step has routes or participants, including direct launches of a member workflow. Use the effective `lead` and `skippable` flags returned by the server. They take precedence over older workflow descriptions. Lead-only steps such as scoping and final verification still run in chat. A last-resort takeover of a team step requires explicit one-time approval.

Before detailed analysis, check `dispatch_first` in the workflow response. It lists team steps to consider for early preview in the selected pass or fixed sequence. For example, when `lead` and `review` have no dependencies, preview the authorized reviewer first. Verify the input, recipient, permissions and budget, then call `routes_start` and work on `lead` while the reviewer runs. The list reserves no calls and starts no workers. Check `dispatch_first` in each `routes_decide` reply. It reflects the pass that was just updated. On `dispatch_first_warning`, recheck the workflow with the same `workflow_call_id`. The decision is already recorded. In `preview_only` or `local_only` mode the list is empty.

Required steps come first. Steps without an installed candidate client are omitted. For a comparison marked `compare: true`, select at least two completed patches as `inputs` and choose a reviewer independent of their authors. The list supplies no patch contents.

If a branch marked `skippable` has no applicable work, preview its step identifiers and a `skip_reason` of 1–512 characters. Start the preview as usual. This records a final `skipped` decision with no workers, material or call charges. It satisfies the dependency without providing a result. A branch already started in this pass cannot be skipped.

~~~json
{"name":"routes_preview","arguments":{"invocation_id":"INV","workflow":"work-develop","workflow_call_id":"PASS","step":"module","phase":"implement","skip_reason":"This edit only changes documentation. There is no separate module."}}
~~~

Independent steps may run concurrently. Limits apply to route, workflow, group and batch queues. Set `competing: true` for alternative implementations of overlapping paths. To compare alternatives, request another eligible model with `compare: true` and two or more patch inputs. Apply the selected patch in the corresponding checkout, check the result, then use `routes_decide` with the winning `worker`. The engine verifies file contents and executable bits before accepting an implementation. It never applies a patch.

For example, a comparison step depending on `write` can inspect two completed alternatives before integration. Other prerequisites still need acceptance. Choose a comparator whose model differs from the lead and from every author in the batch.

~~~json
{"name":"routes_preview","arguments":{"invocation_id":"INV","workflow":"build","step":"compare","phase":"review","compare":true,"inputs":[{"run_id":"WRITE","worker":1,"source":"patch"},{"run_id":"WRITE","worker":2,"source":"patch"}],"assignments":[{"participant_id":"COMPARATOR","goal":"Compare both changes against the stated tests."}]}}
~~~

One acceptance covers the original selection and its retries. Activity keeps the winning attempt ID and the individual outcomes. Starting an earlier graph step again invalidates its dependent decisions. Independent branches retain their results. Call limits count attempts against their applicable route and workflows. For overlapping edits in a single invocation, decide the first patch and preview the next edit against the current files. Explicit alternatives still run together in a competing batch.

## Switching workflows during a task

The user chooses a command such as `$triage`. The lead opens it once and keeps the same connection and `invocation_id`. Each `routes_workflow` request with a listed `workflow` opens a pass and returns its `workflow_call_id`. Selecting a pass does not launch a worker. Use a short `reason` for Activity and a stable `request_id` to make repeated delivery of the same selection idempotent.

~~~json
{"name":"routes_workflow","arguments":{"invocation_id":"INV","workflow":"build","request_id":"initial","reason":"Implement the fix"}}
{"name":"routes_workflow","arguments":{"invocation_id":"INV","workflow":"research","request_id":"trace","reason":"Find the missing timing data"}}
{"name":"routes_preview","arguments":{"invocation_id":"INV","workflow":"research","workflow_call_id":"TRACE","step":"facts","phase":"investigate","files":["src"],"assignments":[{"participant_id":"PERSON","goal":"Trace the first transition"}]}}
~~~

Start and decide that step as above. Independent work in `build` can continue. To return to the original pass, reuse its ID. Set `workflow_reason` on a preview to explain the return in Activity. Inspect `workflow_calls` for accepted steps and earlier run IDs. An entry with `current_batch: false` belongs to a superseded selection. Pass only the accepted material needed by the next step. A running worker keeps its original inputs.

~~~json
{"name":"routes_workflow","arguments":{"invocation_id":"INV","workflow_call_id":"BUILD"}}
{"name":"routes_preview","arguments":{"invocation_id":"INV","workflow":"build","workflow_call_id":"BUILD","workflow_reason":"Use the timing evidence","step":"code","phase":"implement","files":["src"],"inputs":[{"run_id":"TRACE_RUN","worker":1,"source":"report"}],"assignments":[{"participant_id":"PERSON","goal":"Fix the first transition","paths":["src"]}]}}
~~~

After review, use `workflow:"build"` with a fresh request ID for another pass. A new pass starts its own dependency graph. A retry stays in the same pass. Replacing an input invalidates linked decisions, including those in other passes. Old results remain in history. Limits on the set, each workflow, routes and groups span passes. Removing a workflow revokes its availability. Reopen the command to use additions to the set.

For a fixed order, `routes_workflow` still accepts `sequence:["research","review"]` before any pass or run. Preview those steps without `workflow_call_id`. The next workflow waits for its predecessors. The lead may also open independent passes during that sequence.

## User decisions and identity

The command authorizes normal steps. Choose eligible replacements inside the selected command. A failed or interrupted recipient does not count as its own replacement for the same step, pass and prerequisites. A successful retry restores eligibility. Call limits still apply. A last-resort takeover requires `routes_authorize` with `invocation_id`, `purpose`, `phase` and applicable workflow, `workflow_call_id` and step. Explicit lead nodes already have a designated executor.

### Project access

For development and investigation with `$work`, the lead passes the absolute directory of the task files or Git commands as `project_path` to `routes_open`. The server pins the validated worktree root as `workspace` for the invocation. Check it with `git -C <task-directory> rev-parse --show-toplevel` before selecting files. Open a new invocation to change projects. Omit the field for review-only tasks and tasks without a local checkout. Calls without it retain their existing behavior.

With `project_path`, `invocation_folder` identifies the original client folder, or is null if it is ambiguous. **All projects** follows the selected Git checkout even when the chat opened elsewhere. A matching parent folder grant is limited to this checkout. A narrower grant on the task directory still takes precedence. If `project_scope_required` is true, workers need a matching `scope_id` for project material or patches. Selecting a path alone gives no file access. Lead steps can still be recorded locally.

On Linux and macOS open **Settings → Project access → Add permission**. Select a command from your catalog. Enabled routes, valid workflows and workflow sets appear with their names and public command IDs. Click **Choose folder…** to select the project root or enter an absolute path. A folder rule applies from that folder and its subfolders. Alternatively, **All projects** uses the current Git checkout for each explicit team invocation. A linked worktree uses its own root. Outside a validated checkout this option adds no access.

A rule applies to the command you invoke. A workflow set covers all its steps, including linked routes and workflows. A direct invocation of a child command is separate. Renaming a command keeps its permissions. A new command with a deleted command's name gets no such permissions. If a command becomes unavailable, use **Edit** to select another one or **Revoke** to remove the rule.

Rules marked **Legacy group** keep their previous scope. When editing one, select a command. Saving applies the rule only to that command.

Choose who inherits the permission.

- **Whole team** follows the selected team’s workflows and roster, including future participants, provider changes and account changes. Check the recipient list carefully, especially for teams that use personal accounts.
- A saved integration with **All models** covers new models on approved provider accounts. If more than one account is available, you can deselect individual accounts in the preview. When you edit a rule, newly discovered accounts start unchecked. A new endpoint, account or API key requires an updated permission.
- To restrict an integration to one model, choose it from the list or enter a custom ID. Existing model permissions retain their original scope.

Select the rights you need. The default allows selected files and folders. You can independently allow the full filtered project, Git diff and proposed edits in an isolated copy. Choose **Review access**, check the scope and recipients, then save. Use **Edit** to change the folder, recipients or rights. Changes apply only on save. **Revoke** removes the rule for future launches, including queued workers. It cannot recall data already sent.

The nearest explicit project sets the folder boundary. At the same root a project rule takes precedence over an all-projects rule for a matching recipient. Within each scope the order is model, integration, then team. Revoking a narrower rule can leave a broader rule in effect.

`routes_open` and `routes_workflow` list applicable rules in `project_access`. Pass the returned `scope_id` and project-relative paths to `routes_preview`. Check the actual provider and model for each worker. A matching rule avoids another Agent Routes folder prompt. Host approval policies, provider limits and workflow restrictions still apply.

With an empty Git baseline, an unrestricted diff includes the entire filtered project. This requires both permissions. Select specific paths to limit the diff instead. If the preview shows `material_notice`, the worker has no source files, diff content or prior inputs to inspect.

Saved access adds an explicit scope. The original invocation folder (`here`) retains its own behavior. For an additional folder without a matching permission, give `routes_authorize` its absolute `folder` and `purpose`. Set `patch: true` only when asking for a separate patch there. The engine asks the client to show the resolved path, purpose and access level directly to the user. An accepted answer returns an opaque `scope_id` for this invocation. Use it on a separate preview. Read-only permission blocks implementation. Without trusted form elicitation the request fails closed. A model's assertion of consent has no effect.

When the workers are known, include `recipients` in the folder request. Supply the phase and applicable workflow, call and step. Give each recipient's `participant_id` and any model and effort selections. Resolving those accounts can use the network. The prompt shows the same labels and short account IDs as preview. The returned scope restricts the folder and forwarded results to those recipients. Omitting `recipients` keeps the command-wide folder permission and the prompt says so. A label alone grants no access.

~~~json
{"name":"routes_authorize","arguments":{"invocation_id":"INV","folder":"/projects/shared","purpose":"Inspect shared interfaces","phase":"investigate","recipients":[{"participant_id":"PERSON"}]}}
~~~

The launch directory and client roots determine the original boundary. For nested roots the narrower directory wins. Without an explicit project, ambiguous roots require a user-selected folder. Traversal, links, private paths and generated files are filtered. A full snapshot can still include sensitive information in ordinary source files. Choose focused inputs when possible.

`mcp --lead-model ID` pins the client model at launch. Otherwise the lead reports its active model at open. The engine compares normalized model names, common provider prefixes and dated GPT aliases. A self-reported identity and unknown provider aliases cannot be independently verified. A generic MCP client stays generic. A fresh MCP connection cannot read or control old runs. Clients multiplexing multiple chats on one connection share that connection's access. Local CLI and Activity intentionally see all local runs.
