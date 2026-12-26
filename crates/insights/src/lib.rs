mod evidence;
use anyhow::{Context, Result, ensure};
use ar_core::*;
use ar_storage::Db;
pub use evidence::*;
use std::path::Path;
pub fn activity(limit: usize) -> Result<Value> {
    let rows = ar_storage::history(limit)?;
    let mut list = vec![];
    for row in rows {
        let state = if row["decision"].is_string() {
            row["decision"].clone()
        } else {
            let states: Vec<_> = row["workers"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|w| w["state"].as_str())
                .collect();
            json!(
                [
                    "running",
                    "queued",
                    "cancelling",
                    "interrupted",
                    "failed",
                    "cancelled"
                ]
                .into_iter()
                .find(|k| states.contains(k))
                .unwrap_or("completed")
            )
        };
        let mut brief = json!({});
        for k in [
            "run_id",
            "invocation_id",
            "command_id",
            "host",
            "lead_model",
            "title",
            "workspace",
            "phase",
            "workflow",
            "step",
            "sequence",
            "attempt",
            "workers",
            "created",
            "finished",
            "legacy",
            "decision",
            "winner",
            "independent",
            "read_scope",
            "retry",
        ] {
            brief[k] = row[k].clone()
        }
        brief["state"] = state;
        if brief["invocation_id"].is_null() {
            brief["invocation_id"] = brief["run_id"].clone()
        }
        list.push(brief);
    }
    Ok(json!(list))
}
pub fn result(run: &str, worker: usize) -> Result<Value> {
    ensure!(id(run) && worker > 0, "invalid attempt");
    let db = Db::open()?;
    if let Ok(r) = db.status(None, run) {
        ensure!(
            r["workers"][worker - 1]["state"] == "completed"
                && (r["independent"] != true || r["finished"] == true),
            "result locked"
        );
        return read(&ar_storage::job(run, worker)?.join("result.json"));
    }
    let dir = state().join("runs").join(run);
    ensure!(
        run.len() == 16
            && !state().join("runs").is_symlink()
            && !dir.is_symlink()
            && !dir.join(worker.to_string()).is_symlink(),
        "unsafe history"
    );
    read(&dir.join(worker.to_string()).join("result.json"))
}
pub fn mark_finding(db: &Db, run: &str, key: &str, decision: &str) -> Result<()> {
    let (slot, finding) = key.split_once('/').context("invalid finding key")?;
    let worker: usize = slot.parse().context("invalid finding worker")?;
    ensure!(slot == worker.to_string(), "invalid finding worker");
    mark_findings(db, run, worker, [(finding, decision)])
}

pub fn mark_findings<'a>(
    db: &Db,
    run: &str,
    worker: usize,
    decisions: impl IntoIterator<Item = (&'a str, &'a str)>,
) -> Result<()> {
    ensure!(worker > 0, "invalid finding worker");
    db.status(None, run)?;
    let result = result(run, worker)?;
    let items = result["findings"].as_array().context("missing findings")?;
    let mut changes = Vec::new();
    for (finding, decision) in decisions {
        ensure!(
            matches!(
                decision,
                "confirmed" | "false_positive" | "duplicate" | "unchecked"
            ),
            "invalid decision"
        );
        ensure!(
            items.iter().any(|item| item["id"] == finding),
            "unknown finding"
        );
        changes.push((format!("{worker}/{finding}"), json!(decision)));
    }
    db.mark_batch(run, &changes)
}
pub fn analytics() -> Result<Value> {
    let mut totals = json!({});
    let mut known = 0;
    let mut workers = 0;
    let mut groups = Map::<Map<u64>>::new();
    let runs = ar_storage::history(100000)?;
    for run in &runs {
        for (i, w) in run["workers"].as_array().into_iter().flatten().enumerate() {
            if w["lead"] == true {
                continue;
            }
            workers += 1;
            for (dimension, k) in [
                ("command", &run["command_id"]),
                ("lead", &run["host"]),
                ("step", &run["step"]),
                ("participant", &w["participant_id"]),
                ("integration", &w["integration"]),
                ("model", &w["recipient"]["model"]),
                ("funding", &w["recipient"]["funding"]),
            ] {
                if let Some(name) = k.as_str().filter(|s| !s.is_empty()) {
                    *groups
                        .entry(dimension.into())
                        .or_default()
                        .entry(name.into())
                        .or_default() += 1
                }
            }
            let metrics = if run["legacy"] == true {
                w["tokens"].clone()
            } else if w["state"] == "completed"
                && (run["independent"] != true || run["finished"] == true)
            {
                run["run_id"]
                    .as_str()
                    .and_then(|id| ar_storage::job(id, i + 1).ok())
                    .and_then(|job| read(&job.join("result.json")).ok())
                    .map(|mut r| r["usage"].take())
                    .unwrap_or_default()
            } else {
                Value::Null
            };
            if metrics.is_object() {
                known += 1;
                add_token_counts(&mut totals, &metrics);
            }
        }
    }
    Ok(
        json!({"runs":runs.len(),"workers":workers,"observed_workers":known,"usage":totals,"groups":groups,"estimated_api_usd":null}),
    )
}
pub fn import_report(run: &str, file: &Path) -> Result<Value> {
    let db = Db::open()?;
    db.status(None, run)?;
    ensure!(
        file.is_file() && !file.is_symlink() && file.metadata()?.len() < 16 * 1024 * 1024,
        "unsafe report"
    );
    let content = std::fs::read(file)?;
    let info = report(&content)?;
    db.mark(run, "report", &info)?;
    Ok(info)
}
pub fn bar(detail: bool) -> Result<Value> {
    let mut running = 0;
    let mut queued = 0;
    let mut items = vec![];
    for row in activity(100)?.as_array().unwrap() {
        for w in row["workers"].as_array().into_iter().flatten() {
            match w["state"].as_str() {
                Some("running" | "cancelling") => running += 1,
                Some("queued") => queued += 1,
                _ => continue,
            }
            if detail {
                items.push(json!({"task":row["title"],"client":w["name"],"state":w["state"]}))
            }
        }
    }
    Ok(json!({"running":running,"queued":queued,"workers":items}))
}
