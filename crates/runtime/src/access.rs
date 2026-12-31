//! Explicit, desktop-managed project scopes. Neither a catalog entry nor a
//! command's generated instructions can mint a permission.
use super::*;

#[derive(Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Audience {
    // Older v2 rows always represented an exact recipient.
    #[default]
    Model,
    Integration,
    Team,
}

// Public names can change or be reused after deletion. Bind the rule to
// the catalog entry, including when a workflow has a public alias.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
enum CommandRef {
    Route(String),
    Workflow(String),
}

impl CommandRef {
    fn resolve(c: &Catalog, id: &str) -> Option<Self> {
        let command = if let Some(route) = c.routes.get(id) {
            Self::Route(route.identity())
        } else {
            let (_, entry) = flow::entry(c, id).ok()?;
            Self::Workflow(entry.key.clone())
        };
        (command.public_id(c) == Some(id)).then_some(command)
    }

    fn public_id<'a>(&self, c: &'a Catalog) -> Option<&'a str> {
        match self {
            Self::Route(key) => c
                .routes
                .iter()
                .find(|(_, r)| r.enabled && r.identity() == *key)
                .map(|(name, _)| name.as_str()),
            Self::Workflow(key) => {
                let mut matches = c.workflows.iter().filter(|(_, e)| &e.key == key);
                let (name, entry) = matches.next()?;
                if matches.next().is_some()
                    || !entry.variants.is_empty()
                    || flow::check(c, &entry.graph).is_err()
                {
                    return None;
                }
                Some(entry.conflict_name.as_ref().unwrap_or(name))
            }
        }
    }
}

#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Grant {
    id: String,
    root: Value,
    #[serde(default)]
    all_projects: bool,
    #[serde(default)]
    audience: Audience,
    team: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    command: Option<CommandRef>,
    key: String,
    model: String,
    client: String,
    provider: String,
    profile: String,
    binding: String,
    // An integration can route different models to different accounts.
    #[serde(default)]
    accounts: Map<(String, String)>,
    full_snapshot: bool,
    diff: bool,
    patch: bool,
    // Written when a route or target binding requires a newer reader.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    protocol: Option<u8>,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    route_archived: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    suspended_target: Option<catalog::SuspendedTarget>,
}

impl Grant {
    // load() has already validated the protocol. Migrating a 1.0.86 row
    // changes its encoding, but not its ID, recipient, scope or rights.
    fn fingerprint(&self) -> String {
        let mut grant = self.clone();
        grant.protocol = None;
        digest(grant)
    }

    fn missing_target(&self, c: &Catalog) -> bool {
        self.suspended_target == Some(catalog::SuspendedTarget::Unresolved)
            || self.audience != Audience::Team && !c.targets.contains_key(&self.key)
    }

    // A model grant can have several participant aliases. Only show a name
    // when the command has a unique one. Team and integration grants are
    // deliberately broader than any particular model.
    fn catalog_view(&self, c: Option<&Catalog>) -> Value {
        let mut row = self.view();
        if self.audience == Audience::Model {
            let display = c
                .and_then(|c| {
                    // Legacy family grants also cover standalone routes
                    // outside the parent's roster. They have no single alias.
                    self.command.as_ref()?;
                    let t = c.targets.get(&self.key)?;
                    if t.kind != self.client || t.profile != self.profile {
                        return None;
                    }
                    let members = roster(c, self);
                    let mut names = members
                        .get(&self.key)?
                        .iter()
                        .filter(|p| p.model.as_ref().is_none_or(|m| m == &self.model))
                        .map(|p| recipient::display(p, t));
                    let first = names.next()?;
                    names.all(|name| name == first).then_some(first)
                })
                .unwrap_or_default();
            row["recipient_label"] = json!(recipient::label(
                display,
                &self.key,
                &self.provider,
                &self.model
            ));
        }
        row
    }

    fn view(&self) -> Value {
        let mut row = json!({
            "path": self.root["path"], "team":self.team, "key":self.key, "model":self.model,
            "all_projects":self.all_projects,"audience":self.audience,
            "client":self.client, "provider":self.provider, "profile":self.profile,
            "account":short(&self.binding),
            "full_snapshot":self.full_snapshot, "diff":self.diff, "patch":self.patch
        });
        if self.audience == Audience::Integration {
            row["members"] = Value::Array(
                self.accounts
                    .iter()
                    .map(|(binding, (provider, source))| {
                        json!({"key":self.key,"client":self.client,"profile":self.profile,
                       "provider":provider,"source":source,"account":short(binding),"models":[]})
                    })
                    .collect(),
            );
        }
        row
    }

    fn same_slot(&self, other: &Self) -> bool {
        let same_command = match (&self.command, &other.command) {
            (Some(a), Some(b)) => a == b,
            (None, None) => self.team == other.team,
            _ => false,
        };
        same_command
            && self.suspended_target == other.suspended_target
            && self.audience == other.audience
            && self.key == other.key
            && self.model == other.model
            && self.all_projects == other.all_projects
            && self.root["path"] == other.root["path"]
    }

    fn covers(&self, key: &str, model: &str) -> bool {
        match self.audience {
            Audience::Model => self.key == key && self.model == model,
            Audience::Integration => self.key == key,
            Audience::Team => true,
        }
    }
}

pub(super) fn short(binding: &str) -> String {
    binding.chars().take(12).collect()
}

fn file() -> std::path::PathBuf {
    config().join("project-permissions-v2.json")
}

fn load() -> Result<Vec<Grant>> {
    let path = file();
    if !path.try_exists()? {
        return Ok(vec![]);
    }
    let rows: Vec<Grant> = serde_json::from_value(read(&path)?)?;
    ensure!(
        rows.iter().all(|g| g
            .protocol
            .is_none_or(|v| v == catalog::PERMISSIONS_PROTOCOL)),
        "unsupported project permissions protocol"
    );
    Ok(rows)
}

// Follow only the selected command's declared participants and references.
// Invoking a child on its own does not invoke its enclosing set.
fn roster<'a>(c: &'a Catalog, g: &Grant) -> Map<Vec<&'a Participant>> {
    let mut keys = Map::<Vec<&Participant>>::new();
    let mut add = |p: &'a Participant| {
        keys.entry(p.integration.clone()).or_default().push(p);
    };
    let team = match &g.command {
        Some(command) => {
            let Some(id) = command.public_id(c) else {
                return keys;
            };
            id
        }
        None => g.team.as_str(),
    };
    let mut route = |name: &str| {
        if let Some(r) = c.routes.get(name).filter(|r| r.enabled) {
            r.participants.iter().for_each(&mut add);
        }
    };
    route(team);
    let root = if g.command.is_none() {
        route(&format!("{team}-team"));
        Some(team)
    } else {
        flow::entry(c, team).ok().map(|(key, _)| key)
    };
    if let Some(root) = root {
        for (key, entry) in &c.workflows {
            if entry.variants.is_empty() && member_workflow(c, root, key) {
                for step in &entry.graph.nodes {
                    if let Ok(participants) = flow::team(c, None, Some(step)) {
                        for (p, _) in participants {
                            add(p);
                        }
                    }
                }
            }
        }
    }
    keys
}

fn member_workflow(c: &Catalog, team: &str, key: &str) -> bool {
    key == team
        || c.workflows
            .get(team)
            .is_some_and(|e| e.graph.workflows.iter().any(|k| k == key))
}

fn members(c: &Catalog, g: &Grant) -> Value {
    Value::Array(roster(c,g).into_iter().filter_map(|(key,participants)| {
        let t=c.targets.get(&key)?;
        let models = participants.iter().filter_map(|p| p.model.as_ref()).collect::<BTreeSet<_>>();
        Some(json!({"key":key,"name":t.name,"client":t.kind,"profile":t.profile,"models":models}))
    }).collect())
}

// A model rule may have been saved by 1.0.86 under the config-only key.
// Never drop it during command filtering and fall through to a team rule.
// Use the same result for the editor and all saved-scope checks.
fn blocked_routes<'a>(
    grants: &'a [Grant],
    catalog: &'a catalog::PermissionCatalog,
) -> BTreeSet<&'a str> {
    let mut blocked = BTreeSet::new();
    let active: BTreeSet<_> = catalog
        .current
        .iter()
        .flat_map(|c| c.routes.values().map(Route::identity))
        .collect();
    let mut ambiguous = BTreeSet::new();
    for grant in grants {
        if let Some(CommandRef::Route(key)) = &grant.command {
            if grant.route_archived {
                blocked.insert(key.as_str());
            } else if grant.protocol != Some(catalog::PERMISSIONS_PROTOCOL) || !active.contains(key)
            {
                // A current protected rule with its own owner cannot be a
                // config-only grant for a route reusing the owner's old roster.
                ambiguous.insert(key.as_str());
            }
        }
    }
    for (key, alias) in &catalog.route_aliases {
        if ambiguous.contains(alias.as_str()) {
            blocked.insert(key);
            blocked.insert(alias);
        }
    }
    blocked
}

fn entries(grants: &[Grant], catalog: &catalog::PermissionCatalog) -> Value {
    let c = catalog.current.as_ref();
    let blocked = blocked_routes(grants, catalog);
    Value::Array(
        grants
            .iter()
            .map(|g| {
                let mut v = g.catalog_view(c);
                if g.suspended_target.is_some() || c.is_some_and(|c| g.missing_target(c)) {
                    v["unavailable"] = json!(true);
                }
                if g.command.is_none() {
                    v["legacy_team"] = json!(true);
                }
                if matches!(&g.command, Some(CommandRef::Route(key)) if blocked.contains(key.as_str())) {
                    v["unavailable"] = json!(true);
                }
                if let Some(c) = c {
                    if let Some(command) = &g.command {
                        if let Some(id) = command.public_id(c) {
                            v["team"] = json!(id);
                        } else {
                            v["unavailable"] = json!(true);
                        }
                    }
                    if g.audience == Audience::Team && v["unavailable"] != true {
                        v["members"] = members(c, g);
                    }
                }
                if !g.id.is_empty() {
                    v["id"] = json!(g.id);
                }
                v
            })
            .collect(),
    )
}

fn candidates(req: &Value) -> Result<(String, Vec<Grant>)> {
    let c = catalog::saved()?;
    let catalog_digest = digest(&c);
    // Older panels sent only the family name. The current picker sends the
    // exact public command ID, including any disambiguating workflow alias.
    let old_panel = req.get("command_id").is_none();
    let team = field(req, if old_panel { "team" } else { "command_id" })?;
    let command = if old_panel && legacy_team(&c, team) == Some(team) {
        None
    } else {
        Some(CommandRef::resolve(&c, team).context("choose an available command")?)
    };
    let audience: Audience =
        serde_json::from_value(req.get("audience").cloned().unwrap_or(json!("model")))?;
    let all_projects = req["all_projects"] == true;
    let root = if all_projects {
        ensure!(
            req["path"].as_str().unwrap_or_default().is_empty(),
            "unexpected project path"
        );
        Value::Null
    } else {
        ws::root(Path::new(field(req, "path")?))?
    };
    let models: Vec<String> =
        serde_json::from_value(req.get("models").cloned().unwrap_or(json!([])))?;
    ensure!(
        audience == Audience::Model || models.is_empty(),
        "unexpected model selection"
    );
    let grant = || Grant {
        root: root.clone(),
        team: team.into(),
        command: command.clone(),
        audience,
        all_projects,
        full_snapshot: req["full_snapshot"] == true,
        diff: req["diff"] == true,
        patch: req["patch"] == true,
        protocol: c
            .routes
            .get(team)
            .filter(|route| route.identity() != route.roster_identity())
            .map(|_| catalog::PERMISSIONS_PROTOCOL),
        ..Default::default()
    };
    if audience == Audience::Team {
        ensure!(
            req["key"].as_str().unwrap_or_default().is_empty(),
            "unexpected integration"
        );
        let entry = grant();
        ensure!(!roster(&c, &entry).is_empty(), "no members in this team");
        return Ok((catalog_digest, vec![entry]));
    }
    let key = field(req, "key")?;
    let t = c.targets.get(key).context("unknown integration")?;
    let target = || Grant {
        key: key.into(),
        client: t.kind.clone(),
        profile: t.profile.clone(),
        ..grant()
    };
    if audience == Audience::Integration {
        return Ok((
            catalog_digest,
            vec![Grant {
                accounts: providers::integration_accounts(t)?,
                ..target()
            }],
        ));
    }
    ensure!(
        (1..=64).contains(&models.len())
            && models.iter().collect::<BTreeSet<_>>().len() == models.len(),
        "choose distinct model IDs"
    );
    let mut grants = Vec::new();
    ensure!(
        models.iter().all(|m| providers::valid_model(m)),
        "invalid model or effort"
    );
    let google = (t.kind == "agy")
        .then(|| providers::resolve_access(t, &models[0], "default"))
        .transpose()?;
    for model in models {
        let levels = providers::model_levels(t, &model);
        let level = levels
            .first()
            .copied()
            .context("unsupported model effort")?;
        let (recipient, binding) = match &google {
            Some(account) => account.clone(),
            None => providers::resolve_access(t, &model, level)?,
        };
        grants.push(Grant {
            model,
            provider: field(&recipient, "provider")?.into(),
            binding,
            ..target()
        });
    }
    Ok((catalog_digest, grants))
}

pub fn panel(req: &Value) -> Result<Value> {
    let action = field(req, "action")?;
    let (probed_catalog, fresh) = match action {
        "project_access_list" => {
            return catalog::read_permissions(false, |c| Ok(entries(&load()?, c)));
        }
        "project_access_preview" | "project_access_grant" => {
            let (catalog_digest, rows) = candidates(req)?;
            (Some(catalog_digest), rows)
        }
        "project_access_revoke" => (None, vec![]),
        _ => bail!("unknown project access action"),
    };
    // Account probes finish before taking either lock. Revalidate their
    // catalog before confirming or modifying any grant.
    let apply = |catalog: &catalog::PermissionCatalog| {
        apply_request(catalog, req, action, probed_catalog, fresh)
    };
    if action == "project_access_preview" {
        catalog::read_permissions(true, apply)
    } else {
        catalog::edit_permissions(action != "project_access_revoke", apply)
    }
}

fn apply_request(
    catalog: &catalog::PermissionCatalog,
    req: &Value,
    action: &str,
    probed_catalog: Option<String>,
    mut fresh: Vec<Grant>,
) -> Result<Value> {
    let current = &catalog.current;
    if let Some(expected) = &probed_catalog {
        let current = current
            .as_ref()
            .context("save or migrate the catalog first")?;
        ensure!(
            digest(current) == *expected,
            "project access preview changed"
        );
    }
    let mut grants = load()?;
    if action == "project_access_revoke" {
        let id = field(req, "grant_id")?;
        let index = grants
            .iter()
            .position(|g| g.id == id)
            .context("unknown project permission")?;
        grants.remove(index);
    } else {
        let edit = req
            .get("edit_id")
            .and_then(Value::as_str)
            .filter(|id| !id.is_empty());
        if let Some(id) = edit {
            ensure!(fresh.len() == 1, "select one rule to edit");
            ensure!(
                grants.iter().any(|g| g.id == id),
                "unknown project permission"
            );
            ensure!(
                !grants.iter().any(|g| g.id != id && g.same_slot(&fresh[0])),
                "project permission already exists"
            );
        }
        // The confirmation binds the full ordered account list. The panel
        // can only narrow it. Keep newly added accounts off during an edit.
        let previous = grants.iter().find(|g| {
            g.audience == Audience::Integration
                && g.suspended_target.is_none()
                && g.key == fresh[0].key
                && edit.map_or_else(|| g.same_slot(&fresh[0]), |id| g.id == id)
        });
        let selected: Vec<bool> = fresh[0]
            .accounts
            .keys()
            .map(|key| previous.is_none_or(|old| old.accounts.contains_key(key)))
            .collect();
        let preview = entries(&fresh, catalog);
        let token = digest((&fresh, &grants, edit, &preview, &probed_catalog));
        if action == "project_access_preview" {
            // Stable, panel-only IDs let Back preserve choices across changes
            // in the account list without relying on the abbreviated labels.
            let ids: Vec<_> = fresh[0]
                .accounts
                .keys()
                .map(|key| digest(("account-choice", &fresh[0].key, key)))
                .collect();
            return Ok(json!({"entries":preview, "token":token,
                "account_selection":selected, "account_ids":ids}));
        }
        ensure!(
            field(req, "token")? == token,
            "project access preview changed"
        );
        if fresh[0].audience == Audience::Integration {
            let selected: Vec<bool> = match req.get("account_selection") {
                Some(mask) => serde_json::from_value(mask.clone())?,
                None => selected,
            };
            ensure!(
                selected.len() == fresh[0].accounts.len() && selected.contains(&true),
                "select a provider account"
            );
            let mut selected = selected.into_iter();
            fresh[0]
                .accounts
                .retain(|_, _| selected.next() == Some(true));
        }
        grants.retain(|g| Some(g.id.as_str()) != edit && !fresh.iter().any(|f| f.same_slot(g)));
        for g in &mut fresh {
            g.id = uid();
        }
        grants.extend(fresh);
    }
    save(&file(), &grants)?;
    Ok(entries(&grants, catalog))
}

// Compatibility only for unbound v2 grants written by older panels.
// No custom command or new rule is matched by a name prefix.
fn legacy_team(c: &Catalog, command: &str) -> Option<&'static str> {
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

/// Keep the folder used to look up permissions separate from the Git root.
/// A rule on a subdirectory can be more restrictive than an all-projects rule.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub(super) struct Location {
    here: Value,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    checkout: Option<Value>,
}

impl Location {
    pub fn select(origin: Option<&Value>, path: Option<&str>) -> Result<Self> {
        let Some(path) = path else {
            return Ok(Self {
                here: origin.context("missing invocation folder")?.clone(),
                checkout: None,
            });
        };
        let mut here = ws::root(Path::new(path))?;
        let checkout = ws::git_root(&here)?.context("project_path must be in a Git worktree")?;
        // A lead resolving the root from the client's subdirectory must not
        // lose a narrower permission on that folder. Ignore unrelated roots.
        if let Some(folder) = origin
            && folder != &here
            && Path::new(field(folder, "path")?).starts_with(field(&here, "path")?)
            && ws::git_root(folder)?.as_ref() == Some(&checkout)
        {
            here = folder.clone();
        }
        Ok(Self {
            here,
            checkout: Some(checkout),
        })
    }

    pub fn workspace(&self) -> &Value {
        self.checkout.as_ref().unwrap_or(&self.here)
    }

    pub fn pinned(&self) -> bool {
        self.checkout.is_some()
    }

    pub fn recheck(&self) -> Result<()> {
        if let Some(checkout) = &self.checkout {
            ensure!(
                ws::git_root(&self.here)?.as_ref() == Some(checkout),
                "target checkout changed, reopen $work"
            );
        }
        Ok(())
    }
}

pub(super) struct Project {
    pub root: Value,
    scope_id: String,
    grants: Vec<Grant>,
}

pub(super) fn project(c: &Catalog, command: &str, location: &Location) -> Result<Option<Project>> {
    if !file().try_exists()? {
        return Ok(None);
    }
    // A rename updates two files. Never apply the new rules to an old
    // catalog (or vice versa), even if the edit finished between reads.
    let Some(current) = CommandRef::resolve(c, command) else {
        return Ok(None);
    };
    let Some(mut grants) = catalog::read_permissions(true, |saved| {
        if saved
            .current
            .as_ref()
            .is_none_or(|saved| digest(saved) != digest(c))
        {
            return Ok(None);
        }
        let grants = load()?;
        // Check the identity actually seen by 1.0.86. An explicit key in
        // config.json is authoritative for that reader, even on first import.
        if let CommandRef::Route(key) = &current {
            ensure!(
                !blocked_routes(&grants, saved).contains(key.as_str()),
                "conflicting route project permissions"
            );
        }
        Ok(Some(grants))
    })?
    else {
        return Ok(None);
    };
    let legacy = legacy_team(c, command);
    grants.retain_mut(|g| {
        if matches!(
            g.suspended_target,
            Some(catalog::SuspendedTarget::Archived(_))
        ) {
            return false;
        }
        if let Some(bound) = &g.command {
            if bound != &current {
                return false;
            }
            g.team = command.into();
            return true;
        }
        let Some(team) = legacy.filter(|&team| team == g.team) else {
            return false;
        };
        let managed = (command == team || command == format!("{team}-team"))
            && c.routes.contains_key(command)
            || flow::entry(c, command).is_ok_and(|(key, _)| member_workflow(c, team, key));
        managed || !g.all_projects && g.audience == Audience::Model
    });
    if grants.is_empty() {
        return Ok(None);
    }
    let dir = ws::physical(&location.here)?;
    let explicit = grants
        .iter()
        .filter(|g| !g.all_projects)
        .filter_map(|g| g.root["path"].as_str())
        .filter(|p| dir.starts_with(p))
        .max_by_key(|s| s.len());
    let git_root = if location.pinned() {
        location.checkout.clone()
    } else if grants.iter().any(|g| g.all_projects) {
        ws::git_root(&location.here).ok().flatten()
    } else {
        None
    };
    let root = if let Some(path) = explicit {
        // A replaced project must never fall back to a broader grant.
        let Ok(current) = ws::root(Path::new(path)) else {
            return Ok(None);
        };
        if !grants.iter().any(|g| !g.all_projects && g.root == current) {
            return Ok(None);
        }
        current
    } else if let Some(root) = &git_root {
        root.clone()
    } else {
        return Ok(None);
    };
    grants.retain(|g| {
        if g.all_projects {
            git_root.as_ref() == Some(&root)
        } else {
            g.root == root
        }
    });
    if grants.is_empty() {
        return Ok(None);
    }
    // 1.0.86 can rename an integration without remapping its model or
    // integration rules. A missing target has no provable successor. Never
    // let that silently widen access to a team grant at the selected root.
    ensure!(
        !grants.iter().any(|g| g.missing_target(c)),
        "unresolved project permission, rebind the missing integration"
    );
    // An explicit grant can cover a parent containing several checkouts.
    // Preserve its rights and precedence, but scope files and Git operations
    // to the chosen checkout, with a different ID for each sibling.
    let root = match &location.checkout {
        Some(checkout)
            if Path::new(field(checkout, "path")?).starts_with(field(&root, "path")?) =>
        {
            checkout.clone()
        }
        _ => root,
    };
    // A project rule takes precedence over a global one. Within a project,
    // a specific model or integration can restrict a team-wide permission.
    grants.sort_by_key(|g| (g.all_projects, g.audience, g.command.is_none()));
    let scope = if grants.iter().any(|g| g.command.is_some()) {
        digest((&current, &root))
    } else {
        digest((&grants[0].team, &root))
    };
    Ok(Some(Project {
        scope_id: format!("project-{scope}"),
        root,
        grants,
    }))
}

impl Project {
    pub fn view(&self, c: &Catalog) -> Value {
        Value::Array(
            self.grants
                .iter()
                .map(|g| {
                    let mut v = g.catalog_view(Some(c));
                    v["scope_id"] = json!(self.scope_id);
                    v["path"] = self.root["path"].clone();
                    if g.audience == Audience::Team {
                        v["members"] = members(c, g);
                    }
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

    fn rule(&self, key: &str, model: &str) -> Result<&Grant> {
        self.grants
            .iter()
            .find(|g| g.covers(key, model))
            .context("project permission missing for this integration or model")
    }

    fn permitted(&self, key: &str, model: &str, permit: &Permit, patch: bool) -> Result<&Grant> {
        let grant = self.rule(key, model)?;
        ensure!(
            !permit.full_snapshot || grant.full_snapshot,
            "project permission excludes full snapshot"
        );
        ensure!(
            !permit.diff || grant.diff,
            "project permission excludes diff"
        );
        ensure!(!patch || grant.patch, "project permission excludes patches");
        Ok(grant)
    }

    pub fn preflight(
        &self,
        key: &str,
        target: &Integration,
        model: &str,
        permit: &Permit,
        patch: bool,
    ) -> Result<bool> {
        let grant = self.permitted(key, model, permit, patch)?;
        ensure!(
            grant.audience == Audience::Team
                || (grant.client == target.kind && grant.profile == target.profile),
            "project permission missing for this account"
        );
        Ok(grant.full_snapshot)
    }

    pub fn authorize(
        &self,
        key: &str,
        recipient: &Value,
        binding: &str,
        permit: &mut Permit,
        patch: bool,
    ) -> Result<Value> {
        let model = field(recipient, "model")?;
        let grant = self.permitted(key, model, permit, patch)?;
        // The workflow has already checked the participant ID. Team grants
        // explicitly follow that roster. Other grants pin their recipients.
        ensure!(
            match grant.audience {
                Audience::Team => true,
                Audience::Integration => grant.accounts.contains_key(binding),
                Audience::Model => grant.binding == binding,
            },
            "project permission missing for this account"
        );
        permit.fingerprints.push(grant.fingerprint());
        let mut v = grant.view();
        v["path"] = self.root["path"].clone();
        v["key"] = json!(key);
        v["account"] = json!(short(binding));
        for k in ["model", "client", "provider", "profile"] {
            v[k] = recipient[k].clone();
        }
        Ok(v)
    }
}

/// Keep source restrictions on reports and proposed patches forwarded through
/// inputs. The hashes bind the exact grant versions for each queued worker.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub(super) struct Permit {
    #[serde(flatten)]
    location: Location,
    scope_id: String,
    pub full_snapshot: bool,
    diff: bool,
    fingerprints: Vec<String>,
}

impl Permit {
    pub fn new(location: &Location, q: &Request) -> Self {
        Self {
            location: location.clone(),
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

    pub fn recheck(&self, c: &Catalog, cmd: &str, n: usize, row: &Value) -> Result<()> {
        self.location.recheck()?;
        let scope = project(c, cmd, &self.location)?.context("project permission revoked")?;
        ensure!(
            scope.scope_id == self.scope_id
                && scope
                    .rule(
                        field(row, "integration")?,
                        field(&row["recipient"], "model")?
                    )?
                    .fingerprint()
                    == self.fingerprints[n - 1],
            "project permission changed"
        );
        Ok(())
    }
}
