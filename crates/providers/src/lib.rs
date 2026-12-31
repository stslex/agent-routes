use anyhow::{Context, Result, bail, ensure};
use ar_core::*;
use ar_sandbox::{Launch, which};
use std::{
    env, fs,
    path::{Path, PathBuf},
    process::Stdio,
};
use tokio::{
    io::{AsyncBufRead, AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
    process::Command,
};
mod acp;
pub use acp::{AcpDiagnostic, CatalogUnavailable};
mod antigravity;
mod progress;
pub use progress::{Progress, Reporter};
pub mod quota;
mod relay;

const FRAME_MAX: usize = 32 * 1024 * 1024 - 1;

// Bound the read itself, including when a child never sends a delimiter or EOF.
async fn next_frame(
    reader: &mut (impl AsyncBufRead + Unpin),
    limit: usize,
) -> Result<Option<Value>> {
    let mut bytes = Vec::new();
    if reader
        .take(limit as u64 + 1)
        .read_until(b'\n', &mut bytes)
        .await?
        == 0
    {
        return Ok(None);
    }
    if bytes.last() == Some(&b'\n') {
        bytes.pop();
    }
    ensure!(bytes.len() <= limit, "oversized frame");
    Ok(Some(serde_json::from_slice(&bytes)?))
}

fn text(v: &Value) -> Result<&str> {
    v.as_str()
        .filter(|s| !s.is_empty())
        .context("incomplete provider configuration")
}
fn codex_home() -> PathBuf {
    env::var_os("CODEX_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| home().join(".codex"))
}
fn login() -> Result<Value> {
    let p = codex_home().join("auth.json");
    let v = read(&p)?;
    ensure!(
        text(&v["tokens"]["access_token"]).is_ok() || text(&v["OPENAI_API_KEY"]).is_ok(),
        "sign into Codex"
    );
    Ok(v)
}
fn binary(t: &Integration) -> &str {
    if t.kind == "zai" { "opencode" } else { &t.kind }
}
pub fn client_available(t: &Integration) -> bool {
    which(binary(t)).is_ok()
}
fn executable(t: &Integration) -> Result<PathBuf> {
    let path = which(binary(t))?.canonicalize()?;
    if t.kind == "agy" {
        return antigravity::executable(path);
    }
    Ok(path)
}
fn levels(t: &Integration) -> Vec<&'static str> {
    if t.kind == "zai" {
        vec!["default"]
    } else if t.kind == "codex" || t.codex_login {
        vec!["low", "medium", "high", "xhigh"]
    } else {
        vec!["low", "medium", "high", "xhigh", "max", "default"]
    }
}
fn codex_supported_levels(t: &Integration, row: &Value) -> Option<Vec<&'static str>> {
    let options = row["supported_reasoning_levels"]
        .as_array()
        .filter(|v| !v.is_empty())?;
    Some(
        levels(t)
            .into_iter()
            .filter(|level| options.iter().any(|v| v == *level || v["effort"] == *level))
            .collect(),
    )
}

/// Supported reasoning efforts for an exact model ID, including hidden Codex
/// cache entries, without adding hidden IDs to suggestions.
pub fn model_levels(t: &Integration, model: &str) -> Vec<&'static str> {
    if (t.kind == "codex" || t.codex_login)
        && let Ok(doc) = read(&codex_home().join("models_cache.json"))
        && let Some(row) = doc["models"]
            .as_array()
            .into_iter()
            .flatten()
            .find(|m| m["slug"] == model)
        && let Some(supported) = codex_supported_levels(t, row)
    {
        return supported;
    }
    levels(t)
}

pub fn models(t: &Integration) -> Value {
    let mut names = std::collections::BTreeSet::new();
    let mut model_levels = Map::new();
    if t.kind == "hermes" && !t.codex_login {
        if let Ok(doc) = relay::profile(t) {
            let x = &doc["model"];
            let k = x["provider"]
                .as_str()
                .unwrap_or("")
                .trim_start_matches("custom:");
            let p = &doc["providers"][k];
            for v in [&x["default"], &p["model"]] {
                if let Some(id) = v.as_str() {
                    names.insert(id.to_string());
                }
            }
            if let Some(obj) = p["models"].as_object() {
                names.extend(obj.keys().cloned())
            }
        }
    } else if t.kind == "opencode" {
        if let Ok(doc) = relay::opencode() {
            for (provider, entry) in doc["providers"].as_object().into_iter().flatten() {
                for model in entry["models"]
                    .as_object()
                    .into_iter()
                    .flatten()
                    .map(|(k, _)| k)
                {
                    names.insert(format!("{provider}/{model}"));
                }
            }
        }
    } else if (t.kind == "codex" || t.codex_login)
        && let Ok(doc) = read(&codex_home().join("models_cache.json"))
    {
        for m in doc["models"].as_array().into_iter().flatten() {
            if let Some(k) = m["slug"].as_str()
                && m["hidden"] != true
                && m["visibility"].as_str().is_none_or(|v| v == "list")
            {
                names.insert(k.to_string());
                if let Some(supported) = codex_supported_levels(t, m) {
                    model_levels.insert(k.to_string(), supported);
                }
            }
        }
    }
    json!({"models":names,"levels":levels(t),"model_levels":model_levels,
        "available":client_available(t)})
}

pub enum ModelRequest {
    Cached,
    Discover,
    Refresh,
}

/// Model suggestions are advisory. A stale listing must never determine
/// replacement eligibility or cause an MCP preview to start a client.
pub async fn model_suggestions(t: &Integration, request: ModelRequest) -> Value {
    let mut list = models(t);
    if t.kind == "agy" {
        antigravity::models(t, request, &mut list).await;
    }
    list
}

pub fn resolve(t: &Integration, model: &str, level: &str) -> Result<Value> {
    Ok(prepare(t, model, level)?.recipient)
}

/// Keep the durable account binding local. Normal previews still pin the exact
/// credentials and client binary, even after a routine login token refresh.
pub fn resolve_access(t: &Integration, model: &str, level: &str) -> Result<(Value, String)> {
    let prepared = prepare(t, model, level)?;
    Ok((prepared.recipient, prepared.access_identity))
}

/// Resolve accounts directly, without depending on model suggestions. One
/// unsupported or signed-out provider must not hide another valid account.
pub fn integration_accounts(t: &Integration) -> Result<Map<(String, String)>> {
    let ids = match t.kind.as_str() {
        "opencode" => relay::opencode()?["providers"]
            .as_object()
            .context("missing OpenCode providers")?
            .keys()
            .filter(|id| !id.is_empty() && !id.contains('/'))
            .cloned()
            .collect(),
        "zai" => vec!["zai".to_owned(), "zai-coding-plan".to_owned()],
        _ => vec![String::new()],
    };
    let mut accounts = Map::new();
    for id in &ids {
        let prepared = match prepare_recipient(t, Selection::Account(id)) {
            Ok(p) => p,
            Err(_) if ids.len() > 1 => continue,
            Err(e) => return Err(e),
        };
        accounts.insert(
            prepared.access_identity,
            (
                text(&prepared.recipient["provider"])?.to_owned(),
                id.clone(),
            ),
        );
    }
    ensure!(!accounts.is_empty(), "no supported signed-in accounts");
    Ok(accounts)
}

#[derive(Clone, Copy)]
enum Selection<'a> {
    Model(&'a str, &'a str),
    Account(&'a str),
}

/// Inspect the signed-in Antigravity account without opening a project or
/// sending a prompt. Only the opaque pin crosses the local panel boundary.
#[cfg(target_os = "macos")]
pub fn current_google_account() -> Result<String> {
    let target = Integration {
        kind: "agy".into(),
        google_login: true,
        ..Default::default()
    };
    ar_sandbox::preflight()?;
    antigravity::account(&executable(&target)?, &target)
}

// Keep credentials out of serializable plans. At launch, compare the exact
// local material we will use to the fingerprint bound by the preview.
struct Prepared {
    recipient: Value,
    access_identity: String,
    executable: PathBuf,
    #[cfg(target_os = "macos")]
    hermes: Option<ar_sandbox::Hermes>,
    skills: Option<PathBuf>,
    codex: Option<Value>,
    relay: Option<relay::Relay>,
    gemini: Option<String>,
}

pub fn valid_model(model: &str) -> bool {
    model.len() <= 100
        && !model_key(model).is_empty()
        && model
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._/+:-".contains(&b))
        && !model.starts_with('-')
}

fn prepare(t: &Integration, model: &str, level: &str) -> Result<Prepared> {
    ensure!(
        valid_model(model) && levels(t).contains(&level),
        "invalid model or effort"
    );
    ensure!(
        model_levels(t, model).contains(&level),
        "unsupported model effort"
    );
    prepare_recipient(t, Selection::Model(model, level))
}

fn prepare_recipient(t: &Integration, selection: Selection<'_>) -> Result<Prepared> {
    let path = executable(t)?;
    ar_sandbox::preflight()?;
    let skills = skills(t)?;
    let (mut codex, mut relay, mut gemini) = (None, None, None);
    let (provider, funding, marker) = match t.kind.as_str() {
        "codex" => {
            let v = codex.insert(login()?);
            (
                "OpenAI".into(),
                if text(&v["tokens"]["access_token"]).is_ok() {
                    "Codex login"
                } else {
                    "API"
                },
                digest((
                    &v["tokens"]["account_id"],
                    &v["OPENAI_API_KEY"],
                    &v["tokens"]["access_token"],
                )),
            )
        }
        "agy" => {
            if cfg!(target_os = "macos") && !t.google_login {
                let key = gemini.insert(antigravity::gemini_key()?);
                ("Gemini".into(), "API", hash(key))
            } else {
                (
                    "Google".into(),
                    "Google login",
                    antigravity::account(&path, t)?,
                )
            }
        }
        "hermes" | "zai" | "opencode" => {
            #[cfg(target_os = "linux")]
            which("socat")?;
            let r = relay.insert(relay::Relay::resolve(t, selection)?);
            (
                reqwest::Url::parse(&r.url)?.host_str().unwrap().to_string(),
                if t.codex_login {
                    "Codex login"
                } else if t.kind == "zai" && r.url == relay::ZAI_CODING_URL {
                    "Coding Plan"
                } else {
                    "API"
                },
                digest((&r.url, &r.secret, &r.ca, &r.proxy, &r.account)),
            )
        }
        _ => bail!("unknown client"),
    };
    // Login tokens rotate. Bind to the account when the adapter knows it.
    // For API credentials a key rotation requires a fresh permission.
    let account = if let Some(v) = &codex
        && text(&v["OPENAI_API_KEY"]).is_err()
        && let Ok(id) = text(&v["tokens"]["account_id"])
    {
        digest(id)
    } else if let Some(r) = &relay
        && r.account.is_some()
    {
        digest((&r.url, &r.ca, &r.proxy, &r.account))
    } else {
        marker.clone()
    };
    let access_identity = digest((&t.kind, &t.profile, &provider, funding, account));
    #[cfg(target_os = "macos")]
    let hermes = if t.kind == "hermes" {
        ar_sandbox::Hermes::resolve(&path)?
    } else {
        None
    };
    #[cfg(target_os = "macos")]
    let marker = match &hermes {
        Some(runtime) => digest((marker, runtime.identity()?)),
        None => marker,
    };
    let meta = path.metadata()?;
    Ok(Prepared {
        access_identity,
        recipient: json!({"provider":provider,"funding":funding,"profile":t.profile,"client":t.kind,
            "identity":digest((t,marker,&path,meta.len(),meta.modified()?,&skills))}),
        executable: path,
        #[cfg(target_os = "macos")]
        hermes,
        skills,
        codex,
        relay,
        gemini,
    })
}
fn skills(t: &Integration) -> Result<Option<PathBuf>> {
    if t.kind != "hermes"
        || t.codex_login
        || env::var("AGENT_ROUTES_NO_PROFILE_SKILLS").is_ok_and(|s| s == "1")
    {
        return Ok(None);
    }
    let dir = relay::hermes_dir(t).join("skills");
    if !dir.exists() {
        return Ok(None);
    }
    ensure!(
        dir.is_dir() && dir.canonicalize()? == dir,
        "unsafe profile skills"
    );
    Ok(Some(dir))
}
#[derive(Default)]
pub struct Output {
    pub report: String,
    pub after_tool: usize,
    pub usage: Value,
}

impl Output {
    fn cli_event(&mut self, frame: &Value) -> Result<()> {
        fn message(value: &Value) -> Option<&str> {
            value.as_str().filter(|s| !s.trim().is_empty())
        }
        match frame["type"].as_str().unwrap_or_default() {
            "item.completed" if frame["item"]["type"] == "agent_message" => {
                if let Some(text) = message(&frame["item"]["text"]) {
                    self.report = text.to_owned();
                    self.after_tool = 0;
                }
            }
            "turn.completed" if frame["usage"].is_object() => self.usage = frame["usage"].clone(),
            "text" => {
                if let Some(part) = message(&frame["part"]["text"]) {
                    // OpenCode text parts are complete messages.
                    let previous = self.report.len();
                    if previous > 0 && !self.report.ends_with('\n') && !part.starts_with('\n') {
                        self.report.push('\n');
                    }
                    if self.after_tool == previous {
                        self.after_tool = self.report.len();
                    }
                    self.report.push_str(part);
                }
            }
            "tool_use" | "tool_call" => self.after_tool = self.report.len(),
            "step_finish" => add_token_counts(&mut self.usage, &frame["part"]["tokens"]),
            "error" | "turn.failed" => bail!("provider error"),
            _ => {}
        }
        ensure!(self.report.len() < 2 * 1024 * 1024, "oversize report");
        Ok(())
    }
}

pub async fn execute(
    t: &Integration,
    expected: &Value,
    work: &Path,
    paths: &[String],
    prompt: &str,
    progress: &Reporter,
    before_launch: impl FnOnce() -> Result<()>,
) -> Result<Output> {
    progress.stage("connecting");
    let edit = !paths.is_empty();
    let helper = (cfg!(target_os = "macos") && t.kind == "codex")
        .then(env::current_exe)
        .transpose()?;
    let model = text(&expected["model"])?;
    let level = text(&expected["effort"])?;
    let Prepared {
        recipient,
        executable: exe,
        #[cfg(target_os = "macos")]
        hermes,
        skills,
        codex,
        relay,
        gemini,
        ..
    } = prepare(t, model, level)?;
    ensure!(
        recipient["identity"] == expected["identity"],
        "provider changed after preview"
    );
    let tmp = tempfile::Builder::new().prefix("routes-").tempdir_in(
        if cfg!(target_os = "linux") && t.kind == "codex" {
            "/dev/shm"
        } else {
            "/tmp"
        },
    )?;
    let dir = tmp.path().canonicalize()?;
    let private_home = dir.join("home");
    private(&private_home)?;
    let mut vars = Map::new();
    let sock = dir.join("model.sock");
    let mut server = None;
    let mut port = None;
    let mut proxy = None;
    let bus = dir.join("keyring");
    let project = if cfg!(target_os = "linux") {
        "/project"
    } else {
        work.to_str().context("project path")?
    };
    let home_name = if cfg!(target_os = "linux") {
        "/home/worker".to_owned()
    } else {
        private_home.display().to_string()
    };
    let args = match t.kind.as_str() {
        "codex" => {
            save(
                &private_home.join(".codex/auth.json"),
                codex.context("missing login")?,
            )?;
            let access = if edit { "write" } else { "read" };
            let rules = format!(
                "permissions.worker.filesystem={{\":root\"=\"read\",{}=\"deny\",{}=\"{access}\"}}",
                json!(format!("{home_name}/.codex")),
                json!(project)
            );
            let mut args = [
                "exec",
                "--json",
                "--ephemeral",
                "--ignore-user-config",
                "--skip-git-repo-check",
                "-m",
                model,
                "-c",
                &format!("model_reasoning_effort=\"{level}\""),
                "-c",
                "default_permissions=\"worker\"",
                "-c",
                &rules,
                "-c",
                "approval_policy=\"never\"",
                "-c",
                "web_search=\"disabled\"",
                "--disable",
                "multi_agent",
                "--disable",
                "shell_snapshot",
                "--disable",
                "apps",
                "--disable",
                "plugins",
                "--disable",
                "browser_use",
            ]
            .map(String::from)
            .to_vec();
            if let Some(binary) = &helper {
                // A nested sandbox-exec cannot run inside the Darwin worker.
                // Supply only file operations on the staged copy to Codex.
                let mut tools = vec!["list_files", "read_file"];
                if edit {
                    tools.push("write_file");
                }
                let approvals = tools
                    .iter()
                    .map(|name| format!("{name}={{approval_mode=\"approve\"}}"))
                    .collect::<Vec<_>>()
                    .join(",");
                let definition = format!(
                    "mcp_servers.snapshot={{command={},args={},cwd={},required=true,enabled_tools={},tools={{{approvals}}}}}",
                    json!(binary),
                    json!(["_files", json!(paths).to_string()]),
                    json!(project),
                    json!(tools)
                );
                args.extend(
                    [
                        "--disable",
                        "shell_tool",
                        "-c",
                        "project_doc_max_bytes=0",
                        "-c",
                        &definition,
                    ]
                    .map(String::from),
                );
            }
            args.push("-".into());
            args
        }
        "agy" => {
            proxy = antigravity::bus(&bus)?;
            antigravity::acp_args(t, &private_home, gemini, &mut vars)?
        }
        _ => {
            let relay = relay.context("missing relay")?;
            let token = relay.token.clone();
            let responses = relay.responses;
            let (p, stop) = relay.start(&sock).await?;
            port = Some(p);
            server = Some(stop);
            let base = format!("http://127.0.0.1:{p}/v1");
            if t.kind == "hermes" {
                let prof = private_home.join(".hermes/profiles/work");
                let tools = if skills.is_some() {
                    vec!["file", "skills", "no_mcp"]
                } else {
                    vec!["file", "no_mcp"]
                };
                let mut settings = json!({"model":{"provider":"route","default":model,"base_url":base},"providers":{"route":{"name":"route","model":model,"base_url":base,"key_env":"ROUTE_KEY","api_mode":if responses{"codex_responses"}else{"chat_completions"},"discover_models":false}},"agent":{"reasoning_effort":level},"auxiliary":{"title_generation":{"enabled":false}},"platform_toolsets":{"acp":tools},"memory":{"memory_enabled":false,"user_profile_enabled":false}});
                if t.codex_login {
                    settings["model"]["provider"] = json!("openai-codex");
                    settings.as_object_mut().unwrap().remove("providers");
                    // This is the disposable local bearer, never the upstream login.
                    save(
                        &prof.join("auth.json"),
                        json!({"providers":{"openai-codex":{"tokens":{
                            "access_token":token, "refresh_token":"local-only"
                        }}}}),
                    )?;
                    vars.insert("HERMES_CODEX_BASE_URL".into(), base.clone());
                } else {
                    // ACP reads the named provider's api_key even when key_env
                    // is set. Only the disposable local bearer goes here.
                    settings["providers"]["route"]["api_key"] = json!(token);
                    vars.insert("ROUTE_KEY".into(), token);
                }
                save(&prof.join("config.yaml"), settings)?;
                if cfg!(target_os = "macos")
                    && let Some(skills) = &skills
                {
                    std::os::unix::fs::symlink(skills, prof.join("skills"))?
                }
                vec!["-p".into(), "work".into(), "acp".into()]
            } else {
                let mut perms = vec![json!({"action":"*","resource":"*","effect":"deny"})];
                for act in ["read", "glob", "grep", "edit"] {
                    if act != "edit" || edit {
                        perms.push(json!({"action":act,"resource":"*","effect":"allow"}))
                    }
                }
                let wire = relay::wire_model(&t.kind, model)?;
                save(
                    &private_home.join(".config/opencode/opencode.json"),
                    json!({"model":format!("route/{wire}"),"share":"disabled","providers":{"route":{"package":"@opencode/ai/providers/openai-compatible","name":"Route","models":{(wire):{"name":wire}},"settings":{"baseURL":base,"apiKey":token}}},"permissions":perms}),
                )?;
                vec![
                    "run".into(),
                    "--standalone".into(),
                    "-m".into(),
                    format!("route/{wire}"),
                    "--format".into(),
                    "json".into(),
                ]
            }
        }
    };
    let launch = Launch {
        home: &private_home,
        work,
        exe: &exe,
        args,
        env: vars,
        edit,
        relay: server.as_ref().map(|_| sock.as_path()),
        port,
        skills: skills.as_deref(),
        snapshot_helper: helper.as_deref(),
        google_login: t.google_login,
        keyring: proxy.as_ref().map(|_| bus.as_path()),
    };
    #[cfg(target_os = "macos")]
    let (command, acp) = if let Some(runtime) = hermes {
        // The managed ACP frontend connects to a shared gateway. Instead,
        // run Hermes itself in this private home through the same relay.
        let mut launch = launch;
        launch.env.insert(
            "HERMES_HOME".into(),
            format!("{home_name}/.hermes/profiles/work"),
        );
        launch.env.insert(
            "HERMES_INSTALL_STATE_DIR".into(),
            format!("{home_name}/install"),
        );
        launch.args = vec![
            "-I".into(),
            "-B".into(),
            "-c".into(),
            include_str!("hermes.py").into(),
            runtime.source().to_str().context("Hermes path")?.into(),
        ];
        (runtime.command(launch)?, false)
    } else {
        (ar_sandbox::command(launch)?, true)
    };
    #[cfg(target_os = "linux")]
    let (command, acp) = (ar_sandbox::command(launch)?, true);
    before_launch()?;
    let mut child = Command::from(command)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()?;
    #[cfg(target_os = "macos")]
    let _group = ar_sandbox::ProcessGroup(child.id().context("missing guard PID")?);
    let mut stdin = child.stdin.take().unwrap();
    let mut lines = BufReader::new(child.stdout.take().unwrap());
    if acp && matches!(t.kind.as_str(), "hermes" | "agy") {
        let output = acp::run(
            &mut stdin,
            &mut lines,
            t,
            (model, level),
            edit,
            (project, prompt),
            progress,
        )
        .await?;
        let _ = child.kill().await;
        return Ok(output);
    }
    // A background descendant may keep stdout open after the CLI has exited.
    // Reap the group on guard exit while still draining buffered result frames.
    let exit = async {
        let status = child.wait().await?;
        #[cfg(target_os = "macos")]
        drop(_group);
        ensure!(status.success(), "worker failed");
        Ok(())
    };
    let output = async {
        stdin.write_all(prompt.as_bytes()).await?;
        drop(stdin);
        progress.stage("waiting");
        let mut output = Output::default();
        while let Some(frame) = next_frame(&mut lines, FRAME_MAX).await? {
            progress.cli(&frame);
            output.cli_event(&frame)?;
        }
        ensure!(!output.report.is_empty(), "empty result");
        Ok(output)
    };
    let ((), result) = tokio::try_join!(exit, output)?;
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn framed_reads_stop_before_the_writer_closes() {
        let mut reader = BufReader::new(&b"true\n{}\r\n1234"[..]);
        for expected in [json!(true), json!({}), json!(1234)] {
            assert_eq!(next_frame(&mut reader, 4).await.unwrap(), Some(expected));
        }
        assert!(next_frame(&mut reader, 4).await.unwrap().is_none());
        let (mut writer, input) = tokio::io::duplex(64);
        writer.write_all(b"12345").await.unwrap();
        let mut reader = BufReader::new(input);
        let err = tokio::time::timeout(
            std::time::Duration::from_secs(2),
            next_frame(&mut reader, 4),
        )
        .await
        .unwrap()
        .unwrap_err();
        assert_eq!(err.to_string(), "oversized frame");
    }

    #[test]
    fn opencode_keeps_distinct_parts_and_a_clean_review_suffix() -> Result<()> {
        let mut out = Output::default();
        for frame in [
            json!({"type":"text","part":{"text":"Читаю"}}),
            json!({"type":"text","part":{"text":"Second part"}}),
            json!({"type":"tool_use"}),
            json!({"type":"text","part":{"text":"  "}}),
            json!({"type":"text","part":{"text":"[]"}}),
            json!({"type":"text","part":{"text":""}}),
        ] {
            out.cli_event(&frame)?;
        }
        assert_eq!(out.report, "Читаю\nSecond part\n[]");
        assert_eq!(&out.report[out.after_tool..], "[]");
        Ok(())
    }

    #[test]
    fn step_totals_keep_missing_counts_and_saturate() -> Result<()> {
        let mut out = Output::default();
        for tokens in [
            json!({"input": u64::MAX,"output": 1,"cache":{"read":2}}),
            json!({"input": 1, "output": -1, "cache":{"write":3},"other":"ignored"}),
            Value::Null,
        ] {
            out.cli_event(&json!({"type":"step_finish","part":{"tokens":tokens}}))?;
        }
        assert_eq!(
            out.usage,
            json!({"input":u64::MAX,"output":1,"cache":{"read":2,"write":3}})
        );
        Ok(())
    }
}
