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
pub mod access;
mod recipient;
#[cfg(test)]
mod recipient_tests;
mod worker;
mod workflow;
pub use recipient::FolderRecipients;
pub use worker::supervise;
use workflow::WorkflowCall;

/// Recheck deferred updates while the panel or MCP stays open. Never fall
/// back to synchronizing an old image after its launcher has been replaced.
pub fn sync_on_launch() {
    let Ok(install) = Installation::current() else {
        return;
    };
    let attempt = move || -> Result<bool> {
        if Installation::identity(&install.launcher)? != install.generation
            || !catalog::needs_sync(&install.generation)?
        {
            return Ok(true);
        }
        let Some(_idle) = ar_storage::idle_guard()? else {
            return Ok(false);
        };
        catalog::sync_after_update(&install.generation)?;
        Ok(true)
    };
    if matches!(attempt(), Ok(true)) {
        return;
    }
    tokio::spawn(async move {
        let mut warned = false;
        loop {
            tokio::time::sleep(Duration::from_secs(2)).await;
            match attempt() {
                Ok(true) => break,
                Err(e) if !warned => {
                    eprintln!("Engine sync deferred: {e}");
                    warned = true;
                }
                _ => {}
            }
        }
    });
}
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
fn usable_material(content: &str) -> bool {
    !content.is_empty() && content.len() <= 16 * 1024 * 1024
}
#[derive(Clone, Debug, Serialize, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Request {
    pub invocation_id: String,
    pub phase: String,
    pub workflow: String,
    pub workflow_call_id: String,
    pub workflow_reason: String,
    pub step: String,
    pub assignments: Vec<Assignment>,
    pub lead: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub skip_reason: Option<String>,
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
    #[serde(default, skip_serializing_if = "Option::is_none")]
    permit: Option<access::Permit>,
    // Keep source restrictions on reports and patches, including those
    // forwarded through a local lead step within this invocation.
    #[serde(default, skip_serializing_if = "BTreeSet::is_empty")]
    recipient_scopes: BTreeSet<String>,
    materials: Vec<Value>,
    revision: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    step_stamp: Option<String>,
    timeout: u32,
    retry: Option<(String, usize)>,
}
#[derive(Serialize, Deserialize)]
struct FolderScope {
    root: Value,
    patch: bool,
    recipients: Option<FolderRecipients>,
}

#[derive(Serialize, Deserialize)]
pub struct Invocation {
    pub id: InvocationId,
    pub command: String,
    // Workflow commands have a persistent identity independent of their public name.
    command_key: Option<String>,
    pub goal: String,
    pub model: String,
    pub preview_only: bool,
    local_only: bool,
    pub sequence: Vec<String>,
    allowed: Map<String>,
    workflow_calls: Vec<WorkflowCall>,
    // The pinned worktree selects the task. Only the original folder and
    // separately approved scopes confer access.
    invocation_folder: Option<Value>,
    location: access::Location,
    scopes: Map<FolderScope>,
    // Step -> original run of its current batch, even before a decision.
    current: Map<String>,
    accepted: Map<String>,
    attempts: Map<Plan>,
    previews: Map<Plan>,
    // Same lifetime signal as a supervisor. Losing the MCP connection
    // releases the locks even if the lead never sent a decision.
    #[serde(skip)]
    lead_locks: Map<fs::File>,
    takeovers: Vec<String>,
    spent: u32,
}
// Transferred only to a compatible replacement on the same live transport,
// over an anonymous socket, after idle_guard has accounted for lead locks.
#[derive(Serialize, Deserialize)]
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

#[cfg(target_os = "macos")]
fn case_sensitive(workspace: &str) -> bool {
    let Ok(path) = std::ffi::CString::new(workspace) else {
        return false;
    };
    // Query the checkout, since a proposed output file may not exist yet.
    // Treat unknown volumes conservatively. SAFETY: path is a live C string.
    unsafe { libc::pathconf(path.as_ptr(), libc::_PC_CASE_SENSITIVE) == 1 }
}

#[cfg(not(target_os = "macos"))]
fn case_sensitive(_workspace: &str) -> bool {
    true
}

fn effective(
    p: &Participant,
    t: &Integration,
    a: &Assignment,
    phase: &str,
    lead: &str,
) -> Result<(Value, String)> {
    resolve_choices(t, choices(p, a, phase, lead)?)
}

fn resolve_choices(t: &Integration, (model, level): (&str, &str)) -> Result<(Value, String)> {
    let (mut dest, binding) = providers::resolve_access(t, model, level)?;
    dest["model"] = json!(model);
    dest["effort"] = json!(level);
    Ok((dest, binding))
}
fn allows_phase(p: &Participant, phase: &str) -> bool {
    p.phases.is_empty() || p.phases.iter().any(|allowed| allowed == phase)
}

fn eligible_for(p: &Participant, phase: &str, lead: &str) -> bool {
    allows_phase(p, phase)
        && p.model
            .as_ref()
            .is_none_or(|model| model_key(model) != model_key(lead))
}

fn fixed_effort<'a>(p: &'a Participant, phase: &str) -> Option<&'a String> {
    p.phase_effort.get(phase).or(p.effort.as_ref())
}

fn choices<'a>(
    p: &'a Participant,
    a: &'a Assignment,
    phase: &str,
    lead: &str,
) -> Result<(&'a str, &'a str)> {
    ensure!(allows_phase(p, phase), "phase unavailable");
    let fixed = fixed_effort(p, phase);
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
    pub fn open(&mut self, c: &Catalog, v: &Value, root: Option<Value>) -> Result<Value> {
        let cmd = field(v, "command_id")?;
        let goal = field(v, "goal")?;
        let model = self
            .model
            .as_deref()
            .or(v["lead_model"].as_str())
            .unwrap_or_default();
        let mut sequence = vec![];
        let mut allowed = Map::new();
        let command_key = if let Some(r) = c.routes.get(cmd) {
            ensure!(r.enabled, "disabled route");
            None
        } else {
            let (k, e) = flow::entry(c, cmd)?;
            ensure!(e.variants.is_empty(), "select variant in editor");
            flow::check(c, &e.graph)?;
            if e.graph.kind == "workflow" {
                sequence.push(k.to_string());
            } else {
                for id in &e.graph.workflows {
                    allowed.insert(id.clone(), c.workflows[id].key.clone());
                }
            }
            Some(e.key.clone())
        };
        let project_path = if v.get("project_path").is_some() {
            ensure!(cmd == "work", "project_path is only available for $work");
            Some(field(v, "project_path")?)
        } else {
            None
        };
        let id = InvocationId::default();
        let inv = Invocation {
            id: id.clone(),
            command: cmd.into(),
            command_key,
            goal: goal.into(),
            model: model.into(),
            preview_only: v["preview_only"] == true,
            local_only: v["local_only"] == true,
            sequence,
            allowed,
            workflow_calls: vec![],
            location: access::Location::select(root.as_ref(), project_path)?,
            invocation_folder: root,
            scopes: Map::new(),
            current: Map::new(),
            accepted: Map::new(),
            attempts: Map::new(),
            previews: Map::new(),
            lead_locks: Map::new(),
            takeovers: vec![],
            spent: 0,
        };
        let out = inv.view(c, None)?;
        self.invocations.insert(id.0, inv);
        Ok(out)
    }
    pub fn invocation(&mut self, v: &Value) -> Result<&mut Invocation> {
        self.invocations
            .get_mut(field(v, "invocation_id")?)
            .context("unknown invocation")
    }
    pub fn call(&mut self, name: &str, v: Value) -> Result<Value> {
        // Local catalog queries must not initialize history or reconcile jobs.
        match name {
            "routes_list" | "routes_capabilities" => {
                let c = catalog::load()?;
                return Ok(
                    json!({"version":2,"commands":flow::list(&c),"history":"connection","client":self.host,"explicit":true}),
                );
            }
            "routes_diagnose" => {
                let c = catalog::load()?;
                return Ok(providers::models(
                    c.targets
                        .get(field(&v, "integration")?)
                        .context("unknown integration")?,
                ));
            }
            "routes_check_plan" => {
                flow::check(
                    &catalog::load()?,
                    &serde_json::from_value(v["graph"].clone())?,
                )?;
                return Ok(json!({"valid":true}));
            }
            _ => {}
        }
        let _start = matches!(name, "routes_start" | "routes_start_lead" | "routes_retry")
            .then(ar_storage::start_guard)
            .transpose()?;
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
                    let result = db.cancel(
                        who,
                        run,
                        if !v["worker"].is_null() {
                            Some(index(&v)?)
                        } else {
                            None
                        },
                    )?;
                    if result["cancelled"] == 1 && status["workers"][0]["lead"] == true {
                        self.invocation(&status)?.lead_locks.remove(run);
                    }
                    return Ok(result);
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
                    let plan =
                        inv.plan(&catalog::load()?, req, &host, Some((run.into(), n)), false)?;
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
            "routes_workflow" => {
                let inv = self.invocation(&v)?;
                inv.location.recheck()?;
                inv.workflow(&c, &v)
            }
            "routes_preview" => {
                let inv = self.invocation(&v)?;
                let plan = inv.plan(&c, serde_json::from_value(v)?, &host, None, false)?;
                Ok(inv.cache(plan))
            }
            "routes_start" | "routes_start_lead" | "routes_retry" => {
                let req = field(&v, "request_id")?;
                let ticket = field(&v, "preview_id")?;
                let fp = digest((name, &v));
                if let Some(run) = db.receipt(&owner, req, &fp)? {
                    return db.status(who, &run);
                }
                // A desktop cancellation can close a lead step independently
                // of MCP. Release its file descriptor before starting more work.
                for invocation in self.invocations.values_mut() {
                    invocation.lead_locks.retain(|run, _| {
                        !matches!(db.state(run, 1), Ok(state) if !ar_storage::active(&state))
                    });
                }
                let inv = self.invocation(&v)?;
                ensure!(!inv.preview_only, "preview-only");
                let local_start = name == "routes_start_lead";
                ensure!(
                    !inv.local_only || local_start,
                    "local_only requires routes_start_lead"
                );
                let cached = inv.previews.get(ticket).context("unknown preview")?.clone();
                if let Some(labels) = v.get("recipient_labels") {
                    ensure!(
                        labels == &cached.info["recipient_labels"],
                        "recipient_labels must match the preview in order"
                    );
                }
                ensure!(
                    (name == "routes_retry") == cached.retry.is_some(),
                    "invalid operation"
                );
                // Reject a worker ticket before replanning can probe any account.
                // plan also checks the current node before considering a takeover.
                if local_start {
                    ensure!(
                        cached.info["local_lead"] == true,
                        "expected a local lead preview"
                    );
                }
                let mut p = inv.plan(
                    &c,
                    cached.request.clone(),
                    &host,
                    cached.retry.clone(),
                    local_start,
                )?;
                ensure!(
                    digest(&p) == digest(&cached),
                    "stale preview, preview again"
                );
                if !p.request.assignments.is_empty() {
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
                p.info["invocation_index"] = json!(inv.attempts.len() + 1);
                p.info["batch_id"] = match &p.retry {
                    Some((parent, _)) => json!(inv.origin(parent)?),
                    None => json!(run),
                };
                // Preserve topology and layout without copying workflow
                // instructions, participant details or path grants.
                if !p.request.workflow.is_empty() {
                    let entry = &c.workflows[&p.request.workflow];
                    let nodes: Vec<_> = entry
                        .graph
                        .nodes
                        .iter()
                        .map(|n| json!({"id":n.id,"phase":n.phase,"requires":n.requires}))
                        .collect();
                    let layout: Map<_> = entry
                        .graph
                        .nodes
                        .iter()
                        .filter_map(|n| entry.layout.get(&n.id).map(|pos| (n.id.clone(), pos)))
                        .collect();
                    p.info["workflow_graph"] = json!({"graph":{"nodes":nodes},"layout":layout});
                }
                for w in &mut p.rows {
                    w["attempt_id"] = json!(AttemptId::default())
                }
                let dir = folder(&run)?;
                let guard = if p.request.lead {
                    Some(lock(&dir.join("running"))?)
                } else {
                    if !p.request.assignments.is_empty() {
                        save(&dir.join("plan.json"), &p)?;
                    }
                    None
                };
                db.register(&owner, req, &fp, &p.info, &p.rows)?;
                if let Some(guard) = guard {
                    inv.lead_locks.insert(run.clone(), guard);
                    let used = inv.approval_key(&c, &p.request);
                    inv.takeovers.retain(|k| k != &used);
                }
                inv.spent += p.request.assignments.len() as u32;
                inv.previews.remove(ticket);
                if !p.request.step.is_empty() && p.retry.is_none() {
                    inv.invalidate(&p.request);
                    inv.current
                        .insert(p.request.key(&p.request.step), run.clone());
                }
                inv.attempts.insert(run.clone(), p.clone());
                if !p.request.assignments.is_empty() {
                    // While an update is waiting for idle, Linux current_exe()
                    // can point to "… (deleted)". Launch the running image
                    // directly so the supervisor still understands this plan.
                    #[cfg(target_os = "linux")]
                    let image = "/proc/self/exe";
                    #[cfg(not(target_os = "linux"))]
                    let image = std::env::current_exe()?;
                    let child = Command::new(image)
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
    // Check before resolving a requested folder, probing replacements or
    // asking the host for approval. A local session can never gain a grant.
    pub fn check_authorization(&self) -> Result<()> {
        ensure!(
            !self.local_only,
            "local_only disables additional folders and takeover. Leave blocked team steps unresolved"
        );
        self.location.recheck()
    }

    fn participants(&self, c: &Catalog, step: Option<&Step>) -> Result<Value> {
        if self.local_only {
            return Ok(json!([]));
        }
        let team = flow::team(c, step.is_none().then_some(self.command.as_str()), step)?;
        Ok(json!(listing(c, team, &self.model)))
    }

    fn needs_scope(&self) -> bool {
        // A nested checkout can include files filtered out of its parent.
        self.invocation_folder.as_ref() != Some(self.location.workspace())
    }

    fn view(&self, c: &Catalog, selected_call: Option<&str>) -> Result<Value> {
        let workspace = self.location.workspace();
        let mut out = json!({"invocation_id":self.id,"command_id":self.command,"lead_model":self.model,"preview_only":self.preview_only,"sequence":self.sequence,"workspace":workspace["path"],"accepted":self.accepted,"calls_used":self.spent});
        if self.location.pinned() {
            out["invocation_folder"] = json!(self.invocation_folder.as_ref().map(|r| &r["path"]));
            out["project_scope_required"] = json!(self.needs_scope());
        }
        let skipped: Map<_> = self
            .current
            .iter()
            .filter_map(|(id, run)| {
                self.attempts[run]
                    .request
                    .skip_reason
                    .as_ref()
                    .map(|_| (id.clone(), run))
            })
            .collect();
        out["skipped"] = json!(skipped);
        if self.local_only {
            out["local_only"] = json!(true);
            out["dispatch_first"] = json!([]);
            out["execution_policy"] = json!(
                "Local only. Use routes_start_lead for explicit lead=true workflow steps in the selected workspace. Do not call routes_authorize or preview workers. Report unavailable team steps and leave them unresolved. Close each started lead step with routes_decide."
            );
        } else {
            self.describe_project(c, &mut out);
        }
        if self.command_key.is_none() {
            out["kind"] = json!("route");
            out["participants"] = self.participants(c, None)?;
        } else {
            let e = self.workflow_entry(c)?;
            if !self.local_only && flow::team_policy(c, flow::entry(c, &self.command)?.0).is_some()
            {
                out["execution_policy"] = json!(
                    "Apply user and host restrictions before dispatch_first, account checks or access requests. Never request routes_authorize to resolve a denial or an excluded account. Leave blocked steps unresolved. Before your own detailed analysis, preview permitted team steps in dispatch_first. Check scope, recipient, permissions and budget, then start approved workers immediately unless preview_only. Use routes_start_lead for local_lead previews. Check dispatch_first in every routes_decide reply. Work in parallel. The returned lead and skippable flags override older workflow descriptions. A last-resort takeover requires one-time approval. A skip needs a reason and supplies no result. Close every in-chat step with routes_decide."
                );
                out["dispatch_first"] = json!(self.dispatch_first(c, &e.graph, selected_call)?);
            }
            out["kind"] = json!(e.graph.kind);
            out["workflows"] = json!(e.graph.workflows.iter()
                .filter(|k| self.allowed.get(*k) == Some(&c.workflows[*k].key))
                .map(|k| json!({"id":k,"name":c.workflows[k].name,"description":c.workflows[k].graph.description}))
                .collect::<Vec<_>>());
            if e.graph.kind == "multi" {
                out["workflow_calls"] = self.call_history();
            }
            for k in self
                .sequence
                .iter()
                .chain(self.workflow_calls.iter().map(|call| &call.workflow))
            {
                if out["graphs"].get(k).is_some() {
                    continue;
                }
                if e.graph.kind == "multi" && self.check_allowed(c, &e.graph, k).is_err() {
                    // Keep the historical runs visible without exposing a
                    // removed or replaced graph to the lead.
                    continue;
                }
                let graph = &c.workflows.get(k).context("workflow removed")?.graph;
                let mut value = json!(graph);
                for (i, node) in graph.nodes.iter().enumerate() {
                    let execution = flow::execution(c, k, node);
                    value["nodes"][i]["lead"] = json!(execution.lead);
                    value["nodes"][i]["skippable"] = json!(!self.local_only && execution.skippable);
                    value["nodes"][i]["available"] = self.participants(c, Some(node))?;
                }
                out["graphs"][k] = value;
            }
        }
        Ok(out)
    }

    fn describe_project(&self, c: &Catalog, out: &mut Value) {
        match access::project(c, &self.command, &self.location) {
            Ok(Some(project)) => {
                out["project_access"] = project.view(c);
                out["project_access_policy"] = json!(
                    "Saved by the user in Agent Routes. Use the first matching rule per recipient in listed order. Team covers current participants, integration covers the listed accounts, model covers just that model and account. For permitted material, use the listed scope_id in routes_preview with paths relative to its project root. No additional Agent Routes folder prompt is needed. Preview verifies the current account. Respect host policy and any earlier denial."
                );
            }
            Ok(None) => {}
            Err(_) => {
                out["project_access_warning"] = json!(
                    "Saved project permissions unavailable. Check Project access in Settings."
                );
            }
        }
    }
    pub fn authorize(
        &mut self,
        root: Value,
        patch: bool,
        recipients: Option<FolderRecipients>,
    ) -> Value {
        let k = uid();
        let mut result = json!({"scope_id":k,"patch":patch});
        if let Some(selected) = &recipients {
            result["recipient_labels"] = json!(selected.labels());
        }
        self.scopes.insert(
            k,
            FolderScope {
                root,
                patch,
                recipients,
            },
        );
        result
    }
    fn cache(&mut self, p: Plan) -> Value {
        let ticket = uid();
        let mut out = p.info.clone();
        out["preview_id"] = json!(ticket);
        // The journal uses a job row for an in-chat lead. A preview lists
        // only actual recipients so a local step cannot look like a dispatch.
        out["lead"] = json!(p.request.lead);
        out["workers"] = if p.request.lead {
            json!([])
        } else {
            json!(p.rows)
        };
        out["sends_to_provider"] = json!(!p.request.assignments.is_empty());
        out["start_tool"] = if self.preview_only {
            Value::Null
        } else if p.info["local_lead"] == true {
            json!("routes_start_lead")
        } else if p.retry.is_some() {
            json!("routes_retry")
        } else {
            json!("routes_start")
        };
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
        let q = &self.attempts[origin].request;
        Ok(q.step.is_empty()
            || self
                .current
                .get(&q.key(&q.step))
                .is_some_and(|id| id == origin))
    }

    // Include undecided batches: an accepted comparison can already refer to
    // competing patches whose winner has not yet been selected. A retry of a
    // failed slot leaves the rest of that same batch and its inputs current.
    fn invalidate(&mut self, q: &Request) {
        let mut stale = vec![q.key(&q.step)];
        while let Some(k) = stale.pop() {
            self.accepted.remove(&k);
            self.current.remove(&k);
            stale.extend(self.current.iter().filter_map(|(id, run)| {
                self.attempts[run].info["dependencies"]
                    .get(&k)
                    .map(|_| id.clone())
            }));
        }
    }

    // A skip unlocks a join but never supplies a report, patch or acceptance.
    fn resolved(&self, id: &str) -> Option<&String> {
        self.accepted.get(id).or_else(|| {
            self.current
                .get(id)
                .filter(|run| self.attempts[*run].request.skip_reason.is_some())
        })
    }

    fn selection<'a>(
        &self,
        c: &'a Catalog,
        q: &Request,
        authorizing: bool,
    ) -> Result<(Option<&'a Step>, Map<String>)> {
        let mut deps = Map::new();
        if self.command_key.is_none() {
            ensure!(
                c.routes.get(&self.command).is_some_and(|r| r.enabled)
                    && q.step.is_empty()
                    && q.workflow.is_empty()
                    && q.workflow_call_id.is_empty(),
                "route unavailable or unexpected step"
            );
            return Ok((None, deps));
        }
        let e = self.workflow_entry(c)?;
        let predecessors = if q.workflow_call_id.is_empty() {
            let pos = self
                .sequence
                .iter()
                .position(|k| k == &q.workflow)
                .context("select a listed workflow")?;
            if e.graph.kind == "multi" {
                self.check_allowed(c, &e.graph, &q.workflow)?;
            }
            &self.sequence[..pos]
        } else {
            self.check_allowed(c, &e.graph, &q.workflow)?;
            ensure!(
                self.workflow_call(&q.workflow_call_id)?.workflow == q.workflow,
                "wrong workflow call"
            );
            &[][..]
        };
        for prev in predecessors {
            self.check_allowed(c, &e.graph, prev)?;
            for n in &c.workflows[prev].graph.nodes {
                let id = key(prev, &n.id);
                if let Some(run) = self.resolved(&id) {
                    deps.insert(id, run.clone());
                } else {
                    // Legacy sequences may omit optional nodes. A local session
                    // must not use that exception to pass blocked team work.
                    ensure!(
                        n.legacy_optional && (!self.local_only || flow::execution(c, prev, n).lead),
                        "previous workflow incomplete"
                    );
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
            let id = q.key(d);
            // Ask before the lead compares alternatives by hand. This is
            // permission only: a normal lead preview still needs a winner.
            if authorizing
                && n.reviews.as_ref() == Some(d)
                && let Some(origin) = self.current.get(&id)
                && self.attempts[origin].request.competing
            {
                let db = Db::open()?;
                for (run, _) in self
                    .attempts
                    .iter()
                    .filter(|(_, p)| p.info["batch_id"] == *origin)
                {
                    ensure!(
                        db.status(None, run)?["finished"] == true,
                        "alternatives still running"
                    );
                }
                deps.insert(id, origin.clone());
                continue;
            }
            // A comparison reviews the isolated alternatives before one of
            // them is integrated. It never unlocks unrelated dependencies.
            if q.compare
                && let Some(input) = q.inputs.first()
            {
                let origin = self.origin(&input.run_id)?;
                let previous = &self.attempts[origin].request;
                if previous.workflow == q.workflow
                    && previous.workflow_call_id == q.workflow_call_id
                    && previous.step == *d
                    && previous.competing
                {
                    ensure!(self.current_batch(origin)?, "superseded alternatives");
                    deps.insert(id, origin.to_owned());
                    continue;
                }
            }
            deps.insert(
                id.clone(),
                self.resolved(&id)
                    .context("dependencies incomplete")?
                    .clone(),
            );
        }
        self.material_dependencies(c, &e.graph, q, &mut deps)?;
        self.check_step_dependencies(c, &e.graph, q, &deps)?;
        Ok((Some(n), deps))
    }
    fn approval_key(&self, c: &Catalog, q: &Request) -> String {
        // Bind consent to prerequisite batches, including the original batch
        // when a retry becomes the selected comparison winner.
        let prerequisites: Vec<_> = c
            .workflows
            .get(&q.workflow)
            .and_then(|e| e.graph.nodes.iter().find(|n| n.id == q.step))
            .into_iter()
            .flat_map(|node| &node.requires)
            .map(|id| self.current.get(&q.key(id)))
            .collect();
        digest((
            &self.sequence,
            &q.phase,
            &q.workflow,
            &q.workflow_call_id,
            &q.step,
            prerequisites,
            self.attempts
                .values()
                .filter(|p| p.request.same_step(q))
                .count(),
            c,
        ))
    }
    fn workflow_calls_used(&self, workflow: &str) -> usize {
        self.attempts
            .values()
            .filter(|p| p.request.workflow == workflow)
            .map(|p| p.request.assignments.len())
            .sum()
    }
    fn route_calls_used(&self, route: &str) -> usize {
        self.attempts
            .values()
            .flat_map(|p| &p.rows)
            .filter(|row| row["route"] == route)
            .count()
    }

    fn candidate(&self, c: &Catalog, p: &Participant, route: Option<&str>, phase: &str) -> bool {
        eligible_for(p, phase, &self.model)
            && route.is_none_or(|k| {
                c.routes[k]
                    .calls
                    .is_none_or(|limit| self.route_calls_used(k) < limit as usize)
            })
    }

    // Local discovery may still succeed after a provider failed to produce a
    // result. Only the latest attempt per participant, account and model in
    // this pass counts. A successful retry or changed prerequisite resets it.
    fn failed_recipients(
        &self,
        q: &Request,
        dependencies: &Map<String>,
    ) -> Result<BTreeSet<String>> {
        let mut failed = BTreeSet::new();
        if q.step.is_empty() {
            return Ok(failed);
        }
        let mut attempts: Vec<_> = self
            .attempts
            .iter()
            .filter(|(_, plan)| {
                plan.request.same_step(q)
                    && plan.request.phase == q.phase
                    && dependencies
                        .iter()
                        .all(|(k, run)| plan.info["dependencies"][k] == *run)
            })
            .collect();
        attempts.sort_unstable_by_key(|(_, plan)| plan.info["invocation_index"].as_u64());
        let db = Db::open()?;
        for (run, plan) in attempts {
            let status = db.status(None, run)?;
            ensure!(status["finished"] == true, "step already in progress");
            if plan.request.lead {
                continue;
            }
            for worker in status["workers"].as_array().into_iter().flatten() {
                let key = digest((
                    &worker["participant_id"],
                    &worker["recipient"]["identity"],
                    &worker["recipient"]["model"],
                ));
                if matches!(worker["state"].as_str(), Some("failed" | "interrupted")) {
                    failed.insert(key);
                } else {
                    failed.remove(&key);
                }
            }
        }
        Ok(failed)
    }

    fn batch_authors(&self, origin: &str) -> BTreeSet<String> {
        self.attempts[origin]
            .rows
            .iter()
            .map(|row| model_key(row["recipient"]["model"].as_str().unwrap_or_default()))
            .collect()
    }

    pub fn takeover_stamp(&self, c: &Catalog, q: &Request) -> Result<String> {
        self.check_authorization()?;
        let (node, dependencies) = self.selection(c, q, true)?;
        ensure!(
            phase(&q.phase) && !self.preview_only && !model_key(&self.model).is_empty(),
            "lead identity required"
        );
        let failed = self.failed_recipients(q, &dependencies)?;
        let authors: BTreeSet<_> = node
            .and_then(|n| n.reviews.as_ref())
            .and_then(|id| self.current.get(&q.key(id)))
            .filter(|run| self.attempts[*run].request.competing)
            .map(|run| self.batch_authors(run))
            .unwrap_or_default();
        // A locally discoverable model is no replacement if this invocation
        // has no calls left. The user must still approve the takeover.
        if node.is_some()
            && (self
                .workflow_entry(c)?
                .graph
                .calls
                .is_some_and(|n| self.spent >= n)
                || c.workflows[&q.workflow]
                    .graph
                    .calls
                    .is_some_and(|n| self.workflow_calls_used(&q.workflow) >= n as usize))
        {
            return Ok(self.approval_key(c, q));
        }
        let rows = flow::team(c, node.is_none().then_some(self.command.as_str()), node)?;
        for (p, route) in rows {
            if !self.candidate(c, p, route, &q.phase) {
                continue;
            }
            let Some(t) = c.targets.get(&p.integration) else {
                continue;
            };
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
                if authors.contains(&model_key(model)) {
                    continue;
                }
                for effort in opts["levels"].as_array().into_iter().flatten() {
                    let choice = Assignment {
                        model: Some(model.to_owned()),
                        effort: effort.as_str().map(String::from),
                        ..Default::default()
                    };
                    if let Ok((recipient, _)) = effective(p, t, &choice, &q.phase, &self.model)
                        && !failed.contains(&digest((&p.id, &recipient["identity"], model)))
                    {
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
        local_start: bool,
    ) -> Result<Plan> {
        let skipping = q.skip_reason.is_some();
        ensure!(
            phase(&q.phase) && q.parallelism != Some(0),
            "invalid phase or parallelism"
        );
        let (step, dependencies) = self.selection(c, &q, false)?;
        let current_stamp = step.map(|s| workflow::step_stamp(c, &q.workflow, s, &self.model));
        let execution = step.map(|s| flow::execution(c, &q.workflow, s));
        let local_lead = q.lead
            && execution.as_ref().is_some_and(|e| e.lead)
            && q.assignments.is_empty()
            && retry.is_none()
            && !skipping
            && q.files.iter().all(|p| relative(p))
            && matches!(q.scope_id.as_str(), "" | "here");
        ensure!(
            !(self.local_only || local_start) || local_lead,
            "local_only and routes_start_lead allow only explicit lead steps in the selected workspace. Leave blocked team steps unresolved"
        );
        if let Some(reason) = &q.skip_reason {
            ensure!(
                !self.current.contains_key(&q.key(&q.step))
                    && !self.attempts.values().any(
                        |plan| plan.request.same_step(&q) && plan.request.skip_reason.is_none()
                    ),
                "cannot skip work already started in this pass"
            );
            ensure!(
                execution.as_ref().is_some_and(|e| e.skippable)
                    && !reason.trim().is_empty()
                    && reason.chars().count() <= 512,
                "only skippable steps accept a nonempty skip_reason of up to 512 characters"
            );
            ensure!(
                !q.lead
                    && q.assignments.is_empty()
                    && q.inputs.is_empty()
                    && q.files.is_empty()
                    && !q.diff
                    && !q.full_snapshot
                    && matches!(q.scope_id.as_str(), "" | "here")
                    && matches!(q.base.as_str(), "" | "HEAD")
                    && !q.competing
                    && !q.compare
                    && q.parallelism.is_none(),
                "a skip cannot assign work or select material"
            );
        } else {
            ensure!(
                q.lead == q.assignments.is_empty(),
                "choose the lead or participants"
            );
        }
        ensure!(
            q.workflow_reason.is_empty()
                || (!q.workflow_call_id.is_empty()
                    && !q.workflow_reason.trim().is_empty()
                    && q.workflow_reason.chars().count() <= 512),
            "provide a short reason for a dynamic workflow step"
        );
        ensure!(
            !q.lead || (!q.compare && !q.competing),
            "a comparison needs an eligible delegate"
        );
        if let Some((parent, idx)) = &retry {
            let parent_plan = &self.attempts[parent];
            ensure!(
                self.current_batch(parent)?
                    && Db::open()?.status(None, parent)?["accepted_run"].is_null()
                    && parent_plan.info["dependencies"] == json!(dependencies)
                    && parent_plan.step_stamp.as_deref() == current_stamp.as_deref(),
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
                if previous.request.same_step(&q) {
                    ensure!(
                        Db::open()?.status(None, id)?["finished"] == true,
                        "step already in progress"
                    )
                }
            }
        }
        self.location.recheck()?;
        if q.lead && !execution.is_some_and(|e| e.lead) {
            ensure!(
                self.takeovers.contains(&self.approval_key(c, &q)),
                "delegation required. Use only permitted assignments. If access or account checks are excluded, leave this step unresolved"
            );
            // A replacement may have become available since the approval.
            self.takeover_stamp(c, &q)?;
        }
        if q.scope_id.is_empty() {
            q.scope_id = "here".into()
        }
        let project = if q.scope_id.starts_with("project-") {
            Some(
                access::project(c, &self.command, &self.location)?
                    .context("unapproved project scope")?
                    .selected(&q)?,
            )
        } else {
            None
        };
        let mut permit = project
            .as_ref()
            .map(|_| access::Permit::new(&self.location, &q));
        let folder = self.scopes.get(&q.scope_id);
        let root = if let Some(scope) = &project {
            &scope.root
        } else if q.scope_id == "here" {
            self.location.workspace()
        } else {
            let folder = folder.context("unapproved folder")?;
            ensure!(
                q.phase != "implement" || folder.patch,
                "folder is read-only"
            );
            &folder.root
        };
        if q.base.is_empty() {
            q.base = "HEAD".into()
        }
        let independent = q.phase == "review" && step.is_none_or(|n| n.independent);
        if let Some(n) = step
            && !skipping
        {
            // Never silently widen a partial selection. A workflow can require
            // this scope, but the caller must explicitly preview both inputs.
            if n.project_with_diff && !q.lead {
                ensure!(
                    q.full_snapshot && q.diff && q.files.is_empty(),
                    "this step requires full_snapshot=true and diff=true without files"
                );
            }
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
        // Check the effective selection, including any implicit node reads.
        // Neither recording a lead nor a text-only investigation reads files.
        if q.scope_id == "here" && !q.assignments.is_empty() && self.needs_scope() {
            ensure!(
                q.phase != "implement"
                    && q.files.is_empty()
                    && !q.diff
                    && !q.full_snapshot
                    && q.inputs.is_empty()
                    && q.assignments.iter().all(|a| a.paths.is_empty()),
                "target project differs from the invocation folder. Use a matching project_access scope_id or an approved folder scope"
            );
        }
        ensure!(
            !q.competing || q.assignments.len() > 1 && q.phase == "implement",
            "invalid competing request"
        );
        let mut materials = vec![];
        let mut excluded = vec![];
        let mut alternatives = BTreeSet::new();
        let mut recipient_scopes = BTreeSet::new();
        if folder.is_some_and(|s| s.recipients.is_some()) {
            recipient_scopes.insert(q.scope_id.clone());
        }
        for input in &q.inputs {
            let prior = self
                .attempts
                .get(&input.run_id)
                .context("input outside invocation")?;
            recipient_scopes.extend(prior.recipient_scopes.iter().cloned());
            if let Some(source) = &prior.permit {
                if q.lead && permit.is_none() {
                    permit = Some(source.clone());
                }
                permit
                    .as_mut()
                    .context("project inputs require the same project scope")?
                    .inherit(source, input.source == "patch")?;
            }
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
                .filter(|s| usable_material(s))
                .context("missing or oversized input")?;
            materials.push(json!({"source":input,"content":content}));
        }
        ensure!(
            !q.compare || materials.len() >= 2,
            "choose multiple alternatives"
        );
        let team = flow::team(c, step.is_none().then_some(self.command.as_str()), step)?;
        let mut rows = vec![];
        let mut permissions = vec![];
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
            let used = self.workflow_calls_used(&q.workflow);
            ensure!(
                used + q.assignments.len() <= limit as usize,
                "workflow call limit"
            );
        }
        let mut route_usage = Map::<usize>::new();
        let workspace = field(root, "path")?;
        let preserve_case = q.phase != "implement" || case_sensitive(workspace);
        struct Preflight<'a> {
            assignment: &'a Assignment,
            selection: (&'a str, &'a str),
            participant: &'a Participant,
            route: Option<&'a str>,
            target: &'a Integration,
            approvals: Vec<&'a recipient::Recipient>,
            full_snapshot: bool,
            keys: Value,
            limits: Map<u32>,
            memberships: BTreeSet<String>,
        }
        // Preflight every assignment's choices, saved rule, inherited material
        // rights, path scope and limits before probing any client account.
        let mut preflight = Vec::with_capacity(q.assignments.len());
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
            let (model, effort) = choices(p, a, &q.phase, &self.model)?;
            let mut approvals = Vec::new();
            if !recipient_scopes.is_empty() {
                let selection = digest((p, t, model, effort));
                for id in &recipient_scopes {
                    let recipients = self
                        .scopes
                        .get(id)
                        .and_then(|s| s.recipients.as_ref())
                        .context("missing recipient permission")?;
                    approvals.push(recipients.approved(&selection)?);
                }
            }
            let full_snapshot = if let Some(project) = &project {
                project.preflight(
                    &p.integration,
                    t,
                    model,
                    permit.as_ref().context("missing permit")?,
                    q.phase == "implement",
                )?
            } else {
                true
            };
            ensure!(
                !excluded.contains(&model_key(model)),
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
            let mut memberships = BTreeSet::new();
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
                    let used = route_usage
                        .entry(k.to_string())
                        .or_insert_with(|| self.route_calls_used(k));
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
            let keys = ar_storage::write_keys(workspace, &a.paths, preserve_case);
            ensure!(
                q.competing
                    || !preflight
                        .iter()
                        .any(|prev: &Preflight<'_>| ar_storage::interferes(&keys, &prev.keys)),
                "overlapping patches need separate steps or competing mode"
            );
            preflight.push(Preflight {
                assignment: a,
                selection: (model, effort),
                participant: p,
                route: *r,
                target: t,
                approvals,
                full_snapshot,
                keys,
                limits,
                memberships,
            });
        }
        let snapshot = if q.assignments.is_empty() {
            Value::Null
        } else {
            ws::snapshot(root, &q.files, q.full_snapshot, q.diff, &q.base, None)?
        };
        if snapshot["diff_includes_all_files"] == true
            && let Some(permit) = &mut permit
        {
            ensure!(
                preflight.iter().all(|item| item.full_snapshot),
                "diff includes the entire project. Select files or use a nonempty Git baseline"
            );
            permit.full_snapshot = true;
        }
        for item in preflight {
            let a = item.assignment;
            let p = item.participant;
            let r = item.route;
            let t = item.target;
            let (recipient, binding) = resolve_choices(t, item.selection)?;
            for approved in item.approvals {
                approved.check(&binding)?;
            }
            let label = recipient::resolved(p, t, &recipient)?;
            if let Some(project) = &project {
                let mut permission = project.authorize(
                    &p.integration,
                    &recipient,
                    &binding,
                    permit.as_mut().context("missing permit")?,
                    q.phase == "implement",
                )?;
                permission["recipient_label"] = json!(label);
                permissions.push(permission);
            }
            let role = if p.specialization.is_empty() {
                a.specialization.as_deref().unwrap_or_default()
            } else {
                &p.specialization
            };
            rows.push(json!({"participant_id":p.id,"name":recipient::display(p,t),"integration":p.integration,"route":r,
                "recipient":recipient,"recipient_label":label,"account":access::short(&binding),
                "specialization":role,"paths":a.paths,"write_keys":item.keys,
                "competing":q.competing,"limits":item.limits,"memberships":item.memberships,"participant_revision":digest(p)}));
        }
        if q.lead {
            rows.push(json!({"lead":true,"name":host,"model":self.model}))
        }
        let attempt = self
            .attempts
            .values()
            .filter(|p| p.request.same_step(&q))
            .count()
            + 1;
        let mut info = json!({
            "version":2,"invocation_id":self.id,"command_id":self.command,"host":host,"lead_model":self.model,
            "title":self.goal.lines().next().unwrap_or("").chars().take(140).collect::<String>(),
            "workspace":root["path"],"scope_id":q.scope_id,"phase":q.phase,"workflow":q.workflow,
            "recipient_labels":rows.iter().filter_map(|row| row.get("recipient_label")).collect::<Vec<_>>(),
            "step":q.step,"sequence":self.sequence,"attempt":attempt,"retry":retry,"competing":q.competing,
            "independent":independent,"read_scope":{"files":q.files,"diff":q.diff,"full_snapshot":q.full_snapshot},
            "snapshot":snapshot,"dependencies":dependencies,"compare":q.compare,"inputs":q.inputs
        });
        if self.local_only {
            info["local_only"] = json!(true);
        }
        if local_lead {
            info["local_lead"] = json!(true);
        }
        if !permissions.is_empty() {
            info["project_access"] = json!(permissions);
        }
        if q.full_snapshot && snapshot["filtered"] == true {
            info["snapshot_notice"] = json!(
                "The filtered project snapshot includes all eligible files. They may still contain sensitive data."
            );
        }
        if !q.assignments.is_empty()
            && snapshot["files"] == 0
            && snapshot["diff_bytes"] == 0
            && materials.is_empty()
        {
            info["material_notice"] = json!(
                "Workers will receive only task text. If source inspection is required, obtain approved inputs first. Do not report this as an independent inspection of the code."
            );
        }
        if !q.workflow_call_id.is_empty() {
            let call = self.workflow_call(&q.workflow_call_id)?;
            info["workflow_call_id"] = json!(call.workflow_call_id);
            info["workflow_pass"] = json!(call.workflow_pass);
            info["workflow_reason"] = if q.workflow_reason.is_empty() {
                json!(call.workflow_reason)
            } else {
                json!(q.workflow_reason)
            };
        }
        if let Some(reason) = &q.skip_reason {
            info["skip_reason"] = json!(reason);
            info["read_scope"] = Value::Null;
        }
        if q.phase == "implement" && !q.assignments.is_empty() {
            info["write_predecessors"] = self.write_predecessors(&rows, &retry)?;
        }
        Ok(Plan {
            revision: revision(c, &self.command, &q)?,
            step_stamp: current_stamp,
            info,
            request: q,
            rows,
            scope: root.clone(),
            permit,
            recipient_scopes,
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
            status["decision"].is_null() && status["accepted_run"].is_null(),
            "selection already decided"
        );
        if p.request.lead {
            ensure!(
                status["workers"][0]["state"] == "running",
                "lead step is no longer running"
            );
        }
        let k = p.request.key(&p.request.step);
        let mut winner = Value::Null;
        if action == "accepted" {
            ensure!(self.current_batch(run)?, "superseded attempt");
            if !p.request.step.is_empty() {
                let c = catalog::load()?;
                let (step, dependencies) = self.selection(&c, &p.request, false)?;
                ensure!(
                    p.info["dependencies"] == json!(dependencies),
                    "step inputs changed"
                );
                ensure!(
                    p.step_stamp
                        == step.map(|s| workflow::step_stamp(
                            &c,
                            &p.request.workflow,
                            s,
                            &self.model
                        )),
                    "workflow step changed, reopen or rerun the step"
                );
            }
            // A retry replaces a single slot of the initial assignment. Siblings
            // remain required, including any that have separate retry chains.
            let origin = self.origin(run)?;
            let initial = &self.attempts[origin];
            let selected = if initial.request.lead {
                // This decision itself finishes the in-chat work.
                vec![]
            } else if initial.request.competing {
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
        db.decide(run, self.origin(run)?, action, &winner, p.request.lead)?;
        self.lead_locks.remove(run);
        if action == "accepted" {
            self.accepted.insert(k, run.into());
        }
        // The decision is durable. A later catalog error must not prompt the
        // client to replay it, or be mistaken for an empty queue.
        let mut reply = json!({"decision":action,"run_id":run,"winner":winner});
        match self.ready_after_decision(status["workflow_call_id"].as_str()) {
            Ok(steps) => reply["dispatch_first"] = json!(steps),
            Err(_) => {
                reply["dispatch_first_warning"] = json!(
                    "Decision recorded. Recheck the workflow before continuing. Ready steps unavailable."
                )
            }
        }
        Ok(reply)
    }
}
use std::collections::BTreeSet;

// The first editor save persists the identity already used by the runtime.
// Keep all other route fields in the preview and queued launch checks.
fn resolved_route(route: &Route) -> Route {
    let mut resolved = route.clone();
    if resolved.key.is_none() {
        resolved.key = Some(route.roster_identity());
    }
    resolved
}

fn revision(c: &Catalog, cmd: &str, q: &Request) -> Result<String> {
    if let Some(r) = c.routes.get(cmd) {
        return Ok(digest(resolved_route(r)));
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
            .map(|k| c.routes.get(k).map(resolved_route))
            .collect::<Vec<_>>(),
    )))
}
