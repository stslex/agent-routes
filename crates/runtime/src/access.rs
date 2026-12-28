//! Explicit, desktop-managed project scopes. Neither a catalog entry nor a
//! command's generated instructions can mint a permission.
use super::*;

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Grant {
    id: String,
    root: Value,
    team: String,
    key: String,
    model: String,
    client: String,
    provider: String,
    profile: String,
    binding: String,
    full_snapshot: bool,
    diff: bool,
    patch: bool,
}

impl Grant {
    fn view(&self) -> Value {
        json!({
            "path": self.root["path"], "team":self.team, "key":self.key, "model":self.model,
            "client":self.client, "provider":self.provider, "profile":self.profile,
            "account":self.binding.chars().take(12).collect::<String>(),
            "full_snapshot":self.full_snapshot, "diff":self.diff, "patch":self.patch
        })
    }

    fn same_slot(&self, other: &Self) -> bool {
        self.team == other.team
            && self.key == other.key
            && self.model == other.model
            && self.root["path"] == other.root["path"]
    }
}

fn file() -> std::path::PathBuf {
    config().join("project-permissions-v2.json")
}

fn load() -> Result<Vec<Grant>> {
    let path = file();
    if !path.try_exists()? {
        return Ok(vec![]);
    }
    Ok(serde_json::from_value(read(&path)?)?)
}

fn entries(grants: &[Grant]) -> Value {
    Value::Array(
        grants
            .iter()
            .map(|g| {
                let mut v = g.view();
                if !g.id.is_empty() {
                    v["id"] = json!(g.id);
                }
                v
            })
            .collect(),
    )
}

fn candidates(req: &Value) -> Result<Vec<Grant>> {
    let team = field(req, "team")?;
    ensure!(
        matches!(team, "work" | "personal"),
        "choose work or personal"
    );
    let key = field(req, "key")?;
    let c = catalog::saved()?;
    let t = c.targets.get(key).context("unknown integration")?;
    let root = ws::root(Path::new(field(req, "path")?))?;
    let models: Vec<String> = serde_json::from_value(req["models"].clone())?;
    ensure!(
        (1..=64).contains(&models.len())
            && models.iter().collect::<BTreeSet<_>>().len() == models.len(),
        "choose distinct model IDs"
    );
    let options = providers::models(t);
    let mut grants = Vec::new();
    // Antigravity's login status is shared by every model. Probe it once
    // per preview or save, even for long lists of model IDs.
    ensure!(
        models.iter().all(|m| providers::valid_model(m)),
        "invalid model or effort"
    );
    let google = (t.kind == "agy")
        .then(|| providers::resolve_access(t, &models[0], "default"))
        .transpose()?;
    for model in models {
        let levels = options["model_levels"]
            .get(&model)
            .unwrap_or(&options["levels"]);
        let level = levels[0].as_str().context("unsupported model effort")?;
        let (recipient, binding) = match &google {
            Some(account) => account.clone(),
            None => providers::resolve_access(t, &model, level)?,
        };
        grants.push(Grant {
            id: String::new(),
            root: root.clone(),
            team: team.into(),
            key: key.into(),
            model,
            client: t.kind.clone(),
            provider: field(&recipient, "provider")?.into(),
            profile: t.profile.clone(),
            binding,
            full_snapshot: req["full_snapshot"] == true,
            diff: req["diff"] == true,
            patch: req["patch"] == true,
        });
    }
    Ok(grants)
}

pub fn panel(req: &Value) -> Result<Value> {
    let action = field(req, "action")?;
    let mut fresh = match action {
        "project_access_list" => return Ok(entries(&load()?)),
        "project_access_preview" | "project_access_grant" => candidates(req)?,
        "project_access_revoke" => vec![],
        _ => bail!("unknown project access action"),
    };
    // Finish local account probes before taking the write lock. Invalidate
    // pending confirmations if another window edited permissions meanwhile.
    let _guard = lock(&config().join(".project-permissions.lock"))?;
    let mut grants = load()?;
    if action == "project_access_revoke" {
        let id = field(req, "grant_id")?;
        let index = grants
            .iter()
            .position(|g| g.id == id)
            .context("unknown project permission")?;
        grants.remove(index);
    } else {
        let token = digest((&fresh, &grants));
        if action == "project_access_preview" {
            return Ok(json!({"entries": entries(&fresh), "token":token}));
        }
        ensure!(
            field(req, "token")? == token,
            "project access preview changed"
        );
        grants.retain(|g| !fresh.iter().any(|f| f.same_slot(g)));
        for g in &mut fresh {
            g.id = uid();
        }
        grants.extend(fresh);
    }
    save(&file(), &grants)?;
    Ok(entries(&grants))
}

// A public alias does not move a workflow between teams. A direct launch
// shared by both sets needs an explicit choice of the enclosing set.
fn team(c: &Catalog, command: &str) -> Option<&'static str> {
    let key = flow::entry(c, command).map_or(command, |(k, _)| k);
    let mut found = None;
    for name in ["work", "personal"] {
        if key == name
            || key.starts_with(&format!("{name}-"))
            || c.workflows
                .get(name)
                .is_some_and(|e| e.graph.workflows.iter().any(|k| k == key))
        {
            if found.is_some() {
                return None;
            }
            found = Some(name);
        }
    }
    found
}

pub(super) struct Project {
    pub root: Value,
    scope_id: String,
    grants: Vec<Grant>,
}

pub(super) fn project(c: &Catalog, command: &str, here: &Value) -> Result<Option<Project>> {
    let Some(team) = team(c, command) else {
        return Ok(None);
    };
    let mut grants = load()?;
    if grants.is_empty() {
        return Ok(None);
    }
    let dir = ws::physical(here)?;
    grants
        .retain(|g| g.team == team && g.root["path"].as_str().is_some_and(|p| dir.starts_with(p)));
    let Some(path) = grants
        .iter()
        .filter_map(|g| g.root["path"].as_str())
        .max_by_key(|s| s.len())
    else {
        return Ok(None);
    };
    // Never fall back to a broader parent when the closest root was replaced.
    let Ok(root) = ws::root(Path::new(path)) else {
        return Ok(None);
    };
    grants.retain(|g| {
        g.root == root
            && c.targets
                .get(&g.key)
                .is_some_and(|t| t.kind == g.client && t.profile == g.profile)
    });
    if grants.is_empty() || catalog::saved().is_err() {
        return Ok(None);
    }
    Ok(Some(Project {
        scope_id: format!("project-{}", digest((team, &root))),
        root,
        grants,
    }))
}

impl Project {
    pub fn view(&self) -> Value {
        Value::Array(
            self.grants
                .iter()
                .map(|g| {
                    let mut v = g.view();
                    v["scope_id"] = json!(self.scope_id);
                    v
                })
                .collect(),
        )
    }

    pub fn selected(self, q: &Request) -> Result<Self> {
        ensure!(
            self.scope_id == q.scope_id && !q.assignments.is_empty(),
            "unapproved project scope"
        );
        Ok(self)
    }

    pub fn authorize(
        &self,
        key: &str,
        model: &str,
        binding: &str,
        permit: &mut Permit,
        patch: bool,
    ) -> Result<Value> {
        let grant = self
            .grants
            .iter()
            .find(|g| g.key == key && g.model == model && g.binding == binding)
            .context("project permission missing for this integration, model or account")?;
        ensure!(
            !permit.full_snapshot || grant.full_snapshot,
            "project permission excludes full snapshot"
        );
        ensure!(
            !permit.diff || grant.diff,
            "project permission excludes diff"
        );
        ensure!(!patch || grant.patch, "project permission excludes patches");
        permit.fingerprints.push(digest(grant));
        Ok(grant.view())
    }
}

/// Keep source restrictions on reports and proposed patches forwarded through
/// inputs. The hashes bind the exact grant versions for each queued worker.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub(super) struct Permit {
    here: Value,
    scope_id: String,
    pub full_snapshot: bool,
    diff: bool,
    fingerprints: Vec<String>,
}

impl Permit {
    pub fn new(here: &Value, q: &Request) -> Self {
        Self {
            here: here.clone(),
            scope_id: q.scope_id.clone(),
            full_snapshot: q.full_snapshot,
            diff: q.diff,
            fingerprints: vec![],
        }
    }

    pub fn inherit(&mut self, prior: &Self, patch: bool) -> Result<()> {
        ensure!(
            self.scope_id == prior.scope_id,
            "project inputs require the same project scope"
        );
        self.full_snapshot |= prior.full_snapshot;
        self.diff |= prior.diff || patch;
        Ok(())
    }

    pub fn recheck(&self, c: &Catalog, cmd: &str, n: usize) -> Result<()> {
        let scope = project(c, cmd, &self.here)?.context("project permission revoked")?;
        ensure!(
            scope.scope_id == self.scope_id
                && scope
                    .grants
                    .iter()
                    .any(|g| digest(g) == self.fingerprints[n - 1]),
            "project permission changed"
        );
        Ok(())
    }
}
