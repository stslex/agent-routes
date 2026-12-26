//! Session capabilities never cross stdio connections.
use anyhow::{Context, Result, bail, ensure};
use ar_catalog as catalog;
use ar_core::*;
use ar_providers as providers;
use ar_storage::{Db, folder, job};
use ar_workflows as flow;
use ar_workspace as ws;
use serde::{Deserialize, Serialize};
use std::{
    fs,
    path::Path,
    process::{Command, Stdio},
    time::Duration,
};
mod worker;
pub use worker::supervise;
#[derive(Clone, Debug, Serialize, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Assignment {
    pub participant_id: String,
    pub goal: String,
    pub model: Option<String>,
    pub effort: Option<String>,
    pub specialization: Option<String>,
    pub paths: Vec<String>,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Input {
    pub run_id: String,
    pub worker: usize,
    pub source: String,
}
#[derive(Clone, Debug, Serialize, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Request {
    pub invocation_id: String,
    pub phase: String,
    pub workflow: String,
    pub step: String,
    pub assignments: Vec<Assignment>,
    pub lead: bool,
    pub scope_id: String,
    pub files: Vec<String>,
    pub full_snapshot: bool,
    pub diff: bool,
    pub base: String,
    pub competing: bool,
    pub inputs: Vec<Input>,
    pub parallelism: Option<u32>,
    pub compare: bool,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Plan {
    request: Request,
    info: Value,
    rows: Vec<Value>,
    scope: Value,
    materials: Vec<Value>,
    revision: String,
    timeout: u32,
    retry: Option<(String, usize)>,
}
pub struct Invocation {
    pub id: InvocationId,
    pub command: String,
    pub goal: String,
    pub model: String,
    pub preview_only: bool,
    pub sequence: Vec<String>,
    pub scopes: Map<(Value, bool)>,
    accepted: Map<String>,
    attempts: Map<Plan>,
    previews: Map<Plan>,
    takeovers: Vec<String>,
    spent: u32,
}
pub struct Session {
    pub host: String,
    pub model: Option<String>,
    owner: String,
    pub invocations: Map<Invocation>,
}
pub fn field<'a>(v: &'a Value, k: &str) -> Result<&'a str> {
    v[k].as_str()
        .filter(|s| !s.trim().is_empty() && s.len() <= 16000)
        .with_context(|| format!("missing {k}"))
}
fn index(v: &Value) -> Result<usize> {
    v["worker"]
        .as_u64()
        .filter(|n| *n > 0)
        .map(|n| n as usize)
        .context("invalid worker")
}
fn key(workflow: &str, step: &str) -> String {
    format!("{workflow}/{step}")
}
fn effective(
    p: &Participant,
    t: &Integration,
    a: &Assignment,
    phase: &str,
    lead: &str,
) -> Result<Value> {
    let (model, level) = choices(p, a, phase, lead)?;
    let mut dest = providers::resolve(t, model, level)?;
    dest["model"] = json!(model);
    dest["effort"] = json!(level);
    Ok(dest)
}
fn choices<'a>(
    p: &'a Participant,
    a: &'a Assignment,
    phase: &str,
    lead: &str,
) -> Result<(&'a str, &'a str)> {
    ensure!(
        p.phases.is_empty() || p.phases.iter().any(|k| k == phase),
        "phase unavailable"
    );
    let fixed = p.phase_effort.get(phase).or(p.effort.as_ref());
    let model = p
        .model
        .as_ref()
        .or(a.model.as_ref())
        .context("choose a model")?;
    let level = fixed.or(a.effort.as_ref()).context("choose effort")?;
    ensure!(
        a.model.as_ref().is_none_or(|m| m == model)
            && a.effort.as_ref().is_none_or(|s| s == level)
            && (p.levels.is_empty() || p.levels.contains(level)),
        "fixed participant settings changed"
    );
    ensure!(
        !lead.trim().is_empty() && !model_key(lead).is_empty(),
        "lead_model required for delegation"
    );
    ensure!(
        model_key(model) != model_key(lead),
        "cannot delegate to the lead model"
    );
    Ok((model, level))
}
fn listing(c: &Catalog, rows: Vec<(&Participant, Option<&str>)>, lead: &str) -> Vec<Value> {
    let mut connections = Map::new();
    rows.into_iter()
        .map(|(p, r)| {
            let mut v = json!(p);
            v["participant_id"] = json!(p.id);
            v["route"] = json!(r);
            v["excluded"] = json!(
                p.model
                    .as_ref()
                    .is_some_and(|m| model_key(m) == model_key(lead))
            );
            if let Some(t) = c.targets.get(&p.integration) {
                let (opts, quota) = connections.entry(p.integration.clone()).or_insert_with(|| {
                    let mut opts = providers::models(t);
                    if let Some(ms) = opts["models"].as_array_mut() {
                        ms.retain(|m| m.as_str().is_some_and(|s| model_key(s) != model_key(lead)));
                    }
                    (opts, providers::quota::cached(t))
                });
                v["options"] = opts.clone();
                v["quota"] = quota.clone();
                v["profile"] = json!(t.profile);
                v["client"] = json!(t.kind);
            }
            v
        })
        .collect()
}
impl Session {
    pub fn new(host: String, model: Option<String>) -> Self {
        Self {
            host,
            model,
            owner: uid(),
            invocations: Map::new(),
        }
    }
    pub fn open(&mut self, c: &Catalog, v: &Value, root: Value) -> Result<Value> {
        let cmd = field(v, "command_id")?;
        let goal = field(v, "goal")?;
        let model = self
            .model
            .as_deref()
            .or(v["lead_model"].as_str())
            .unwrap_or_default();
        let mut sequence = vec![];
        if let Some(r) = c.routes.get(cmd) {
            ensure!(r.enabled, "disabled route")
        } else {
            let (k, e) = flow::entry(c, cmd)?;
            ensure!(e.variants.is_empty(), "select variant in editor");
            flow::check(c, &e.graph)?;
            if e.graph.kind == "workflow" {
                sequence.push(k.to_string());
            }
        }
        let id = InvocationId::default();
        let inv = Invocation {
            id: id.clone(),
            command: cmd.into(),
            goal: goal.into(),
            model: model.into(),
            preview_only: v["preview_only"] == true,
            sequence,
            scopes: Map::from([("here".into(), (root, true))]),
            accepted: Map::new(),
            attempts: Map::new(),
            previews: Map::new(),
            takeovers: vec![],
            spent: 0,
        };
        let out = inv.view(c)?;
        self.invocations.insert(id.0, inv);
        Ok(out)
    }
    pub fn invocation(&mut self, v: &Value) -> Result<&mut Invocation> {
        self.invocations
            .get_mut(field(v, "invocation_id")?)
            .context("unknown invocation")
    }
    pub fn call(&mut self, name: &str, v: Value) -> Result<Value> {
        let mut db = Db::open()?;
        db.reconcile()?;
        let owner = self.owner.clone();
        let who = Some(owner.as_str());
        let host = self.host.clone();
        if name == "routes_status" && v["run_id"].is_null() {
            return Ok(
                json!({"runs":db.recent(who,v["limit"].as_u64().unwrap_or(10).min(50)as usize)?}),
            );
        }
        if let Some(run) = v["run_id"].as_str() {
            let status = db.status(who, run)?;
            match name {
                "routes_status" => return Ok(status),
                "routes_events" => {
                    let after = if v["after"].is_null() {
                        0
                    } else {
                        v["after"]
                            .as_i64()
                            .filter(|n| *n >= 0)
                            .context("invalid event cursor")?
                    };
                    return db.events(run, after);
                }
                "routes_result" => return result(&status, index(&v)?),
                "routes_cancel" => {
                    return db.cancel(
                        who,
                        run,
                        if !v["worker"].is_null() {
                            Some(index(&v)?)
                        } else {
                            None
                        },
                    );
                }
                "routes_decide" => return self.invocation(&status)?.decide(&mut db, &status, &v),
                "routes_delivery" => return ar_insights::delivery(&db, run),
                "routes_retry_preview" => {
                    let n = index(&v)?;
                    let w = status["workers"].get(n - 1).context("unknown worker")?;
                    ensure!(
                        matches!(
                            w["state"].as_str(),
                            Some("failed" | "cancelled" | "interrupted")
                        ),
                        "worker not retryable"
                    );
                    let inv = self.invocation(&status)?;
                    let p = inv.attempts.get(run).context("unknown attempt")?.clone();
                    ensure!(
                        !inv.attempts
                            .values()
                            .any(|p| p.retry == Some((run.into(), n))),
                        "already retried"
                    );
                    let mut req = p.request.clone();
                    req.assignments =
                        vec![req.assignments.get(n - 1).context("not a worker")?.clone()];
                    req.competing = false;
                    let plan = inv.plan(&catalog::load()?, req, &host, Some((run.into(), n)))?;
                    ensure!(
                        plan.info["snapshot"] == p.info["snapshot"]
                            && plan.rows[0]["recipient"] == w["recipient"],
                        "retry scope or recipient changed"
                    );
                    return Ok(inv.cache(plan));
                }
                _ => {}
            }
        }
        let c = catalog::load()?;
        match name {
            "routes_list" | "routes_capabilities" => Ok(
                json!({"version":2,"commands":flow::list(&c),"history":"connection","client":host,"explicit":true}),
            ),
            "routes_diagnose" => Ok(providers::models(
                c.targets
                    .get(field(&v, "integration")?)
                    .context("unknown integration")?,
            )),
            "routes_check_plan" => {
                flow::check(&c, &serde_json::from_value(v["graph"].clone())?)?;
                Ok(json!({"valid":true}))
            }
            "routes_workflow" => {
                let inv = self.invocation(&v)?;
                if let Some(a) = v.get("sequence") {
                    let seq: Vec<String> = serde_json::from_value(a.clone())?;
                    let (_, e) = flow::entry(&c, &inv.command)?;
                    ensure!(
                        e.graph.kind == "multi"
                            && !seq.is_empty()
                            && flow::unique(&seq)
                            && seq.iter().all(|k| e.graph.workflows.contains(k))
                            && inv.attempts.is_empty(),
                        "invalid or frozen sequence"
                    );
                    inv.sequence = seq;
                    inv.previews.clear();
                }
                inv.view(&c)
            }
            "routes_preview" => {
                let inv = self.invocation(&v)?;
                let plan = inv.plan(&c, serde_json::from_value(v)?, &host, None)?;
                Ok(inv.cache(plan))
            }
            "routes_start" | "routes_retry" => {
                let req = field(&v, "request_id")?;
                let ticket = field(&v, "preview_id")?;
                let fp = digest((name, &v));
                if let Some(run) = db.receipt(&owner, req, &fp)? {
                    return db.status(who, &run);
                }
                let inv = self.invocation(&v)?;
                ensure!(!inv.preview_only, "preview-only");
                let cached = inv.previews.get(ticket).context("unknown preview")?.clone();
                ensure!(
                    (name == "routes_retry") == cached.retry.is_some(),
                    "invalid operation"
                );
                let mut p = inv.plan(&c, cached.request.clone(), &host, cached.retry.clone())?;
                ensure!(
                    digest(&p) == digest(&cached),
                    "stale preview, preview again"
                );
                if !p.request.lead {
                    let memory_home = cfg!(target_os = "linux")
                        && p.rows.iter().any(|w| w["recipient"]["client"] == "codex");
                    ar_sandbox::probe_worker(memory_home)?;
                }
                let run = RunId::default().0;
                for w in &mut p.rows {
                    if let Some(limit) = p.request.parallelism {
                        w["limits"][format!("batch/{run}")] = json!(limit);
                    }
                }
                p.info["run_id"] = json!(run);
                p.info["batch_id"] = match &p.retry {
                    Some((parent, _)) => json!(inv.origin(parent)?),
                    None => json!(run),
                };
                for w in &mut p.rows {
                    w["attempt_id"] = json!(AttemptId::default())
                }
                let dir = folder(&run)?;
                private(&dir)?;
                let spec = dir.join("plan.json");
                save(&spec, &p)?;
                db.register(&owner, req, &fp, &p.info, &p.rows)?;
                inv.spent += p.request.assignments.len() as u32;
                inv.previews.remove(ticket);
                if !p.request.step.is_empty() {
                    inv.invalidate(&p.request);
                }
                inv.attempts.insert(run.clone(), p.clone());
                if p.request.lead {
                    let used = inv.approval_key(&c, &p.request);
                    inv.takeovers.retain(|k| k != &used);
                    db.finish(&run, 1, "completed", "lead in current session")?;
                    fs::remove_file(spec)?;
                } else {
                    let child = Command::new(std::env::current_exe()?)
                        .args(["_worker", &run, &digest(&p)])
                        .stdin(Stdio::null())
                        .stdout(Stdio::null())
                        .stderr(Stdio::null())
                        .spawn();
                    match child {
                        Ok(mut child) => {
                            std::thread::spawn(move || {
                                let _ = child.wait();
                            });
                        }
                        Err(_) => {
                            for n in 1..=p.rows.len() {
                                db.finish(&run, n, "failed", "supervisor unavailable")?;
                            }
                        }
                    }
                }
                db.status(who, &run)
            }
            _ => bail!("unsupported v2 action"),
        }
    }
}
pub fn result(status: &Value, n: usize) -> Result<Value> {
    ensure!(
        n > 0 && status["workers"].get(n - 1).is_some(),
        "unknown worker"
    );
    if status["phase"] == "review" && status["independent"] == true {
        ensure!(status["finished"] == true, "independent review in progress")
    }
    ensure!(
        status["workers"][n - 1]["state"] == "completed",
        "no completed result"
    );
    read(&job(field(status, "run_id")?, n)?.join("result.json"))
}
impl Invocation {
    fn view(&self, c: &Catalog) -> Result<Value> {
        let mut out = json!({"invocation_id":self.id,"command_id":self.command,"lead_model":self.model,"preview_only":self.preview_only,"sequence":self.sequence,"workspace":self.scopes["here"].0["path"],"accepted":self.accepted,"calls_used":self.spent});
        if c.routes.contains_key(&self.command) {
            out["kind"] = json!("route");
            out["participants"] = json!(listing(
                c,
                flow::team(c, Some(&self.command), None)?,
                &self.model
            ));
        } else {
            let (_, e) = flow::entry(c, &self.command)?;
            flow::check(c, &e.graph)?;
            out["kind"] = json!(e.graph.kind);
            out["workflows"]=json!(e.graph.workflows.iter().map(|k|json!({"id":k,"name":c.workflows[k].name,"description":c.workflows[k].graph.description})).collect::<Vec<_>>());
            for k in &self.sequence {
                let graph = &c.workflows.get(k).context("workflow removed")?.graph;
                let mut value = json!(graph);
                for (i, node) in graph.nodes.iter().enumerate() {
                    value["nodes"][i]["available"] =
                        json!(listing(c, flow::team(c, None, Some(node))?, &self.model));
                }
                out["graphs"][k] = value;
            }
        }
        Ok(out)
    }
    pub fn authorize(&mut self, root: Value, patch: bool) -> Value {
        let k = uid();
        self.scopes.insert(k.clone(), (root, patch));
        json!({"scope_id":k,"patch":patch})
    }
    fn cache(&mut self, p: Plan) -> Value {
        let ticket = uid();
        let mut out = p.info.clone();
        out["preview_id"] = json!(ticket);
        out["workers"] = json!(p.rows);
        if let Ok(c) = catalog::load() {
            let mut observed = Map::new();
            for w in &p.rows {
                if let Some(k) = w["integration"].as_str()
                    && let Some(t) = c.targets.get(k)
                {
                    observed
                        .entry(k.to_owned())
                        .or_insert_with(|| providers::quota::cached(t));
                }
            }
            out["quota_by_integration"] = json!(observed);
        }
        out["allowed"] = json!(true);
        self.previews.insert(ticket, p);
        out
    }

    fn origin<'a>(&'a self, mut run: &'a str) -> Result<&'a str> {
        while let Some((parent, _)) = &self.attempts.get(run).context("unknown attempt")?.retry {
            run = parent;
        }
        Ok(run)
    }

    fn current_batch(&self, run: &str) -> Result<bool> {
        let origin = self.origin(run)?;
        let p = &self.attempts[origin];
        Ok(p.request.step.is_empty()
            || !self.attempts.values().any(|other| {
                other.retry.is_none()
                    && other.request.workflow == p.request.workflow
                    && other.request.step == p.request.step
                    && other.info["attempt"].as_u64() > p.info["attempt"].as_u64()
            }))
    }

    // Invalidate only the re-run step and its transitive dependents. Sibling
    // branches retain both their decisions and their pending previews.
    fn invalidate(&mut self, q: &Request) {
        let mut stale = vec![key(&q.workflow, &q.step)];
        while let Some(k) = stale.pop() {
            self.accepted.remove(&k);
            stale.extend(self.accepted.iter().filter_map(|(id, run)| {
                self.attempts[run].info["dependencies"]
                    .get(&k)
                    .map(|_| id.clone())
            }));
        }
    }

    fn selection<'a>(
        &self,
        c: &'a Catalog,
        q: &Request,
    ) -> Result<(Option<&'a Step>, Map<String>)> {
        let mut deps = Map::new();
        if let Some(r) = c.routes.get(&self.command) {
            ensure!(
                r.enabled && q.step.is_empty() && q.workflow.is_empty(),
                "route unavailable or unexpected step"
            );
            return Ok((None, deps));
        }
        let (k, e) = flow::entry(c, &self.command)?;
        flow::check(c, &e.graph)?;
        ensure!(
            e.variants.is_empty()
                && (if e.graph.kind == "multi" {
                    self.sequence.iter().all(|w| e.graph.workflows.contains(w))
                } else {
                    self.sequence == [k]
                }),
            "workflow changed"
        );
        let pos = self
            .sequence
            .iter()
            .position(|k| k == &q.workflow)
            .context("select a listed workflow")?;
        for prev in &self.sequence[..pos] {
            for n in &c.workflows[prev].graph.nodes {
                let id = key(prev, &n.id);
                if let Some(run) = self.accepted.get(&id) {
                    deps.insert(id, run.clone());
                } else {
                    ensure!(n.legacy_optional, "previous workflow incomplete");
                }
            }
        }
        let n = c.workflows[&q.workflow]
            .graph
            .nodes
            .iter()
            .find(|n| n.id == q.step)
            .context("unknown step")?;
        ensure!(n.phase == q.phase, "phase mismatch");
        for d in &n.requires {
            let id = key(&q.workflow, d);
            // A comparison reviews the isolated alternatives before one of
            // them is integrated. It never unlocks unrelated dependencies.
            if q.compare
                && let Some(input) = q.inputs.first()
            {
                let origin = self.origin(&input.run_id)?;
                let previous = &self.attempts[origin].request;
                if previous.workflow == q.workflow && previous.step == *d && previous.competing {
                    ensure!(self.current_batch(origin)?, "superseded alternatives");
                    deps.insert(id, origin.to_owned());
                    continue;
                }
            }
            deps.insert(
                id.clone(),
                self.accepted
                    .get(&id)
                    .context("dependencies incomplete")?
                    .clone(),
            );
        }
        Ok((Some(n), deps))
    }
    fn approval_key(&self, c: &Catalog, q: &Request) -> String {
        digest((&self.sequence, &q.phase, &q.workflow, &q.step, c))
    }
    pub fn takeover_stamp(&self, c: &Catalog, q: &Request) -> Result<String> {
        let (node, _) = self.selection(c, q)?;
        ensure!(
            phase(&q.phase) && !self.preview_only && !model_key(&self.model).is_empty(),
            "lead identity required"
        );
        let rows = flow::team(c, node.is_none().then_some(self.command.as_str()), node)?;
        for (p, _) in rows {
            let Some(t) = c.targets.get(&p.integration) else {
                continue;
            };
            if !p.phases.is_empty() && !p.phases.contains(&q.phase) {
                continue;
            }
            if let Some(m) = &p.model
                && model_key(m) == model_key(&self.model)
            {
                continue;
            }
            let opts = providers::models(t);
            let mut models = vec![];
            if let Some(m) = &p.model {
                models.push(m.as_str())
            } else {
                models.extend(
                    opts["models"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .filter_map(Value::as_str),
                );
                ensure!(
                    !models.is_empty() || opts["available"] != true,
                    "check dynamic replacements first"
                );
            }
            for model in models {
                for effort in opts["levels"].as_array().into_iter().flatten() {
                    let choice = Assignment {
                        model: Some(model.to_owned()),
                        effort: effort.as_str().map(String::from),
                        ..Default::default()
                    };
                    if effective(p, t, &choice, &q.phase, &self.model).is_ok() {
                        bail!("eligible replacement available")
                    }
                }
            }
        }
        Ok(self.approval_key(c, q))
    }
    pub fn takeover(&mut self, stamp: String) {
        self.takeovers.push(stamp);
    }
    fn plan(
        &self,
        c: &Catalog,
        mut q: Request,
        host: &str,
        retry: Option<(String, usize)>,
    ) -> Result<Plan> {
        ensure!(
            phase(&q.phase) && q.lead == q.assignments.is_empty() && q.parallelism != Some(0),
            "choose the lead or participants"
        );
        let (step, dependencies) = self.selection(c, &q)?;
        ensure!(
            !q.lead || (!q.compare && !q.competing),
            "a comparison needs an eligible delegate"
        );
        if let Some((parent, idx)) = &retry {
            ensure!(
                self.current_batch(parent)?
                    && Db::open()?.status(None, parent)?["accepted_run"].is_null()
                    && self.attempts[parent].info["dependencies"] == json!(dependencies),
                "superseded attempt"
            );
            ensure!(
                !self
                    .attempts
                    .values()
                    .any(|p| p.retry.as_ref() == Some(&(parent.clone(), *idx))),
                "already retried"
            );
        }
        if step.is_some() {
            for (id, previous) in &self.attempts {
                if previous.request.workflow == q.workflow && previous.request.step == q.step {
                    ensure!(
                        Db::open()?.status(None, id)?["finished"] == true,
                        "step already in progress"
                    )
                }
            }
        }
        if q.lead && !step.is_some_and(|s| s.lead) {
            ensure!(
                self.takeovers.contains(&self.takeover_stamp(c, &q)?),
                "explicit takeover approval required"
            );
        }
        if q.scope_id.is_empty() {
            q.scope_id = "here".into()
        }
        let (root, patch) = self.scopes.get(&q.scope_id).context("unapproved folder")?;
        ensure!(q.phase != "implement" || *patch, "folder is read-only");
        if q.base.is_empty() {
            q.base = "HEAD".into()
        }
        let independent = q.phase == "review" && step.is_none_or(|n| n.independent);
        if let Some(n) = step {
            if q.files.is_empty() && !q.full_snapshot {
                q.files = n.reads.clone()
            }
            if !n.reads.is_empty() {
                ensure!(
                    !q.full_snapshot
                        && q.files
                            .iter()
                            .all(|p| n.reads.iter().any(|r| Path::new(p).starts_with(r))),
                    "outside step read scope"
                )
            }
        }
        ensure!(
            !q.competing || q.assignments.len() > 1 && q.phase == "implement",
            "invalid competing request"
        );
        let mut materials = vec![];
        let mut excluded = vec![];
        let mut alternatives = BTreeSet::new();
        for input in &q.inputs {
            let prior = self
                .attempts
                .get(&input.run_id)
                .context("input outside invocation")?;
            ensure!(
                input.worker > 0 && matches!(input.source.as_str(), "report" | "patch"),
                "invalid material"
            );
            ensure!(
                !independent || input.source == "patch" && prior.request.phase == "implement",
                "reviewer requires neutral material"
            );
            if q.compare {
                let origin = self.origin(&input.run_id)?;
                let batch = &self.attempts[origin];
                let slot = prior
                    .rows
                    .get(input.worker - 1)
                    .context("unknown alternative")?;
                ensure!(
                    batch.request.competing
                        && input.source == "patch"
                        && self.origin(&q.inputs[0].run_id)? == origin
                        && self.current_batch(origin)?
                        && alternatives.insert(field(slot, "participant_id")?)
                        && Db::open()?.status(None, origin)?["finished"] == true,
                    "select distinct finished alternatives from one batch"
                );
                excluded.extend(
                    batch
                        .rows
                        .iter()
                        .map(|w| model_key(w["recipient"]["model"].as_str().unwrap_or_default())),
                )
            }
            let status = Db::open()?.status(None, &input.run_id)?;
            let data = result(&status, input.worker)?;
            let content = data[&input.source]
                .as_str()
                .filter(|s| !s.is_empty() && s.len() <= 16 * 1024 * 1024)
                .context("missing or oversized input")?;
            materials.push(json!({"source":input,"content":content}));
        }
        ensure!(
            !q.compare || materials.len() >= 2,
            "choose multiple alternatives"
        );
        let team = flow::team(c, step.is_none().then_some(self.command.as_str()), step)?;
        let mut rows = vec![];
        let mut assigned = BTreeSet::new();
        let graph = step.map(|_| &c.workflows[&q.workflow].graph);
        let top = flow::entry(c, &self.command).ok().map(|(_, e)| &e.graph);
        let calls = q.assignments.len() as u32;
        ensure!(
            top.and_then(|g| g.calls)
                .is_none_or(|n| self.spent + calls <= n),
            "command call limit"
        );
        if let Some(limit) = graph.and_then(|g| g.calls) {
            let used: usize = self
                .attempts
                .values()
                .filter(|p| p.request.workflow == q.workflow)
                .map(|p| p.request.assignments.len())
                .sum();
            ensure!(
                used + q.assignments.len() <= limit as usize,
                "workflow call limit"
            );
        }
        let mut route_usage = Map::<usize>::new();
        for a in &q.assignments {
            ensure!(
                assigned.insert(&a.participant_id)
                    && !a.goal.trim().is_empty()
                    && a.goal.len() <= 16000,
                "duplicate participant or invalid task"
            );
            let (p, r) = team
                .iter()
                .find(|(p, _)| p.id.0 == a.participant_id)
                .context("participant outside command")?;
            let t = c
                .targets
                .get(&p.integration)
                .context("missing integration")?;
            let recipient = effective(p, t, a, &q.phase, &self.model)?;
            ensure!(
                !excluded.contains(&model_key(field(&recipient, "model")?)),
                "select independent comparison model"
            );
            ensure!(
                a.paths.iter().all(|s| ws::safe(s))
                    && (q.phase == "implement") != a.paths.is_empty(),
                "implementation requires explicit patch paths"
            );
            if let Some(n) = step
                && q.phase == "implement"
                && !n.host_paths
            {
                ensure!(
                    a.paths
                        .iter()
                        .all(|s| n.writes.iter().any(|w| Path::new(s).starts_with(w))),
                    "writes outside node"
                )
            }
            let mut limits = Map::new();
            let mut memberships = std::collections::BTreeSet::new();
            let mut include = |key: String, cap: Option<u32>| {
                memberships.insert(key.clone());
                if let Some(cap) = cap {
                    limits.insert(key, cap);
                }
            };
            if let Some(k) = r {
                let route = &c.routes[*k];
                include(format!("route/{k}"), route.limit);
                if let Some(group) = &p.group {
                    include(
                        format!("route/{k}/group/{group}"),
                        route.groups.get(group).copied(),
                    );
                }
                if let Some(max) = route.calls {
                    let used = route_usage.entry(k.to_string()).or_insert_with(|| {
                        self.attempts
                            .values()
                            .flat_map(|p| &p.rows)
                            .filter(|row| row["route"] == *k)
                            .count()
                    });
                    *used += 1;
                    ensure!(*used <= max as usize, "route call limit")
                }
            }
            for (k, g) in [(&self.command, top), (&q.workflow, graph)] {
                if let Some(g) = g {
                    include(format!("workflow/{k}"), g.limit);
                    if let Some(group) = &p.group {
                        include(
                            format!("workflow/{k}/group/{group}"),
                            g.groups.get(group).copied(),
                        );
                    }
                }
            }

            let keys = json!(
                a.paths
                    .iter()
                    .map(|path| Path::new(root["path"].as_str().unwrap()).join(path))
                    .collect::<Vec<_>>()
            );
            ensure!(
                q.competing
                    || !rows
                        .iter()
                        .any(|w: &Value| ar_storage::interferes(&keys, &w["write_keys"])),
                "overlapping patches need separate steps or competing mode"
            );
            let role = if p.specialization.is_empty() {
                a.specialization.as_deref().unwrap_or_default()
            } else {
                &p.specialization
            };
            rows.push(json!({"participant_id":p.id,"name":if p.name.is_empty(){&t.name}else{&p.name},"integration":p.integration,"route":r,"recipient":recipient,"specialization":role,"paths":a.paths,"write_keys":keys,"competing":q.competing,"limits":limits,"memberships":memberships,"participant_revision":digest(p)}));
        }
        if q.lead {
            rows.push(json!({"lead":true,"name":host,"model":self.model}))
        }
        let snapshot = if q.lead {
            Value::Null
        } else {
            ws::snapshot(root, &q.files, q.full_snapshot, q.diff, &q.base, None)?
        };
        let attempt = self
            .attempts
            .values()
            .filter(|p| p.request.workflow == q.workflow && p.request.step == q.step)
            .count()
            + 1;
        let info = json!({
            "version":2,"invocation_id":self.id,"command_id":self.command,"host":host,"lead_model":self.model,
            "title":self.goal.lines().next().unwrap_or("").chars().take(140).collect::<String>(),
            "workspace":root["path"],"scope_id":q.scope_id,"phase":q.phase,"workflow":q.workflow,
            "step":q.step,"sequence":self.sequence,"attempt":attempt,"retry":retry,"competing":q.competing,
            "independent":independent,"read_scope":{"files":q.files,"diff":q.diff,"full_snapshot":q.full_snapshot},
            "snapshot":snapshot,"dependencies":dependencies,"compare":q.compare
        });
        Ok(Plan {
            revision: revision(c, &self.command, &q)?,
            info,
            request: q,
            rows,
            scope: root.clone(),
            materials,
            timeout: c.timeout_minutes,
            retry,
        })
    }
    fn decide(&mut self, db: &mut Db, status: &Value, v: &Value) -> Result<Value> {
        let run = field(status, "run_id")?;
        let action = field(v, "action")?;
        ensure!(
            matches!(action, "accepted" | "rejected" | "failed" | "cancelled"),
            "unknown decision"
        );
        let p = self.attempts.get(run).context("unknown run")?;
        ensure!(
            status["accepted_run"].is_null(),
            "selection already accepted"
        );
        let k = key(&p.request.workflow, &p.request.step);
        let mut winner = Value::Null;
        if action == "accepted" {
            ensure!(self.current_batch(run)?, "superseded attempt");
            if !p.request.step.is_empty() {
                let (_, dependencies) = self.selection(&catalog::load()?, &p.request)?;
                ensure!(
                    p.info["dependencies"] == json!(dependencies),
                    "step inputs changed"
                );
            }
            // A retry replaces a single slot of the initial assignment. Siblings
            // remain required, including any that have separate retry chains.
            let origin = self.origin(run)?;
            let initial = &self.attempts[origin];
            let selected = if initial.request.competing {
                if p.retry.is_some() {
                    ensure!(
                        v["worker"].is_null() || index(v)? == 1,
                        "invalid retry worker"
                    );
                    vec![
                        initial
                            .rows
                            .iter()
                            .position(|row| row["participant_id"] == p.rows[0]["participant_id"])
                            .context("unknown retry slot")?
                            + 1,
                    ]
                } else {
                    vec![index(v)?]
                }
            } else {
                (1..=initial.rows.len()).collect()
            };
            for mut n in selected {
                let mut current = origin;
                while let Some((id, _)) = self.attempts.iter().find(|(_, next)| {
                    next.retry
                        .as_ref()
                        .is_some_and(|(r, i)| r == current && *i == n)
                }) {
                    current = id;
                    n = 1;
                }
                let latest = db.status(None, current)?;
                ensure!(
                    latest["finished"] == true
                        && latest["workers"]
                            .get(n - 1)
                            .is_some_and(|w| w["state"] == "completed"),
                    "incomplete worker"
                );
                ensure!(
                    latest["decision"].is_null() || latest["decision"] == "accepted",
                    "attempt already rejected"
                );
                if initial.request.phase == "implement" && !initial.request.lead {
                    ws::verify(&initial.scope, &result(&latest, n)?["postimage"])?
                }
                if initial.request.competing {
                    let worker = &latest["workers"][n - 1];
                    winner = json!({"run_id":current, "worker":n, "participant_id":worker["participant_id"],
                        "attempt_id":worker["attempt_id"]});
                }
            }
        }
        if let Some(report) = v.get("report") {
            ensure!(
                p.request.lead
                    && action == "accepted"
                    && status["decision"].is_null()
                    && report
                        .as_str()
                        .is_some_and(|s| !s.trim().is_empty() && s.len() <= 2 * 1024 * 1024),
                "only an accepted lead step can supply a report"
            );
            save(
                &job(run, 1)?.join("result.json"),
                json!({"lead":true,"report":report,"attempt_id":p.rows[0]["attempt_id"]}),
            )?;
        }
        db.decide(run, self.origin(run)?, action, &winner)?;
        if action == "accepted" {
            self.accepted.insert(k, run.into());
        }
        Ok(json!({"decision":action,"run_id":run,"winner":winner}))
    }
}
use std::collections::BTreeSet;
fn revision(c: &Catalog, cmd: &str, q: &Request) -> Result<String> {
    if let Some(r) = c.routes.get(cmd) {
        return Ok(digest(r));
    }
    let e = c.workflows.get(&q.workflow).context("workflow removed")?;
    let step = e
        .graph
        .nodes
        .iter()
        .find(|n| n.id == q.step)
        .context("node removed")?;
    Ok(digest((
        flow::entry(c, cmd)?.1,
        e,
        step.routes
            .iter()
            .map(|k| c.routes.get(k))
            .collect::<Vec<_>>(),
    )))
}
