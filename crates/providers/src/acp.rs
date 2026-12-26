use super::*;
use tokio::process::{ChildStdin, ChildStdout};
struct Client<'a> {
    input: &'a mut ChildStdin,
    lines: &'a mut BufReader<ChildStdout>,
    id: usize,
    session_id: Option<String>,
    output: Output,
    selected: Map<String>,
}
impl Client<'_> {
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
        while let Some(frame) = next_frame(self.lines, FRAME_MAX).await? {
            if frame["method"] == "session/update" {
                let Some(active) = self.session_id.as_deref() else {
                    continue;
                };
                if frame["params"]["sessionId"].as_str() != Some(active) {
                    continue;
                }
                let u = &frame["params"]["update"];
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
pub async fn run(
    input: &mut ChildStdin,
    lines: &mut BufReader<ChildStdout>,
    t: &Integration,
    model: &str,
    level: &str,
    edit: bool,
    (cwd, prompt): (&str, &str),
) -> Result<Output> {
    let mut client = Client {
        input,
        lines,
        id: 0,
        session_id: None,
        output: Output::default(),
        selected: Map::new(),
    };
    client.call("initialize",json!({"protocolVersion":1,"clientCapabilities":{},"clientInfo":{"name":"agent-routes","version":"1.0.0"}})).await?;
    let params = json!({"cwd":cwd,"mcpServers":[]});
    let mut session = client.call("session/new", params.clone()).await?;
    // A cold Antigravity catalog may arrive after the initial session.
    // Retry session creation once, never a prompt or a failed selection.
    if t.kind == "agy"
        && !session["configOptions"]
            .as_array()
            .is_some_and(|options| options.iter().any(|o| o["category"] == "model"))
    {
        session = client.call("session/new", params).await?;
    }
    let sid = text(&session["sessionId"])?;
    client.session_id = Some(sid.to_owned());
    let mut options = session["configOptions"].clone();
    let wire = if t.kind == "agy" {
        model.into()
    } else if t.codex_login {
        format!("openai-codex:{model}")
    } else {
        format!("custom:route:{model}")
    };
    if t.kind == "hermes" && options.as_array().is_none_or(|a| a.is_empty()) {
        ensure!(
            (!t.codex_login && session["models"]["currentModelId"] == format!("custom:{model}"))
                || session["models"]["currentModelId"] == wire,
            "unconfirmed model"
        );
        if edit {
            client
                .call(
                    "session/set_mode",
                    json!({"sessionId":sid,"modeId":"accept_edits"}),
                )
                .await?;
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
                .context("missing config options")?
                .iter()
                .find(|o| o["category"] == category)
                .context("missing ACP selector")?;
            let key = text(&opt["id"])?.to_string();
            if opt["currentValue"] != value {
                options = client
                    .call(
                        "session/set_config_option",
                        json!({"sessionId":sid,"configId":key,"value":value}),
                    )
                    .await?["configOptions"]
                    .clone();
            }
            client.selected.insert(key, value.into());
            client.verify(&options)?;
        }
    }
    client.output = Output::default();
    let response = client
        .call(
            "session/prompt",
            json!({"sessionId":sid,"prompt":[{"type":"text","text":prompt}]}),
        )
        .await?;
    ensure!(
        response["stopReason"] == "end_turn" && !client.output.report.is_empty(),
        "incomplete ACP result"
    );
    Ok(client.output)
}
