//! Shared domain types. IDs never depend on row numbers or display names.
use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
pub use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    io::Write,
    os::unix::fs::{DirBuilderExt, OpenOptionsExt},
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};
pub type Map<T> = std::collections::BTreeMap<String, T>;

/// OpenCode reports the counters of one step, including nested cache hits
/// and writes. Use the same addition for step totals and worker totals.
pub fn add_token_counts(total: &mut Value, sample: &Value) {
    let Some(fields) = sample
        .as_object()
        .filter(|_| total.is_object() || total.is_null())
    else {
        return;
    };
    for (name, value) in fields {
        if name == "turns" {
            continue;
        }
        if name == "cache"
            && value.is_object()
            && (total[name].is_null() || total[name].is_object())
        {
            for kind in ["read", "write"] {
                if let Some(n) = value[kind].as_u64() {
                    let old = total[name][kind].as_u64().unwrap_or_default();
                    total[name][kind] = json!(old.saturating_add(n));
                }
            }
        } else if let Some(n) = value.as_u64()
            && !total[name].is_object()
        {
            let old = total[name].as_u64().unwrap_or_default();
            total[name] = json!(old.saturating_add(n));
        }
    }
}

pub fn uid() -> String {
    uuid::Uuid::new_v4().simple().to_string()
}
pub fn stable(s: &str) -> String {
    uuid::Uuid::new_v5(&uuid::Uuid::NAMESPACE_URL, s.as_bytes())
        .simple()
        .to_string()
}
pub fn hash(bytes: impl AsRef<[u8]>) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
pub fn digest(t: impl Serialize) -> String {
    hash(serde_json::to_vec(&t).expect("serializable domain data"))
}
pub fn now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as i64
}
pub fn slug(s: &str) -> bool {
    (1..=40).contains(&s.len())
        && s.as_bytes()[0].is_ascii_lowercase()
        && s.bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}
pub fn id(s: &str) -> bool {
    matches!(s.len(), 16 | 32) && s.bytes().all(|b| b.is_ascii_hexdigit())
}
pub fn home() -> PathBuf {
    PathBuf::from(env::var_os("HOME").expect("HOME required"))
}
fn xdg(key: &str, default: &str) -> PathBuf {
    env::var_os(key)
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .unwrap_or_else(|| home().join(default))
        .join("agent-routes")
}
pub fn config() -> PathBuf {
    xdg("XDG_CONFIG_HOME", ".config")
}
pub fn state() -> PathBuf {
    xdg("XDG_STATE_HOME", ".local/state")
}

/// Keep the launcher's stable path across an app bundle swap or Nix profile
/// switch. Never discover an executable from a catalog or another process.
pub struct Installation {
    pub launcher: PathBuf,
    pub generation: String,
}

impl Installation {
    pub fn current() -> Result<Self> {
        let exe = env::current_exe()?.canonicalize()?;
        let wrapper = exe.file_name().is_some_and(|s| s == "agent-routes-engine");
        let expected = if wrapper {
            exe.with_file_name("agent-routes")
        } else {
            exe.clone()
        };
        let candidate = if wrapper {
            env::var_os("AGENT_ROUTES_BIN")
        } else {
            env::args_os().next()
        }
        .map(PathBuf::from);
        let matches =
            |p: &PathBuf| p.is_absolute() && p.canonicalize().is_ok_and(|path| path == expected);
        let launcher = match candidate {
            Some(p) if matches(&p) => p,
            Some(p) if !wrapper && p.components().count() == 1 => {
                env::split_paths(&env::var_os("PATH").unwrap_or_default())
                    .map(|dir| dir.join(&p))
                    .find(matches)
                    .unwrap_or(exe)
            }
            _ => exe,
        };
        Ok(Self {
            generation: Self::identity(&launcher)?,
            launcher,
        })
    }

    pub fn identity(path: &Path) -> Result<String> {
        use std::os::unix::fs::MetadataExt;
        let info = fs::metadata(path)?;
        ensure!(info.is_file() && info.mode() & 0o111 != 0, "invalid engine");
        Ok(digest((
            info.dev(),
            info.ino(),
            info.len(),
            info.mtime(),
            info.mtime_nsec(),
        )))
    }
}

pub fn private(dir: &Path) -> Result<()> {
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(dir)?;
    ensure!(!dir.is_symlink() && dir.is_dir(), "unsafe directory");
    Ok(())
}
pub fn read(path: &Path) -> Result<Value> {
    let file = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW)
        .open(path)?;
    ensure!(file.metadata()?.is_file(), "expected a regular file");
    serde_json::from_reader(std::io::BufReader::new(file)).context("invalid document")
}
pub fn atomic(path: &Path, data: &[u8]) -> Result<()> {
    atomic_checked(path, data, || Ok(()))
}
/// Revalidate an optimistic edit after staging and syncing the replacement.
pub fn atomic_checked(path: &Path, data: &[u8], check: impl FnOnce() -> Result<()>) -> Result<()> {
    let parent = path.parent().context("missing parent")?;
    private(parent)?;
    ensure!(!path.is_symlink(), "symlink refused");
    let temp = parent.join(format!(".new-{}", uid()));
    let mut f = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&temp)?;
    let res = (|| -> Result<()> {
        f.write_all(data)?;
        f.sync_all()?;
        check()?;
        fs::rename(&temp, path)?;
        fs::File::open(parent)?.sync_all()?;
        Ok(())
    })();
    if res.is_err() {
        let _ = fs::remove_file(temp);
    }
    res
}

#[test]
fn guarded_write_preserves_edits_during_staging() -> Result<()> {
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("SKILL.md");
    fs::write(&path, "original")?;
    let result = atomic_checked(&path, b"upgrade", || {
        assert_eq!(fs::read_dir(dir.path())?.count(), 2);
        fs::write(&path, "user edit")?;
        ensure!(fs::read_to_string(&path)? == "original", "changed");
        Ok(())
    });
    assert!(result.is_err());
    assert_eq!(fs::read_to_string(&path)?, "user edit");
    assert_eq!(fs::read_dir(dir.path())?.count(), 1);
    Ok(())
}

pub fn save(path: &Path, value: impl Serialize) -> Result<()> {
    atomic(path, &serde_json::to_vec_pretty(&value)?)
}
pub fn lock(path: &Path) -> Result<fs::File> {
    let f = lock_file(path)?;
    f.lock()?;
    Ok(f)
}
pub fn lock_file(path: &Path) -> Result<fs::File> {
    private(path.parent().unwrap())?;
    let f = fs::OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .custom_flags(libc::O_NOFOLLOW)
        .mode(0o600)
        .open(path)?;
    Ok(f)
}
macro_rules! identity {
    ($name:ident) => {
        #[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq, Hash, PartialOrd, Ord)]
        #[serde(transparent)]
        pub struct $name(pub String);
        impl Default for $name {
            fn default() -> Self {
                Self(uid())
            }
        }
        impl std::fmt::Display for $name {
            fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
                self.0.fmt(f)
            }
        }
    };
}
identity!(ParticipantId);
identity!(InvocationId);
identity!(RunId);
identity!(AttemptId);
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Integration {
    pub name: String,
    pub kind: String,
    pub profile: String,
    pub codex_login: bool,
    pub google_login: bool,
    pub proxy: String,
    pub keyring_account: Option<String>,
}
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Participant {
    pub id: ParticipantId,
    pub integration: String,
    pub name: String,
    pub specialization: String,
    pub instructions: String,
    pub model: Option<String>,
    pub effort: Option<String>,
    pub phase_effort: Map<String>,
    pub levels: Vec<String>,
    pub group: Option<String>,
    pub phases: Vec<String>,
}
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Route {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub key: Option<String>,
    pub name: String,
    pub participants: Vec<Participant>,
    #[serde(default = "yes")]
    pub enabled: bool,
    pub public_instructions: String,
    pub limit: Option<u32>,
    pub calls: Option<u32>,
    pub groups: Map<u32>,
}
impl Route {
    pub fn identity(&self) -> String {
        self.key.clone().unwrap_or_else(|| self.roster_identity())
    }

    /// The identity seen by readers of a keyless v2 route.
    pub fn roster_identity(&self) -> String {
        let mut ids: Vec<_> = self.participants.iter().map(|p| p.id.0.as_str()).collect();
        ids.sort_unstable();
        stable(&format!("route/{}", ids.join("/")))
    }
}
fn yes() -> bool {
    true
}
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Step {
    pub id: String,
    pub phase: String,
    pub outcome: String,
    pub acceptance: String,
    pub lead: bool,
    pub participants: Vec<Participant>,
    pub routes: Vec<String>,
    pub requires: Vec<String>,
    pub reads: Vec<String>,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub project_with_diff: bool,
    pub writes: Vec<String>,
    pub host_paths: bool,
    pub reviews: Option<String>,
    #[serde(default = "yes")]
    pub independent: bool,
    pub legacy_native: bool,
    pub legacy_optional: bool,
}
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Graph {
    pub kind: String,
    pub description: String,
    pub nodes: Vec<Step>,
    pub workflows: Vec<String>,
    pub limit: Option<u32>,
    pub calls: Option<u32>,
    pub groups: Map<u32>,
}
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Entry {
    #[serde(default = "uid")]
    pub key: String,
    pub name: String,
    pub graph: Graph,
    pub layout: Map<(i32, i32)>,
    pub installed: bool,
    pub conflict_name: Option<String>,
    pub variants: Vec<Graph>,
}
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Catalog {
    pub version: u8,
    pub name: String,
    pub targets: Map<Integration>,
    pub routes: Map<Route>,
    pub workflows: Map<Entry>,
    pub timeout_minutes: u32,
    pub tray: bool,
    #[serde(default)]
    pub notices: Vec<String>,
}
pub fn model_key(m: &str) -> String {
    let lower = m.trim().to_ascii_lowercase();
    let short = lower
        .rsplit('/')
        .next()
        .unwrap_or("")
        .trim_start_matches("custom:route:")
        .trim_start_matches("custom:")
        .trim_start_matches("openai-codex:")
        .trim_start_matches("openai:")
        .trim_start_matches("anthropic:")
        .trim_start_matches("google:")
        .trim_end_matches("-latest");
    if short.starts_with("gpt-") && short.len() > 11 && short.is_ascii() {
        let (base, tail) = short.split_at(short.len() - 11);
        if tail.bytes().enumerate().all(|(i, b)| {
            if [0, 5, 8].contains(&i) {
                b == b'-'
            } else {
                b.is_ascii_digit()
            }
        }) {
            return base.into();
        }
    }
    short.to_string()
}
pub fn phase(p: &str) -> bool {
    matches!(p, "implement" | "investigate" | "review")
}
pub fn relative(s: &str) -> bool {
    !s.is_empty()
        && !s.contains(['\\', '*', '?', '\0'])
        && s.split('/').all(|p| !matches!(p, "" | "." | ".."))
}
