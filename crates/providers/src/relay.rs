//! Single destination relay. The sandbox only receives a disposable local token.
use super::*;
use std::sync::Arc;
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
pub struct Relay {
    pub url: String,
    pub token: String,
    pub secret: String,
    pub account: Option<String>,
    pub ca: Option<Vec<u8>>,
    pub proxy: Option<String>,
    pub responses: bool,
    pub model: String,
    pub effort: String,
}
fn env_value(dir: &Path, key: &str) -> String {
    fs::read_to_string(dir.join(".env"))
        .unwrap_or_default()
        .lines()
        .filter_map(|line| line.split_once('='))
        .find(|(k, _)| k.trim() == key)
        .map(|(_, v)| v.trim().trim_matches(['\'', '"']).into())
        .or_else(|| env::var(key).ok())
        .unwrap_or_default()
}
pub fn hermes_dir(t: &Integration) -> PathBuf {
    let dir = home().join(".hermes");
    if matches!(t.profile.as_str(), "" | "default") {
        dir
    } else {
        dir.join("profiles").join(&t.profile)
    }
}
pub fn profile(t: &Integration) -> Result<Value> {
    let dir = hermes_dir(t);
    ensure!(dir.canonicalize()? == dir, "unsafe profile");
    Ok(serde_yaml::from_slice(&fs::read(dir.join("config.yaml"))?)?)
}
pub fn opencode() -> Result<Value> {
    let path = env::var_os("OPENCODE_CONFIG")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            let plain = config().parent().unwrap().join("opencode/opencode.json");
            let commented = plain.with_extension("jsonc");
            if commented.exists() { commented } else { plain }
        });
    ensure!(
        path.is_absolute() && path.is_file() && !path.is_symlink(),
        "invalid OpenCode config"
    );
    jsonc(&fs::read_to_string(path)?)
}

fn jsonc(source: &str) -> Result<Value> {
    // Keep quoted URLs and escapes intact. Only discard comments and terminal
    // commas outside strings. This reader never rewrites the client's file.
    let tokens = regex::Regex::new(r#"(?s)"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*.*?\*/"#)?;
    let raw = tokens.replace_all(source, |m: &regex::Captures| {
        if m[0].starts_with('"') {
            m[0].to_owned()
        } else {
            " ".into()
        }
    });
    let commas = regex::Regex::new(r#""(?:\\.|[^"\\])*"|,\s*[}\]]"#)?;
    let cleaned = commas.replace_all(&raw, |m: &regex::Captures| {
        m[0].trim_start_matches(',').to_owned()
    });
    Ok(serde_json::from_str(&cleaned)?)
}

fn account_key(id: &str) -> Result<String> {
    ensure!(
        id.starts_with(|c: char| c.is_ascii_alphanumeric())
            && id
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c)),
        "invalid provider ID"
    );
    let data = env::var_os("XDG_DATA_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| home().join(".local/share"))
        .join("opencode");
    ensure!(data.is_absolute(), "invalid OpenCode data directory");
    if data.join("opencode.db").try_exists()? {
        // Never fall back to a potentially stale auth.json when the client has
        // an active account database. Only the local adapter sees this reply.
        let mut cmd = std::process::Command::new(which("opencode")?);
        cmd.env_clear()
            .current_dir("/")
            .args(["auth", "export", id, "--standalone"]);
        for key in [
            "PATH",
            "HOME",
            "XDG_CONFIG_HOME",
            "XDG_DATA_HOME",
            "XDG_STATE_HOME",
            "OPENCODE_CONFIG",
        ] {
            if let Some(value) = env::var_os(key) {
                cmd.env(key, value);
            }
        }
        let accounts: Value =
            serde_json::from_slice(&ar_sandbox::probe_output(&mut cmd, 1024 * 1024)?)?;
        let mut active = accounts
            .as_array()
            .context("unexpected account list")?
            .iter()
            .filter(|a| a["integrationID"] == id && a["active"] == true);
        let row = active.next().context("no active account")?;
        ensure!(
            active.next().is_none() && row["value"]["type"] == "key",
            "ambiguous or unsupported account"
        );
        return Ok(text(&row["value"]["key"])?.to_owned());
    }
    let auth = read(&data.join("auth.json"))?;
    ensure!(auth[id]["type"] == "api", "no active OpenCode API account");
    Ok(text(&auth[id]["key"])?.to_owned())
}

fn responses_proxy() -> Option<String> {
    let setting = |key: &str| {
        env::var(key.to_lowercase())
            .or_else(|_| env::var(key))
            .unwrap_or_default()
    };
    let host = "api.openai.com";
    let bypass = setting("NO_PROXY").split(',').any(|value| {
        let name = value.trim().trim_start_matches('.').to_ascii_lowercase();
        name == "*" || name == host || host.ends_with(&format!(".{name}"))
    });
    let proxy = setting("HTTPS_PROXY");
    (!bypass && !proxy.is_empty()).then_some(proxy)
}
/// Only OpenCode's catalog IDs include a local routing prefix. The HTTP model
/// remains the full suffix, including any slashes in the provider's own ID.
pub(super) fn wire_model<'a>(kind: &str, model: &'a str) -> Result<&'a str> {
    if matches!(kind, "opencode" | "zai") {
        let (provider, id) = model.split_once('/').context("use provider/model")?;
        ensure!(!provider.is_empty() && !id.is_empty(), "use provider/model");
        Ok(id)
    } else {
        Ok(model)
    }
}

impl Relay {
    pub fn resolve(t: &Integration, model: &str, level: &str) -> Result<Self> {
        let mut account = None;
        let mut responses = false;
        let mut ca = None;
        let (url, secret) = if t.codex_login {
            ensure!(
                cfg!(target_os = "macos"),
                "Hermes Codex login requires macOS"
            );
            let auth = login()?;
            let tokens = &auth["tokens"];
            responses = true;
            account = Some(text(&tokens["account_id"])?.to_owned());
            (
                "https://chatgpt.com/backend-api/codex".to_owned(),
                text(&tokens["access_token"])?.into(),
            )
        } else if t.kind == "hermes" {
            let dir = hermes_dir(t);
            let v = profile(t)?;
            let selected = &v["model"];
            let name = text(&selected["provider"])?;
            let expand = |source: &str| {
                regex::Regex::new(r"\$\{(?:env:)?(\w+)\}")
                    .unwrap()
                    .replace_all(source, |m: &regex::Captures| env_value(&dir, &m[1]))
                    .to_string()
            };
            if name == "openai-api" && selected["api_mode"] == "codex_responses" {
                responses = true;
                ensure!(
                    selected["default"] == model
                        && text(&selected["base_url"])?.trim_end_matches('/')
                            == "https://api.openai.com/v1",
                    "invalid Responses provider"
                );
                (
                    "https://api.openai.com/v1".into(),
                    env_value(&dir, "OPENAI_API_KEY"),
                )
            } else {
                let entry = &v["providers"][name.trim_start_matches("custom:")];
                ensure!(
                    entry["api_mode"].as_str().unwrap_or("chat_completions") == "chat_completions"
                        && (selected["default"] == model
                            || entry["model"] == model
                            || entry["models"].get(model).is_some()),
                    "model unavailable in profile"
                );
                if let Some(p) = entry["ssl_ca_cert"].as_str() {
                    ca = Some(fs::read(expand(p))?)
                }
                (
                    expand(text(&entry["base_url"])?),
                    env_value(&dir, text(&entry["key_env"])?),
                )
            }
        } else {
            let (id, m) = model.split_once('/').context("use provider/model")?;
            if t.kind == "zai" {
                let url = match id {
                    "zai" => "https://api.z.ai/api/paas/v4",
                    "zai-coding-plan" => "https://api.z.ai/api/coding/paas/v4",
                    _ => anyhow::bail!("unknown Z.ai endpoint"),
                };
                (
                    url.to_string(),
                    match env::var("ZAI_API_KEY") {
                        Ok(key) => key,
                        Err(_) => account_key(id)?,
                    },
                )
            } else {
                let v = opencode()?;
                let provider = &v["providers"][id];
                let row = &provider["models"][m];
                ensure!(
                    provider["package"] == "@opencode/ai/providers/openai-compatible"
                        && row.is_object()
                        && row["modelID"].as_str().unwrap_or(m) == m
                        && row.get("package").is_none(),
                    "unsupported OpenCode model"
                );
                if let Some(p) = env::var_os("AGENT_ROUTES_OPENCODE_CA")
                    .or_else(|| env::var_os("NODE_EXTRA_CA_CERTS"))
                {
                    ca = Some(fs::read(p)?)
                }
                let settings = &provider["settings"];
                let key = settings["apiKey"].as_str().unwrap_or_default();
                let token = if let Some(name) =
                    key.strip_prefix("{env:").and_then(|k| k.strip_suffix('}'))
                {
                    env::var(name)?
                } else if settings["apiKey"].is_null() {
                    account_key(id)?
                } else {
                    key.to_string()
                };
                (text(&settings["baseURL"])?.into(), token)
            }
        };
        ensure!(
            !secret.is_empty() && !secret.starts_with(['$', '{']),
            "missing credential"
        );
        let u = reqwest::Url::parse(&url)?;
        ensure!(
            u.scheme() == "https"
                && u.host_str().is_some()
                && u.username().is_empty()
                && u.password().is_none()
                && u.query().is_none()
                && u.fragment().is_none(),
            "invalid HTTPS destination"
        );
        let proxy = match t.proxy.as_str() {
            "" | "default" if responses && !t.codex_login => responses_proxy(),
            "" | "default" | "direct" => None,
            s => Some(if let Some(k) = s.strip_prefix('@') {
                env::var(format!(
                    "AGENT_ROUTES_PROXY_{}",
                    k.to_uppercase().replace('-', "_")
                ))?
            } else {
                s.into()
            }),
        };
        if let Some(p) = &proxy {
            let v = reqwest::Url::parse(p)?;
            ensure!(
                v.scheme() == "http"
                    && matches!(v.host_str(), Some("localhost" | "127.0.0.1" | "[::1]"))
                    && v.password().is_none()
                    && v.username().is_empty()
                    && v.query().is_none()
                    && v.fragment().is_none()
                    && v.path() == "/"
                    && v.port_or_known_default().is_some_and(|p| p > 0),
                "loopback proxy required"
            );
        }
        Ok(Self {
            url,
            secret,
            account,
            ca,
            proxy,
            model: wire_model(&t.kind, model)?.into(),
            effort: level.into(),
            responses,
            token: uid(),
        })
    }
    async fn serve(self: Arc<Self>, mut io: impl AsyncRead + AsyncWrite + Unpin) -> Result<()> {
        let mut header = Vec::new();
        while !header.ends_with(b"\r\n\r\n") {
            ensure!(header.len() < 16384, "headers");
            header.push(io.read_u8().await?)
        }
        let h = std::str::from_utf8(&header)?;
        let suffix = if self.responses {
            "/responses"
        } else {
            "/chat/completions"
        };
        ensure!(
            h.starts_with(&format!("POST /v1{suffix} HTTP/1.")),
            "path refused"
        );
        let field = |key: &str| {
            h.lines()
                .filter_map(|s| s.split_once(':'))
                .find(|(name, _)| name.eq_ignore_ascii_case(key))
                .map(|(_, v)| v.trim())
        };
        ensure!(
            field("Authorization") == Some(format!("Bearer {}", self.token).as_str()),
            "unauthorized"
        );
        let len = field("Content-Length")
            .context("length")?
            .parse::<usize>()?;
        ensure!(len <= 32 * 1024 * 1024, "oversize");
        let mut buf = vec![0; len];
        io.read_exact(&mut buf).await?;
        let mut data: Value = serde_json::from_slice(&buf)?;
        ensure!(data["model"] == self.model, "model mismatch");
        if self.responses {
            ensure!(
                data["tools"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .all(|t| t["type"] == "function")
                    && (data["reasoning"].is_null() || data["reasoning"].is_object()),
                "invalid tools"
            );
            data["store"] = json!(false);
            data["reasoning"]["effort"] = json!(self.effort);
        } else if self.effort != "default" {
            data["reasoning_effort"] = json!(self.effort)
        }
        let mut builder = reqwest::Client::builder()
            .https_only(true)
            .redirect(reqwest::redirect::Policy::none())
            .timeout(std::time::Duration::from_secs(180))
            .no_proxy();
        if let Some(p) = &self.proxy {
            builder = builder.proxy(reqwest::Proxy::https(p)?);
        }
        if let Some(bytes) = &self.ca {
            for cert in reqwest::Certificate::from_pem_bundle(bytes)? {
                builder = builder.add_root_certificate(cert);
            }
        }
        let mut req = builder
            .build()?
            .post(format!("{}{suffix}", self.url.trim_end_matches('/')))
            .bearer_auth(&self.secret)
            .json(&data);
        if let Some(a) = &self.account {
            req = req
                .header("ChatGPT-Account-ID", a)
                .header("originator", "hermes-agent");
        }
        let mut resp = req.send().await?;
        let kind = if resp
            .headers()
            .get("content-type")
            .and_then(|h| h.to_str().ok())
            .is_some_and(|s| s.starts_with("text/event-stream"))
        {
            "text/event-stream"
        } else {
            "application/json"
        };
        io.write_all(
            format!(
                "HTTP/1.1 {}\r\nContent-Type: {kind}\r\nConnection: close\r\n\r\n",
                resp.status()
            )
            .as_bytes(),
        )
        .await?;
        if resp.status().is_success() {
            while let Some(chunk) = resp.chunk().await? {
                io.write_all(&chunk).await?
            }
        }
        Ok(())
    }
    pub async fn start(self, path: &Path) -> Result<(u16, Stop)> {
        let r = Arc::new(self);
        #[cfg(target_os = "linux")]
        let (listener, port) = (tokio::net::UnixListener::bind(path)?, 5147);
        #[cfg(target_os = "macos")]
        let (listener, port) = {
            let _ = path;
            let l = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
            let p = l.local_addr()?.port();
            (l, p)
        };
        Ok((
            port,
            Stop(tokio::spawn(async move {
                let mut tasks = tokio::task::JoinSet::new();
                while let Ok((io, _)) = listener.accept().await {
                    tasks.spawn(r.clone().serve(io));
                    while tasks.try_join_next().is_some() {}
                }
            })),
        ))
    }
}
pub struct Stop(tokio::task::JoinHandle<()>);
impl Drop for Stop {
    fn drop(&mut self) {
        self.0.abort()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn commented_provider_settings_preserve_urls() {
        let v = jsonc(
            r#"{/* local */ "url": "https://example.invalid/a,}", // note
                        "models": ["test",],}"#,
        )
        .unwrap();
        assert_eq!(v["url"], "https://example.invalid/a,}");
        assert_eq!(v["models"], json!(["test"]));
        assert!(jsonc("{/* unfinished").is_err());
    }
    #[test]
    fn wire_ids_match_client_requests() {
        for kind in ["opencode", "zai"] {
            assert_eq!(wire_model(kind, "office/demo").unwrap(), "demo");
            assert_eq!(
                wire_model(kind, "office/vendor/model").unwrap(),
                "vendor/model"
            );
            assert!(wire_model(kind, "office/").is_err());
        }
        assert_eq!(wire_model("hermes", "office/demo").unwrap(), "office/demo");
    }
}
