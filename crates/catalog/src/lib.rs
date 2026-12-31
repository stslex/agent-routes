//! Catalog v2 and one-way import of project-bound v1 data.
use anyhow::{Context, Result, ensure};
use ar_core::*;
use std::{
    collections::BTreeSet,
    fs,
    path::{Path, PathBuf},
};
pub mod archive;
mod commands;
pub mod hosts;
mod permissions;
pub use commands::{needs_sync, preview, refresh_mcp_commands, restore, sync, sync_after_update};
pub use permissions::{PERMISSIONS_PROTOCOL, SuspendedTarget};
fn cfg() -> PathBuf {
    config().join("config.json")
}
fn entries(p: &Path) -> Result<Vec<PathBuf>> {
    if !p.exists() {
        return Ok(vec![]);
    }
    ensure!(p.is_dir() && !p.is_symlink(), "unsafe migration source");
    let mut paths = fs::read_dir(p)?
        .map(|e| Ok(e?.path()))
        .collect::<Result<Vec<_>>>()?;
    paths.sort();
    Ok(paths)
}
fn object(v: &Value) -> impl Iterator<Item = (&String, &Value)> {
    v.as_object().into_iter().flatten()
}
fn array(v: &Value) -> impl Iterator<Item = &Value> {
    v.as_array().into_iter().flatten()
}
fn s(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}
fn cap(v: &Value) -> Option<u32> {
    v.as_u64().and_then(|n| u32::try_from(n).ok())
}
fn participant(
    v: &Value,
    r: &Value,
    key: &str,
    location: String,
    override_model: Option<&str>,
) -> Participant {
    let t = &v["targets"][key];
    let pin = override_model.or(r["member_models"][key].as_str());
    let dynamic = override_model.is_none()
        && (r["host_choice"] == true || t["host_choice"] == true && pin.is_none());
    let mut p = Participant {
        id: ParticipantId(stable(&location)),
        integration: key.into(),
        specialization: s(&r["review_roles"][key]).into(),
        ..Default::default()
    };
    if !dynamic {
        p.model = pin
            .or(t["model"].as_str())
            .filter(|m| !m.is_empty())
            .map(String::from);
        let default = match s(&t["kind"]) {
            "zai" | "opencode" => "default",
            _ => "high",
        };
        for phase in ["implement", "investigate", "review"] {
            let field = if phase == "implement" {
                "effort"
            } else {
                "deep"
            };
            let fallback = if field == "effort" || default == "default" {
                default
            } else if t["kind"] == "codex" || t["codex_login"] == true {
                "xhigh"
            } else {
                "max"
            };
            let level = r["member_effort"][key][phase]
                .as_str()
                .or(t["phase_effort"][phase].as_str())
                .or(t[field].as_str())
                .unwrap_or(fallback);
            if phase == "implement" {
                p.effort = Some(level.into())
            } else if p.effort.as_deref() != Some(level) {
                p.phase_effort.insert(phase.into(), level.into());
            }
        }
    }
    p
}
fn graph(v: &Value, old: &Value, p: &Value, identity: &str) -> Result<Graph> {
    let mut graph = Graph {
        kind: "workflow".into(),
        limit: cap(&p["parallel"]),
        calls: cap(&p["calls"]),
        groups: serde_json::from_value::<Option<_>>(p["groups"].clone())?.unwrap_or_default(),
        ..Default::default()
    };
    for n in array(&old["nodes"]) {
        let mut data = n.clone();
        let obj = data.as_object_mut().context("invalid node")?;
        for k in [
            "owners",
            "alternatives",
            "models",
            "levels",
            "effort",
            "optional",
        ] {
            obj.remove(k);
        }
        let mut node: Step = serde_json::from_value(data)?;
        node.lead = array(&n["owners"]).any(|o| o == "self");
        node.legacy_native = array(&n["owners"]).any(|o| o == "native");
        node.legacy_optional = n["optional"] == true;
        for (i, a) in array(&n["alternatives"]).enumerate() {
            let key = s(a);
            let binding = &p["targets"][key];
            let mut routes = object(&v["routes"])
                .filter(|(k, r)| {
                    (p["routes"].is_null() || array(&p["routes"]).any(|id| id == *k))
                        && array(&r["members"]).any(|m| m == a)
                })
                .map(|(_, r)| r)
                .collect::<Vec<_>>();
            if routes.is_empty() {
                routes.push(&Value::Null)
            }
            let mut seen = BTreeSet::new();
            for r in routes {
                let pin = n["models"][key].as_str().or(binding["model"].as_str());
                let mut part = participant(v, r, key, format!("{identity}/{}/{i}", node.id), pin);
                part.group = binding["group"].as_str().map(String::from);
                part.phases = array(&binding["phases"])
                    .map(|x| s(x).to_string())
                    .collect();
                if let Some(e) = part.phase_effort.remove(&node.phase) {
                    part.effort = Some(e)
                }
                part.phase_effort.clear();
                // Legacy steps could narrow a policy's choices, but not mix
                // one mode with the other source's levels.
                let mode = binding["mode"].as_str().unwrap_or(s(&n["effort"]));
                let from_node = !binding["mode"].is_string()
                    || (mode == s(&n["effort"])
                        && n["levels"].as_array().is_some_and(|levels| {
                            !levels.is_empty()
                                && levels
                                    .iter()
                                    .all(|l| array(&binding["levels"]).any(|b| b == l))
                        }));
                if matches!(mode, "fixed" | "choose") {
                    let source = if from_node { n } else { binding };
                    part.levels = array(&source["levels"]).map(|x| s(x).to_string()).collect();
                    part.effort = if mode == "fixed" {
                        part.levels.first().cloned()
                    } else {
                        None
                    };
                }
                let fingerprint = digest(&part);
                if seen.insert(fingerprint.clone()) {
                    if seen.len() > 1 {
                        part.id = ParticipantId(stable(&fingerprint));
                    }
                    node.participants.push(part)
                }
            }
        }
        graph.nodes.push(node);
    }
    Ok(graph)
}
// 0.x tracked the last imported graph and layout per project using Python's
// json.dumps(sort_keys=True), including ASCII escapes and spaces after separators.
fn legacy_stamp(graph: &Value, layout: &Value) -> String {
    fn encode(v: &Value) -> String {
        match v {
            Value::Array(a) => format!("[{}]", a.iter().map(encode).collect::<Vec<_>>().join(", ")),
            Value::Object(o) => {
                let mut keys = o.keys().collect::<Vec<_>>();
                keys.sort();
                let fields = keys
                    .into_iter()
                    .map(|k| format!("{}: {}", encode(&json!(k)), encode(&o[k])));
                format!("{{{}}}", fields.collect::<Vec<_>>().join(", "))
            }
            _ => {
                let mut text = String::new();
                for unit in v.to_string().encode_utf16() {
                    if unit < 127 {
                        text.push(unit as u8 as char)
                    } else {
                        text.push_str(&format!("\\u{unit:04x}"))
                    }
                }
                text
            }
        }
    }
    hash(encode(&json!([graph, layout])))
}
pub fn convert(v: &Value, fresh: bool) -> Result<Catalog> {
    ensure!(
        v["targets"].is_object() && v["routes"].is_object() && v.get("version").is_none(),
        "unsupported catalog version"
    );
    let mut c = Catalog {
        version: 2,
        name: v["name"].as_str().unwrap_or("Agent Routes").into(),
        targets: Map::new(),
        routes: Map::new(),
        workflows: Map::new(),
        tray: v["tray"] != false,
        timeout_minutes: cap(&v["timeout_minutes"]).unwrap_or(30),
        notices: vec![],
    };
    if !fresh {
        c.notices
            .push("Access starts in the invocation folder. Old project grants are inactive.".into())
    }
    for (k, t) in object(&v["targets"]) {
        let mut d = t.clone();
        let o = d.as_object_mut().context("invalid integration")?;
        for key in ["model", "effort", "deep", "phase_effort", "host_choice"] {
            o.remove(key);
        }
        if !o.contains_key("profile") {
            o.insert("profile".into(), json!("work"));
        }
        c.targets.insert(k.clone(), serde_json::from_value(d)?);
    }
    for (k, r) in object(&v["routes"]) {
        let parts = array(&r["members"])
            .enumerate()
            .map(|(i, a)| participant(v, r, s(a), format!("route/{k}/{i}"), None))
            .collect();
        c.routes.insert(
            k.clone(),
            Route {
                name: s(&r["name"]).into(),
                participants: parts,
                enabled: r["enabled"] != false,
                public_instructions: s(&r["public_instructions"]).into(),
                limit: if fresh { None } else { cap(&r["limit"]) },
                ..Default::default()
            },
        );
    }
    let base = config();
    let lib = base.join("workflows-v1.json");
    let library = if lib.exists() { read(&lib)? } else { json!({}) };
    let mut items: Map<Value> = object(&library["items"])
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect();
    let mut projects = Map::<String>::new();
    for dir in entries(&base.join("templates-v1"))? {
        if dir.is_symlink() || !dir.join("graph.json").exists() {
            continue;
        }
        let project = dir.file_name().unwrap().to_string_lossy().to_string();
        let Ok(g) = read(&dir.join("graph.json")) else {
            c.notices
                .push(format!("Unreadable legacy template {project}"));
            continue;
        };
        let key = s(&g["id"]);
        let layout = if dir.join("layout.json").exists() {
            read(&dir.join("layout.json")).unwrap_or(Value::Null)
        } else {
            json!({})
        };
        if library["imported"][&project] == legacy_stamp(&g, &layout) {
            continue;
        }
        if !slug(key) || !g["nodes"].is_array() || graph(v, &g, &Value::Null, key).is_err() {
            c.notices.push(format!("Invalid legacy template {project}"));
            continue;
        }
        let layout: Map<(i32, i32)> = serde_json::from_value(layout).unwrap_or_else(|_| {
            c.notices.push(format!("Invalid legacy layout {project}"));
            Map::new()
        });
        let mut k = key.to_string();
        let mut i = 1;
        while items.contains_key(&k) {
            i += 1;
            k = format!("{}-{i}", key.chars().take(32).collect::<String>());
        }
        projects.insert(k.clone(), project);
        items.insert(
            k.clone(),
            json!({"key":stable(&dir.to_string_lossy()),"name":k,"graph":g,"layout":layout}),
        );
    }
    let mut policies = vec![];
    for d in ["coordination-v1", "command-access-v1"] {
        for f in entries(&base.join(d))? {
            if f.extension().is_some_and(|x| x == "json") {
                match read(&f) {
                    Ok(x) => {
                        // Single-command policies are scoped by filename in 0.x.
                        // Their saved policy need not contain a graph or library ID.
                        let source = f.file_stem().unwrap().to_string_lossy().to_string();
                        policies.push((d == "command-access-v1", source, x["policy"].clone()));
                    }
                    Err(_) => c
                        .notices
                        .push(format!("Unreadable legacy policy {}", f.display())),
                }
            }
        }
    }
    let mut used = c.routes.keys().cloned().collect::<BTreeSet<_>>();
    for (k, e) in items {
        let key = e["key"]
            .as_str()
            .map(String::from)
            .unwrap_or_else(|| stable(&k));
        let mut variants = vec![];
        let mut invalid_policy = false;
        for (command, source, p) in &policies {
            if *command && (source != &k || projects.contains_key(&k)) {
                continue;
            }
            // Project templates are keyed by the project digest, not by their
            // display slug. Two different projects may both be called review.
            let project_matches = projects.get(&k) == Some(source) && !*command;
            if p["library"] == key
                || p["library"].is_null()
                    && (project_matches && p["graph"] == e["graph"]["id"]
                        || *command && p["graph"] == k
                        || p["mode"] == "commands"
                            && !projects.contains_key(&k)
                            && e["skill"].is_string()
                            && array(&e["graph"]["nodes"]).all(|n| {
                                array(&n["alternatives"]).all(|m| p["targets"].get(s(m)).is_some())
                            }))
            {
                let Ok(g) = graph(v, &e["graph"], p, &key) else {
                    invalid_policy = true;
                    c.notices
                        .push(format!("{k} · invalid legacy policy {source}"));
                    continue;
                };
                if !variants.iter().any(|other| digest(other) == digest(&g)) {
                    variants.push(g)
                }
            }
        }
        let g = if variants.is_empty() {
            let Ok(g) = graph(v, &e["graph"], &Value::Null, &key) else {
                c.notices.push(format!("Invalid legacy workflow {k}"));
                continue;
            };
            g
        } else {
            variants[0].clone()
        };
        // Never silently run an unrestricted fallback after losing limits.
        if invalid_policy && variants.is_empty() {
            variants.push(g.clone());
            c.notices.push(format!(
                "{k} · review migrated limits before selecting the variant"
            ));
        } else if variants.len() < 2 {
            variants.clear()
        } else {
            c.notices.push(format!("{k} · select a migrated variant"))
        }
        if g.nodes
            .iter()
            .any(|n| n.legacy_native && n.participants.is_empty() && !n.lead)
        {
            c.notices
                .push(format!("{k} · choose an executor for legacy native steps"))
        }
        for missing in g
            .nodes
            .iter()
            .flat_map(|n| &n.participants)
            .map(|p| &p.integration)
            .filter(|id| !c.targets.contains_key(*id))
            .collect::<BTreeSet<_>>()
        {
            c.notices
                .push(format!("{k} · reassign missing integration {missing}"));
        }
        let prefix = format!("workflow-{k}");
        let conflict = used.contains(&k) || !commands::available(&k);
        let mut name = if conflict { prefix.clone() } else { k.clone() };
        if used.contains(&name) {
            name = format!(
                "workflow-{}-{}",
                k.chars().take(22).collect::<String>(),
                &stable(&key)[..7]
            );
        }
        ensure!(used.insert(name.clone()), "command collision");
        if conflict || e["skill"].is_string() {
            c.notices.push(format!("${prefix} → ${name}"))
        }
        c.workflows.insert(
            k.clone(),
            Entry {
                key,
                name: s(&e["name"]).into(),
                graph: g,
                layout: serde_json::from_value::<Option<_>>(e["layout"].clone())
                    .unwrap_or_else(|_| {
                        c.notices.push(format!("Invalid legacy layout {k}"));
                        None
                    })
                    .unwrap_or_default(),
                installed: e["skill"].is_string(),
                conflict_name: (name != k).then_some(name),
                variants,
            },
        );
    }
    validate(&c)?;
    Ok(c)
}
pub fn validate(c: &Catalog) -> Result<()> {
    ensure!(
        c.version == 2 && (1..=180).contains(&c.timeout_minutes),
        "unsupported catalog or timeout"
    );
    let mut ids = BTreeSet::new();
    let mut names = BTreeSet::new();
    for (k, t) in &c.targets {
        ensure!(
            slug(k)
                && matches!(
                    t.kind.as_str(),
                    "codex" | "hermes" | "agy" | "opencode" | "zai"
                )
                && (t.profile.is_empty() || slug(&t.profile))
                && (!t.google_login || t.kind == "agy")
                && (!t.codex_login || t.kind == "hermes"),
            "invalid connection {k}"
        );
    }
    let mut route_keys = BTreeSet::new();
    for (k, r) in &c.routes {
        ensure!(
            slug(k)
                && names.insert(k)
                && r.key.as_deref().is_none_or(id)
                && route_keys.insert(r.identity())
                && !r.participants.is_empty()
                && r.participants
                    .iter()
                    .all(|p| c.targets.contains_key(&p.integration))
                && r.limit != Some(0)
                && !r.groups.values().any(|&v| v == 0)
                && r.calls != Some(0),
            "invalid route {k}"
        )
    }
    for (k, e) in &c.workflows {
        let name = e.conflict_name.as_ref().unwrap_or(k);
        ensure!(
            slug(k)
                && names.insert(name)
                && (name == k || name.starts_with("workflow-") && slug(&name[9..]))
                && id(&e.key),
            "invalid or duplicate command {k}"
        );
    }
    for p in c.routes.values().flat_map(|r| &r.participants).chain(
        c.workflows
            .values()
            .flat_map(|w| &w.graph.nodes)
            .flat_map(|n| &n.participants),
    ) {
        ensure!(
            id(&p.id.0) && ids.insert(&p.id) && slug(&p.integration),
            "duplicate or invalid participant"
        );
    }
    Ok(())
}
enum Source {
    Fresh,
    Legacy,
    // Effective route key -> different key seen by a config-only reader.
    Current(Map<String>),
}

// Route.key is part of the editor and archive protocols, not the original v2
// config schema. Bind each key to its slug and roster, not to the catalog.
const ROUTE_KEYS: &str = "route-keys-v2.json";

#[derive(serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct RouteKey {
    key: String,
    roster: String,
}

fn route_roster(route: &Route) -> String {
    let mut roster: Vec<_> = route
        .participants
        .iter()
        .map(|p| (&p.id, &p.integration))
        .collect();
    roster.sort_unstable();
    digest(roster)
}

fn disk_catalog(c: &Catalog) -> Result<(String, Option<String>)> {
    let mut disk = c.clone();
    let keys: Map<_> = disk
        .routes
        .iter_mut()
        .filter_map(|(name, route)| {
            let key = route.key.take()?;
            let roster = route_roster(route);
            Some((name.clone(), RouteKey { key, roster }))
        })
        .collect();
    let sidecar = (!keys.is_empty())
        .then(|| serde_json::to_string(&keys))
        .transpose()?;
    Ok((serde_json::to_string_pretty(&disk)?, sidecar))
}

fn hydrate_route_keys(c: &mut Catalog) -> Result<Map<String>> {
    let mut aliases = Map::new();
    let path = config().join(ROUTE_KEYS);
    if path.is_symlink() || path.try_exists()? {
        let keys: Map<RouteKey> = serde_json::from_value(read(&path)?)?;
        for (name, entry) in &keys {
            if let Some(route) = c.routes.get_mut(name) {
                let disk_key = route.identity();
                let roster = route_roster(route);
                let inline = route.key.as_deref();
                // 1.0.86 can materialize exactly the key it already used for
                // this roster on a display-only edit. Keep the sidecar binding
                // and still check for grants written under that other key.
                if roster == entry.roster
                    && inline.is_none_or(|k| k == entry.key || k == route.roster_identity())
                {
                    route.key = Some(entry.key.clone());
                } else {
                    // Neither a keyless replacement nor an inline key written
                    // by an older client may override the sidecar or revive a
                    // grant bound to the old key or the derived roster identity.
                    route.key = Some(stable(&format!(
                        "external-route/{name}/{}/{}/{roster}",
                        entry.key,
                        inline.unwrap_or("")
                    )));
                }
                let key = route.identity();
                if key != disk_key {
                    aliases.insert(key, disk_key);
                }
            }
        }
        // 1.0.86 can rename a route without moving its sidecar, persisting
        // a roster ID already owned by a different, still-bound route.
        // A roster match alone cannot distinguish a rename from recreation.
        // Keep the known owner and require an explicit rebind on the new name.
        let bound: BTreeSet<_> = aliases.keys().cloned().collect();
        for (name, route) in &mut c.routes {
            if keys.contains_key(name) {
                continue;
            }
            let disk_key = route.identity();
            if bound.contains(&disk_key) {
                let key = stable(&format!(
                    "external-route/{name}/collision/{disk_key}/{}",
                    route_roster(route)
                ));
                route.key = Some(key.clone());
                aliases.insert(key, disk_key);
            }
        }
    }
    Ok(aliases)
}

fn snapshot() -> Result<(Catalog, Source)> {
    if !cfg().try_exists()? {
        let c = convert(
            &serde_json::from_str(include_str!("../data/defaults.json"))?,
            true,
        )?;
        // The 0.x editor can install workflows before saving global settings.
        for item in [
            "workflows-v1.json",
            "templates-v1",
            "coordination-v1",
            "command-access-v1",
            "backup-v1/manifest.json",
        ] {
            if config().join(item).try_exists()? {
                return Ok((c, Source::Legacy));
            }
        }
        return Ok((c, Source::Fresh));
    }
    let v = read(&cfg())?;
    if v["version"] == 2 {
        let mut c = serde_json::from_value(v)?;
        let aliases = hydrate_route_keys(&mut c)?;
        validate(&c)?;
        Ok((c, Source::Current(aliases)))
    } else {
        Ok((convert(&v, false)?, Source::Legacy))
    }
}

pub fn load() -> Result<Catalog> {
    commands::with_snapshot(|catalog, _| Ok(catalog))
}

/// Persistent permissions apply only to integrations saved in the current
/// catalog, never to a migration preview or factory defaults.
pub fn saved() -> Result<Catalog> {
    commands::with_snapshot(|catalog, source| {
        ensure!(
            matches!(source, Source::Current(_)),
            "save or migrate the catalog first"
        );
        Ok(catalog)
    })
}

/// Only used while both the catalog and its permissions are stable.
pub struct PermissionCatalog {
    pub current: Option<Catalog>,
    pub route_aliases: Map<String>,
}

fn permission_catalog(require_valid: bool) -> Result<PermissionCatalog> {
    let (current, route_aliases) = match snapshot() {
        Ok((catalog, Source::Current(aliases))) => (Some(catalog), aliases),
        Err(error) if require_valid => return Err(error),
        _ => (None, Map::new()),
    };
    Ok(PermissionCatalog {
        current,
        route_aliases,
    })
}

/// Hold shared locks (or detect the first writer) across both reads. Only
/// listing and revoking by ID may tolerate missing or broken catalog labels.
pub fn read_permissions<T>(
    require_valid: bool,
    read: impl FnOnce(&PermissionCatalog) -> Result<T>,
) -> Result<T> {
    commands::with_shared_lock(".catalog.lock", || {
        let catalog = permission_catalog(require_valid)?;
        commands::with_shared_lock(permissions::LOCK, || read(&catalog))
    })
}

pub fn edit_permissions<T>(
    require_valid: bool,
    edit: impl FnOnce(&PermissionCatalog) -> Result<T>,
) -> Result<T> {
    let _catalog = lock(&config().join(".catalog.lock"))?;
    // An interrupted transaction can restore a revoked entry.
    commands::ensure_readable()?;
    let catalog = permission_catalog(require_valid)?;
    let _permissions = permissions::lock()?;
    edit(&catalog)
}

// A rollback can restore exactly the same content as a v2 catalog. A preview
// must still have a distinct revision so a stale panel cannot undo that rollback.
pub fn panel_revision(c: &Catalog, pending: bool) -> String {
    if pending {
        digest(("legacy", c))
    } else {
        digest(c)
    }
}

fn checked_snapshot(expected: &str) -> Result<(fs::File, Catalog, Source)> {
    let guard = lock(&config().join(".catalog.lock"))?;
    commands::recover()?;
    let (current, source) = snapshot()?;
    let pending = matches!(source, Source::Legacy);
    let current = if pending {
        commands::planned(&current)?
    } else {
        current
    };
    ensure!(
        !matches!(source, Source::Fresh) && panel_revision(&current, pending) == expected,
        "catalog changed, reload before saving"
    );
    Ok((guard, current, source))
}

pub fn commit(c: &Catalog, expected: &str) -> Result<Catalog> {
    let (_guard, current, source) = checked_snapshot(expected)?;
    validate(c)?;
    commands::write(c, &current, source)
}

pub fn sync_panel(expected: &str) -> Result<Catalog> {
    let (_guard, current, source) = checked_snapshot(expected)?;
    commands::sync_catalog(&current, source)
}

/// Apply a panel edit to the recovered snapshot. Derive a deletion's archive
/// record from that exact preimage, never from an unsaved client draft.
pub fn edit(
    expected: &str,
    change: archive::Change,
    apply: impl FnOnce(&Catalog) -> Result<Catalog>,
) -> Result<Catalog> {
    let (_guard, current, source) = checked_snapshot(expected)?;
    let updated = apply(&current)?;
    validate(&updated)?;
    let (archive, target) = change.apply_to_archive(&current, &updated)?;
    commands::write_with_archive(&updated, &current, source, archive, target, None)
}

/// Opening a panel (including an automatic restart) must not migrate an
/// existing 0.x catalog or install its commands. A subsequent save uses the
/// ordinary revision check and creates the rollback manifest in commands::write.
pub fn open_panel() -> Result<(Catalog, bool)> {
    initialize(false)
}

pub fn upgrade() -> Result<Catalog> {
    Ok(initialize(true)?.0)
}

fn initialize(migrate: bool) -> Result<(Catalog, bool)> {
    let _guard = lock(&config().join(".catalog.lock"))?;
    commands::recover()?;
    let (c, source) = snapshot()?;
    match source {
        Source::Current(_) => {
            commands::refresh_installed(&c);
            Ok((c, false))
        }
        Source::Legacy if !migrate => Ok((commands::planned(&c)?, true)),
        _ => Ok((commands::write(&c, &c, source)?, false)),
    }
}
