mod analytics;
mod evidence;
pub use analytics::{analytics, analytics_details};
use anyhow::{Context, Result, ensure};
use ar_core::*;
use ar_storage::Db;
pub use evidence::*;
use std::path::Path;
pub fn activity(limit: usize) -> Result<Value> {
    Ok(Value::Array(activity_rows(ar_storage::history(limit)?)))
}

pub fn activity_rows(rows: Vec<Value>) -> Vec<Value> {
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
            "workflow_graph",
            "workflow_call_id",
            "workflow_pass",
            "workflow_reason",
            "skip_reason",
            "invocation_index",
            "inputs",
            "step",
            "sequence",
            "attempt",
            "workers",
            "created",
            "finished",
            "legacy",
            "decision",
            "accepted_run",
            "winner",
            "independent",
            "read_scope",
            "retry",
        ] {
            brief[k] = row[k].clone()
        }
        brief["state"] = state;
        if let Some(cursor) = row.get("event_cursor") {
            brief["event_cursor"] = cursor.clone();
        }
        if brief["invocation_id"].is_null() {
            brief["invocation_id"] = brief["run_id"].clone()
        }
        list.push(brief);
    }
    list
}
fn result_released(run: &Value, worker: &Value) -> bool {
    worker["state"] == "completed" && (run["independent"] != true || run["finished"] == true)
}

pub fn result(run: &str, worker: usize) -> Result<Value> {
    ensure!(id(run) && worker > 0, "invalid attempt");
    let db = Db::open()?;
    if let Ok(r) = db.status(None, run) {
        ensure!(
            result_released(&r, &r["workers"][worker - 1]),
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
    let rows = activity(100)?;
    Ok(bar_snapshot(rows.as_array().unwrap(), detail, now()))
}

fn bar_snapshot(rows: &[Value], detail: bool, time: i64) -> Value {
    let mut running = 0;
    let mut queued = 0;
    let mut failed = 0;
    let mut phase = "idle";
    let mut items = vec![];
    let mut recent = vec![];
    for (index, row) in rows.iter().enumerate() {
        for w in row["workers"].as_array().into_iter().flatten() {
            let state = w["state"].as_str().unwrap_or_default();
            let active = ar_storage::active(state);
            if active {
                if running == 0 && (queued == 0 || state != "queued") {
                    phase = row["phase"].as_str().unwrap_or("active");
                }
                if state == "queued" {
                    queued += 1;
                } else {
                    running += 1;
                }
            } else if index == 0 && matches!(state, "failed" | "interrupted") {
                failed += 1;
            }
            if !detail || (!active && recent.len() >= 6) {
                continue;
            }
            // The bar only needs display fields. In v2 the title can contain
            // the first line of a prompt. Use a step or command label instead.
            let project = row["workspace"]
                .as_str()
                .and_then(|s| Path::new(s).file_name())
                .and_then(|s| s.to_str())
                .unwrap_or_default();
            let created = row["created"].as_i64().unwrap_or(time);
            let end = if active {
                time
            } else {
                w["updated"].as_i64().unwrap_or(created)
            };
            let mut item = json!({
                "run":row["run_id"],"worker":w["worker"],"phase":row["phase"],
                "project":project,"route":row["command_id"],
                "task":row["step"].as_str().filter(|v| !v.is_empty()).or(row["command_id"].as_str()),
                "name":w["name"],"client":w["name"],"effort":w["recipient"]["effort"],
                "state":if state=="completed" {"done"} else {state},
                "started":created / 1000,"elapsed":end.saturating_sub(created).max(0) / 1000
            });
            if active {
                let progress = &w["progress"];
                let steps: Vec<_> = progress["steps"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .take(5)
                    .map(|s| json!({"tool":s["tool"],"state":s["state"],"time":s["time"]}))
                    .collect();
                if let Some(step) = steps
                    .iter()
                    .find(|s| s["state"] == "in_progress" || s["state"] == "pending")
                    .or_else(|| steps.first())
                {
                    item["tool"] = step["tool"].clone();
                    item["toolStatus"] = step["state"].clone();
                    item["steps"] = json!(steps);
                }
                if let (Some(used), Some(size)) =
                    (progress["used"].as_u64(), progress["size"].as_u64())
                {
                    item["used"] = json!(used);
                    item["size"] = json!(size);
                }
                items.push(item);
            } else {
                recent.push(item);
            }
        }
    }
    items.sort_by_key(|w| w["state"] == "queued");
    items.extend(recent.into_iter().take(6usize.saturating_sub(items.len())));
    json!({"active":running+queued,"running":running,"queued":queued,
           "phase":phase,"failed":failed,"workers":items})
}

#[test]
fn bar_keeps_live_workers_first_and_limits_display_data() {
    let rows = [
        json!({"run_id":"job","phase":"review","created":1000,
        "command_id":"team","step":"check","title":"private task","workspace":"/private/src",
        "workers":[{"worker":1,"state":"queued"},{"worker":2,"state":"failed","updated":3100},
            {"worker":3,"state":"running","recipient":{"model":"private model"},
             "progress":{"used":9,"size":128,"steps":[{"tool":"search","state":"completed","file":"private file","time":4},
                {"tool":"read","state":"in_progress","time":3}]}}]}),
        json!({"run_id":"old","workers":[{"state":"completed"}]}),
    ];
    let v = bar_snapshot(&rows, true, 5400);
    assert_eq!(v["active"], 2);
    assert_eq!(v["running"], 1);
    assert_eq!(v["queued"], 1);
    assert_eq!(v["phase"], "review");
    assert_eq!(v["failed"], 1);
    let w = &v["workers"];
    assert_eq!(w[0]["worker"], 3);
    assert_eq!(w[0]["project"], "src");
    assert_eq!(w[0]["elapsed"], 4);
    assert_eq!(w[0]["tool"], "read");
    assert_eq!(w[0]["toolStatus"], "in_progress");
    assert_eq!(w[0]["steps"][0]["time"], 4);
    assert_eq!(w[0]["used"], 9);
    assert_eq!(w[1]["state"], "queued");
    assert_eq!(w[2]["elapsed"], 2);
    assert_eq!(w[3]["state"], "done");
    assert!(!v.to_string().contains("private"));
    assert_eq!(bar_snapshot(&rows, false, 5400)["workers"], json!([]));
    assert_eq!(bar_snapshot(&[], true, 5400)["active"], 0);
}
