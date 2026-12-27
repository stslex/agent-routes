use super::*;
use std::time::Duration;
use tokio::process::{ChildStdin, ChildStdout};

#[derive(Debug)]
pub struct CatalogUnavailable;

impl std::fmt::Display for CatalogUnavailable {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Antigravity did not return its model catalog. No prompt was sent.")
    }
}
impl std::error::Error for CatalogUnavailable {}

// Only fixed messages may cross the worker boundary. An ACP error can
// contain the entire request, endpoint, or other private session details.
#[derive(Debug)]
pub struct AcpDiagnostic(&'static str);

impl std::fmt::Display for AcpDiagnostic {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.0)
    }
}
impl std::error::Error for AcpDiagnostic {}
impl AcpDiagnostic {
    pub const NO_CHANGES: Self = Self("Antigravity returned neither a report nor file changes.");
}

const SESSION: AcpDiagnostic = AcpDiagnostic("Could not open the ACP session. No prompt was sent.");
const SELECTION: AcpDiagnostic =
    AcpDiagnostic("ACP did not confirm the requested model, effort or mode. No prompt was sent.");
const PROMPT: AcpDiagnostic =
    AcpDiagnostic("The ACP request failed after submission. Check the provider before retrying.");
const EMPTY: AcpDiagnostic = AcpDiagnostic("The ACP client finished without a report.");
const STOPPED: AcpDiagnostic =
    AcpDiagnostic("The ACP client stopped before completing the report.");

struct Client<'a> {
    input: &'a mut ChildStdin,
    lines: &'a mut BufReader<ChildStdout>,
    id: usize,
    session_id: Option<String>,
    output: Output,
    selected: Map<String>,
    progress: Option<&'a Reporter>,
}
impl<'a> Client<'a> {
    fn new(input: &'a mut ChildStdin, lines: &'a mut BufReader<ChildStdout>) -> Self {
        Self {
            input,
            lines,
            id: 0,
            session_id: None,
            output: Output::default(),
            selected: Map::new(),
            progress: None,
        }
    }

    async fn open(&mut self, cwd: &str, ready: impl Fn(&Value) -> bool) -> Result<Value> {
        self.call(
            "initialize",
            json!({"protocolVersion":1, "clientCapabilities":{},
                   "clientInfo":{"name":"agent-routes","version":"1.0.0"}}),
        )
        .await?;
        // Antigravity can start before its catalog. Retry only session creation,
        // never a failed request, a selection or a prompt.
        let mut delays = [250, 1000, 2500].into_iter();
        loop {
            let session = self
                .call("session/new", json!({"cwd":cwd,"mcpServers":[]}))
                .await?;
            let sid = text(&session["sessionId"])?;
            if ready(&session["configOptions"]) {
                self.session_id = Some(sid.to_owned());
                return Ok(session);
            }
            let delay = delays.next().ok_or(CatalogUnavailable)?;
            tokio::time::sleep(Duration::from_millis(delay)).await;
        }
    }

    async fn send(&mut self, frame: Value) -> Result<()> {
        self.input
            .write_all(format!("{frame}\n").as_bytes())
            .await?;
        self.input.flush().await?;
        Ok(())
    }
    fn verify(&self, options: &Value) -> Result<()> {
        for (k, value) in &self.selected {
            ensure!(
                options
                    .as_array()
                    .context("missing ACP options")?
                    .iter()
                    .any(|o| o["id"] == *k && o["currentValue"] == *value),
                "ACP selection changed"
            );
        }
        Ok(())
    }
    async fn call(&mut self, method: &str, params: Value) -> Result<Value> {
        self.id += 1;
        self.send(json!({"jsonrpc":"2.0","id":self.id,"method":method,"params":params}))
            .await?;
        if let Some(progress) = self.progress {
            progress.stage("waiting");
        }
        while let Some(frame) = next_frame(self.lines, FRAME_MAX).await? {
            if frame["method"] == "session/update" {
                let Some(active) = self.session_id.as_deref() else {
                    continue;
                };
                if frame["params"]["sessionId"].as_str() != Some(active) {
                    continue;
                }
                let u = &frame["params"]["update"];
                if let Some(progress) = self.progress {
                    progress.acp(u);
                }
                if u["sessionUpdate"] == "agent_message_chunk"
                    && let Some(s) = u["content"]["text"].as_str()
                {
                    self.output.report.push_str(s);
                    ensure!(
                        self.output.report.len() < 2 * 1024 * 1024,
                        "report too large"
                    )
                }
                if u["sessionUpdate"] == "tool_call" {
                    self.output.after_tool = self.output.report.len();
                }
                if u["sessionUpdate"] == "usage_update" {
                    for key in ["used", "size"] {
                        if let Some(n) = u[key].as_u64() {
                            self.output.usage[key] = json!(n);
                        }
                    }
                }
                if u["sessionUpdate"] == "config_option_update" {
                    self.verify(&u["configOptions"])?
                }
            } else if frame["method"].is_string() && !frame["id"].is_null() {
                let response = if frame["method"] == "session/request_permission" {
                    if let Some(progress) = self.progress
                        && frame["params"]["sessionId"].as_str() == self.session_id.as_deref()
                    {
                        progress.stage("permission_denied");
                    }
                    json!({"jsonrpc":"2.0","id":frame["id"],"result":{"outcome":{"outcome":"cancelled"}}})
                } else {
                    json!({"jsonrpc":"2.0","id":frame["id"],"error":{"code":-32601,"message":"Unsupported"}})
                };
                self.send(response).await?;
            } else if frame["id"] == self.id {
                ensure!(frame["error"].is_null(), "ACP request failed");
                return Ok(frame["result"].clone());
            }
        }
        bail!("ACP session closed")
    }
}

// ACP select options are either flat or grouped one level deep. Only wire
// values can be used as model IDs, never the display names.
fn choices<'a>(options: &'a Value, category: &'a str) -> impl Iterator<Item = &'a str> {
    options
        .as_array()
        .into_iter()
        .flatten()
        .filter(move |o| o["category"] == category)
        .flat_map(|o| o["options"].as_array().into_iter().flatten())
        .flat_map(|o| {
            o["options"]
                .as_array()
                .map_or(std::slice::from_ref(o), Vec::as_slice)
        })
        .filter_map(|o| o["value"].as_str())
}

#[derive(serde::Serialize, serde::Deserialize)]
pub struct ModelCatalog {
    pub models: Vec<String>,
    pub model_levels: Map<Vec<String>>,
}

pub async fn catalog(
    input: &mut ChildStdin,
    lines: &mut BufReader<ChildStdout>,
    cwd: &str,
    t: &Integration,
) -> Result<ModelCatalog> {
    let session = Client::new(input, lines)
        .open(cwd, |options| choices(options, "model").any(valid_model))
        .await?;
    let options = &session["configOptions"];
    let mut seen = std::collections::BTreeSet::new();
    let models = choices(options, "model")
        .filter(|&id| valid_model(id) && seen.insert(id))
        .map(str::to_owned)
        .collect();
    // The effort selector describes only the current model. Do not select
    // each model to inspect it or infer its capabilities from the first one.
    let mut model_levels = Map::new();
    let selected = options
        .as_array()
        .ok_or(CatalogUnavailable)?
        .iter()
        .find(|o| o["category"] == "model")
        .and_then(|o| o["currentValue"].as_str());
    if let Some(id) = selected.filter(|id| seen.contains(id)) {
        let supported: Vec<_> = levels(t)
            .into_iter()
            .filter(|level| choices(options, "thought_level").any(|v| v == *level))
            .map(str::to_owned)
            .collect();
        if !supported.is_empty() {
            model_levels.insert(id.to_string(), supported);
        }
    }
    Ok(ModelCatalog {
        models,
        model_levels,
    })
}

pub async fn run(
    input: &mut ChildStdin,
    lines: &mut BufReader<ChildStdout>,
    t: &Integration,
    (model, level): (&str, &str),
    edit: bool,
    (cwd, prompt): (&str, &str),
    progress: &Reporter,
) -> Result<Output> {
    let mut client = Client::new(input, lines);
    let session = client
        .open(cwd, |options| {
            t.kind != "agy"
                || choices(options, "model").any(valid_model)
                || options.as_array().is_some_and(|opts| {
                    opts.iter().any(|o| {
                        o["category"] == "model"
                            && o["currentValue"].as_str().is_some_and(valid_model)
                    })
                })
        })
        .await
        .context(SESSION)?;
    let sid = text(&session["sessionId"])?;
    let mut options = session["configOptions"].clone();
    let wire = if t.kind == "agy" {
        model.into()
    } else if t.codex_login {
        format!("openai-codex:{model}")
    } else {
        format!("custom:route:{model}")
    };
    if t.kind == "hermes" && options.as_array().is_none_or(|a| a.is_empty()) {
        if (t.codex_login || session["models"]["currentModelId"] != format!("custom:{model}"))
            && session["models"]["currentModelId"] != wire
        {
            bail!(SELECTION)
        }
        if edit {
            client
                .call(
                    "session/set_mode",
                    json!({"sessionId":sid,"modeId":"accept_edits"}),
                )
                .await
                .context(SELECTION)?;
        }
    } else {
        for (category, value) in [
            ("model", wire.as_str()),
            ("thought_level", level),
            (
                "mode",
                if t.kind == "agy" {
                    "accept-edits"
                } else {
                    "workspace_session"
                },
            ),
        ] {
            if category == "mode" && !edit {
                continue;
            }
            let opt = options
                .as_array()
                .context(SELECTION)?
                .iter()
                .find(|o| o["category"] == category)
                .context(SELECTION)?;
            let key = text(&opt["id"]).context(SELECTION)?.to_string();
            if opt["currentValue"] != value {
                options = client
                    .call(
                        "session/set_config_option",
                        json!({"sessionId":sid,"configId":key,"value":value}),
                    )
                    .await
                    .context(SELECTION)?["configOptions"]
                    .clone();
            }
            client.selected.insert(key, value.into());
            client.verify(&options).context(SELECTION)?;
        }
    }
    client.output = Output::default();
    client.progress = Some(progress);
    let response = client
        .call(
            "session/prompt",
            json!({"sessionId":sid,"prompt":[{"type":"text","text":prompt}]}),
        )
        .await
        .context(PROMPT)?;
    if response["stopReason"] != "end_turn" {
        bail!(STOPPED);
    }
    // An edit may be the only output. The supervisor must validate the
    // workspace diff before accepting a textless Antigravity turn.
    if client.output.report.trim().is_empty() && !(edit && t.kind == "agy") {
        bail!(EMPTY);
    }
    Ok(client.output)
}

#[cfg(test)]
mod tests {
    use super::*;

    // A local ACP peer, with no network or access to a provider account.
    async fn agy(script: &str) -> Result<Output> {
        let mut peer = Command::new("sh")
            .args(["-ec", script])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .kill_on_drop(true)
            .spawn()?;
        let mut lines = BufReader::new(peer.stdout.take().unwrap());
        let integration = Integration {
            kind: "agy".into(),
            ..Default::default()
        };
        let progress = Reporter::default();
        let exchange = run(
            peer.stdin.as_mut().unwrap(),
            &mut lines,
            &integration,
            ("test", "xhigh"),
            false,
            ("/project", "test"),
            &progress,
        );
        let result = tokio::time::timeout(Duration::from_secs(10), exchange).await?;
        drop(peer.stdin.take());
        assert!(peer.wait().await?.success());
        result
    }

    #[tokio::test]
    async fn discovery_waits_for_model_ids_without_selecting_or_prompting() -> Result<()> {
        let mut peer = Command::new("sh")
            .args(["-ec", r#"
                read -r line
                case "$line" in *initialize*) ;; *) exit 1 ;; esac
                echo '{"id":1,"result":{}}'
                read -r line
                case "$line" in *session/new*'/project'*'"mcpServers":[]'*) ;; *) exit 1 ;; esac
                echo '{"id":2,"result":{"sessionId":"cold","configOptions":[{"category":"model","options":[]}]}}'
                read -r line
                case "$line" in *session/new*) ;; *) exit 1 ;; esac
                echo '{"id":3,"result":{"sessionId":"ready","configOptions":[{"category":"model","currentValue":"selected","options":[{"value":"selected","name":"Label"},{"group":"other","options":[{"value":"also/valid"},{"value":"selected"},{"value":"-no"},{"value":"bad id"}]}]},{"category":"thought_level","options":[{"value":"high"},{"value":"unknown"}]}]}}'
                if read -r line; then exit 1; fi
            "#])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .kill_on_drop(true)
            .spawn()?;
        let mut lines = BufReader::new(peer.stdout.take().unwrap());
        let target = Integration {
            kind: "agy".into(),
            ..Default::default()
        };
        let list = tokio::time::timeout(
            Duration::from_secs(5),
            catalog(
                peer.stdin.as_mut().unwrap(),
                &mut lines,
                "/project",
                &target,
            ),
        )
        .await??;
        drop(peer.stdin.take());
        assert!(peer.wait().await?.success());
        assert_eq!(list.models, ["selected", "also/valid"]);
        assert_eq!(json!(list.model_levels), json!({"selected":["high"]}));
        Ok(())
    }

    #[tokio::test]
    async fn waits_for_catalog_before_selecting_and_prompting_once() {
        let output = agy(
            r#"
            read -r line
            echo '{"id":1,"result":{}}'
            for id in 2 3; do
                read -r line
                case "$line" in *session/new*) ;; *) exit 1 ;; esac
                printf '{"id":%d,"result":{"sessionId":"cold","configOptions":[{"category":"model","options":[]}]}}\n' "$id"
            done
            read -r line
            case "$line" in *session/new*) ;; *) exit 1 ;; esac
            echo '{"id":4,"result":{"sessionId":"ready","configOptions":[{"id":"m","category":"model","currentValue":"test"},{"id":"e","category":"thought_level","currentValue":"high"}]}}'
            read -r line
            case "$line" in *session/set_config_option*ready*xhigh*) ;; *) exit 1 ;; esac
            echo '{"id":5,"result":{"configOptions":[{"id":"m","currentValue":"test"},{"id":"e","currentValue":"xhigh"}]}}'
            read -r line
            case "$line" in *session/prompt*ready*) ;; *) exit 1 ;; esac
            echo '{"method":"session/update","params":{"sessionId":"ready","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"ok"}}}}'
            echo '{"id":6,"result":{"stopReason":"end_turn"}}'
            ! read -r line
            "#,
        )
        .await
        .unwrap();
        assert_eq!(output.report, "ok");
    }

    #[tokio::test]
    async fn rejected_model_selection_is_not_retried() {
        let result = agy(
            r#"
            read -r line
            echo '{"id":1,"result":{}}'
            read -r line
            echo '{"id":2,"result":{"sessionId":"ready","configOptions":[{"id":"m","category":"model","currentValue":"other"}]}}'
            read -r line
            case "$line" in *session/set_config_option*test*) ;; *) exit 1 ;; esac
            echo '{"id":3,"error":{"code":-32602,"message":"unavailable"}}'
            ! read -r line
            "#,
        )
        .await;
        assert!(result.is_err_and(|e| e.to_string() == SELECTION.0));
    }

    #[tokio::test]
    async fn distinguishes_a_rejected_prompt_from_an_empty_response() {
        for (frame, diagnostic) in [
            (r#"{"id":3,"error":{"message":"private"}}"#, PROMPT),
            (r#"{"id":3,"result":{"stopReason":"end_turn"}}"#, EMPTY),
            (r#"{"id":3,"result":{"stopReason":"cancelled"}}"#, STOPPED),
        ] {
            let script = r#"
                read -r line
                echo '{"id":1,"result":{}}'
                read -r line
                echo '{"id":2,"result":{"sessionId":"ready","configOptions":[{"id":"m","category":"model","currentValue":"test"},{"id":"e","category":"thought_level","currentValue":"xhigh"}]}}'
                read -r line
                case "$line" in *session/prompt*) ;; *) exit 1 ;; esac
                echo 'FRAME'
            "#.replace("FRAME", frame);
            assert!(agy(&script).await.is_err_and(|e| {
                e.downcast_ref::<AcpDiagnostic>()
                    .is_some_and(|d| d.0 == diagnostic.0)
            }));
        }
    }

    #[tokio::test]
    async fn missing_catalog_stops_without_a_prompt() {
        let result = agy(r#"
            read -r line
            echo '{"id":1,"result":{}}'
            for id in 2 3 4 5; do
                read -r line
                case "$line" in *session/new*) ;; *) exit 1 ;; esac
                printf '{"id":%d,"result":{"sessionId":"cold","configOptions":[]}}\n' "$id"
            done
            ! read -r line
            "#)
        .await;
        assert!(result.is_err_and(|e| e.is::<CatalogUnavailable>()));
    }
}
