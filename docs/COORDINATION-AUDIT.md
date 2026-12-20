# Codex v1 requirements and verification

This checklist follows the original implementation brief. [First use and recovery](COORDINATION.md) covers the operating steps. File and test names below refer to the current checkout. The tests use disposable homes and repositories, fake clients and synthetic credentials. No provider inference or live account check is part of this verification.

## Activation and compatibility

| Requirement | Implementation and evidence |
| --- | --- |
| Preserve the checkout, ordinary routes, member selection, queue, grants, presets and history | All changes are local. Existing suites cover routes, grants, permissions, queueing, retries, identity, presets, activity and reports. The new project journal also protects ordinary starts and retries while managed work is active. |
| Keep Codex in charge with its current model and effort | The host skill in coordinator.py describes decomposition, worker selection, integration and final checks. There is no selector model or host model override. Max and Ultra are outside the worker protocol. |
| Default off, explicit workflow or persistent opt-in | coordination.py validates Codex, canonical root, policy version, manual workflow ID or auto mode, recipients, route settings and project grants. A manual workflow is explicitly requested through the coordinator skill. The host supplies the user's intent. MCP cannot authenticate chat wording. |
| Show changes, pause, revoke and renew | The Policy form shows current and proposed settings, recipient labels and transfer scope. The server recomputes the reviewed seal on confirmation. Identical reapproval keeps accepted dependencies. Changed consent cannot reuse them. Covered by the studio, drift and pause tests in test_coordination.py. |
| Separate host instructions and ordinary route skills | Host preview exposes install, remove, attach and detach. Ordinary skills retain explicit invocation. A modified global fragment or unrelated skill blocks replacement. Tests exercise temporary files only. Loading the instructions still depends on host support. |
| Local work only | No system installation, real hooks, provider calls, npm, web view or second editor service. The current Python panel protocol serves both native clients. Nix checks use the source staging procedure in NIX.md. |

## Destinations and reasoning effort

| Requirement | Implementation and evidence |
| --- | --- |
| Approved capabilities only | routes_capabilities uses the server host and approved policy. It lists client, integration, model, phase, review role, read or patch scope, effort, freshness, availability, route limit, project limit, group and load. Local catalog inspection separately reports denied choices. Quota stays unknown. |
| Discover exact IDs without a prompt | models.py reads local Hermes and OpenCode configuration. Explicit Codex discovery paginates model/list using a disposable home with file-backed login, excluding the coordinator's provider configuration. Explicit Antigravity discovery uses isolated ACP selectors. Tests cover duplicate names, pagination, timeout and malformed output in test_models.py and test_agy_probe.py. An alias cannot verify the underlying GLM or Qwen version. |
| Reopen without another live refresh | Both editors and the CLI share the private listing cache. Fresh listings last one hour. Failed refreshes preserve ID hints and invalidate the levels. Login markers and client changes separate contexts. A system keyring cannot establish an account identity. Tests cover fresh, expired, failed, replaced, corrupt and changed-login listings, including an actual Qt reopen. |
| Clear, consistent picker | ModelOptions.qml shows exact IDs inline with the app palette for content, background, hover and selection. Local Codex cache hints cannot supply verified levels. ModelPicker.swift uses native appearance. Both preserve exact IDs. test_picker.py exercises keyboard selection, long IDs, profile changes, late replies and incompatible effort. test_desktop.py checks dark colors and cached selection. |
| Create a local binding and authorize its destination | Integrations saves the default. Routes, policy recipients and graph nodes expose inline overrides in increasing order of precedence. Restricted grants bind the exact effective model. Tests cover two routes sharing a member, per-node overrides, review model selection, cache validation, strict grants, bulk access and dispatch through fake clients. Projects pins recipients. Workflow policy explicitly includes integrations and phases. Client credentials and endpoint settings cannot be supplied in a managed node. An unverifiable keyring destination is blocked. |
| Inherit, fix or choose effort | Route overrides precede target phase settings and fallback. Graph constraints can narrow the policy list. Host choice needs a supported level, the adapter must permit it and the preview rejects mismatches. Codex login excludes max. Z.ai keeps default. See the effort, expiry and manual-order tests. |
| Distinguish evidence levels | Preview, worker history, Activity and Runs distinguish requested, computed, sent and confirmed. The client or relay records delivery. Mere success leaves provider confirmation unknown. No quota is inferred from a listing or a client switch. |

## Planning, ownership and execution

| Requirement | Implementation and evidence |
| --- | --- |
| Declare, check, reserve, start and decide | A graph is an optional template. routes_check_plan checks hypothetical choices. Each real result uses a typed node, task ID, workflow ID, outcome, criterion, roles, paths, dependencies and reason code. Only start reserves. The decision journal uses normalized digests and compact metadata. Private task inputs stay with the local run. |
| 1. Cross-process ownership | ownership.py uses flock and atomic replacement. Outcome identity is distinct from input fingerprints, request receipts and generations. Exact active duplicates and overlapping writes conflict across routes and workflows. A word-overlap heuristic allows explained separation for ambiguous matches. Paraphrases cannot be recognized reliably. |
| 2. Readiness, idempotency and legacy paths | Only accepted dependencies under current consent count. The project lock publishes the receipt before enqueue. A lost response replays the handle. Changed payloads conflict. A crash during enqueue requires reconciliation. Self and native registration share the same lock. See the two-process, stdio restart, receipt and legacy-fence tests. |
| 3. Cancellation, uncertainty and recovery | Reserved, queued, running, ready, accepted, rejected, failed, cancelled, stale and unknown states are distinct. Generation and owner gate completion. Unknown outcomes hold ownership until explicit resolution. Release and retry are separate local decisions. Fresh preview and start are still necessary. Tests cover queued cancellation, late generation and death after dispatch. |
| 4. Snapshot and recipient integrity | Preview binds ordered assignments, graph revision, consent, full review plan, recipe version and hash, base commit and filtered file contents. Worker preparation, queue exit and dispatch recheck the plan and staged copy. Tests alter credentials, permissions, graph, recipe, dirty contents, file type and prepared files. Moving a card leaves the proof unchanged. |
| 5. Concurrency and cost | Route admission, project slots, shared budget group slots and a workflow call ceiling work together. Use consistent group limits across projects. Calls reserve capacity for mandatory review and conservatively count previously reserved external assignments. No monetary or native quota is assumed. |
| 6. Observation and native modes | Managed plans exclude native. Hybrid permits preregistered read-only native work. A session-scoped optional hook correlates matching PreToolUse and PostToolUse events using a reservation handle. The installed CLI schema and anonymous fixtures establish event shape only. Completion and errors still require host reporting. There is no global interception or exactly-once guarantee outside cooperating processes. |

## Host decisions, graph and transfer

| Requirement | Implementation and evidence |
| --- | --- |
| Decide whether to delegate | The coordinator skill permits a self-only plan and one narrow native question without recursive delegation. Preferences are editable. Role, access, cost group, load and local history inform selection. No built-in model ranking is assumed. These judgments are host instructions. |
| Avoid repeated work and preserve independent review | One non-review assignment selects one member. Competing assignments are disabled in v1. Always review retains every member, role and effort, checks integration and original base, and gates dependent work. A graph that makes a required review wait on its own blocked successor fails validation. Manual review needs a user request. See the full-review and blocked-dependent tests. |
| Treat evidence as untrusted | The host inspects compact reports, checks patch applicability against the current tree, integrates and tests. Automatic merge is absent. Acceptance checks the delivered patch hash and reverse applicability. Stale reviews cannot be accepted. A clean process exit only makes a result ready. Human or host judgment is still necessary for semantic conflicts. |
| Native, optional graph editor | Workflow.qml and WorkflowView.swift leave the route list available. Forms cover names, outcomes, phases, acceptance criteria, owners, model alternatives, effort, paths, optional steps, dependencies and review references. Renaming updates edges and coordinates. Removing nodes cleans up references. No JSON authoring is required. |
| Edit edges and inspect errors | Drag cards and ports, reconnect destinations, remove links, use keyboard dependency toggles, undo, redo, reset, zoom and fit. process.py checks cycles, self-dependencies, paths, recipients and mandatory review. Layout is stored separately. An attempt records its original revision. |
| Inspect runs and simulate | Runs shows actual attempts, stored reason, readiness, missing inputs, optional skips, queue wait, group, effort and review obligations. Check structure is offline. Check project plan also applies consent and local evidence for selected candidates. Neither creates a reservation, workspace or inference. |
| Android and small changes | The shared fixture starts with a self-owned KMP contract. Two abstract slots cover separate implementation and test paths. Change test dependencies when a private API becomes necessary. Codex handles integration and verification. Native race analysis is optional. A manual self-only example appears in COORDINATION.md. |
| Portability | Transfer copies only role and effort rules, anonymous integration slots and positional edges. Import requires local mapping and leaves private fields blank. Malformed imports and missing bindings fail. The ordinary route preset format remains separate. |

## Skills, recipes and analytics

| Requirement | Implementation and evidence |
| --- | --- |
| 1. Separate stores | The host skill, legacy named Hermes proposals, project recipe versions and untrusted drafts have distinct lifecycles. Project recipes record scope, provenance, hash, version, enabled clients and phases. |
| 2. Read-only delivery | Approved bounded text is included in the worker brief. Preview and dispatch compare the selected hash and version. There is no installation of recipe files in worker profiles. The recipe tests include tampering and client isolation. |
| 3. Review before enablement | Successful workers can supply a host-proposed draft. The local Recipes page shows evidence and a diff, supports edits, explicit approval, rejection, disabling and rollback. Filters reject paths, links, common code and command syntax. Deduplication uses scope and content hashes. Text filters cannot recognize every secret or equivalent paraphrase. |
| 4. Hermes login isolation | The macOS relay and temporary profile support approved plain text without importing user skills, memory or arbitrary MCP. Linux keeps named profiles. The synthetic login-channel test runs on Linux. Native isolation still requires macOS. |
| 5. Shared quota and comparison | ChatGPT login requires the shared chatgpt group. Comparison reads two accepted runs and checks task, inputs, phase, listed model, delivered effort and recipe. It starts no worker. Usage measurements cannot establish the remaining quota. The separate quota adapter requires provider confirmation. |
| Accepted-result analytics | Existing export and local analytics add observed launches per group, duplicate prevention, accepted and useful reviews, wait, duration, retries, rework, observed client turns and telemetry coverage. Unknown usage stays unknown. Existing finding classifications remain intact. |

## Delivery and account checks

| Priority | Enforcement and reproducible evidence |
| --- | --- |
| P0, original coverage | `test_delivery.py` exercises real CLI definitions and checks, an unplanned requirement, distinct build variants, explicit exceptions, edited criteria, removals and read-only spec proposals. `test_external_inputs_and_panel_contract` compares the Python response with the Swift fixture. |
| P0, local evidence | The ledger records a pending command before execution and compares the filtered tree and extra inputs on both sides. A newer failure, unchanged report, interrupted run, malformed result, duplicate or empty suite cannot inherit a previous pass. Imported results have no authority. The wrapper cannot attest the truthfulness of a local build tool. |
| P0, review | Tests reproduce three processes with two valid reports, recheck after rejection, classify a confirmed finding, resolve it and run again. Prepared identities, exact report checksums, full parser output and the original base constrain acceptance. Legacy attempts retain history and need new verification. |
| P0, renewal | Tests edit bytes, executable bits, untracked data, the review reference and layout. The same selection gates preview, dispatch, acceptance, calls and progress. Existing process and stdio tests cover contention and receipt replay. A second required review can renew after the primary one. |
| P1, account scope | `test_quota.py` exercises a fake isolated app-server, shared Codex/Hermes login, multiple windows and buckets, stale resets, a failed refresh, account rotation and late responses. No live entitlement, macOS relay or provider bill is established. |
| P2, preview | A deterministic advisory uses local coverage, outstanding findings and declared paths. Tests check the selected worker, effort and mandatory team. It cannot change a reservation. |

See the [walkthrough and verification commands](DELIVERY.md#offline-verification). The Qt test opens Delivery and saves an original criterion through the native bridge. Swift tests decode the same panel contract. Native interaction still requires the Mac checklist.

## Verification boundaries

- The Python suite and Nix flake checks include Qt offscreen tests. The Qt interaction test uses actual mouse and keyboard events for connection, rename, edits, policy review and approval on a temporary project. The Android fixture round-trips through both document formats.
- Swift parsing and portable Swift tests cover the graph, reconnection, deletion, history, rename, serialization, policy fields and model picker state. Linux lacks SwiftUI, AppKit and Seatbelt. Follow the [Mac verification checklist](MACOS.md#coordination-verification-on-a-second-mac) for the application build, native interactions, signed bundle smoke and platform isolation tests.
- Provider entitlements, live login changes, remote cancellation and event coverage in a production Codex session have not been tested against live accounts. No real project consent or host installation is needed for the offline suite.
