# Coordination v1

The host you approve plans the work, integrates patches and verifies the result. Coordination v1 is optional. Choose one supported host (`codex`, `agy`, `opencode`, or `zcode`) for an installed command or a registered project. Changing that host requires local approval. Ordinary routes still require explicit selection.

Coordination starts **off**. The selected host remains the only planner and integrator under the active consent. Codex CLI, its login and its project grants are not required when you approve another host and non-Codex workers. Nothing reads a Max or Ultra flag, changes the host model, or asks a second model to select a worker. Existing commands such as `$work-glm` still need explicit selection. Their generated skills keep implicit invocation disabled.

## Try it in five minutes

From a checkout with the dependencies in [pyproject.toml](../pyproject.toml), try a deterministic example. On Linux you can substitute the packaged CLI for `python -m agent_routes`.

```sh
python -m agent_routes coordinate demo | python -m agent_routes coordinate check --json -
python -m unittest discover -s tests -p test_coordination.py -v
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software python -m unittest discover -s tests -p test_desktop.py -k workflow
```

The example shows one ready contract and four waiting steps. Implementation and tests become ready once the contract is accepted. The tests use disposable Git repositories, a fake CLI, real stdio MCP sessions and separate competing processes. These commands do not install instructions or run provider probes.

## Visual editor

Open **Routes → Workflows** to see every saved workflow on this device. Search by name or command, then choose **Open** to edit it. Use **New workflow** for a blank graph or **Android demo** for an example. Saving, opening, renaming and deleting work without a project. You can save incomplete work as a draft. Use **Check plan → Check structure** to find missing details.

### Call a workflow by name

1. Give the graph a name such as **Проверка сборки**. Leave the command field blank to generate an ID from the name or enter `build-check`. Save. The resulting command for that ID is `$workflow-build-check`. The display name, card positions and command are separate.
2. Choose **Install command** and restart your host. For a command with older Git-only instructions, choose **Update command** to add standalone folder support. Edited files are preserved. The generated skill contains no task text, project paths or credentials. Installation alone grants no access. You can install several commands without selecting a repository.
3. Open **Policy → Project access**. Choose **Any project** to authorize just this installed command in the current task's folder without registering each project. Alternatively, select a registered Git root and **Installed commands** to permit compatible commands, including future installations, in that repository only.
4. Choose a **Coordinating host**. Check the enabled routes, recipients, model choices, phases, limits and file access, then choose **Review changes → Approve locally**. For host-only tasks, leave routes and recipients empty. Each review worker counts toward the call limit. Shared group limits can serialize otherwise parallel steps.
5. Type `$workflow-build-check Check this build` in the current project. If your host does not load shared skills, call the MCP tool directly. The host calls `routes_workflow(project=<absolute current project root>, workflow="build-check", goal=<task>)`. The engine checks the installed graph, permissions and destinations, then returns the template and its `workflow_id`. Use that ID for all steps. Use `run_id` instead of `goal` to resume a specific run. Repeating the same normalized task in this folder on this revision under the same consent reuses the ID. A different task or folder gets a separate run. A legacy manual policy still requires a locally approved run ID.

### Any project

This option appears on Linux and macOS for a saved, installed command. It authorizes explicit invocations only. It leaves ordinary route access, project registration, automatic coordination and all other commands unchanged. Keep **Allow all** off if you want to limit ordinary routes. A command approved for **Any project** can send the filtered contents of a new project to its approved recipients, so choose the appropriate command for each project.

- Use the exact, canonical Git root or a standalone code folder. A Git subdirectory, private directory, symlink alias or empty project string cannot select a different scope. Workers see the full filtered snapshot, including local edits and non-ignored untracked files. Patch paths limit accepted changes. For a folder without Git or a repository before its first commit, preview identifies a full-snapshot review. All included files count as additions. The app builds its private index outside the folder.
- The command's host, graph revision, routes, model recipients and limits are checked again at use. Pass `workflow="build-check"` to `routes_capabilities` to see destinations for that selection. Without a local policy, an unqualified query lists only eligible command names. Project recipes require project-specific consent.
- Registered project grants still restrict the host and workers. A local coordination policy takes priority, including when paused or invalid. Revoking a project policy blocks fallback. On that root use **Block any-project commands** or **Allow any-project commands again** to change the exception. The local CLI equivalents are `agent-routes coordinate revoke` and `agent-routes coordinate inherit-commands`. **Pause** or **Revoke** under **Any project** affects just the selected command across projects.
- Changing the graph or command ID removes this approval. Reinstall and review it again. Changes to approved routes or recipients also require a new review. The previous project policies and the ordinary **Allow all** setting never confer this approval.

**Library** returns to the list. **Delete workflow** asks for confirmation. Changing the graph or command, deleting a workflow or saving a draft removes its unmodified generated skill. Install again after completing changes. User edits to skill files are preserved. Moving cards or editing only the display name keeps the installation. Installing a different workflow does not replace the first one.

The first visit copies previous project saves and their layouts to `workflows-v1.json` beside the local settings. Duplicate command IDs receive numeric suffixes. The originals in `templates-v1`, legacy CLI operations and earlier project approvals are preserved. Unchanged originals stay out of the list after deletion. Install the library copy before using its named command.

After you remove or replace a command, completed attempts remain as local history labels in **Runs**. The host can only read or continue runs for the currently installed revision under the current consent. Outstanding reservations remain visible locally for reconciliation.

### Edit the graph

Use **Settings** on macOS or **Preferences** on Linux to switch between English and Russian. Click the color next to a role or integration in **Workflow colors** or in the inspector to choose a swatch or restore its default. These preferences stay on the device. Changing them leaves prompts, paths, identifiers, template revisions and permissions intact.

1. In **Graph**, select a card or pick a node ID in **Node settings**. Use **+ Node** to add a result. Under **Task**, set a unique lowercase ID, phase, expected result and acceptance criteria. Confirm a rename with Return on Linux or **Rename** on Mac. References and saved coordinates follow the new ID. Removing a card also removes its connections. A dashed outline marks an optional step. For implementation steps enter comma-separated relative patch paths or turn on **Host chooses paths**.
2. Under **Agents**, choose who can perform the task. **Host** performs it directly, **Subagent** delegates read-only work, and **Route** uses configured integrations. Card counts describe the available choices. **Runs** shows who actually participated. A manual review may use the reviewers selected in the step. Mandatory review requires the entire team. Picking a model adds that integration as a candidate. Use the first row to follow the policy or route, or choose an exact ID to pin it here. If the integration has no default, enter a model ID in the step and choose **Pin**. Removing an alternative clears its model. Undo restores both. Deselect unbound demo slots when replacing them with real integrations. For a fixed effort select one level. For host choice select the allowed levels.
3. Vertical layout follows dependencies from top to bottom. Switch to horizontal for left-to-right reading. Drag from an output port to an input or select the ports in sequence. An arrow A → B means B requires an accepted result from A. Select B and open **Links** to toggle A, reconnect the dependency or choose which result a review inspects.
4. Drag a card to move it. Drag the background or scroll to pan, pinch to zoom and use **Fit** for an overview. **Arrange** clears manual positions and lays out dependencies again. **Undo** and **Redo** include position changes. **Save** updates this workflow in the library. **Open** reloads the graph and its positions together. Saving grants no access.
5. In **Check plan**, mark the contract as accepted and pick a candidate per node. **Check structure** simulates readiness without project consent. After choosing a root in **Policy**, **Check project plan** additionally validates the approved bindings, required reviews and selected candidates. The checks run locally without a reservation, workspace, client call or permission change. The results describe the supplied scenario. They do not predict a decision by the coordinating host.
6. In **Policy**, choose the coordinating host, installed commands, manual or automatic consent, managed or hybrid native agents (hybrid is Codex-only), concurrency and call limits. For a self-only test leave routes and recipients empty. Otherwise select routes, then include each individual integration and choose its phases, budget group, group limit, preference and effort rule. Pick a model under a recipient to set a project-wide default for managed work. A node can select a model from the approved destinations. To allow another model, change the recipient or host choices and review the new access. Review the current and proposed host, policy, recipient descriptions and data scope under **Review changes**. Only **Approve locally** writes consent. Pause, resume or revoke here.
7. **Runs** shows attempts, readiness, pending reviews and the actual workers. Select two accepted results to compare them. Reconcile an unknown outcome before releasing it. **Recipes** shows proposed changes, their local evidence and version history. Edit the prose and choose clients and phases before approval. Reject, disable or restore versions here.
8. Under **Transfer** choose **Copy template**. In the destination editor use **Read from clipboard**, select a saved integration for each anonymous slot, then **Open as draft**. Fill in the private result descriptions, checks and any fixed paths. Review and approve access independently.
9. **Host → Preview instructions** shows the shared coordinator skill and, for Codex, the automatic `AGENTS.md` instruction before any installation. Installing or removing the shared skill writes only to `~/.agents/skills/route-coordinator-v1/`. Attaching or detaching the automatic instruction is Codex-only and never writes to the Codex home when another host is selected. Restart your host after changes.

### Choose patch paths per task

In the Linux or macOS workflow editor, select **Task → Implementation → Patch paths → Host chooses paths**. This option lets any approved host reuse the step across projects. Fixed paths remain the default. Switching to host selection clears this step's fixed list. **Undo** restores it.

The approved template records `"host_paths": true` and an empty `writes` list. Before `routes_preview`, the host inspects the task and supplies the same concrete relative files or directories in `node.writes` and `tasks[0].paths`, for example `["src/parser.py"]`. The preview shows the resolved `writes`. A changed list requires a fresh preview. An empty list, the project root and wildcard assignments are rejected. Fixed steps still require the exact saved list. Both choices limit the accepted patch. Workers still read the filtered snapshot.

Parallel branches need disjoint paths. The engine checks against fixed paths, accepted branches and active reservations. Add a dependency to edit the same file in sequence. A structure check can validate the dependency graph before any project or file is chosen. It cannot predict the host's eventual choices. Export carries the selection mode without file names. Review access on the destination before use.

See the [requirements and verification matrix](COORDINATION-AUDIT.md) for enforcement boundaries and platform coverage.

## Verify delivery

Open **Routes → Workflows → Runs → Open delivery** for one workflow ID. Capture the original intent and criteria before assigning tasks. Inspect the result, source tree, checks and decisions together. A missing mapping remains visible even after every planned task is accepted. Follow the [local walkthrough](DELIVERY.md) for a manual workflow, an Android/KMP change with OpenSpec, both Gradle variants and a second full review after a local edit.

- `coordinate define`, `spec`, `delivery`, `history`, `verify`, `import-report`, `decision`, `resolve-finding`, `renew-review`, `preview-replacement` and `accept-replacement` are local. Only `verify` executes a host command. It needs explicit arguments after `--`. `routes_delivery` is read-only and uses the server host and current project consent.
- `done` records a finished process. `ready` means the attempt can be inspected. `accepted` records the host decision on a specific node. Delivery separately checks the original criteria, actual integrated tree and current obligations. `review_incomplete` still describes worker completion. Inspect `review.completed`, `review.valid`, `review.blockers` and `review.current` for the managed review.
- Keep the original base commit for the next preview. An accepted historical review stays accepted after an edit, while `review_due` reflects the current tree. **Allow new review** authorizes a new generation locally. It neither launches workers nor refunds any calls. Reject a bad report and explicitly approve a retry instead.
- A required manual review can renew under the same task ID, even without a graph. Delivery checks current review evidence through both task and review links. The server checks the original artifact, file modes and changed regions before each new review. Follow the [renewal steps](DELIVERY.md#renew-a-manual-review) for compatible edits. A rewrite needs [local acceptance as a new generation](DELIVERY.md#replace-an-accepted-implementation).
- Workflow history keeps earlier accepted dependencies visible. Current review status controls new work. Delivery proofs use recorded group event times and can be read across CLI and MCP restarts. A decision rechecks live inputs and refuses a superseded proof.

## First use with a registered project

1. Install the CLI and connect your chosen MCP host as described in [the guide](GUIDE.md#connect-a-host). MCP registration connects a client to `agent-routes mcp --host <id>`, while the project policy separately authorizes which single host may coordinate that Git root. Use the same user, config and state roots for the desktop, MCP and supervisors. Run the commands below from the registered Git root, or add `--project /absolute/canonical/root` to each project action.
2. In **Integrations** save a client. Its default model is optional. Review the endpoint and network choice. Add the integration to a route and review its model, roles, limit and review policy. You can [override its model](GUIDE.md#choose-a-model) in the route, project policy or an approved node. Grant each distinct recipient in restricted projects. Under **Projects**, register the Git root and approve your selected coordinating host and the worker recipients. Prefer restricted projects. Ordinary project access remains necessary.
3. Inspect the local catalog. Listing and preview stay offline. A model refresh can contact a provider and consume quota. Verify aliases with the provider before sharing code. For Antigravity system sign-in, [verify the account](#worker-access-in-workflow-policy) before approving the policy.
4. Review the coordinator skill and install it only if wanted. Installation has no effect on existing grants, MCP registration, account logins or hooks.

```sh
agent-routes coordinate catalog
agent-routes coordinate instructions --host opencode
agent-routes coordinate install --host opencode
# Optional, for an existing integration named implementation
agent-routes coordinate refresh --json '{"integration":"implementation"}'
```

The shared skill lives at `~/.agents/skills/route-coordinator-v1/`. Automatic `AGENTS.md` instruction attach (`coordinate attach`), `spawn_agent` observation hooks, and `hybrid` native subagent registration are currently Codex-only; for `agy`, `opencode`, and `zcode`, use the MCP tools directly (`routes_capabilities`, `routes_workflow`, `routes_preview`, `routes_start`, `routes_decide`, `routes_delivery`) or shared skills where the client supports them. [Codex skills](https://developers.openai.com/codex/skills/) vary across versions. CLI 0.176 and newer can omit descriptions from the initial skill list. Restart your host after installing. Instructions convey intent. The server independently checks local consent and host identity on every use.

### Host capabilities

| Host (`--host`) | Managed MCP tools | Shared skill (`~/.agents/skills`) | Auto `AGENTS.md` attach | `hybrid` native / hooks |
| --- | --- | --- | --- | --- |
| `codex` (Codex) | Supported (stdio verified) | Supported | Supported (`$CODEX_HOME/AGENTS.md`) | Supported (host instruction + optional hook) |
| `agy` (Antigravity) | Supported (stdio verified) | Shared file only (client discovery depends on client) | Not supported | Not supported (`managed` only) |
| `opencode` (OpenCode 2) | Supported (stdio verified) | Shared file only (client discovery depends on client) | Not supported | Not supported (`managed` only) |
| `zcode` (ZCode · Z.ai) | Supported (stdio verified) | Shared file only (client discovery depends on client) | Not supported | Not supported (`managed` only) |

### Manual workflow without Codex (OpenCode 2 example)

MCP registration and project coordination policy serve separate functions: registering `agent-routes mcp --host opencode` connects OpenCode 2 to the server, while project grants and the local Coordination v1 policy authorize OpenCode 2 for a specific Git root. No Codex CLI, Codex login, or Codex project grant is required.

1. Register the MCP server for OpenCode 2 (`agent-routes register --host opencode` or configure `agent-routes mcp --host opencode`).
2. In **Projects**, register the canonical Git root and grant **OpenCode 2** host access (under a restricted policy or legacy host switch).
3. Inspect and approve a self-only manual policy for `opencode`. This spends no worker quota.

```sh
policy='{"version":1,"host":"opencode","mode":"manual","workflow":"small-fix",
 "routes":[],"targets":{},"groups":{},"native":"managed"}'
agent-routes coordinate inspect --json "$policy"
agent-routes coordinate approve --json "$policy"
agent-routes coordinate show
```

4. In a fresh **OpenCode 2** session in that repository, ask the host to call `routes_capabilities(project="<root>", phase="investigate")`, then reserve and complete a `self` node with `routes_preview`, `routes_start` (`route="coordinator"`, no `members`), and `routes_decide` (`ready`, then `accepted`).

The same flow works for `codex`, `agy`, or `zcode` by substituting `host` and granting that host in **Projects**.

Manual authorization covers one workflow including its dependent stages. The user must request it explicitly. MCP cannot authenticate the wording of a chat message. Use a new workflow ID for a different request and revoke the old grant. Changing `host` requires a new local approval and invalidates prior previews, receipts, results, retry approvals and proofs for the previous host. A tool argument, a repository instruction and a preset cannot enable v1.

### Persistent choice

Example for a route called `android-team` with two existing integration IDs. Replace these IDs using the local catalog. The policy must cover every mandatory reviewer. Keep unrelated work and personal targets out of this list.

```sh
policy='{
  "version":1, "host":"codex", "mode":"auto", "native":"hybrid",
  "routes":["android-team"], "parallel":2, "calls":6,
  "groups":{"corporate":2},
  "targets":{
    "implementation":{"group":"corporate","phases":["implement","investigate","review"],"mode":"inherit","preference":10},
    "tests":{"group":"corporate","phases":["implement","investigate","review"],"mode":"inherit"}
  },
  "recipes":["kmp-checks"]
}'
agent-routes coordinate inspect --json "$policy"
agent-routes coordinate approve --json "$policy"
agent-routes coordinate attach
agent-routes coordinate show
```

`attach` appends one marked fragment to `$CODEX_HOME/AGENTS.md` or `~/.codex/AGENTS.md` (Codex-only). It applies the skill only when capabilities return `auto` for the current root. It does not replace existing prose. Start a fresh session. Subsequent tasks need no special prefix when the instructions load. **Routes → Workflows → Policy** offers the same settings through native controls. Check the current and proposed host, policy and recipients before approval. Editing the coordinating host, data scope, endpoint, model, route, grants or a bound graph revision invalidates consent. Reinspect and approve locally. Moving cards leaves the revision intact.

Use `"graph":"android"` only after saving a locally bound graph. The optional Android example assumes the coordinating host defines the contract, a GLM slot implements it and a Qwen slot writes separate public contract tests. Replace both slots with approved integration IDs and select real source directories or let the host choose them per task. When tests need a new private API, change the dependency from `contract` to `implementation`. The host integrates both patches and runs Gradle. Use the optional native race investigation only for a remaining question when coordinating with Codex in `hybrid` mode. For an always-review route add a required route review for each implementation, reference its task in `reviews` and `requires` and list the complete team. The host integrates the patch before accepting the implementation. Connect the review to downstream nodes that require that implementation. A final integration check can then depend on both reviews. Making review wait on that downstream check would deadlock and is rejected. Keep manual reviews optional and start them only on user request. A small coupled edit needs only self.

## Worker access in workflow policy

In **Workflows → Policy**, include the recipient and choose its permitted phases. The following settings apply to that integration in the project policy. They stay out of exported templates. Review the proposed policy locally before approving changes.

- **Hermes** starts without profile skills in managed work. To let that worker use them, select **Read-only profile skills** (`profile_skills: true`). The worker can read the entire live `skills/` directory of its configured profile. Only enable this for trusted contents, including future edits. Text from skills can reach the model. The directory must exist and its path cannot contain symlinks. Memory, profile history and external MCP servers remain disabled. The host and other workers receive no mount. Hermes with Codex login has no profile grant. On macOS, `AGENT_ROUTES_NO_PROFILE_SKILLS=1` also prevents this grant.
- **Antigravity system sign-in** uses the desktop keyring on Linux and **Google login (agy)** on macOS. Select **Verify Antigravity account**. The app runs `agy login --status` in isolation with no project files. This can contact Google, without sending a model prompt. The draft receives a fingerprint of the reported account. The local CLI equivalent is `agent-routes coordinate verify-account --json '{"integration":"reviewer"}'` for an example integration named `reviewer`. Copy the returned `keyring_account` into that policy binding locally. Treat it as private. It is separate from the project grant for the model and login mode.
- Approval and MCP preview stay offline. The supervisor repeats the status check immediately before launching each managed Antigravity worker that uses system sign-in. Missing, ambiguous or changed identities block that launch. Verify again and review the policy after changing accounts. A status check cannot guarantee that the session stays unchanged after the check or that a model has remaining quota. The separate macOS Gemini API mode uses its own grant and skips this check.

MCP capability and preview rows expose only `profile_skills: true` or `account_check: "before_launch"` when applicable. The coordinating host cannot supply or override these policy fields in a task.

## Tools and data boundary

For a bound template, capabilities show the task ID for each effective model. A mandatory review uses its own model selection, independent of the implementation. If several required full-team reviews cover one implementation, the preview identifies the reserved one in `review_task`. Accept it before additional reviews. The original implementation base and route still apply.

Use `routes_capabilities(project, phase, policy=1)` to read approved IDs, clients, roles, local load, history counts, effort choices and group limits. Local `catalog` also shows unapproved choices and reasons. Local provider metadata is unverified. A refreshed listing lasts one hour. Reopening either editor or restarting the panel reuses it without querying the client. An expired or failed refresh leaves old IDs available as hints with the levels cleared. A successful refresh replaces the listing. Local Hermes and OpenCode configuration is read directly. See [model selection](GUIDE.md#choose-a-model) for the cache boundary. A listing is evidence of advertised support. A listing cannot establish online availability, charges or remaining quota. See [cached account limits](DELIVERY.md#cached-account-limits-and-preview-advice) for the separate read-only observation. Missing or expired evidence cannot authorize a host-selected level. `Ultra` is never an effort.

- With **Host choice**, local approval covers the listed model destinations individually. Each delegated row in `routes_capabilities` carries `host_choice`. Supply `node.models` keyed by delegated integration ID, and `node.review_models` to reserve a mandatory review. Pick a selectable effort for delegated `inherit` mode. If none are available, refresh models or set a fixed effort in policy. Policy or step pins and fixed effort still take precedence. Review the approval again if the set of destinations changes.
- `inherit` on a manual member uses route member override, target phase override, then the existing phase fallback. `fixed` needs one permitted level in `levels`. `choose` requires the host to select a supported level from the local list. Codex and Hermes with Codex login exclude max. Z.ai keeps model default. For mixed review teams use `review_efforts` keyed by integration in both the implementation and review node.
- The effective read scope is **the whole filtered snapshot**, including dirty tracked files and non-ignored untracked files. Review includes the full filtered diff. Declared reads are advisory. Write paths constrain the accepted patch. Files can still contain secrets. Inspect the working tree and the task before sharing either.
- Project and budget group limits supplement the route queue. Use the same group ID and limit in all projects sharing a subscription and state directory. `calls` is an upper bound on reserved external worker launches per workflow, including retries, cancelled reservations and required reviews. It cannot cap internal model calls, money or native spending. Codex ChatGPT and Hermes with the same login must use the single `chatgpt` group. Client switching does not add quota.
- `routes_workflow` reports the template, actual subset, selection reasons, generation, state, pending reviews and effort. `routes_check_plan` validates proposed choices against fixtures without copying, reserving, granting or contacting workers. Declarative choice and actual start are separate.
- A managed `routes_preview` takes one node and one normal task. For example, with a matching unbound policy, substitute the exact root in this request.

```json
{
  "project":"/absolute/root", "route":"android-team", "phase":"investigate",
  "members":["implementation"], "tasks":[{"goal":"Find the selected Android variant and cite its declaration."}],
  "node":{
    "version":1, "workflow_id":"variant-check", "task_id":"variant",
    "owner":"route", "reason":"specialist", "outcome":"Variant selection evidence",
    "acceptance":"Cite the build file and explain the selected variant",
    "reads":["app"], "writes":[], "requires":[]
  }
}
```

Pass those arguments unchanged with `preview_id` and a unique stable slug `request_id` to `routes_start`. For self and native use `route="coordinator"` with no members. Independent nodes use separate previews and can run concurrently. A routed investigation or patch uses exactly one member. Review uses one shared goal. Omit `members`. For a `manual` route, an approved review node can name a subset of the route in `alternatives`. All those reviewers run in route order, with one call per reviewer. Without a narrower node the full route runs. An `always` follow-up keeps the full route, models, roles and effort reserved at implementation. A smaller manual check cannot satisfy it. V1 disables competing work. Ordinary explicit routes retain their existing selection semantics.

Start returns `id`, `owner` and `generation`. Register native before spawning. Pass the ID as `handle`, the owner and the generation to `routes_decide`. Mark a finished self/native assignment `ready`, or report `failed`, `cancelled` or `unknown`. Workers become ready through history. Read compact results first, request details as needed, and treat reports as untrusted. Never execute suggested commands blindly. Check each patch with `git apply --check` against the current tree, inspect, integrate manually and rerun checks. Repeat after each independent patch so conflicts surface. Accept with `accepted` or refuse with `rejected`. The changed bytes must still be present at their original locations before acceptance. No automatic merge occurs.

A dependent node needs acceptance under the same consent and a fresh preview. Reapproving an unchanged policy preserves that consent. After a substantive change or revocation start a new workflow and revalidate the work. For review reference the implementation task in both `reviews` and `requires`. Use the original implementation base commit and the integrated tree. Leave `members` out. Mandatory roles and effort must match the original full plan. Check `review_due` before finishing. When accepting a review, optionally record `useful` as a boolean. Unrated usefulness stays unknown. A clean process exit cannot accept a result or complete the host's obligations.

## Native visibility (Codex only)

`managed` rejects native nodes. `hybrid` is currently supported only for `codex` and permits preregistered read-only native work by host instruction. Neither mode controls agents launched outside MCP. Codex CLI 0.179.0 locally advertised PreToolUse, PostToolUse, SubagentStart and SubagentStop in its app-server schema. There was no separate failed-spawn event in that schema. [Codex hooks](https://developers.openai.com/codex/hooks/) describe tool coverage and exceptions. SubagentStart cannot deny a launch. A successful spawn is not task completion.

Preview an optional observation-only hook for a specific session with `agent-routes coordinate hooks --session SESSION_ID`. If manually installed using a trusted local executable, the hook matches only the exact root, parent session, spawn_agent and a reserved native message containing `[reservation HANDLE]`. It stores hashed call correlation only. Missing events mean unknown coverage. It never approves or blocks a tool, reads a transcript or installs itself. Report actual completion and errors through `routes_decide`.

## Recipes, comparison and portability

The installed host skill, project recipes and untrusted drafts have separate stores. The ordinary named Hermes profile proposal flow is unchanged. For a successful managed worker the host may call `routes_propose_recipe` with the run ID, worker number and a short draft. A Gradle example follows.

```json
{"scope":"kmp-checks","when":"A shared module changes","steps":"Identify affected Gradle compile and test tasks","verify":"Ask the host to widen checks if shared API or CI results change"}
```

Use `agent-routes coordinate recipes` to inspect the local evidence reference and diff. Review for secrets, internal names, links, code and logs. Plain-text restrictions reduce risk and cannot recognize every secret. Use `coordinate recipe --json -` with an edited body and the draft hash from inspection.

```json
{"action":"approve","scope":"kmp-checks","draft":"HASH","body":{"scope":"kmp-checks","when":"A shared module changes","steps":"Identify affected Gradle compile and test tasks","verify":"Widen checks for a shared API change"},"enable":{"clients":["hermes","codex"],"phases":["investigate"]}}
```

Reject with `{"action":"reject","scope":"kmp-checks","draft":"HASH"}`, roll back with `{"action":"rollback","scope":"kmp-checks","version":1}` or use action `disable`. Approval does not edit the project policy. List the scope under policy `recipes`, then use `node.recipe` to select one procedure. Preview binds the exact version and hash. The checked prose travels in the task prompt, up to 3000 UTF-8 bytes. The optional read-only Hermes skills grant is independent of recipes. Hermes Codex login remains Mac-only, uses the existing temporary profile and relay and gets no real token.

`agent-routes analytics --json` includes `accepted_results`. Inspect observed client turns separately from worker launches, retries, review acceptance, queue time and partial coverage. Duplicate counts cover blocked starts and identical receipt replays. They are not projected savings. `coordinate compare --json '{"first":"HANDLE","second":"HANDLE"}'` compares existing approved single-worker results on equal task, input, model, sent effort and recipe with refreshed listings. It never starts another run. Unconfirmed provider effort remains unknown.

Ordinary portable presets retain role slots. For graph portability use `coordinate export --json -` with a graph document. `coordinate import --json -` takes `template` containing that export, a new local `id`, a positional `bindings` array of integration IDs and `local` entries with id, outcome, acceptance, reads and writes per node. Import only returns a draft. Review, save, grant and approve on the destination separately. No paths, prompts, account bindings, access, history or recipe trust are exported.

## Recovery and removal

Reuse the same request ID and payload after a lost reply. A changed payload conflicts. Unknown outcomes keep the project reservation. Check **Workflow → Runs**, **Activity**, `agent-routes status RUN_ID` and the actual worker or provider history. Queued cancellation may stop before launch. After dispatch, the provider may still be working even after local teardown. Never resubmit just because a deadline expired.

```sh
agent-routes coordinate show
agent-routes cancel RUN_ID
# Only after independent reconciliation, abandon the exact reservation
agent-routes coordinate release --json '{"handle":"HANDLE","generation":1}'
# Only after approving possible additional spend for a failed or released attempt
agent-routes coordinate retry --json '{"handle":"HANDLE","generation":1}'
```

Retry approval does not start a worker. Inspect the recipient and use a new preview and request ID. Ownership is local to cooperating processes sharing a state directory. Normalized words and scope checks cannot identify every paraphrase. Merge a conflict by reusing the existing result or explain a genuinely different near match in `separation`. Exact active duplicates and overlapping writes cannot be overridden. Separate machines, unrelated local processes and external APIs cannot provide global exactly-once execution.

```sh
agent-routes coordinate pause
agent-routes coordinate resume
# For complete shutdown, stop active work and reconcile reservations first
agent-routes coordinate revoke
agent-routes coordinate detach --host codex  # Codex only
agent-routes coordinate uninstall
```

Pause and revoke prevent new managed dispatches. They cannot recall submitted data. Detach removes only the intact global instruction block. Uninstall removes only matching generated skill files. Remove any observation hook you installed separately. Repeat revocation per project. Local history and recipes remain private on disk. Ordinary routes continue to require explicit selection.

### Switching hosts and recovery

- Existing `host: "codex"` policies keep their consent after upgrading; legacy host-less journal entries bind only to Codex under confirmed Codex consent. Downgrading to an older binary that only accepts `host: "codex"` fails closed for non-Codex projects.
- Changing `policy.host` (including switching `A → B → A`) always requires local approval and rotates consent. Previews, receipts, results, retry approvals and evidence from the previous host cannot be reused by the new host. To repeat an installed command, supply the goal again to get a new run ID.
- **Review changes** lists active reservations from all hosts before a switch. **Runs** keeps their host names visible even after pause or revocation.
- Use `--host` with commands such as `coordinate pause`, `coordinate revoke` and `coordinate verify` to guard against a concurrent host switch. If the project approves another host while the command waits for the project lock, the operation stops.
- If the saved policy is invalid, review and approve the policy again locally. This creates fresh consent. Local diagnostics can show the approved host. MCP diagnostics omit the coordination policy.
- Queued or running route workers from the previous host fail closed at their next verification check. Active `self` or `native` reservations from the previous host continue blocking overlapping work until you reconcile them and run `agent-routes coordinate release --json '{"handle":"HANDLE","generation":1}'`; `agent-routes coordinate show` and **Workflow → Runs** display each active reservation's `host`.
- `agent-routes coordinate retry` refuses attempts from a previous host; previewing the task under the new host starts cleanly at the next generation.
