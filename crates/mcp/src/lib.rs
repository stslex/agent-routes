//! One session per stdio transport. Only the peer may answer an elicitation.
use anyhow::{Context, Result, ensure};
use ar_core::{Value, json};
use ar_runtime::{Request, Session, field};
use rmcp::{RoleServer, ServerHandler, ServiceExt, model::*, service::RequestContext};
use std::path::{Path, PathBuf};
use tokio::sync::Mutex;
type Ctx = RequestContext<RoleServer>;
#[cfg(target_os = "macos")]
mod files;
#[cfg(target_os = "macos")]
pub use files::serve_snapshot;
struct Server {
    session: Mutex<Session>,
    cwd: PathBuf,
}

// Require a classification at registration. A local operation can still
// change session state, request consent, or cancel a running job.
#[derive(Clone, Copy)]
enum Effect {
    Read,
    Prepare,
    AccountCheck,
    Update,
    Dispatch,
}

impl Effect {
    fn annotations(self) -> ToolAnnotations {
        let hints = ToolAnnotations::new()
            // Login-status probes can use a network-enabled client, even
            // though only dispatch can forward worker inputs to a provider.
            .open_world(matches!(self, Self::AccountCheck | Self::Dispatch))
            .read_only(matches!(self, Self::Read));
        match self {
            Self::Read => hints,
            Self::Prepare | Self::AccountCheck => hints.destructive(false).idempotent(false),
            Self::Update | Self::Dispatch => hints.destructive(true).idempotent(false),
        }
    }
}

fn tools() -> Vec<Tool> {
    use Effect::*;
    let mut out = vec![];
    let mut add = |name: &'static str, effect: Effect, description: &'static str, fields: &str| {
        let mut schema =
            json!({"type":"object","properties":{},"required":[],"additionalProperties":false});
        for f in fields.split_whitespace() {
            let k = f.trim_end_matches('?');
            let property = match k {
                "preview_only" | "local_only" | "lead" | "patch" | "diff" | "competing"
                | "compare" | "full_snapshot" => json!({"type":"boolean"}),
                "after" | "limit" | "worker" | "parallelism" => {
                    json!({"type":"integer","minimum":if k=="after"{0}else{1},"maximum":i64::MAX})
                }
                "sequence" | "files" => json!({"type":"array","items":{"type":"string"}}),
                "recipient_labels" => json!({
                    "type":"array","items":{"type":"string"},
                    "description":"Copy recipient_labels exactly from the matching worker preview, including order. The server checks these labels against the cached preview. Labels cannot select or authorize a worker."
                }),
                "recipients" => json!({
                    "type":"array","minItems":1,
                    "description":"For a folder request, limit access to the selected participants. Supply phase and the applicable workflow, call and step. Account checks may use the network.",
                    "items":{"type":"object","required":["participant_id"],"additionalProperties":false,
                        "properties":{"participant_id":{"type":"string"},"model":{"type":"string"},"effort":{"type":"string"}}}
                }),
                "project_path" => {
                    json!({"type":"string","description":"For $work only. Absolute directory in the Git worktree being edited or investigated. Use the task's actual working directory. Selecting a project does not grant file access."})
                }
                "graph" => json!({"type":"object"}),
                "assignments" => {
                    json!({"type":"array","items":{"type":"object","required":["participant_id","goal"],"additionalProperties":false,"properties":{"participant_id":{"type":"string"},"goal":{"type":"string"},"specialization":{"type":"string"},"model":{"type":"string"},"effort":{"type":"string"},"paths":{"type":"array","items":{"type":"string"}}}}})
                }
                "inputs" => {
                    json!({"type":"array","items":{"type":"object","properties":{"source":{"enum":["patch","report"]},"run_id":{"type":"string"},"worker":{"type":"integer"}},"required":["source","run_id","worker"]}})
                }
                "phase" => json!({"enum":["implement","investigate","review"]}),
                "action" => json!({"enum":["accepted","failed","rejected","cancelled"]}),
                _ => json!({"type":"string"}),
            };
            schema["properties"][k] = property;
            if f == k {
                schema["required"].as_array_mut().unwrap().push(json!(k));
            }
        }
        out.push(
            Tool::new(name, description, schema.as_object().unwrap().clone())
                .with_annotations(effect.annotations()),
        );
    };
    add(
        "routes_list",
        Read,
        "List commands in the local catalog.",
        "",
    );
    add(
        "routes_capabilities",
        Read,
        "Local client and command availability.",
        "command_id?",
    );
    add(
        "routes_open",
        Prepare,
        "Create a local in-memory session for the selected command. No worker starts, no project snapshot is taken and no task or files are sent to a provider. Supply the active lead_model and a short goal. For $work development or investigation pass project_path from the task's Git working directory and check workspace and project_access. Omit it for review-only tasks. Set local_only=true when the entire session must exclude delegation or account checks. A local lead step alone does not require that restriction. preview_only prevents all starts. Respect user and host restrictions before dispatch_first.",
        "command_id goal lead_model? preview_only? local_only? project_path?",
    );
    add(
        "routes_workflow",
        Update,
        "Inspect or select workflows in the local session. No worker starts and no data goes to a provider. Supply workflow to open a pass (optional reason and stable request_id) or workflow_call_id to return to one. Pass its ID to preview. Setting a sequence replaces prior choices and clears previews. Check dispatch_first as prerequisites change.",
        "invocation_id workflow? workflow_call_id? request_id? reason? sequence?",
    );
    add(
        "routes_authorize",
        AccountCheck,
        "Ask for additional folder access or a last-resort takeover. For folder access include recipients to show and restrict the approved destinations. Without recipients the folder scope covers the command. Selected recipients and takeover can trigger network account checks. Never call for local_only, to work around a denial, or if it could check an excluded account. Explicit lead steps need no takeover. Approval changes this session only. Does not dispatch a worker.",
        "invocation_id purpose folder? patch? workflow? workflow_call_id? step? phase? recipients?",
    );
    add(
        "routes_preview",
        AccountCheck,
        "Prepare and cache a local preview of selected files, Git diff and prior inputs. Client account checks may use the network. The preview lists only external recipients in workers. Check lead, sends_to_provider and start_tool before starting. For matching project_access pass scope_id and project-relative paths. Check the verified recipient before starting. Use assignments for team steps. Use lead=true only on an explicit lead node or with one-time takeover approval. Only for a skippable branch with no applicable work, send skip_reason alone with the step identifiers. For a dynamic pass include workflow and workflow_call_id. Select accepted inputs explicitly. For authorized project-wide review or planning use full_snapshot=true and diff=true together, omit files, and optionally set base (default HEAD).",
        "invocation_id phase assignments? lead? skip_reason? workflow? workflow_call_id? workflow_reason? step? scope_id? files? diff? base? full_snapshot? inputs? competing? compare? parallelism?",
    );
    add(
        "routes_start_lead",
        Update,
        "Record an explicit in-chat lead step in local history until routes_decide. Only accepts a cached local_lead preview with zero workers in the selected workspace. Rejects worker, takeover, skip and retry previews before any account checks. No worker starts, no network requests are made and no files or inputs are sent. Use the same request_id for the identical call.",
        "invocation_id preview_id request_id",
    );
    add(
        "routes_start",
        Dispatch,
        "Start a preview marked start_tool=routes_start. Delegated workers can send the selected files, diff and inputs to their model providers. Verify the destination and authorized scope first. Copy recipient_labels from the worker preview for approval. Use routes_start_lead for local_lead previews. A skip is final at start. Reuse request_id only for the identical call.",
        "invocation_id preview_id request_id recipient_labels?",
    );
    // History queries reconcile interrupted jobs and may update the journal.
    add(
        "routes_status",
        Update,
        "Refresh interrupted jobs in local history and read this connection's run status.",
        "run_id? limit?",
    );
    add(
        "routes_events",
        Update,
        "Refresh interrupted jobs in local history and read worker events from cursor.",
        "run_id after?",
    );
    add(
        "routes_result",
        Update,
        "Refresh interrupted jobs in local history and read a completed result and its isolated patch.",
        "run_id worker",
    );
    add(
        "routes_cancel",
        Update,
        "Cancel a local worker or run. This cannot recall data already sent.",
        "run_id worker?",
    );
    add(
        "routes_decide",
        Update,
        "Finish in-chat lead work or record a decision in local history after integration. Pick a worker for competing patches. Check dispatch_first in the reply for newly ready team steps. No worker starts automatically.",
        "run_id action worker? report?",
    );
    add(
        "routes_retry_preview",
        AccountCheck,
        "Recheck the original inputs and cache a retry preview locally. Client account checks may use the network. No worker receives data until routes_retry. Check possible previous charges.",
        "run_id worker",
    );
    add(
        "routes_retry",
        Dispatch,
        "Dispatch the reviewed retry with a new request ID. Copy recipient_labels from the retry preview for approval. This can resend task text and selected project data to the worker's provider and incur charges.",
        "invocation_id preview_id request_id recipient_labels?",
    );
    add(
        "routes_check_plan",
        Read,
        "Validate graph offline.",
        "graph",
    );
    add(
        "routes_delivery",
        Update,
        "Refresh interrupted jobs in local history and read the run and its checks.",
        "run_id",
    );
    add(
        "routes_diagnose",
        Read,
        "Read cached model information.",
        "integration",
    );
    out
}
async fn ask(ctx: &Ctx, message: String, folder: bool) -> Result<Value> {
    ensure!(
        ctx.peer
            .peer_info()
            .is_some_and(|p| p.capabilities.elicitation.is_some()),
        "client cannot confirm directly, no permission granted"
    );
    let schema = if folder {
        json!({"type":"object","properties":{"folder":{"type":"string","title":"Absolute invocation folder"}},"required":["folder"]})
    } else {
        json!({"type":"object","properties":{"allow":{"type":"boolean","title":"Allow this action once","default":false}},"required":["allow"]})
    };
    let request =
        serde_json::from_value(json!({"mode":"form","message":message,"requestedSchema":schema}))?;
    let response = ctx.peer.create_elicitation(request).await?;
    ensure!(response.action == ElicitationAction::Accept, "declined");
    let v = response.content.context("no answer")?;
    ensure!(folder || v["allow"] == true, "declined");
    Ok(v)
}
async fn root(ctx: &Ctx, cwd: &Path, explicit_project: bool) -> Result<Option<Value>> {
    let mut selected = Some(cwd.to_owned());
    if ctx
        .peer
        .peer_info()
        .is_some_and(|p| p.capabilities.roots.is_some())
    {
        #[allow(deprecated)] // Compatibility with clients advertising the roots capability.
        let roots = ctx.peer.list_roots().await?.roots;
        if !roots.is_empty() {
            selected = None;
            if roots.len() == 1
                && let Ok(url) = url::Url::parse(&roots[0].uri)
                && url.scheme() == "file"
                && url.query().is_none()
                && url.fragment().is_none()
                && let Ok(p) = url.to_file_path()
                && let Ok(r) = p.canonicalize()
            {
                if r.starts_with(cwd) || ar_workspace::root(cwd).is_err() {
                    selected = Some(r)
                } else if cwd.starts_with(r) {
                    selected = Some(cwd.to_owned())
                }
            }
        }
    }
    if let Some(p) = selected
        && let Ok(root) = ar_workspace::root(&p)
    {
        return Ok(Some(root));
    }
    if explicit_project {
        // The task has a location but no trusted invocation folder. An
        // ambiguous host root must not give the selected checkout access.
        return Ok(None);
    }
    let reply = ask(
        ctx,
        "Identify the folder where you invoked this command.".into(),
        true,
    )
    .await?;
    ar_workspace::root(Path::new(field(&reply, "folder")?)).map(Some)
}
impl Server {
    async fn execute(&self, ctx: &Ctx, name: &str, mut v: Value) -> Result<Value> {
        let tool = tools()
            .into_iter()
            .find(|t| t.name == name)
            .context("unknown tool")?;
        for k in tool.input_schema["required"]
            .as_array()
            .into_iter()
            .flatten()
        {
            ensure!(
                !v[k.as_str().unwrap()].is_null(),
                "missing required argument {k}"
            );
        }
        let props = &tool.input_schema["properties"];
        let args = v.as_object_mut().context("arguments")?;
        for (k, x) in &mut *args {
            let p = props.get(k).context("unsupported v2 argument")?;
            if x.is_null() {
                continue;
            }
            if k == "assignments"
                && let Some(entries) = x.as_array_mut()
            {
                for entry in entries {
                    if let Some(fields) = entry.as_object_mut() {
                        fields.retain(|name, v| {
                            !v.is_null()
                                || !matches!(
                                    name.as_str(),
                                    "effort" | "model" | "specialization" | "paths"
                                )
                        });
                    }
                }
            }
            ensure!(
                p["enum"]
                    .as_array()
                    .is_none_or(|options| options.contains(x))
                    && match p["type"].as_str() {
                        Some("boolean") => x.is_boolean(),
                        Some("integer") => x.as_u64().is_some_and(|n| {
                            p["minimum"].as_u64().is_none_or(|m| n >= m)
                                && p["maximum"].as_u64().is_none_or(|m| n <= m)
                        }),
                        Some("string") => x.is_string(),
                        Some("array") => x.is_array(),
                        Some("object") => x.is_object(),
                        _ => true,
                    },
                "invalid argument: {k}"
            );
        }
        args.retain(|_, x| !x.is_null());
        if name == "routes_open" {
            let r = root(ctx, &self.cwd, v.get("project_path").is_some()).await?;
            let mut s = self.session.lock().await;
            if s.host == "MCP"
                && let Some(info) = ctx.peer.peer_info()
            {
                s.host = info
                    .client_info
                    .name
                    .chars()
                    .filter(|c| !c.is_control())
                    .take(80)
                    .collect();
            }
            return s.open(&ar_catalog::load()?, &v, r);
        }
        if name == "routes_authorize" {
            let purpose = field(&v, "purpose")?;
            // Elicitation can last minutes. Do not block cancellation or status.
            let command = {
                let mut session = self.session.lock().await;
                let inv = session.invocation(&v)?;
                inv.check_authorization()?;
                inv.command.clone()
            };
            let q = Request {
                phase: v["phase"].as_str().unwrap_or("").into(),
                workflow: v["workflow"].as_str().unwrap_or("").into(),
                workflow_call_id: v["workflow_call_id"].as_str().unwrap_or("").into(),
                step: v["step"].as_str().unwrap_or("").into(),
                ..Default::default()
            };
            if let Some(path) = v["folder"].as_str() {
                let r = ar_workspace::root(Path::new(path))?;
                let patch = v["patch"] == true;
                let mode = if patch {
                    "read and prepare a separate patch"
                } else {
                    "read only"
                };
                let selected = if let Some(choices) = v.get("recipients") {
                    ensure!(
                        ctx.peer
                            .peer_info()
                            .is_some_and(|p| p.capabilities.elicitation.is_some()),
                        "client cannot confirm directly, no permission granted"
                    );
                    let mut session = self.session.lock().await;
                    Some(session.invocation(&v)?.folder_recipients(
                        &ar_catalog::load()?,
                        &q,
                        choices,
                    )?)
                } else {
                    None
                };
                let labels = selected
                    .as_ref()
                    .map(|r| r.confirmation())
                    .unwrap_or_else(|| "All eligible participants of this command".into());
                let message = format!(
                    "Command: ${command}\nFolder: {}\nPermission: {mode}\nRecipients:\n{labels}\nFor this invocation only.\nPurpose: {purpose:?}",
                    r["path"]
                );
                ask(ctx, message, false).await?;
                ar_workspace::physical(&r)?;
                return Ok(self
                    .session
                    .lock()
                    .await
                    .invocation(&v)?
                    .authorize(r, patch, selected));
            }
            ensure!(v.get("recipients").is_none(), "recipients require a folder");
            field(&v, "phase")?;
            let (goal, stamp) = {
                let mut session = self.session.lock().await;
                let inv = session.invocation(&v)?;
                let stamp = inv.takeover_stamp(&ar_catalog::load()?, &q)?;
                (inv.goal.clone(), stamp)
            };
            ask(
                ctx,
                format!(
                    "No eligible replacement. Allow the lead to perform this task itself once?\nCommand: ${command}\nPhase: {}\nWorkflow: {}\nCall: {}\nStep: {}\nGoal: {}\nPurpose: {purpose}",
                    q.phase, q.workflow, q.workflow_call_id, q.step, goal
                ),
                false,
            )
            .await?;
            let mut session = self.session.lock().await;
            let inv = session.invocation(&v)?;
            ensure!(
                stamp == inv.takeover_stamp(&ar_catalog::load()?, &q)?,
                "selection changed during approval"
            );
            inv.takeover(stamp);
            return Ok(json!({"approved":true}));
        }
        self.session.lock().await.call(name, v)
    }
}
impl ServerHandler for Server {
    fn get_info(&self) -> ServerInfo {
        ServerInfo::new(ServerCapabilities::builder().enable_tools().build()).with_instructions("Only explicit commands. You are the lead. Open routes_open with your active model. Set local_only=true if the entire session must exclude delegation or account checks. Use routes_start_lead for local_lead previews even in a mixed workflow. Follow start_tool. Never retry a denied operation through another tool. Check dispatch_first after routes_decide. Never use routes_authorize to resolve a denial or an excluded account. Respect user and host restrictions before previews or takeover, which may check accounts. Only routes_start and routes_retry can send selected material to worker providers. Check recipient, scope and approval. Unless preview_only, launch permitted independent workers before your own detailed analysis and work in parallel. No additional planner. Never delegate to your own model or alias. Use matching project_access scope_id when available.")
    }
    async fn list_tools(
        &self,
        _: Option<PaginatedRequestParams>,
        _: Ctx,
    ) -> Result<ListToolsResult, rmcp::ErrorData> {
        Ok(ListToolsResult::with_all_items(tools()))
    }
    async fn call_tool(
        &self,
        request: CallToolRequestParams,
        ctx: Ctx,
    ) -> Result<CallToolResult, rmcp::ErrorData> {
        let result = self
            .execute(
                &ctx,
                &request.name,
                Value::Object(request.arguments.unwrap_or_default()),
            )
            .await;
        Ok(match result {
            Ok(v) => CallToolResult::structured(v),
            Err(e) => CallToolResult::structured_error(json!({"error":e.to_string()})),
        })
    }
}
pub async fn serve(host: Option<String>, model: Option<String>) -> Result<()> {
    if let Err(error) = ar_catalog::refresh_mcp_commands() {
        eprintln!("Could not refresh Agent Routes commands: {error}");
    }
    let service = Server {
        session: Mutex::new(Session::new(host.unwrap_or_else(|| "MCP".into()), model)),
        cwd: std::env::current_dir()?.canonicalize()?,
    }
    .serve(rmcp::transport::stdio())
    .await?;
    service.waiting().await?;
    Ok(())
}
