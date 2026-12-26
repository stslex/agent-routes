# Verification of [issue 38](https://github.com/stslex/agent-routes/issues/38)

The rows follow the issue in order. This is a map of checks and their limits. Use the CI record for the exact revision under test. Contract names below omit the `test_` prefix from [the offline suite](../tests/contracts/test_engine.py). Other evidence comes from [Rust tests](../crates), [Swift tests](../desktop/macOS/Tests/AgentRoutesTests), the [Qt fixture](../tests/contracts/panel.py) and the [extracted bundle check](../desktop/macOS/scripts/check-archive.sh).

## Product and implementation

| Requirement | Behavior and evidence |
| --- | --- |
| Goal and examples | The existing chat leads `$team`, `$review` and `$triage`. The [guide](GUIDE.md) shows MCP equivalents. The [command generator](../crates/catalog/src/commands.rs) uses explicit invocation. The desktop has no start action, checked by `connections`. |
| 1 · Integration | A named connection holds the worker client and optional Hermes profile. `hermes_profile`, `active_opencode_profile` and `codex_local_catalog_and_efforts` exercise synthetic profiles. |
| 1 · Participant | Each occurrence has a separate ID, name, instructions, specialization, model and effort. The caller supplies the task. `many`, `many_workflow_participants_and_review` and Swift `bothEditorsRoundTripThroughRust` verify both kinds of assignment. |
| 1 · Route | A reusable group can contribute a subset of its participants to a task. `retry_slots` and `live_route_and_joint_steps` select by ID. |
| 1 · Specialized workflow | The graph contains steps, dependencies, expected outcomes, acceptance criteria and inputs. Rust `joins_live_references_and_cycles` checks broken graphs. |
| 1 · Multi-workflow | `graph` and `multi_budgets_and_selected_material` exercise a subset and the chosen order. `multi_rename_checks_final_references_before_commit` rejects self-references after renaming, including in drafts. Both editors exclude the original and pending IDs from new choices and let the user remove invalid selections. |
| 1 · Fixed and unset fields | `lead_aliases_and_independent_choices` preserves explicit fields and rejects overrides. `codex_local_catalog_and_efforts` rejects a known unsupported level. `live_route_and_joint_steps` checks the preview destination. |
| 1 · Repeated occurrences | Swift `repeatedAssignments` tests duplicate, deletion, edit and reversal. Both editors save 100 separate occurrences of the same integration. `many` rejects duplicate IDs. `retry_slots` checks cancellation, stable IDs and fresh attempt IDs. |
| 1 · Local skills | `hermes_profile` checks that the worker can use the selected skills without receiving the profile environment or Codex login. The provider relay holds the account material. No shared workflow skill store is created. |
| 1 · Account, funding and substitution | `account_cache` covers shared account identity, changed accounts and corrupt cache data. `active_opencode_profile` rejects stale fallback. Preview and Activity carry provider, profile and funding when known. Substitution is limited to the selected team. |
| 2 · Caller and connection | `graph`, `host_preflight` and `connections` use a custom client and synthetic setup files, handle conflicts and preserve existing launchers. The server uses the peer identity or a generic label. |
| 2 · Explicit lead | `live_route_and_joint_steps` accepts a lead report in the existing session and then starts two worker branches. A lead-only step launches no worker. |
| 2 · Model exclusion | `lead_excluded`, `lead_aliases_and_independent_choices` and Rust `canonical_model_names_ignore_harness_and_effort_aliases` cover normalized aliases and fixed or supplied choices. The same check applies to graph, route, retry and substitute selection. |
| 2 · Last resort | `lead_takeover_declined` leaves no run after refusal. `lead_aliases_and_independent_choices` blocks takeover when a substitute is available. The acceptance stamp binds the phase, sequence, step and catalog. |
| 2 · User decisions | `isolated_worker` prohibits starting a preview-only request. `confirm` rejects model-generated consent and clients without elicitation. `confirmation_does_not_block_status` checks concurrent control. |
| 3 · Nodes, branches and joins | `live_route_and_joint_steps` combines lead, direct assignment, live route, independent steps and a join. `many_workflow_participants_and_review` exercises several people per node. |
| 3 · Live references | `stale_and_competing` and `live_route_and_joint_steps` reject dispatch after edits. `decisions_follow_current_dependencies` invalidates stale decisions. Historical runs keep the resolved recipient. |
| 3 · Sequence and inputs | `graph` rejects unlisted and out-of-order work. `multi_budgets_and_selected_material` selects review alone or research then review, with explicit inputs. The server returns IDs and descriptions. |
| 3 · Parallelism | `disjoint_edits_and_changing_limit` waits for both isolated clients to edit separate files and then queues a job under a new cap. `review_visibility_and_disconnect` checks serialization. `result_write_failure_is_local` preserves sibling work. |
| 3 · Alternatives | `compare_before_integration_and_persist_winner` rejects repeated inputs, author-as-comparator and an unapplied patch. `competing_retry_has_one_winner` prevents a second winner through the parent run. |
| 3 · Git boundaries | Rust workspace tests check ownership, reject redirected metadata and alternate object stores, validate worktree and submodule links, and skip non-UTF-8 Git paths on Linux. The snapshot disables the multi-pack index even when enabled locally. The subtree diff test reads packed objects in a repository with an index. |
| 3 · Context and patch paths | `subtree_and_consent`, Rust `nested_git_diff_stays_in_the_subtree`, `standalone_filters_nested_ignores_and_git_stores`, `patch_scope_and_postimage_are_separate_from_reads` and `implementation_needs_one_patch_policy` distinguish focused files, snapshots, diffs and patch paths. |
| 3 · Independent review | `review_visibility_and_disconnect` blocks early results. `review_inputs_and_delegated_fix` rejects a peer report in an independent review and confirms delivery to an implementer. Review can start without an implementation. |
| 3 · Findings and fixes | The lead receives each result. Unstructured reviews remain marked as such. Follow-up fixes and further review are explicit. There is no automatic loop. |
| 4 · Invocation boundary | `client_roots_and_ambiguous_folder` chooses the narrower root, refuses untrusted ambiguity and accepts a direct user choice. `subtree_and_consent` covers standalone and nested folders. |
| 4 · Retired grants | The suite starts with the old global switch enabled. `private_roots_with_aliased_home`, `subtree_and_consent` and `per_command_policy_migration` check that old grants do not expand scope. Both clients use Settings for MCP clients. |
| 4 · Expansion | `confirm` and `subtree_and_consent` separate approval to read from approval to prepare an external patch. Access does not carry into another invocation. Rust `links_and_root_replacement_are_rejected` and the Darwin boundary test exercise aliases and changed paths. |
| 4 · History ownership | `graph` sends valid status, cancel, decision, events, delivery and result requests from a second caller. `review_visibility_and_disconnect` verifies that the local CLI and panel can still inspect completed work. |
| 5.1 · IDs throughout | Stable IDs, per-attempt accounting and histories are covered by `many`, `retry_slots`, `commands_and_history` and the two desktop fixtures. Storage tests force event insertion to fail during claim and finish, check rollback and verify that a late finish cannot duplicate a cancellation. |
| 5.2 · Shared runtime | [Engine notes](ENGINE.md) map the Rust crates. `darwin_worker_boundary_and_descendants` and `darwin_snapshot_tools_inside_worker` cover the Darwin process guard and staged file tools. `relay_model_ids` checks the local relay on both platforms. |
| Provider protocols | Rust tests bound unterminated frames, hold eight relay connections through a retry, and check Chat and Responses effort handling. `darwin_codex_relay_and_cold_acp_catalog` injects late updates from an old session. The Linux VM tests writable sibling files and pinned parent directories for Codex, OpenCode and Hermes. |
| 5.3 · UI and rollout | Both clients have Activity, Routes, Workflows, Integrations and Settings. On macOS, [Usage](MACOS.md#usage) is a sixth tab. Linux opens usage from Activity. Swift tests cover grouping, filtering, interrupted saves, a stopped child, step references and stale selections. See [macOS](MACOS.md), [Linux](NIX.md) and [Russian onboarding](RU.md). |
| 5.4 · Upgrade and recovery | `legacy_effort_and_partial_policy_migration`, `migration`, `project_templates_and_pinned_effort`, `commands_and_history`, `missing_legacy_integration_is_editable_but_not_runnable` and `rename_keeps_pending_migration_variants_editable` cover choices, variants, legacy native steps, conflicts and history. |
| 5.4 · Non-destructive opening | `panel_launch_preserves_legacy_files_until_explicit_save`, `panel_previews_workflow_library_without_config` and `stale_panel_cannot_undo_rollback` protect 0.x installations. |
| 5.4 · Repeated import | `rollback_reimport`, `rollback_keeps_latest_v1_edits`, `rollback_preserves_recreated_command`, `rollback_refuses_fifo` and `interrupted_migration_preserves_manual_edits` exercise restore, edits and recovery. |

## Implementation choices

| Choice | Boundary |
| --- | --- |
| Identity and lifetime | A transport owns its runs. Multiplexed chats on one connection share that access. Reconnecting loses it. Extra folder grants belong to one invocation. |
| Model identity | A pinned model takes priority. Otherwise the caller supplies the active ID at open. Missing identity blocks delegation. Unknown aliases and a dishonest client cannot be verified offline. |
| Patch delivery | Each worker receives its own copy. The lead integrates changes and the engine checks the postimage. No checkout writes or worktrees are required from the worker. |
| Budgets | Queue parallelism, per-command calls, worker timeout and cached provider quotas remain separate. A retry is a new attempt. |

## Acceptance checks

| Issue checklist | Evidence and remaining boundary |
| --- | --- |
| A1 · Custom client and second caller | `graph`, `isolated_worker`, `review_visibility_and_disconnect`. Local fake executables exercise blank CLI messages and multi-step usage in `codex_ignores_blank_messages_but_requires_a_report` and `relay_model_ids`. |
| A2 · Subtree, expansion, links and aliases | `client_roots_and_ambiguous_folder`, `confirm`, `subtree_and_consent`, `private_roots_with_aliased_home`, Rust scope tests and Darwin process guard. |
| A3 · 100 occurrences | Swift `bothEditorsRoundTripThroughRust`, Qt `panel.py`, `many`, `many_workflow_participants_and_review` and `retry_slots`. The Qt fixture also exercises keyboard edits, checkbox focus across workflow edits, a mouse drag, single-step undo, filters, journal selection, tray startup, failed engine startup and a catalog reload after saving the timeout. Swift `tabChangesEndHiddenEditingAndKeepArrowNavigation` switches an inactive panel and sends three consecutive arrow keys. |
| A4 · Dynamic choices and consent | `lead_aliases_and_independent_choices`, `lead_takeover_declined`, `hermes_profile` and provider tests. |
| A5 · Graph, parallel edits and comparison | `live_route_and_joint_steps`, `disjoint_edits_and_changing_limit`, `stale_and_competing`, `compare_before_integration_and_persist_winner`, `competing_retry_has_one_winner`. |
| A6 · Multi-workflow and independent review | `graph`, `multi_budgets_and_selected_material`, `review_visibility_and_disconnect`, `review_inputs_and_delegated_fix`. |
| A7 · Upgrade twice and stale destinations | `migration`, `commands_and_history`, `rollback_reimport`, `stale_panel_cannot_undo_rollback`, `live_route_and_joint_steps`. |
| A8 · Platforms | The [macOS workflow](../.github/workflows/macos.yml) tests the debug and archived engines. The Swift tests cover explicit save retry, interrupted saves and deletes, concurrent preference changes, step ID edits and links inside the update bundle. The archive check verifies the signed app through a parent alias. [Nix checks](../nix/checks.nix) test the package and offscreen Qt. The [Linux workflow](../.github/workflows/nix-flake.yml) runs the full isolation suite in a [NixOS VM](../nix/isolated-workers.nix). `doctor_checks_worker_launch` separates installed tools from a usable sandbox. Physical pointer behavior, assistive technology, live accounts and installed upgrades require separate acceptance. |
