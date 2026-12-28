//! Single destination relay. The sandbox only receives a disposable local token.
use super::*;
use http_body_util::{BodyExt, Limited};
use hyper::{Response, StatusCode};
use std::{sync::Arc, time::Duration};
use tokio::io::{AsyncRead, AsyncWrite};

const MAX_CONNECTIONS: usize = 8;
pub(super) const ZAI_CODING_URL: &str = "https://api.z.ai/api/coding/paas/v4";

type Reply = Response<reqwest::Body>;

// Never forward raw upstream errors, profile data or credentials to a worker.
fn failure(status: StatusCode) -> Reply {
    let json = json!({"error":{"message":status.canonical_reason().unwrap_or("Relay error"),"code":status.as_u16()}});
    Response::builder()
        .status(status)
        .header("content-type", "application/json")
        .body(json.to_string().into())
        .expect("static response headers")
}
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
    pub(super) fn resolve(t: &Integration, selection: Selection<'_>) -> Result<Self> {
        let (model, level) = match selection {
            Selection::Model(model, level) => (Some(model), level),
            Selection::Account(_) => (None, ""),
        };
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
                    model.is_none_or(|m| selected["default"] == m)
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
                        && model.is_none_or(|m| selected["default"] == m
                            || entry["model"] == m
                            || entry["models"].get(m).is_some()),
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
            let (id, requested) = match selection {
                Selection::Account(id) => (id, None),
                Selection::Model(name, _) => {
                    let (id, m) = name.split_once('/').context("use provider/model")?;
                    (id, Some(m))
                }
            };
            if t.kind == "zai" {
                let url = match id {
                    "zai" => "https://api.z.ai/api/paas/v4",
                    "zai-coding-plan" => ZAI_CODING_URL,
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
                let supported = |m: &str| {
                    let row = &provider["models"][m];
                    row.is_object()
                        && row["modelID"].as_str().unwrap_or(m) == m
                        && row.get("package").is_none()
                };
                ensure!(
                    provider["package"] == "@opencode/ai/providers/openai-compatible"
                        && match requested {
                            Some(m) => supported(m),
                            None => provider["models"]
                                .as_object()
                                .is_some_and(|rows| rows.keys().any(|m| supported(m))),
                        },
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
            model: model
                .map(|m| wire_model(&t.kind, m))
                .transpose()?
                .unwrap_or_default()
                .into(),
            effort: level.into(),
            responses,
            token: uid(),
        })
    }
    fn prepare_body(&self, bytes: &[u8]) -> Result<Value> {
        let mut data: Value = serde_json::from_slice(bytes)?;
        ensure!(data["model"] == self.model, "model mismatch");
        if self.responses {
            ensure!(
                (data["tools"].is_null()
                    || data["tools"]
                        .as_array()
                        .is_some_and(|tools| tools.iter().all(|t| t["type"] == "function")))
                    && (data["reasoning"].is_null() || data["reasoning"].is_object()),
                "invalid tools"
            );
            data["store"] = json!(false);
            if self.effort == "default" {
                if let Some(reasoning) = data.get_mut("reasoning").and_then(Value::as_object_mut) {
                    reasoning.remove("effort");
                }
            } else {
                data["reasoning"]["effort"] = json!(self.effort);
            }
        } else if self.effort != "default" {
            data["reasoning_effort"] = json!(self.effort);
        } else if let Some(fields) = data.as_object_mut() {
            fields.remove("reasoning_effort");
        }
        Ok(data)
    }

    async fn serve(
        self: Arc<Self>,
        io: impl AsyncRead + AsyncWrite + Unpin + Send + 'static,
    ) -> Result<()> {
        // Hyper handles framing, including chunked uploads and 100-continue.
        // Only poll the request body after validating the path and local token.
        hyper::server::conn::http1::Builder::new()
            .keep_alive(false)
            .half_close(true) // socat can signal the end of the upload before reading the reply.
            .max_buf_size(16 * 1024)
            .timer(hyper_util::rt::TokioTimer::new())
            .header_read_timeout(Duration::from_secs(15))
            .serve_connection(
                hyper_util::rt::TokioIo::new(io),
                hyper::service::service_fn(move |request| {
                    let relay = self.clone();
                    async move {
                        let reply = relay.handle(request).await.unwrap_or_else(failure);
                        Ok::<_, std::convert::Infallible>(reply)
                    }
                }),
            )
            .await?;
        Ok(())
    }

    async fn handle(
        &self,
        request: hyper::Request<hyper::body::Incoming>,
    ) -> std::result::Result<Reply, StatusCode> {
        const LIMIT: usize = 32 * 1024 * 1024;
        let suffix = if self.responses {
            "/responses"
        } else {
            "/chat/completions"
        };
        if request.method() != hyper::Method::POST
            || request.uri() != format!("/v1{suffix}").as_str()
        {
            return Err(StatusCode::NOT_FOUND);
        }
        let mut auth = request.headers().get_all("authorization").iter();
        if auth.next().and_then(|v| v.to_str().ok()) != Some(&format!("Bearer {}", self.token))
            || auth.next().is_some()
        {
            return Err(StatusCode::UNAUTHORIZED);
        }
        if request
            .headers()
            .get("content-length")
            .and_then(|v| v.to_str().ok())
            .and_then(|n| n.parse::<u64>().ok())
            .is_some_and(|n| n > LIMIT as u64)
        {
            return Err(StatusCode::PAYLOAD_TOO_LARGE);
        }
        let body = tokio::time::timeout(
            Duration::from_secs(30),
            Limited::new(request.into_body(), LIMIT).collect(),
        )
        .await
        .map_err(|_| StatusCode::REQUEST_TIMEOUT)?
        .map_err(|e| {
            if e.is::<http_body_util::LengthLimitError>() {
                StatusCode::PAYLOAD_TOO_LARGE
            } else {
                StatusCode::BAD_REQUEST
            }
        })?;
        let data = self
            .prepare_body(&body.to_bytes())
            .map_err(|_| StatusCode::BAD_REQUEST)?;
        self.forward(suffix, data)
            .await
            .map_err(|_| StatusCode::BAD_GATEWAY)
    }

    async fn forward(&self, suffix: &str, data: Value) -> Result<Reply> {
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
        let resp = req.send().await?;
        if !resp.status().is_success() {
            return Ok(failure(resp.status()));
        }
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
        Ok(Response::builder()
            .status(resp.status())
            .header("content-type", kind)
            .body(resp.into())?)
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
            Stop(tokio::spawn(
                async move { r.listen(|| listener.accept()).await },
            )),
        ))
    }
    async fn listen<I, A, F>(self: Arc<Self>, mut accept: impl FnMut() -> F)
    where
        I: AsyncRead + AsyncWrite + Unpin + Send + 'static,
        F: Future<Output = std::io::Result<(I, A)>>,
    {
        let mut tasks = tokio::task::JoinSet::new();
        loop {
            // Leave overflow in the socket backlog instead of spawning waiting tasks.
            if tasks.len() >= MAX_CONNECTIONS {
                tasks.join_next().await;
            }
            match accept().await {
                Ok((io, _)) => {
                    tasks.spawn(self.clone().serve(io));
                }
                Err(err)
                    if matches!(
                        err.kind(),
                        std::io::ErrorKind::Interrupted
                            | std::io::ErrorKind::ConnectionAborted
                            | std::io::ErrorKind::ConnectionReset
                            | std::io::ErrorKind::WouldBlock
                    ) || matches!(
                        err.raw_os_error(),
                        Some(libc::EMFILE | libc::ENFILE | libc::ENOBUFS | libc::ENOMEM)
                    ) =>
                {
                    tokio::time::sleep(Duration::from_millis(100)).await;
                }
                Err(_) => break,
            }
            while tasks.try_join_next().is_some() {}
        }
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
    use tokio::io::AsyncReadExt;

    fn fixture() -> Relay {
        Relay {
            url: "https://example.invalid".into(),
            token: "local".into(),
            secret: "private".into(),
            account: None,
            ca: None,
            proxy: None,
            responses: true,
            model: "expected".into(),
            effort: "default".into(),
        }
    }

    #[test]
    fn chat_effort_follows_the_preview() {
        let mut r = fixture();
        r.responses = false;
        for value in ["default", "high"] {
            let raw = json!({"model":"expected","reasoning_effort":value}).to_string();
            assert!(
                r.prepare_body(raw.as_bytes())
                    .unwrap()
                    .get("reasoning_effort")
                    .is_none()
            );
        }
        r.effort = "low".into();
        assert_eq!(
            r.prepare_body(br#"{"model":"expected","reasoning_effort":"high"}"#)
                .unwrap()["reasoning_effort"],
            "low"
        );
    }

    #[tokio::test]
    async fn listener_recovers_and_waits_for_a_free_slot() {
        let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel();
        let mut errors = [libc::ECONNABORTED, libc::ECONNRESET, libc::EMFILE].into_iter();
        let task = tokio::spawn(Arc::new(fixture()).listen(move || {
            std::future::ready(if let Some(code) = errors.next() {
                Err(std::io::Error::from_raw_os_error(code))
            } else {
                let (client, server) = tokio::io::duplex(64);
                tx.send(client).unwrap();
                Ok((server, ()))
            })
        }));
        let mut held = Vec::new();
        for _ in 0..MAX_CONNECTIONS {
            held.push(
                tokio::time::timeout(Duration::from_secs(3), rx.recv())
                    .await
                    .unwrap()
                    .unwrap(),
            );
        }
        assert!(
            tokio::time::timeout(Duration::from_millis(50), rx.recv())
                .await
                .is_err()
        );
        held.pop();
        assert!(
            tokio::time::timeout(Duration::from_secs(2), rx.recv())
                .await
                .unwrap()
                .is_some()
        );
        task.abort();
    }

    #[test]
    fn responses_keep_server_defaults_and_validate_tools() {
        let mut r = fixture();
        let raw = br#"{"model":"expected","reasoning":{"effort":"default","summary":"auto"}}"#;
        let out = r.prepare_body(raw).unwrap();
        assert_eq!(out["reasoning"], json!({"summary":"auto"}));
        assert_eq!(out["store"], false);
        assert!(
            r.prepare_body(br#"{"model":"expected","tools":[{"type":"web_search"}]}"#)
                .is_err()
        );
        r.effort = "high".into();
        assert_eq!(r.prepare_body(raw).unwrap()["reasoning"]["effort"], "high");
    }

    #[tokio::test]
    async fn relay_validates_before_continue_and_rejects_bad_chunked_models() {
        for (auth, transfer, status) in [
            ("incorrect", "Transfer-Encoding: chunked", 401),
            ("local", "Content-Length: 33554433", 413),
            ("local", "Transfer-Encoding: chunked", 400),
        ] {
            let (mut client, server) = tokio::io::duplex(8192);
            let task = tokio::spawn(Arc::new(fixture()).serve(server));
            let request = format!(
                "POST /v1/responses HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer {auth}\r\n{transfer}\r\nExpect: 100-continue\r\n\r\n"
            );
            client.write_all(request.as_bytes()).await.unwrap();
            if status == 400 {
                let mut interim = [0; 25];
                tokio::time::timeout(Duration::from_secs(2), client.read_exact(&mut interim))
                    .await
                    .unwrap()
                    .unwrap();
                assert_eq!(&interim, b"HTTP/1.1 100 Continue\r\n\r\n");
                client
                    .write_all(b"9\r\n{\"model\":\r\n8\r\n\"other\"}\r\n0\r\n\r\n")
                    .await
                    .unwrap();
                client.shutdown().await.unwrap();
            }
            let mut response = String::new();
            tokio::time::timeout(Duration::from_secs(2), client.read_to_string(&mut response))
                .await
                .unwrap()
                .unwrap();
            task.await.unwrap().unwrap();
            assert!(
                response.starts_with(&format!("HTTP/1.1 {status} ")),
                "{response}"
            );
            let body: Value =
                serde_json::from_str(response.split_once("\r\n\r\n").unwrap().1).unwrap();
            assert_eq!(body["error"]["code"], status);
            assert!(!response.contains("private"));
        }
    }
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
