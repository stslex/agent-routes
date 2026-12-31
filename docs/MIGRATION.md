# 1.0 release notes and migration

This release replaces the runtime with Rust, the Linux Python bridge with C++20 and the macOS UI with a SwiftUI client for Apple Silicon on macOS 26+. The 0.x updater cannot select the new platform-specific ZIP. On Mac, [install the new app from the DMG](MACOS.md#install) after completing step 1.

## Upgrade

1. Finish active 0.x work and close old panels and MCP servers. Keep the 0.x binary until the migration is verified.
2. Open the new app. It previews the 0.x catalog without changing the catalog or commands. Review command names, model choices and notices. To preview in a terminal, run `agent-routes migrate --preview` and review the local output before sharing it.
3. When ready, click **Migrate and refresh commands** under **Settings → Commands** on macOS or **Settings** on Linux. You can also run `agent-routes migrate`. Saving a catalog edit, including a tray or timeout change, also commits the migration. The engine writes a v2 catalog, records a rollback manifest and updates owned command files. Repeating migration returns the same saved IDs.
4. Check that your MCP client launches `agent-routes mcp` using the new executable. Update old paths, especially versioned Nix store paths, then restart the client. See [stdio setup](GUIDE.md#connect-any-stdio-client) and [optional client registration](GUIDE.md#optional-client-registration).
5. Resolve notices in **Workflows**. Select a variant if project policies supplied different worker choices. For a legacy `native` node that has no other executor, choose a participant, a route or an explicit lead. You can no longer create native subagent nodes.
6. Try a migrated command in your chat and inspect old runs in **Activity**. For a local preview, run `agent-routes preview ID`.

Old project registrations, host grants, strict pins and global access switches grant no access in 1.0. A new invocation starts at its folder. After migration, you can [save new project permissions](GUIDE.md#project-access) for specific integrations and models. Other folders need fresh user approval. Existing configurations retain route order, profile names, explicit choices, phase overrides, old caps, graph links and layout where present. Existing log files remain in place. The v2 supervisor cannot resume old processes.

The preview also detects a standalone `workflows-v1.json` without `config.json`. Project templates with the same name are disambiguated. Previously removed templates stay removed. Migrating the catalog leaves your MCP client configuration unchanged. A missing integration stays visible for reassignment and blocks execution of the affected graph.

`$workflow-review` becomes `$review` when available. A command conflict retains the prefixed ID, with a unique disambiguator if needed. The notices list shows changed names and edited files. Edited command files are preserved. Inspect them before use because their instructions may still refer to the 0.x server.

### Keeping route identities across v2 updates

When updating from 1.0.86, let work finish, close old panels and reconnect older MCP servers once before editing permissions. Subsequent [live MCP updates](GUIDE.md#updating-a-running-connection) keep the connection open and run a full sync when idle. Back up `config.json` and `route-keys-v2.json` together. The second file keeps route IDs stable while leaving the catalog readable by 1.0.75.

After a roster change, deletion or integration rename, saved rules may require the updated reader. In that case 1.0.86 loses access to the entire permissions file. Updating restores access to valid rules. Creating a route from an old draft gives it a new identity. Only restoring the original route from the archive reactivates its rules.

When you delete an integration, its model and integration rules stay with that archive entry, even if the command is still active. Reusing the name does not reactivate those rules. Restore the original integration to recover them.

If 1.0.86 renamed an integration and left a rule pointing to a missing name, the updated server suspends saved access for the affected command and project. Automatic sync records the unresolved rule. Edit the unavailable rule and select the intended integration before reusing the old name.

If a route renamed in 1.0.86 would share another route's ID, the updated server keeps the original owner's ID and assigns the renamed route a separate one. Review and rebind its unavailable rules before using it.

If different versions already saved rules under conflicting IDs, the updated server blocks saved access for that route even after a restart. In **Settings → Project access**, edit the unavailable rules and select the intended command again. Check model and integration restrictions before revoking any rule, since a broader team permission may remain.

## Rollback

Close v2 clients and stop workers first. `agent-routes migrate --restore` checks managed command files against the migration manifest. It refuses to overwrite a subsequently edited command, saves the current catalog as `backup-v2.json` and restores the original catalog and migrated files. The manifest lives at `$XDG_CONFIG_HOME/agent-routes/backup-v1/manifest.json`, with `~/.config` as the default configuration home. Later additions and host registrations are outside that initial manifest. Restore your previous client launcher when switching binaries. Keep backups private.

Rollback also saves existing route IDs in `backup-v2-route-keys.json` and moves saved project permissions to a private `backup-v2-permissions-<id>.json` file. A fresh migration also sets aside any v2 permissions left by an older rollback. Review the new catalog and grant project access again, even if the command names are unchanged.

After rollback, close or reload any old editors. A save from a stale v2 session fails even if the converted catalog has the same content. If an interrupted migration encounters a file matching neither the saved original nor the intended replacement, recovery stops before overwriting manual changes. Preserve that file and reconcile it against the backup before retrying.

## Protocol changes

- Start with `routes_open`. Replace `project`, saved host bindings and integration-keyed assignment maps with an invocation and participant IDs. Each launch requires a preview ID and a request ID. Old tool arguments are rejected.
- Use explicit commands. Planning and integration belong to the calling chat. There is no separate planner process, implicit auto-routing, forced fix loop or automatic full-team review.
- Use `routes_workflow` for graph details, switching between allowed workflows in one invocation or selecting a sequence in advance. After migration, opening the app or starting MCP automatically refreshes intact v2 command instructions. If you have customized a command, incorporate the [new call and resume instructions](GUIDE.md#switching-workflows-during-a-task) manually. Use `routes_result` for one attempt and `routes_decide` to accept or reject.
- Activity and CLI history are local. MCP access ends when the transport closes. A disconnected supervisor may complete work after its client exits.
- The local `coordinate` and evidence commands use v2 run IDs. Legacy policy management, grant editing and old project-scoped scripts are retired. The old delivery database is not converted into v2 criteria or decisions.
