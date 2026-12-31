//! Catalog-side changes to the runtime's existing grant file. Keep rows and
//! their order intact; the runtime owns account binding and rule selection.
use super::archive::TargetChange;
use super::commands::{Backup, existing_text};
use anyhow::{Context, Result, ensure};
use ar_core::{Catalog, Map, Route, Value, config, id, json, uid};
use serde::{Deserialize, Serialize};
use std::{collections::BTreeSet, fs::File};

pub(super) const FILE: &str = "project-permissions-v2.json";
pub(super) const LOCK: &str = ".project-permissions.lock";
const BACKUP_PREFIX: &str = "backup-v2-permissions-";
// 1.0.86 rejects unknown Grant fields. Mark only changes that a reader
// without the sidecar or catalog transaction lock cannot safely interpret.
pub const PERMISSIONS_PROTOCOL: u8 = 3;

/// An archived target has a provable owner. A target lost during an
/// old-client edit instead requires an explicit choice in Project access.
#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SuspendedTarget {
    Archived(String),
    Unresolved,
}

pub(super) fn is_backup(name: &str) -> bool {
    name.strip_prefix(BACKUP_PREFIX)
        .and_then(|s| s.strip_suffix(".json"))
        .is_some_and(id)
}

// Only take this lock under .catalog.lock, including journal recovery.
pub(super) fn lock() -> Result<File> {
    ar_core::lock(&config().join(LOCK))
}

pub(super) fn quarantine(changes: &mut Backup) -> Result<()> {
    if let Some(data) = existing_text(&config().join(FILE))? {
        let backup = format!("{BACKUP_PREFIX}{}.json", uid());
        changes.insert(backup, Some(data));
    }
    changes.insert(FILE.into(), None);
    Ok(())
}

fn rule_target(row: &Value) -> Option<&str> {
    match row["audience"].as_str().unwrap_or("model") {
        "model" | "integration" => row["key"].as_str(),
        _ => None,
    }
}

fn applies(change: &TargetChange<'_>, row: &Value, previous: &Catalog) -> bool {
    let Some(key) = rule_target(row) else {
        return false;
    };
    let suspended = &row["suspended_target"];
    match change {
        TargetChange::Restore { key: restored, id } => {
            key == *restored && suspended["archived"] == *id
        }
        _ if !suspended.is_null() => false,
        TargetChange::Reconcile => !previous.targets.contains_key(key),
        TargetChange::Delete { key: deleted, .. } => key == *deleted,
        TargetChange::Rename(rename) => key == rename.old && !rename.pending(&row["command"]),
    }
}

/// Return the permission lock to the caller for the duration of the commit.
pub(super) fn update(
    changes: &mut Backup,
    previous: &Catalog,
    next: &Catalog,
    aliases: &Map<String>,
    target_change: Option<TargetChange<'_>>,
    restored: Option<&str>,
) -> Result<Option<File>> {
    let active: BTreeSet<_> = next.routes.values().map(Route::identity).collect();
    let prior: BTreeSet<_> = previous.routes.values().map(Route::identity).collect();
    let mut retired: BTreeSet<_> = prior.difference(&active).cloned().collect();
    let mut protected = BTreeSet::new();
    let prior_aliases: BTreeSet<_> = aliases.values().map(String::as_str).collect();
    let mut disappearing = prior_aliases.clone();
    for route in next.routes.values() {
        let key = route.identity();
        let roster = route.roster_identity();
        if key != roster {
            // An orphaned grant for the incoming roster (e.g. on import of
            // an inline key) must stay inactive when we remove the inline key.
            if !active.contains(&roster) && !prior_aliases.contains(roster.as_str()) {
                retired.insert(roster.clone());
            }
            if aliases.get(&key) == Some(&roster) {
                disappearing.remove(roster.as_str());
            }
            protected.extend([key, roster]);
        }
    }
    if target_change.is_none()
        && restored.is_none()
        && retired.is_empty()
        && protected.is_empty()
        && aliases.is_empty()
    {
        return Ok(None);
    }

    let guard = lock()?;
    let Some(text) = existing_text(&config().join(FILE))? else {
        return Ok(Some(guard));
    };
    let mut rows: Vec<Value> = serde_json::from_str(&text)?;
    ensure!(
        rows.iter().all(|row| row
            .get("protocol")
            .is_none_or(|v| *v == PERMISSIONS_PROTOCOL)),
        "unsupported project permissions protocol"
    );
    if let Some(TargetChange::Rename(rename)) = &target_change {
        let new = rename.new;
        // Even a different slot at the destination can shadow the moved rule.
        ensure!(
            !rows
                .iter()
                .any(|row| row["suspended_target"].is_null() && rule_target(row) == Some(new)),
            "conflicting project permission on {new}; review destination rules before renaming"
        );
    }
    let mut changed = false;
    for row in &mut rows {
        let key = row["command"]["route"].as_str();
        let archived = row["route_archived"] == true;
        // Never let another roster edit hide an existing split between two
        // writers. The user can still inspect, rebind or revoke those rows.
        if let Some(id) = key
            && !archived
            && prior_aliases.contains(id)
        {
            // A protected grant with its own active owner is independent of
            // a second route reusing the owner's former roster. Never upgrade
            // an ambiguous legacy row into such a grant during sync.
            let conflict = if prior.contains(id) {
                row["protocol"] != PERMISSIONS_PROTOCOL
            } else {
                disappearing.contains(id)
            };
            ensure!(
                !conflict,
                "conflicting route project permissions; review them before changing the route"
            );
        }
        let archive = key.is_some_and(|id| retired.contains(id));
        let restore = key.is_some() && key == restored;
        // A live command may have temporarily detached the integration.
        // Its rule belongs to the exact deletion, even if the slug is reused.
        let target = target_change
            .as_ref()
            .filter(|change| applies(change, row, previous));
        if !archive && !restore && target.is_none() && !key.is_some_and(|id| protected.contains(id))
        {
            continue;
        }
        let obj = row.as_object_mut().context("invalid project permission")?;
        if !obj.contains_key("protocol") {
            obj.insert("protocol".into(), json!(PERMISSIONS_PROTOCOL));
            changed = true;
        }
        if let Some(change) = target {
            match change {
                TargetChange::Reconcile => {
                    obj.insert(
                        "suspended_target".into(),
                        json!(SuspendedTarget::Unresolved),
                    );
                }
                TargetChange::Delete { id, .. } => {
                    obj.insert(
                        "suspended_target".into(),
                        json!(SuspendedTarget::Archived(id.clone())),
                    );
                }
                TargetChange::Restore { .. } => {
                    obj.remove("suspended_target");
                }
                TargetChange::Rename(rename) => {
                    obj.insert("key".into(), json!(rename.new));
                }
            }
            changed = true;
        }
        if archive && !archived {
            obj.insert("route_archived".into(), json!(true));
            changed = true;
        } else if restore && obj.remove("route_archived").is_some() {
            changed = true;
        }
    }
    if changed {
        changes.insert(FILE.into(), Some(serde_json::to_string_pretty(&rows)?));
    }
    Ok(Some(guard))
}
