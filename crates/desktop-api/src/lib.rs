//! Local panel protocol. No dispatch operation is available to either UI.
use anyhow::{Context, Result, bail, ensure};
use ar_catalog as catalog;
use ar_core::*;
use ar_runtime::field;
use ar_storage::Db;
use std::io::{BufRead, Write};
fn view(c: &Catalog) -> Value {
    json!({"catalog":c,"revision":digest(c),"commands":ar_workflows::list(c)})
}
fn save_edit(req: &Value) -> Result<Value> {
    let c = catalog::load()?;
    let group = field(req, "group")?;
    let k = field(req, "key")?;
    let old = req["original"]
        .as_str()
        .filter(|s| !s.is_empty())
        .unwrap_or(k);
    let remove = req["delete"] == true;
    ensure!(
        slug(k) && slug(old) && matches!(group, "routes" | "targets" | "workflows"),
        "invalid entry ID"
    );
    if cfg!(target_os = "linux") && group == "targets" && !remove {
        ensure!(
            req["value"]["codex_login"] != true
                || c.targets.get(old).is_some_and(|target| target.codex_login),
            "Hermes Codex login requires macOS"
        );
    }
    let mut doc = json!(&c);
    let target = doc[group].as_object_mut().unwrap();
    if k != old || req["new"] == true {
        ensure!(!target.contains_key(k), "ID already exists")
    }
    if remove || old != k {
        ensure!(target.remove(old).is_some(), "entry missing")
    }
    if !remove {
        target.insert(k.into(), req["value"].clone());
    }
    let original = c.workflows.get(old);
    let mut c: Catalog = serde_json::from_value(doc)?;
    if group == "workflows" && !remove && k != old {
        c.workflows.get_mut(k).unwrap().conflict_name = None;
    }
    if group == "workflows" && !remove {
        let entry = c.workflows.get_mut(k).unwrap();
        ensure!(
            entry.variants.is_empty()
                || original.is_some_and(|e| digest(&e.variants) == digest(&entry.variants)),
            "migration variants are read-only"
        );
        let migrated: std::collections::BTreeSet<_> = original
            .into_iter()
            .flat_map(|e| std::iter::once(&e.graph).chain(&e.variants))
            .flat_map(|g| &g.nodes)
            .filter(|n| n.legacy_native)
            .map(|n| n.id.as_str())
            .collect();
        for node in entry.graph.nodes.iter_mut().filter(|n| n.legacy_native) {
            let assigned = node.lead || !node.routes.is_empty() || !node.participants.is_empty();
            ensure!(
                migrated.contains(node.id.as_str()) || assigned && !migrated.is_empty(),
                "native is legacy-only"
            );
            node.legacy_native = !assigned;
        }
    }
    if k != old || remove {
        // Unresolved migration variants remain selectable after a rename.
        let replace = |key: &mut String| -> Result<()> {
            if key == old {
                ensure!(!remove, "entry in use");
                *key = k.into();
            }
            Ok(())
        };
        if group == "targets" {
            for participant in c.routes.values_mut().flat_map(|r| &mut r.participants) {
                replace(&mut participant.integration)?;
            }
        }
        for entry in c.workflows.values_mut() {
            for graph in std::iter::once(&mut entry.graph).chain(&mut entry.variants) {
                match group {
                    "targets" => {
                        for person in graph.nodes.iter_mut().flat_map(|n| &mut n.participants) {
                            replace(&mut person.integration)?;
                        }
                    }
                    "routes" => {
                        for route in graph.nodes.iter_mut().flat_map(|n| &mut n.routes) {
                            replace(route)?;
                        }
                    }
                    "workflows" => {
                        for workflow in &mut graph.workflows {
                            replace(workflow)?;
                        }
                    }
                    _ => unreachable!(),
                }
            }
        }
    }
    // Validate the graph that will actually be committed, including old -> k.
    // Drafts can be incomplete, but a workflow must never include itself.
    if group == "workflows" && !remove {
        let entry = &c.workflows[k];
        ensure!(
            !entry.graph.workflows.iter().any(|id| id == k),
            "a workflow cannot reference itself"
        );
        if entry.installed {
            ar_workflows::check(&c, &entry.graph)?
        }
    }
    Ok(view(&catalog::commit(&c, field(req, "revision")?)?))
}
pub fn handle(req: &Value) -> Result<Value> {
    ensure!(req["version"] == 2, "desktop protocol v2 required");
    let db = Db::open()?;
    match field(req, "action")? {
        "load" => {
            let (catalog, pending) = catalog::open_panel()?;
            let mut data = view(&catalog);
            if pending {
                data["migration_pending"] = json!(true);
                data["revision"] = json!(catalog::panel_revision(&catalog, true));
            }
            Ok(data)
        }
        "save" => save_edit(req),
        "preferences" => {
            let mut c = catalog::load()?;
            if let Some(tray) = req["tray"].as_bool() {
                c.tray = tray
            }
            if let Some(minutes) = req["timeout_minutes"].as_u64() {
                c.timeout_minutes = u32::try_from(minutes)?
            }
            Ok(view(&catalog::commit(&c, field(req, "revision")?)?))
        }
        "sync" => Ok(view(&catalog::commit(
            &catalog::load()?,
            field(req, "revision")?,
        )?)),
        "hosts" => Ok(catalog::hosts::list()),
        "install" => catalog::hosts::install(field(req, "host")?, true),
        "models" => Ok(ar_providers::models(
            catalog::load()?
                .targets
                .get(field(req, "key")?)
                .context("unknown connection")?,
        )),
        "check" => {
            ar_workflows::check(
                &catalog::load()?,
                &serde_json::from_value(req["graph"].clone())?,
            )?;
            Ok(json!({"valid":true}))
        }
        "test_connection" => ar_providers::resolve(
            &serde_json::from_value(req["connection"].clone())?,
            field(req, "model")?,
            field(req, "effort")?,
        ),
        "activity" => ar_insights::activity(200),
        "analytics" => ar_insights::analytics(),
        "events" => db.events(field(req, "run_id")?, req["after"].as_i64().unwrap_or(0)),
        "inspect" => ar_insights::result(
            field(req, "run_id")?,
            req["worker"].as_u64().context("missing worker")? as usize,
        ),
        "stop" => db.cancel(
            None,
            field(req, "run_id")?,
            req["worker"].as_u64().map(|n| n as usize),
        ),
        "delivery" => ar_insights::delivery(&db, field(req, "run_id")?),
        "finding" => {
            ar_insights::mark_finding(
                &db,
                field(req, "run_id")?,
                field(req, "key")?,
                field(req, "decision")?,
            )?;
            Ok(json!(true))
        }
        _ => bail!("unsupported desktop action"),
    }
}
pub fn serve() -> Result<()> {
    let stdout = std::io::stdout();
    let mut out = stdout.lock();
    for line in std::io::stdin().lock().lines() {
        let line = line?;
        ensure!(line.len() < 16 * 1024 * 1024, "request too large");
        let req: Value = serde_json::from_str(&line).unwrap_or_default();
        let mut reply = match handle(&req) {
            Ok(v) => json!({"value":v}),
            Err(e) => json!({"error":e.to_string()}),
        };
        reply["version"] = json!(2);
        reply["id"] = req["id"].clone();
        writeln!(out, "{reply}")?;
        out.flush()?;
    }
    Ok(())
}
