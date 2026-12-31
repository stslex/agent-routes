//! Interprocess coordination. Every claim and idempotency receipt is committed before dispatch.
use anyhow::{Context, Result, ensure};
use ar_core::*;
use rusqlite::{Connection, OptionalExtension, Transaction, TransactionBehavior, params};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
pub struct Db(Connection);
const BUSY_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(8);
pub fn folder(run: &str) -> Result<PathBuf> {
    ensure!(id(run), "invalid run");
    Ok(state().join("v2").join(run))
}
pub fn job(run: &str, worker: usize) -> Result<PathBuf> {
    ensure!(worker > 0, "invalid worker");
    Ok(folder(run)?.join(worker.to_string()))
}
fn decoded(s: String) -> Result<Value> {
    Ok(serde_json::from_str(&s)?)
}
pub fn active(s: &str) -> bool {
    matches!(s, "queued" | "running" | "cancelling")
}

// A start holds the shared side from before reading the catalog until the
// jobs are visible. Maintenance takes the exclusive side before testing
// whether the last job (including an in-chat lead) has finished.
pub fn start_guard() -> Result<std::fs::File> {
    let file = lock_file(&state().join(".engine-update.lock"))?;
    file.lock_shared()?;
    Ok(file)
}

pub fn idle_guard() -> Result<Option<std::fs::File>> {
    let file = lock_file(&state().join(".engine-update.lock"))?;
    match file.try_lock() {
        Ok(()) => {}
        Err(std::fs::TryLockError::WouldBlock) => return Ok(None),
        Err(std::fs::TryLockError::Error(e)) => return Err(e.into()),
    }
    if state().join("v2/history.sqlite3").try_exists()? {
        let db = Db::open()?;
        db.reconcile()?;
        let busy: bool = db.0.query_row(
            "SELECT EXISTS(SELECT 1 FROM jobs WHERE state IN ('queued','running','cancelling'))",
            [],
            |r| r.get(0),
        )?;
        if busy {
            return Ok(None);
        }
    }
    Ok(Some(file))
}

impl Db {
    pub fn open() -> Result<Self> {
        let dir = state().join("v2");
        private(&dir)?;
        let file = dir.join("history.sqlite3");
        ensure!(!file.is_symlink(), "unsafe database");
        Self::initialize(Connection::open(file)?)
    }
    fn initialize(c: Connection) -> Result<Self> {
        c.busy_timeout(BUSY_TIMEOUT)?;
        c.execute_batch("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;
 CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,owner TEXT NOT NULL,request TEXT NOT NULL, fingerprint TEXT NOT NULL, info TEXT NOT NULL,created INTEGER NOT NULL,decision TEXT, UNIQUE(owner,request));
 CREATE TABLE IF NOT EXISTS jobs(run TEXT REFERENCES runs(id),worker INTEGER,attempt TEXT UNIQUE,state TEXT,meta TEXT,updated INTEGER,PRIMARY KEY(run,worker));
 CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY,run TEXT, worker INTEGER,at INTEGER,body TEXT);
 CREATE INDEX IF NOT EXISTS by_run ON events(run,seq);
 CREATE INDEX IF NOT EXISTS by_state ON jobs(state);
 CREATE TABLE IF NOT EXISTS marks(run TEXT,key TEXT,value TEXT,PRIMARY KEY(run,key));")?;
        Ok(Self(c))
    }
    pub fn receipt(&self, owner: &str, req: &str, fingerprint: &str) -> Result<Option<String>> {
        let pair = self
            .0
            .query_row(
                "SELECT id,fingerprint FROM runs WHERE owner=? AND request=?",
                params![owner, req],
                |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()?;
        if let Some((id, d)) = pair {
            ensure!(d == fingerprint, "request_id conflict");
            Ok(Some(id))
        } else {
            Ok(None)
        }
    }
    pub fn register(
        &mut self,
        owner: &str,
        req: &str,
        fp: &str,
        info: &Value,
        workers: &[Value],
    ) -> Result<()> {
        let tx = self
            .0
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let run = info["run_id"].as_str().context("run ID")?;
        let skipped = info["skip_reason"].is_string();
        ensure!(workers.is_empty() == skipped, "invalid worker selection");
        tx.execute(
            "INSERT INTO runs(id,owner,request,fingerprint,info,created,decision) VALUES(?,?,?,?,?,?,?)",
            params![run, owner, req, fp, info.to_string(), now(), skipped.then_some("skipped")],
        )?;
        for (i, w) in workers.iter().enumerate() {
            let lead = w["lead"] == true;
            tx.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,?,?)",
                params![
                    run,
                    i + 1,
                    w["attempt_id"].as_str(),
                    if lead { "running" } else { "queued" },
                    w.to_string(),
                    now()
                ],
            )?;
            if lead {
                Self::event(
                    &tx,
                    run,
                    i + 1,
                    json!({"state":"running","message":"lead in current session"}),
                )?;
            } else {
                Self::event(&tx, run, i + 1, json!({"state":"queued"}))?;
            }
        }
        tx.commit()?;
        Ok(())
    }
    pub fn status(&self, owner: Option<&str>, run: &str) -> Result<Value> {
        let (info, created, decision) = self
            .0
            .query_row(
                "SELECT info,created,decision FROM runs WHERE id=? AND (? IS NULL OR owner=?)",
                params![run, owner, owner],
                |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, i64>(1)?,
                        r.get::<_, Option<String>>(2)?,
                    ))
                },
            )
            .optional()?
            .context("unknown run")?;
        let mut row = decoded(info)?;
        row["created"] = json!(created);
        row["decision"] = json!(decision);
        let mut st = self
            .0
            .prepare("SELECT worker,state,meta,updated FROM jobs WHERE run=? ORDER BY worker")?;
        let mut cursor = st.query([run])?;
        let mut workers = vec![];
        let mut done = true;
        while let Some(r) = cursor.next()? {
            let mut w = decoded(r.get(2)?)?;
            let state: String = r.get(1)?;
            done &= !active(&state);
            w["state"] = json!(state);
            w["worker"] = json!(r.get::<_, usize>(0)?);
            w["updated"] = json!(r.get::<_, i64>(3)?);
            workers.push(w)
        }
        row["finished"] = json!(done);
        row["workers"] = json!(workers);
        Ok(row)
    }
    pub fn recent(&self, owner: Option<&str>, limit: usize) -> Result<Vec<Value>> {
        let mut st=self.0.prepare("SELECT id FROM runs WHERE (? IS NULL OR owner=?) ORDER BY EXISTS(SELECT 1 FROM jobs WHERE run=runs.id AND state IN ('queued','running','cancelling')) DESC,created DESC,rowid DESC LIMIT ?")?;
        let rows = st.query_map(params![owner, owner, limit], |r| r.get::<_, String>(0))?;
        rows.map(|id| self.status(owner, &id?)).collect()
    }
    // Activity readers refresh the journal only when the job changes.
    fn event(tx: &Transaction<'_>, run: &str, n: usize, body: Value) -> Result<()> {
        tx.execute(
            "INSERT INTO events(run,worker,at,body) VALUES(?,?,?,?)",
            params![run, n, now(), body.to_string()],
        )?;
        Ok(())
    }
    pub fn events(&self, run: &str, after: i64) -> Result<Value> {
        let mut st = self.0.prepare(
            "SELECT seq,worker,at,body FROM events WHERE run=? AND seq>? ORDER BY seq LIMIT 200",
        )?;
        let mut cursor = st.query(params![run, after])?;
        let mut items = vec![];
        let mut seq = after;
        while let Some(r) = cursor.next()? {
            seq = r.get(0)?;
            items.push(json!({"seq":seq,"worker":r.get::<_,usize>(1)?,"time":r.get::<_,i64>(2)?,"data":decoded(r.get(3)?)?}));
        }
        Ok(json!({"events":items,"cursor":seq}))
    }
    pub fn latest_events(&self, run: &str) -> Result<Value> {
        let after = self
            .0
            .query_row(
                "SELECT seq FROM events WHERE run=? ORDER BY seq DESC LIMIT 1 OFFSET 6",
                [run],
                |r| r.get(0),
            )
            .optional()?
            .unwrap_or(0);
        self.events(run, after)
    }
    pub fn progress(
        &mut self,
        run: &str,
        n: usize,
        snapshot: &Value,
        event: Option<Value>,
    ) -> Result<()> {
        // A busy writer must not stall provider reads or cancellation.
        // The supervisor retries with the latest snapshot on its next tick.
        self.0.busy_timeout(std::time::Duration::ZERO)?;
        let result = (|| {
            let tx = self
                .0
                .transaction_with_behavior(TransactionBehavior::Immediate)?;
            let changed = tx.execute(
                "UPDATE jobs SET meta=json_set(meta,'$.progress',json(?))
                 WHERE run=? AND worker=? AND state='running'",
                params![snapshot.to_string(), run, n],
            )?;
            if changed == 1
                && let Some(progress) = event
            {
                Self::event(&tx, run, n, json!({"state":"running","progress":progress}))?;
            }
            tx.commit()?;
            Ok(())
        })();
        self.0.busy_timeout(BUSY_TIMEOUT)?;
        result
    }
    pub fn cancel(&self, owner: Option<&str>, run: &str, n: Option<usize>) -> Result<Value> {
        let status = self.status(owner, run)?;
        if status["workers"][0]["lead"] == true {
            // A lead has no supervisor to acknowledge a cancellation.
            let tx = self.0.unchecked_transaction()?;
            let count = tx.execute(
                "UPDATE jobs SET state='cancelled',updated=? WHERE run=? AND (? IS NULL OR worker=?) AND state='running'",
                params![now(),run,n,n],
            )?;
            if count == 1 {
                Self::event(
                    &tx,
                    run,
                    1,
                    json!({"state":"cancelled","message":"stopped"}),
                )?;
            }
            tx.commit()?;
            return Ok(json!({"cancelled":count}));
        }
        let tx = self.0.unchecked_transaction()?;
        let changes = tx.prepare(
            "UPDATE jobs SET state=CASE state WHEN 'queued' THEN 'cancelled' ELSE 'cancelling' END,
             updated=? WHERE run=? AND (? IS NULL OR worker=?) AND state IN ('queued','running')
             RETURNING worker,state",
        )?.query_map(params![now(), run, n, n], |r| Ok((r.get::<_,usize>(0)?, r.get::<_,String>(1)?)))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        for (worker, state) in &changes {
            Self::event(&tx, run, *worker, json!({"state":state}))?;
        }
        tx.commit()?;
        Ok(json!({"cancelled":changes.len()}))
    }
    pub fn state(&self, run: &str, n: usize) -> Result<String> {
        Ok(self.0.query_row(
            "SELECT state FROM jobs WHERE run=? AND worker=?",
            params![run, n],
            |r| r.get(0),
        )?)
    }
    pub fn finish(&mut self, run: &str, n: usize, state: &str, msg: &str) -> Result<()> {
        let tx = self
            .0
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let changed = tx
            .query_row(
                "UPDATE jobs SET state=CASE state WHEN 'cancelling' THEN 'cancelled' ELSE ? END,
                     updated=? WHERE run=? AND worker=? AND state IN ('queued','running','cancelling')
                 RETURNING state",
                params![state, now(), run, n],
                |row| row.get::<_, String>(0),
            )
            .optional()?;
        if let Some(actual) = changed {
            Self::event(&tx, run, n, json!({"state":actual,"message":msg}))?;
        } else {
            // A late finish is harmless, but an unknown worker is still an error.
            tx.query_row(
                "SELECT 1 FROM jobs WHERE run=? AND worker=?",
                params![run, n],
                |_| Ok(()),
            )?;
        }
        tx.commit()?;
        Ok(())
    }
    pub fn claim(&mut self, run: &str, n: usize) -> Result<bool> {
        let tx = self
            .0
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let Some((index, j)) = tx
            .query_row(
                "SELECT rowid,meta FROM jobs WHERE run=? AND worker=? AND state='queued'",
                params![run, n],
                |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()?
        else {
            return Ok(false);
        };
        let job = decoded(j)?;
        let mut limits = serde_json::from_value::<Map<u32>>(job["limits"].clone())?;
        {
            let mut st=tx.prepare("SELECT run,meta FROM jobs WHERE state IN ('running','cancelling') OR (state='queued' AND rowid<?)")?;
            let mut cursor = st.query([index])?;
            while let Some(r) = cursor.next()? {
                let other = decoded(r.get(1)?)?;
                for (key, left) in &mut limits {
                    if other["limits"].get(key).is_some()
                        || other["memberships"]
                            .as_array()
                            .is_some_and(|items| items.iter().any(|k| k == key.as_str()))
                    {
                        if *left <= 1 {
                            return Ok(false);
                        }
                        *left -= 1
                    }
                }
                if !(job["competing"] == true && r.get::<_, String>(0)? == run)
                    && interferes(&job["write_keys"], &other["write_keys"])
                {
                    return Ok(false);
                }
            }
        }
        tx.execute(
            "UPDATE jobs SET state='running',updated=? WHERE rowid=?",
            params![now(), index],
        )?;
        Self::event(&tx, run, n, json!({"state":"running"}))?;
        tx.commit()?;
        Ok(true)
    }
    pub fn decide(
        &mut self,
        run: &str,
        batch: &str,
        action: &str,
        winner: &Value,
        lead: bool,
    ) -> Result<()> {
        let tx = self
            .0
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        // Make the lead's terminal event and decision visible together. A
        // competing cancellation or reconciliation must win if it arrived first.
        if lead {
            let state = if action == "accepted" {
                "completed"
            } else {
                action
            };
            ensure!(tx.execute(
                "UPDATE jobs SET state=?,updated=? WHERE run=? AND worker=1 AND state='running' AND json_extract(meta,'$.lead')=1",
                params![state, now(), run],
            )? == 1, "lead step is no longer running");
            Self::event(&tx, run, 1, json!({"state":state}))?;
        }
        ensure!(tx.execute("UPDATE runs SET decision=?
            WHERE id=? AND decision IS NULL AND json_extract(info,'$.accepted_run') IS NULL
            AND NOT EXISTS(SELECT 1 FROM jobs WHERE run=? AND state IN ('queued','running','cancelling'))",
            params![action,run,run])?==1,"running or decided");
        // A retry can supply the accepted worker for its original selection.
        // Keep individual outcomes, but close every handle to that same batch.
        if action == "accepted" {
            tx.execute("UPDATE runs SET info=json_set(info,'$.winner',json(?),'$.accepted_run',?)
                WHERE json_extract(info,'$.batch_id')=? AND owner=(SELECT owner FROM runs WHERE id=?)",
                params![winner.to_string(),run,batch,run])?;
        }
        tx.commit()?;
        Ok(())
    }
    pub fn mark(&self, run: &str, key: &str, v: &Value) -> Result<()> {
        self.0.execute(
            "INSERT OR REPLACE INTO marks VALUES(?,?,?)",
            params![run, key, v.to_string()],
        )?;
        Ok(())
    }
    pub fn mark_batch(&self, run: &str, values: &[(String, Value)]) -> Result<()> {
        let tx = self.0.unchecked_transaction()?;
        for (key, value) in values {
            self.mark(run, key, value)?;
        }
        tx.commit()?;
        Ok(())
    }
    pub fn marks(&self, run: &str) -> Result<Value> {
        let mut st = self.0.prepare("SELECT key,value FROM marks WHERE run=?")?;
        let mut rows = st.query([run])?;
        let mut out = json!({});
        while let Some(r) = rows.next()? {
            out[r.get::<_, String>(0)?] = decoded(r.get(1)?)?;
        }
        Ok(out)
    }
    pub fn reconcile(&self) -> Result<()> {
        // A lead locks the run before registration. Only spawned supervisors
        // need the grace period between registration and taking the lock.
        let mut st = self.0.prepare(
            "SELECT DISTINCT run FROM jobs WHERE state IN ('queued','running','cancelling')
            AND (updated<? OR json_extract(meta,'$.lead')=1)",
        )?;
        let ids = st
            .query_map([now() - 10000], |r| r.get::<_, String>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        for run in ids {
            let p = folder(&run)?.join("running");
            // Hold the supervisor lock across the update. A read error alone
            // is insufficient evidence that the worker has exited.
            let Ok(file) = lock_file(&p) else { continue };
            if file.try_lock().is_err() {
                continue;
            }
            let tx = self.0.unchecked_transaction()?;
            let workers = tx.prepare("UPDATE jobs SET state='interrupted',updated=? WHERE run=? AND state IN ('queued','running','cancelling') RETURNING worker")?
                .query_map(params![now(),run], |r| r.get::<_,usize>(0))?
                .collect::<rusqlite::Result<Vec<_>>>()?;
            for worker in workers {
                Self::event(&tx, &run, worker, json!({"state":"interrupted"}))?;
            }
            tx.commit()?;
        }
        Ok(())
    }
}
/// Use the same keys for the preview, pending decisions and interprocess queue.
/// The assignment and patch retain the original spelling of each path.
pub fn write_keys(workspace: &str, paths: &[String], case_sensitive: bool) -> Value {
    Value::Array(
        paths
            .iter()
            .map(|path| {
                let key = format!("{workspace}/{path}");
                Value::String(if case_sensitive {
                    key
                } else {
                    key.to_lowercase()
                })
            })
            .collect(),
    )
}

pub fn interferes(a: &Value, b: &Value) -> bool {
    a.as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .any(|x| {
            b.as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .any(|y| Path::new(x).starts_with(y) || Path::new(y).starts_with(x))
        })
}
/// Read the v1 archive without changing it or granting an MCP connection access.
/// Keep a slot for a missing status so that worker numbers still point to the right results.
pub fn legacy_status(run: &str) -> Result<Value> {
    ensure!(run.len() == 16 && id(run), "unknown run");
    let archive = state().join("runs");
    let path = archive.join(run);
    ensure!(
        !archive.is_symlink() && !path.is_symlink(),
        "unsafe history"
    );
    let mut row = read(&path.join("run.json"))?;
    ensure!(row.is_object(), "invalid history");
    row["run_id"] = json!(run);
    row["invocation_id"] = json!(run);
    row["legacy"] = json!(true);
    row["finished"] = json!(true);
    row["command_id"] = row["route"].clone();
    row["workspace"] = row["project"].clone();
    row["title"] = row["name"].clone();
    if row["managed"].is_object() {
        row["workflow"] = row["managed"]["workflow"].clone();
        row["step"] = row["managed"]["task"].clone();
        row["attempt"] = row["managed"]["generation"].clone();
        if row["host"].is_null() {
            row["host"] = row["managed"]["host"].clone();
        }
    }
    row["created"] = json!((row["created"].as_f64().unwrap_or_default() * 1000.) as i64);
    let mut workers = Vec::new();
    for i in 1..=row["count"].as_u64().unwrap_or(0).min(1000) {
        let dir = path.join(i.to_string());
        let mut w = (!dir.is_symlink())
            .then(|| read(&dir.join("status.json")).ok())
            .flatten()
            .filter(Value::is_object)
            .unwrap_or_else(|| json!({}));
        w["worker"] = json!(i);
        if let Some(updated) = w["updated"].as_f64() {
            w["updated"] = json!((updated * 1000.) as i64);
        }
        w["state"] = match w["state"].as_str() {
            Some("done" | "completed") => json!("completed"),
            Some("failed" | "cancelled") => w["state"].clone(),
            _ => json!("interrupted"),
        };
        w["recipient"] = json!({"model":w["model"],"effort":w["effort"],"provider":w["kind"],
                               "profile":w["profile"], "funding":w["budget"]});
        workers.push(w);
    }
    row["workers"] = json!(workers);
    Ok(row)
}

pub fn history(limit: usize) -> Result<Vec<Value>> {
    let db = Db::open()?;
    db.reconcile()?;
    with_archive(db.recent(None, limit)?, limit)
}

fn with_archive(mut rows: Vec<Value>, limit: usize) -> Result<Vec<Value>> {
    if rows.len() < limit
        && let Ok(entries) = std::fs::read_dir(state().join("runs"))
    {
        // Read worker files only for the rows that can actually be displayed.
        let mut old = entries
            .flatten()
            .filter_map(|dir| {
                let name = dir.file_name().into_string().ok()?;
                if name.len() != 16 || !id(&name) || !dir.file_type().ok()?.is_dir() {
                    return None;
                }
                let run = read(&dir.path().join("run.json")).ok()?;
                Some((
                    (run["created"].as_f64().unwrap_or_default() * 1000.) as i64,
                    name,
                ))
            })
            .collect::<Vec<_>>();
        old.sort_unstable_by(|a, b| b.cmp(a));
        rows.extend(
            old.into_iter()
                .filter_map(|(_, name)| legacy_status(&name).ok())
                .take(limit - rows.len()),
        );
    }
    Ok(rows)
}

/// One reader per panel connection. SQLite data_version values are comparable
/// only on the same connection. Include local writes made by reconciliation.
#[derive(Default)]
pub struct HistoryWatch {
    reader: Option<(Db, (u64, u64))>,
    seen: Option<(i64, u64, usize)>,
    live: bool,
    archive_check: Option<Instant>,
}

impl HistoryWatch {
    pub fn changes(&mut self, limit: usize) -> Result<Option<Vec<Value>>> {
        let path = state().join("v2/history.sqlite3");
        let identity = || -> Result<_> {
            let m = path.symlink_metadata()?;
            ensure!(m.is_file(), "unsafe database");
            Ok((m.dev(), m.ino()))
        };
        if self
            .reader
            .as_ref()
            .is_none_or(|(_, id)| identity().ok() != Some(*id))
        {
            self.reader = Some((Db::open()?, identity()?));
            self.seen = None;
        }
        let (db, _) = self.reader.as_ref().unwrap();
        let version: i64 = db.0.query_row("PRAGMA data_version", [], |r| r.get(0))?;
        // A dead supervisor can release its lock without writing to SQLite.
        // An idle panel with an unchanged database needs no job queries.
        if self.live || self.seen != Some((version, db.0.total_changes(), limit)) {
            db.reconcile()?;
        }
        let revision = (version, db.0.total_changes(), limit);
        if self.seen == Some(revision) && self.archive_check.is_none_or(|due| Instant::now() < due)
        {
            return Ok(None);
        }
        // Sample before reading. A commit during the read will trigger the
        // next check, never be recorded as already delivered.
        let tx = db.0.unchecked_transaction()?;
        let mut rows = db.recent(None, limit)?;
        {
            let mut cursor = tx.prepare("SELECT COALESCE(MAX(seq),0) FROM events WHERE run=?")?;
            for row in &mut rows {
                let seq: i64 = cursor.query_row([row["run_id"].as_str()], |r| r.get(0))?;
                row["event_cursor"] = json!(seq);
            }
        }
        tx.commit()?;
        self.live = rows.iter().any(|row| row["finished"] == false);
        // Legacy runs live outside SQLite. Only installations with an
        // archive and space in the visible history need to rescan it.
        self.archive_check = (rows.len() < limit && state().join("runs").is_dir())
            .then(|| Instant::now() + Duration::from_secs(30));
        let rows = with_archive(rows, limit)?;
        self.seen = Some(revision);
        Ok(Some(rows))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn queued() -> Result<Db> {
        let mut db = Db::initialize(Connection::open_in_memory()?)?;
        db.register(
            "owner",
            "request",
            "fingerprint",
            &json!({"run_id":"run"}),
            &[json!({"attempt_id":"one","limits":{}})],
        )?;
        Ok(db)
    }

    #[test]
    fn write_key_case_is_shared_across_scopes_and_queue_claims() -> Result<()> {
        for case_sensitive in [true, false] {
            let mut db = Db::initialize(Connection::open_in_memory()?)?;
            for (id, root, path) in [
                ("first", "/work", "Docs"),
                ("second", "/work/docs", "Note.md"),
                ("third", "/work", "docs-extra/Note.md"),
            ] {
                let keys = write_keys(root, &[path.into()], case_sensitive);
                db.register(
                    id,
                    id,
                    id,
                    &json!({"run_id":id}),
                    &[json!({"attempt_id":id, "limits":{}, "write_keys":keys})],
                )?;
            }
            assert!(db.claim("first", 1)?);
            assert_eq!(db.claim("second", 1)?, case_sensitive);
            assert!(db.claim("third", 1)?);
            db.finish("first", 1, "completed", "done")?;
            if !case_sensitive {
                assert!(db.claim("second", 1)?);
            }
        }
        Ok(())
    }

    #[test]
    fn progress_respects_cancellation_and_the_journal_tail() -> Result<()> {
        let mut db = queued()?;
        assert!(db.claim("run", 1)?);
        for i in 1..=205 {
            let progress = json!({"stage":"tool","at":i});
            db.progress("run", 1, &progress, Some(progress.clone()))?;
        }
        db.cancel(None, "run", None)?;
        db.progress("run", 1, &json!({}), Some(json!({})))?;
        db.finish("run", 1, "completed", "done")?;
        db.progress("run", 1, &json!({}), Some(json!({})))?;
        let status = db.status(None, "run")?;
        assert_eq!(status["workers"][0]["progress"]["at"], 205);
        let tail = db.latest_events("run")?;
        assert_eq!(tail["events"].as_array().unwrap().len(), 6);
        assert_eq!(tail["events"][0]["data"]["progress"]["at"], 202);
        assert_eq!(tail["events"][4]["data"]["state"], "cancelling");
        assert_eq!(tail["events"][5]["data"]["state"], "cancelled");
        Ok(())
    }

    #[test]
    fn event_failure_rolls_back_claim_and_finish() -> Result<()> {
        let mut db = queued()?;
        let reject = "CREATE TEMP TRIGGER reject_event BEFORE INSERT ON events
                      BEGIN SELECT RAISE(ABORT, 'event unavailable'); END;";
        db.0.execute_batch(reject)?;
        assert!(db.claim("run", 1).is_err());
        assert!(db.cancel(None, "run", None).is_err());
        assert_eq!(db.state("run", 1)?, "queued");
        db.0.execute_batch("DROP TRIGGER reject_event")?;
        assert!(db.claim("run", 1)?);
        db.0.execute_batch(reject)?;
        assert!(db.finish("run", 1, "completed", "result ready").is_err());
        assert_eq!(db.state("run", 1)?, "running");
        db.0.execute_batch("DROP TRIGGER reject_event")?;
        db.finish("run", 1, "completed", "result ready")?;
        let events = db.events("run", 0)?;
        assert_eq!(events["events"].as_array().unwrap().len(), 3);
        assert_eq!(events["events"][0]["data"], json!({"state":"queued"}));
        assert_eq!(events["events"][1]["data"], json!({"state":"running"}));
        assert_eq!(
            events["events"][2]["data"],
            json!({"state":"completed","message":"result ready"})
        );
        Ok(())
    }

    #[test]
    fn only_first_finish_records_the_effective_state() -> Result<()> {
        let mut db = queued()?;
        assert!(db.finish("run", 2, "failed", "unknown worker").is_err());
        assert!(db.claim("run", 1)?);
        db.cancel(None, "run", Some(1))?;
        db.finish("run", 1, "completed", "done")?;
        db.finish("run", 1, "failed", "late failure")?;
        assert_eq!(db.state("run", 1)?, "cancelled");
        let events = db.events("run", 0)?;
        assert_eq!(events["events"].as_array().unwrap().len(), 4);
        assert_eq!(events["events"][2]["data"]["state"], "cancelling");
        assert_eq!(
            events["events"][3]["data"],
            json!({"state":"cancelled","message":"done"})
        );
        Ok(())
    }

    #[test]
    fn queued_job_cancelled_before_claim_keeps_both_events() -> Result<()> {
        let mut db = queued()?;
        assert_eq!(db.cancel(None, "run", None)?["cancelled"], 1);
        assert_eq!(db.cancel(None, "run", None)?["cancelled"], 0);
        assert!(!db.claim("run", 1)?);
        let events = db.events("run", 0)?;
        assert_eq!(events["events"].as_array().unwrap().len(), 2);
        assert_eq!(events["events"][0]["data"]["state"], "queued");
        assert_eq!(events["events"][1]["data"]["state"], "cancelled");
        Ok(())
    }
}
