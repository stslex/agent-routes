//! Resolve the account and list models without opening a project or sending a prompt.
use super::*;
use acp::ModelCatalog;
use std::process::{Child, Command};
use std::time::Duration;

pub struct Bus(Child);
impl Drop for Bus {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

pub fn bus(socket: &Path) -> Result<Option<Bus>> {
    if !cfg!(target_os = "linux") {
        return Ok(None);
    }
    // SAFETY: geteuid has no preconditions and returns the process identity,
    // independent of the owner of the configured home directory.
    let uid = unsafe { libc::geteuid() };
    let addr = format!("unix:path=/run/user/{uid}/bus");
    let proxy = Bus(Command::new(which("xdg-dbus-proxy")?)
        // Also stop if the panel engine exits before Bus::drop can run.
        // The child's stdout pipe stays open for the lifetime of Bus.
        .arg("--fd=1")
        .arg(addr)
        .arg(socket)
        .args(["--filter", "--talk=org.freedesktop.secrets"])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()?);
    for _ in 0..100 {
        if socket.exists() {
            return Ok(Some(proxy));
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    bail!("keyring unavailable")
}

pub fn executable(path: PathBuf) -> Result<PathBuf> {
    #[cfg(target_os = "macos")]
    if let Some(dir) = path.parent()
        && dir.ends_with(".homebrew-command-wrappers")
    {
        let exe = dir
            .parent()
            .context("missing Antigravity")?
            .join("antigravity");
        ensure!(
            exe.is_file() && !exe.is_symlink(),
            "missing native Antigravity client"
        );
        return Ok(exe);
    }
    Ok(path)
}

pub fn gemini_key() -> Result<String> {
    let key = env::var("GEMINI_API_KEY")?;
    ensure!(!key.is_empty(), "missing credential");
    Ok(key)
}

pub fn acp_args(
    t: &Integration,
    private_home: &Path,
    gemini: Option<String>,
    vars: &mut Map<String>,
) -> Result<Vec<String>> {
    vars.insert("AGY_CLI_DISABLE_AUTO_UPDATE".into(), "true".into());
    let mut args = vec![
        "acp".into(),
        "--include-default-customizations=false".into(),
        "--disable-telemetry".into(),
    ];
    if cfg!(target_os = "macos") {
        if t.google_login {
            args.extend([
                "--gemini-dir".into(),
                private_home.join(".gemini").display().to_string(),
            ]);
        } else {
            vars.insert("GEMINI_API_KEY".into(), gemini.context("missing account")?);
            save(
                &private_home.join(".gemini/antigravity-cli/settings.json"),
                json!({"modelProvider":"gemini"}),
            )?;
        }
    }
    Ok(args)
}

// Scope hints to the installation and login without accessing the keyring on
// cache hits. Only the opaque digest is used as a filename.
fn cache_paths(t: &Integration, exe: &Path) -> (PathBuf, PathBuf) {
    use std::os::unix::fs::MetadataExt;
    let scope = if cfg!(target_os = "macos") && !t.google_login {
        gemini_key().ok().map(hash)
    } else {
        let file = if cfg!(target_os = "macos") {
            "Library/Application Support/Antigravity/credential-user-scope"
        } else {
            ".config/antigravity/credential-user-scope"
        };
        home()
            .join(file)
            .symlink_metadata()
            .ok()
            .map(|m| digest((m.dev(), m.ino(), m.mtime(), m.mtime_nsec(), m.len())))
    };
    let id = |path: &Path| digest((path, &t.profile, t.google_login, &t.keyring_account, &scope));
    let dir = state().join("agy-models-v1");
    // All installations for this login share one generation counter and
    // fallback, while installed clients only see their own model choices.
    (
        dir.join(format!("{}.json", id(exe))),
        dir.join(format!("{}.last", id(Path::new("")))),
    )
}

#[derive(serde::Deserialize, serde::Serialize)]
struct Entry {
    #[serde(default)]
    generation: u64,
    #[serde(flatten)]
    data: ModelCatalog,
}

fn cached(path: &Path, t: &Integration) -> Option<Entry> {
    let entry: Entry = serde_json::from_value(read(path).ok()?).ok()?;
    let data = &entry.data;
    let supported = levels(t);
    if data.models.is_empty()
        || !data.models.iter().all(|id| valid_model(id))
        || !data.model_levels.iter().all(|(name, values)| {
            data.models.contains(name)
                && !values.is_empty()
                && values.iter().all(|v| supported.contains(&v.as_str()))
        })
    {
        return None;
    }
    Some(entry)
}

// Order probes across panel and CLI processes. Never hold the file lock
// while starting ACP. A failed refresh does not invalidate a successful one.
fn reserve(path: &Path) -> Result<u64> {
    let _guard = lock(&path.with_extension("lock"))?;
    let counter = path.with_extension("seq");
    let current = read(&counter)
        .ok()
        .and_then(|v| v.as_u64())
        .unwrap_or_default();
    let committed = read(path)
        .ok()
        .and_then(|v| v["generation"].as_u64())
        .unwrap_or_default();
    let next = current
        .max(committed)
        .checked_add(1)
        .context("invalid cache generation")?;
    save(&counter, next)?;
    Ok(next)
}

fn publish(path: &Path, last: &Path, t: &Integration, entry: &mut Entry) -> Result<()> {
    let _guard = lock(&last.with_extension("lock"))?;
    if let Some(newer) = cached(path, t).filter(|v| v.generation > entry.generation) {
        *entry = newer;
        return Ok(());
    }
    save(path, &*entry)?;
    if cached(last, t).is_none_or(|v| v.generation < entry.generation) {
        save(last, entry)?;
    }
    Ok(())
}

fn show(list: &mut Value, entry: Entry) {
    list["models"] = json!(entry.data.models);
    list["model_levels"] = json!(entry.data.model_levels);
}

pub async fn models(t: &Integration, request: ModelRequest, list: &mut Value) {
    let exe = super::executable(t).ok();
    let (path, last) = cache_paths(t, exe.as_deref().unwrap_or(Path::new("")));
    let Some(exe) = exe else {
        list["available"] = json!(false);
        if let Some(entry) = cached(&last, t) {
            show(list, entry);
        }
        return;
    };
    load_catalog(t, request, &path, &last, list, async {
        // Stay below the desktop protocol's 15-second watchdog.
        let data = tokio::time::timeout(Duration::from_secs(11), probe(&exe, t)).await??;
        ensure!(cache_paths(t, &exe).0 == path, "account changed");
        Ok(data)
    })
    .await;
}

async fn load_catalog(
    t: &Integration,
    request: ModelRequest,
    path: &Path,
    last: &Path,
    list: &mut Value,
    fetch: impl Future<Output = Result<ModelCatalog>>,
) {
    let mut catalog = cached(path, t);
    // Migrate an existing v1 hit without another ACP session.
    if let Some(entry) = &catalog
        && !last.exists()
        && let Ok(_guard) = lock(&last.with_extension("lock"))
        && !last.exists()
        && save(last, entry).is_err()
    {
        list["warning"] = json!("Could not save the model list.");
    }
    if matches!(request, ModelRequest::Refresh)
        || (matches!(request, ModelRequest::Discover) && catalog.is_none())
    {
        let generation = reserve(last);
        match fetch.await {
            Ok(data) => {
                let mut entry = Entry {
                    generation: generation.unwrap_or_default(),
                    data,
                };
                if entry.generation == 0 || publish(path, last, t, &mut entry).is_err() {
                    list["warning"] = json!("Could not save the model list.");
                }
                catalog = Some(entry);
            }
            Err(_) => {
                catalog = cached(path, t).or(catalog);
                list["warning"] =
                    json!("Could not load Antigravity models. Check your sign-in and refresh.");
            }
        }
    }
    if let Some(entry) = catalog {
        show(list, entry);
    }
}

async fn probe(exe: &Path, t: &Integration) -> Result<ModelCatalog> {
    ar_sandbox::preflight()?;
    let mut vars = Map::new();
    let gemini = if cfg!(target_os = "macos") && !t.google_login {
        Some(gemini_key()?)
    } else {
        if t.keyring_account.is_some() {
            let (path, target) = (exe.to_owned(), t.clone());
            tokio::task::spawn_blocking(move || account(&path, &target)).await??;
        }
        None
    };
    let sandbox = Probe::new()?;
    let args = acp_args(t, &sandbox.private_home, gemini, &mut vars)?;
    let command = sandbox.command(t, exe, args, vars)?;
    let cwd = if cfg!(target_os = "linux") {
        "/project"
    } else {
        sandbox.empty.to_str().context("project path")?
    };
    let mut child = tokio::process::Command::from(command)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()?;
    #[cfg(target_os = "macos")]
    let _group = ar_sandbox::ProcessGroup(child.id().context("missing guard PID")?);
    let mut lines = BufReader::new(child.stdout.take().unwrap());
    let result = acp::catalog(child.stdin.as_mut().unwrap(), &mut lines, cwd, t).await;
    let _ = child.kill().await;
    result
}

// Keep the isolated directories and keyring proxy alive for the entire probe.
struct Probe {
    empty: PathBuf,
    private_home: PathBuf,
    socket: PathBuf,
    proxy: Option<Bus>,
    _temp: tempfile::TempDir,
}

impl Probe {
    fn new() -> Result<Self> {
        let temp = tempfile::Builder::new()
            .prefix("routes-check-")
            .tempdir_in("/tmp")?;
        let dir = temp.path().canonicalize()?;
        let empty = dir.join("empty");
        let private_home = dir.join("home");
        private(&empty)?;
        private(&private_home)?;
        let socket = dir.join("keyring");
        let proxy = bus(&socket)?;
        Ok(Self {
            empty,
            private_home,
            socket,
            proxy,
            _temp: temp,
        })
    }

    fn command(
        &self,
        t: &Integration,
        exe: &Path,
        args: Vec<String>,
        env: Map<String>,
    ) -> Result<Command> {
        ar_sandbox::command(Launch {
            home: &self.private_home,
            work: &self.empty,
            exe,
            args,
            env,
            relay: None,
            port: None,
            skills: None,
            snapshot_helper: None,
            edit: false,
            keyring: self.proxy.as_ref().map(|_| self.socket.as_path()),
            google_login: t.google_login,
        })
    }
}

pub fn account(exe: &Path, t: &Integration) -> Result<String> {
    let sandbox = Probe::new()?;
    let mut cmd = sandbox.command(
        t,
        exe,
        vec!["login".into(), "--status".into()],
        Map::from([("AGY_CLI_DISABLE_AUTO_UPDATE".into(), "true".into())]),
    )?;
    let value = fingerprint(&ar_sandbox::probe_output(&mut cmd, 8192)?)?;
    ensure!(
        t.keyring_account.as_ref().is_none_or(|pin| pin == &value),
        "account changed"
    );
    Ok(value)
}
fn fingerprint(bytes: &[u8]) -> Result<String> {
    let status = std::str::from_utf8(bytes)?.trim();
    let re = regex::Regex::new(
        r"^Signed in as ([a-zA-Z0-9_.+-]+@[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)+)(?: \(Google [a-zA-Z0-9_ -]+\))?\.?$",
    )?;
    let captures = re.captures(status).context("cannot verify agy account")?;
    Ok(digest(("agy-login-v1", captures[1].to_ascii_lowercase())))
}

#[test]
fn account_is_unambiguous_and_private() {
    let a = fingerprint(b"Signed in as a@b.test (Google AI)\n").unwrap();
    assert_eq!(a, fingerprint(b"Signed in as A@B.test").unwrap());
    assert!(!a.contains('@'));
    assert!(fingerprint(b"Signed in as a@b.test\nSecond account").is_err());
}

#[tokio::test]
async fn model_cache_is_lazy_and_keeps_the_last_success_on_error() -> Result<()> {
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("models.json");
    let last = dir.path().join("account.last");
    let target = Integration {
        kind: "agy".into(),
        ..Default::default()
    };
    let fetch = |name: &'static str| async move {
        Ok(ModelCatalog {
            models: vec![name.into()],
            model_levels: Map::new(),
        })
    };
    let mut list = json!({});
    load_catalog(
        &target,
        ModelRequest::Cached,
        &path,
        &last,
        &mut list,
        async { panic!("editor ran ACP") },
    )
    .await;
    assert!(!path.exists());
    save(&path, json!({"models":["bad id"],"model_levels":{}}))?;
    load_catalog(
        &target,
        ModelRequest::Discover,
        &path,
        &last,
        &mut list,
        fetch("first"),
    )
    .await;
    assert_eq!(list["models"], json!(["first"]));
    let mut reopened = json!({});
    load_catalog(
        &target,
        ModelRequest::Discover,
        &path,
        &last,
        &mut reopened,
        async { panic!("reopened ACP") },
    )
    .await;
    assert_eq!(reopened, list);
    load_catalog(
        &target,
        ModelRequest::Refresh,
        &path,
        &last,
        &mut reopened,
        fetch("second"),
    )
    .await;
    assert_eq!(reopened["models"], json!(["second"]));
    let mut offline = json!({});
    load_catalog(
        &target,
        ModelRequest::Refresh,
        &path,
        &last,
        &mut offline,
        async { bail!("private message") },
    )
    .await;
    assert_eq!(offline["models"], json!(["second"]));
    assert!(offline["warning"].is_string() && !offline.to_string().contains("private message"));
    assert_eq!(cached(&path, &target).unwrap().data.models, ["second"]);
    Ok(())
}

#[tokio::test]
async fn later_success_wins_over_slow_discovery_and_slow_refresh() -> Result<()> {
    let dir = tempfile::tempdir()?;
    let last = dir.path().join("account.last");
    let target = Integration {
        kind: "agy".into(),
        ..Default::default()
    };
    for (i, request) in [ModelRequest::Discover, ModelRequest::Refresh]
        .into_iter()
        .enumerate()
    {
        let path = dir.path().join(format!("{i}.json"));
        let mut slow = json!({});
        let catalog = |id: &str| ModelCatalog {
            models: vec![id.to_owned()],
            model_levels: Map::new(),
        };
        load_catalog(&target, request, &path, &last, &mut slow, async {
            let mut fast = json!({});
            load_catalog(
                &target,
                ModelRequest::Refresh,
                &path,
                &last,
                &mut fast,
                async { Ok(catalog("fresh")) },
            )
            .await;
            assert_eq!(fast["models"], json!(["fresh"]));
            if i == 0 {
                Ok(catalog("stale"))
            } else {
                bail!("provider offline")
            }
        })
        .await;
        assert_eq!(slow["models"], json!(["fresh"]));
        assert_eq!(cached(&path, &target).unwrap().data.models, ["fresh"]);
    }
    Ok(())
}

#[test]
fn different_installations_share_only_the_latest_offline_fallback() -> Result<()> {
    let dir = tempfile::tempdir()?;
    let last = dir.path().join("account.last");
    let target = Integration {
        kind: "agy".into(),
        ..Default::default()
    };
    let entry = |id: &str| -> Result<Entry> {
        Ok(Entry {
            generation: reserve(&last)?,
            data: ModelCatalog {
                models: vec![id.to_owned()],
                model_levels: Map::new(),
            },
        })
    };
    let mut slow = entry("old-installation")?;
    let mut fast = entry("new-installation")?;
    let old = dir.path().join("old.json");
    publish(&dir.path().join("new.json"), &last, &target, &mut fast)?;
    publish(&old, &last, &target, &mut slow)?;
    assert_eq!(
        cached(&last, &target).unwrap().data.models,
        ["new-installation"]
    );
    assert_eq!(
        cached(&old, &target).unwrap().data.models,
        ["old-installation"]
    );
    Ok(())
}
