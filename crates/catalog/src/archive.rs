//! Deleted items live outside the active v2 catalog. Only metadata goes to
//! the panel. Restoring uses the exact saved entry under the catalog lock.
use super::*;
use serde::{Deserialize, Serialize};

pub(super) const FILE: &str = "archive-v2.json";

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Deleted {
    id: String,
    deleted_at: i64,
    group: String,
    key: String,
    value: Value,
    // If a dependency is deleted too, only restoring that exact archive
    // record makes this link live again. A reused slug is a different item.
    #[serde(default, skip_serializing_if = "Map::is_empty")]
    pending: Map<String>,
}

fn read_items() -> Result<Vec<Deleted>> {
    let path = config().join(FILE);
    if path.is_symlink() || path.try_exists()? {
        return Ok(serde_json::from_value(read(&path)?)?);
    }
    Ok(Vec::new())
}

pub fn list(group: &str) -> Result<Value> {
    let _guard = lock(&config().join(".catalog.lock"))?;
    commands::recover()?;
    Ok(Value::Array(
        read_items()?
            .into_iter()
            .rev()
            .filter(|item| item.group == group)
            .map(|item| {
                let value = item.value;
                json!({
                    "id": item.id, "key": item.key, "deleted_at": item.deleted_at,
                    "name": value["name"],
                    "kind": value["graph"]["kind"].as_str().or(value["kind"].as_str())
                })
            })
            .collect(),
    ))
}

#[derive(Clone, Copy)]
pub struct Change<'a> {
    pub group: &'a str,
    pub old: &'a str,
    pub new: Option<&'a str>,
}

pub(super) enum TargetChange<'a> {
    Reconcile,
    Rename(TargetRename<'a>),
    Delete { key: &'a str, id: String },
    Restore { key: &'a str, id: &'a str },
}

/// A reused target name can refer to a different archived integration.
/// Keep its dependent commands bound to the exact deletion they await.
pub(super) struct TargetRename<'a> {
    pub old: &'a str,
    pub new: &'a str,
    pending_routes: BTreeSet<String>,
    pending_workflows: BTreeSet<String>,
}

impl<'a> TargetRename<'a> {
    fn new(old: &'a str, new: &'a str, items: &[Deleted]) -> Result<Self> {
        let link = format!("targets/{old}");
        let mut pending_routes = BTreeSet::new();
        let mut pending_workflows = BTreeSet::new();
        let mut pending = BTreeSet::new();
        // Deleting a dependency appends it after all its dependents. Walk
        // backwards so this also covers workflows using an archived route.
        for item in items.iter().rev() {
            if !item.pending.contains_key(&link)
                && !item.pending.values().any(|id| pending.contains(id))
            {
                continue;
            }
            pending.insert(&item.id);
            match item.group.as_str() {
                "routes" => {
                    let route: Route = serde_json::from_value(item.value.clone())?;
                    pending_routes.insert(route.identity());
                }
                "workflows" => {
                    let key = item.value["key"]
                        .as_str()
                        .context("missing archived workflow key")?;
                    pending_workflows.insert(key.to_owned());
                }
                _ => {}
            }
        }
        Ok(Self {
            old,
            new,
            pending_routes,
            pending_workflows,
        })
    }

    pub fn pending(&self, command: &Value) -> bool {
        command["route"]
            .as_str()
            .is_some_and(|k| self.pending_routes.contains(k))
            || command["workflow"]
                .as_str()
                .is_some_and(|k| self.pending_workflows.contains(k))
    }
}

impl<'a> Change<'a> {
    fn replace(self, reference: &mut String) -> bool {
        if reference != self.old {
            return false;
        }
        if let Some(new) = self.new {
            *reference = new.to_owned();
        }
        true
    }

    fn route(self, route: &mut Route) -> bool {
        let mut found = false;
        if self.group == "targets" {
            for person in &mut route.participants {
                found |= self.replace(&mut person.integration);
            }
        }
        found
    }

    fn workflow(self, entry: &mut Entry) -> bool {
        let mut found = false;
        for graph in std::iter::once(&mut entry.graph).chain(&mut entry.variants) {
            match self.group {
                "targets" => {
                    for person in graph.nodes.iter_mut().flat_map(|n| &mut n.participants) {
                        found |= self.replace(&mut person.integration);
                    }
                }
                "routes" => {
                    for route in graph.nodes.iter_mut().flat_map(|n| &mut n.routes) {
                        found |= self.replace(route);
                    }
                }
                "workflows" => {
                    for child in &mut graph.workflows {
                        found |= self.replace(child);
                    }
                }
                _ => {}
            }
        }
        found
    }

    pub fn update_references(self, catalog: &mut Catalog) -> Result<()> {
        if self.new == Some(self.old) {
            return Ok(());
        }
        for route in catalog.routes.values_mut() {
            ensure!(!self.route(route) || self.new.is_some(), "entry in use");
        }
        for entry in catalog.workflows.values_mut() {
            ensure!(!self.workflow(entry) || self.new.is_some(), "entry in use");
        }
        Ok(())
    }

    // Follow renames in the same journalled transaction as the active catalog.
    pub(super) fn apply_to_archive(
        self,
        current: &Catalog,
        updated: &Catalog,
    ) -> Result<(Option<String>, Option<TargetChange<'a>>)> {
        if self.new == Some(self.old) {
            // Before reusing a vacant name, record any unresolved 1.0.86
            // bindings against the pre-edit catalog.
            let added = self.group == "targets" && !current.targets.contains_key(self.old);
            return Ok((None, added.then_some(TargetChange::Reconcile)));
        }
        let mut items = read_items()?;
        let link = format!("{}/{}", self.group, self.old);
        let id = uid();
        let target = if self.group == "targets"
            && current.targets.contains_key(self.old)
            && !updated.targets.contains_key(self.old)
        {
            match self.new {
                Some(new)
                    if !current.targets.contains_key(new) && updated.targets.contains_key(new) =>
                {
                    Some(TargetChange::Rename(TargetRename::new(
                        self.old, new, &items,
                    )?))
                }
                None => Some(TargetChange::Delete {
                    key: self.old,
                    id: id.clone(),
                }),
                _ => None,
            }
        } else {
            None
        };
        let mut changed = false;
        for item in &mut items {
            if item.pending.contains_key(&link) {
                continue;
            }
            let value = match item.group.as_str() {
                "routes" if self.group == "targets" => {
                    let mut route = serde_json::from_value(item.value.clone())?;
                    if !self.route(&mut route) {
                        continue;
                    }
                    json!(route)
                }
                "workflows" => {
                    let mut entry = serde_json::from_value(item.value.clone())?;
                    if !self.workflow(&mut entry) {
                        continue;
                    }
                    json!(entry)
                }
                _ => continue,
            };
            changed = true;
            if let Some(new) = self.new {
                ensure!(
                    !item.pending.contains_key(&format!("{}/{new}", self.group)),
                    "restore linked entries first"
                );
                item.value = value;
            } else {
                item.pending.insert(link.clone(), id.clone());
            }
        }
        if self.new.is_none() {
            let value = json!(current)[self.group][self.old].take();
            ensure!(value.is_object(), "entry missing");
            items.push(Deleted {
                id,
                deleted_at: now(),
                group: self.group.into(),
                key: self.old.into(),
                value,
                pending: Map::new(),
            });
            changed = true;
        }
        let archive = changed.then(|| serde_json::to_string(&items)).transpose()?;
        Ok((archive, target))
    }
}

pub fn restore(
    group: &str,
    key: &str,
    id: &str,
    expected: &str,
    check: impl FnOnce(&Catalog, &Graph) -> Result<()>,
) -> Result<Catalog> {
    let (_guard, current, source) = checked_snapshot(expected)?;
    let mut items = read_items()?;
    let index = items
        .iter()
        .position(|item| item.id == id && item.group == group && item.key == key)
        .context("archived entry missing")?;
    ensure!(
        items[index].pending.is_empty(),
        "restore linked entries first"
    );
    let value = items.remove(index).value;
    for item in &mut items {
        item.pending.retain(|_, dependency| dependency != id);
    }
    let mut c = current.clone();
    let command_exists = |name: &str| {
        c.routes.contains_key(name)
            || c.workflows
                .iter()
                .any(|(k, e)| e.conflict_name.as_ref().unwrap_or(k) == name)
    };
    match group {
        "targets" => {
            ensure!(!c.targets.contains_key(key), "ID already exists");
            c.targets.insert(key.into(), serde_json::from_value(value)?);
        }
        "routes" => {
            ensure!(!command_exists(key), "ID already exists");
            let route: Route = serde_json::from_value(value)?;
            ensure!(
                route
                    .participants
                    .iter()
                    .all(|p| c.targets.contains_key(&p.integration)),
                "restore linked entries first"
            );
            c.routes.insert(key.into(), route);
        }
        "workflows" => {
            let mut entry: Entry = serde_json::from_value(value)?;
            ensure!(
                !c.workflows.contains_key(key)
                    && !command_exists(entry.conflict_name.as_deref().unwrap_or(key))
                    && !c.workflows.values().any(|e| e.key == entry.key),
                "ID already exists"
            );
            if !entry.variants.is_empty() {
                entry.installed = false;
            } else if entry.installed && check(&c, &entry.graph).is_err() {
                // A migrated native step may never have had an executor.
                // Bring it back for editing, without installing a broken command.
                ensure!(
                    entry
                        .graph
                        .workflows
                        .iter()
                        .all(|id| c.workflows.contains_key(id))
                        && entry.graph.nodes.iter().all(|node| node
                            .routes
                            .iter()
                            .all(|id| c.routes.get(id).is_some_and(|r| r.enabled))
                            && node
                                .participants
                                .iter()
                                .all(|p| c.targets.contains_key(&p.integration))),
                    "restore linked entries first"
                );
                entry.installed = false;
            }
            c.workflows.insert(key.into(), entry);
        }
        _ => anyhow::bail!("invalid entry ID"),
    }
    validate(&c)?;
    let restored_route = (group == "routes").then(|| c.routes[key].identity());
    commands::write_with_archive(
        &c,
        &current,
        source,
        Some(serde_json::to_string(&items)?),
        (group == "targets").then_some(TargetChange::Restore { key, id }),
        restored_route.as_deref(),
    )
}
