//! Local panel protocol. No dispatch operation is available to either UI.
use anyhow::{Context, Result, bail, ensure};
use ar_catalog as catalog;
use ar_core::*;
use ar_providers::ModelRequest;
use ar_runtime::field;
use ar_storage::Db;
use std::io::{BufRead, Write};
fn view(c: &Catalog) -> Value {
    let policies: Map<_> = c
        .workflows
        .keys()
        .filter_map(|id| ar_workflows::team_policy(c, id).map(|optional| (id.clone(), optional)))
        .collect();
    json!({"catalog":c,"revision":digest(c),"commands":ar_workflows::list(c),"team_policies":policies})
}

// Drafts have not passed catalog validation yet. Restrict profile paths and
// executable selection before inspecting any local integration.
fn draft_connection(req: &Value) -> Result<Integration> {
    let t: Integration = serde_json::from_value(req["connection"].clone())?;
    ensure!(
        matches!(
            t.kind.as_str(),
            "codex" | "hermes" | "agy" | "opencode" | "zai"
        ) && (t.profile.is_empty() || slug(&t.profile))
            && (!t.google_login || t.kind == "agy")
            && (!t.codex_login || t.kind == "hermes"),
        "invalid draft connection"
    );
    Ok(t)
}
fn save_edit(req: &Value) -> Result<Value> {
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
    if req.get("restore").is_some() {
        ensure!(
            !remove && old == k && req.get("value").is_none() && req["new"] != true,
            "invalid restore request"
        );
        return Ok(view(&catalog::archive::restore(
            group,
            k,
            field(req, "restore")?,
            field(req, "revision")?,
            ar_workflows::check,
        )?));
    }
    let change = catalog::archive::Change {
        group,
        old,
        new: (!remove).then_some(k),
    };
    Ok(view(&catalog::edit(
        field(req, "revision")?,
        change,
        |c| apply_edit(c, req, k, change),
    )?))
}

fn apply_edit(
    c: &Catalog,
    req: &Value,
    k: &str,
    change: catalog::archive::Change,
) -> Result<Catalog> {
    let (group, old) = (change.group, change.old);
    let remove = req["delete"] == true;
    if cfg!(target_os = "linux") && group == "targets" && !remove {
        ensure!(
            req["value"]["codex_login"] != true
                || c.targets.get(old).is_some_and(|target| target.codex_login),
            "Hermes Codex login requires macOS"
        );
    }
    let mut doc = json!(c);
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
    let original_route = c.routes.get(old);
    let mut c: Catalog = serde_json::from_value(doc)?;
    // Keep permission identities across renames and roster edits. A new
    // command must never inherit a key copied from another editor draft.
    if group == "routes" && !remove {
        c.routes.get_mut(k).unwrap().key = Some(original_route.map_or_else(uid, Route::identity));
    }
    if group == "workflows" && !remove && k != old {
        c.workflows.get_mut(k).unwrap().conflict_name = None;
    }
    if group == "workflows" && !remove {
        let entry = c.workflows.get_mut(k).unwrap();
        entry.key = original.map_or_else(uid, |e| e.key.clone());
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
    change.update_references(&mut c)?;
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
    Ok(c)
}
pub async fn handle(req: &Value) -> Result<Value> {
    ensure!(req["version"] == 2, "desktop protocol v2 required");
    // Loading the catalog and refreshing commands must work independently of
    // history, including when another process is initializing the database.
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
        "archive" => catalog::archive::list(field(req, "group")?),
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
        "sync" => Ok(view(&catalog::sync_panel(field(req, "revision")?)?)),
        "hosts" => Ok(catalog::hosts::list()),
        "install" => catalog::hosts::install(field(req, "host")?, true),
        "models" => {
            let draft = req.get("connection").is_some();
            let t = if draft {
                draft_connection(req)?
            } else {
                catalog::load()?
                    .targets
                    .remove(field(req, "key")?)
                    .context("unknown connection")?
            };
            let request = if req["refresh"] == true {
                ModelRequest::Refresh
            } else if draft {
                ModelRequest::Discover
            } else {
                // Route and workflow editors only read the saved suggestions.
                ModelRequest::Cached
            };
            Ok(ar_providers::model_suggestions(&t, request).await)
        }
        "check" => {
            ar_workflows::check(
                &catalog::load()?,
                &serde_json::from_value(req["graph"].clone())?,
            )?;
            Ok(json!({"valid":true}))
        }
        #[cfg(target_os = "macos")]
        "current_google_account" => Ok(json!({
            "keyring_account": ar_providers::current_google_account()?
        })),
        "test_connection" => ar_providers::resolve(
            &draft_connection(req)?,
            field(req, "model")?,
            field(req, "effort")?,
        ),
        "activity" => ar_insights::activity(200),
        "analytics" if req["details"] == true => {
            let bound = |key: &str| {
                req.get(key)
                    .map(|v| {
                        v.as_i64()
                            .context("expected integer timestamp in milliseconds")
                    })
                    .transpose()
            };
            ar_insights::analytics_details(bound("since")?, bound("until")?)
        }
        "analytics" => ar_insights::analytics(),
        "events" if req["latest"] == true => Db::open()?.latest_events(field(req, "run_id")?),
        "events" => Db::open()?.events(field(req, "run_id")?, req["after"].as_i64().unwrap_or(0)),
        "inspect" => ar_insights::result(
            field(req, "run_id")?,
            req["worker"].as_u64().context("missing worker")? as usize,
        ),
        "stop" => Db::open()?.cancel(
            None,
            field(req, "run_id")?,
            req["worker"].as_u64().map(|n| n as usize),
        ),
        "delivery" => ar_insights::delivery(&Db::open()?, field(req, "run_id")?),
        "finding" => {
            ar_insights::mark_finding(
                &Db::open()?,
                field(req, "run_id")?,
                field(req, "key")?,
                field(req, "decision")?,
            )?;
            Ok(json!(true))
        }
        _ => bail!("unsupported desktop action"),
    }
}
#[test]
fn validate_drafts_before_loading_models_or_testing() {
    let valid = json!({"connection":{"kind":"hermes","profile":"demo","codex_login":true}});
    assert_eq!(draft_connection(&valid).unwrap().profile, "demo");
    for bad in [
        json!({"kind":"hermes","profile":"../outside"}),
        json!({"kind":"other"}),
        json!({"kind":"codex","google_login":true}),
        json!({"kind":"agy","codex_login":true}),
    ] {
        assert!(draft_connection(&json!({"connection": bad})).is_err());
    }
}
async fn respond(req: Value) -> Result<()> {
    // Permission edits belong to the desktop protocol only. The coordinator
    // also calls handle() and must not be able to issue persistent grants.
    if req["version"] == 2
        && req["action"]
            .as_str()
            .is_some_and(|s| s.starts_with("project_access_"))
    {
        return reply(&req, ar_runtime::access::panel(&req));
    }
    reply(&req, handle(&req).await)
}

fn reply(req: &Value, result: Result<Value>) -> Result<()> {
    let mut reply = match result {
        Ok(v) => json!({"value":v}),
        Err(e) => json!({"error":e.to_string()}),
    };
    reply["version"] = json!(2);
    reply["id"] = req["id"].clone();
    let mut out = std::io::stdout().lock();
    writeln!(out, "{reply}")?;
    out.flush()?;
    Ok(())
}

/// Opt-in, connection-local activity updates. The first reply (including
/// after reconnect) contains every row. The order also accounts for removals.
#[derive(Default)]
struct ActivityFeed {
    history: ar_storage::HistoryWatch,
    previous: Map<Value>,
    order: Option<Vec<String>>,
}

impl ActivityFeed {
    fn read(&mut self) -> Result<Value> {
        let Some(rows) = self.history.changes(200)? else {
            return Ok(Value::Null);
        };
        let mut next = Map::new();
        let mut order = Vec::new();
        let mut updates = Vec::new();
        let (mut running, mut queued) = (0, 0);
        for row in ar_insights::activity_rows(rows) {
            let id = field(&row, "run_id")?.to_owned();
            if self.previous.get(&id) != Some(&row) {
                updates.push(row.clone());
            }
            for worker in row["workers"].as_array().into_iter().flatten() {
                match worker["state"].as_str() {
                    Some("running" | "cancelling") => running += 1,
                    Some("queued") => queued += 1,
                    _ => {}
                }
            }
            order.push(id.clone());
            next.insert(id, row);
        }
        if updates.is_empty() && Some(&order) == self.order.as_ref() {
            return Ok(Value::Null);
        }
        self.previous = next;
        self.order = Some(order);
        Ok(json!({"order":self.order,"updates":updates,"running":running,"queued":queued}))
    }
}

pub async fn serve() -> Result<()> {
    // Keep model reads ordered so a second open can reuse the first result.
    // A cold ACP session must not block saves, cancellation or activity polls.
    let (models, mut queue) = tokio::sync::mpsc::channel(8);
    let reader = tokio::spawn(async move {
        while let Some(req) = queue.recv().await {
            respond(req).await?;
        }
        Ok::<_, anyhow::Error>(())
    });
    let mut activity = ActivityFeed::default();
    let mut opened = false;
    for line in std::io::stdin().lock().lines() {
        let line = line?;
        ensure!(line.len() < 16 * 1024 * 1024, "request too large");
        let req: Value = serde_json::from_str(&line).unwrap_or_default();
        if !opened && req["version"] == 2 && req["action"] == "load" {
            opened = true;
            ar_runtime::sync_on_launch();
        }
        if req["version"] == 2 && req["action"] == "activity" && req["watch"] == true {
            let result = activity.read();
            if result.is_err() {
                activity = ActivityFeed::default();
            }
            reply(&req, result)?;
        } else if matches!(
            req["action"].as_str(),
            Some("models" | "project_access_preview" | "project_access_grant")
        ) {
            use tokio::sync::mpsc::error::TrySendError;
            // A full queue must never stall stdin. Always resolve the request
            // ID so the panel can clear its spinner and watchdog.
            match models.try_send(req) {
                Ok(()) => {}
                Err(TrySendError::Full(req)) => {
                    reply(
                        &req,
                        Err(anyhow::anyhow!("Model list busy. Refresh again shortly.")),
                    )?;
                }
                Err(TrySendError::Closed(_)) => bail!("model reader stopped"),
            }
        } else {
            respond(req).await?;
        }
    }
    drop(models);
    reader.await?
}
