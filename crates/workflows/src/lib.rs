use anyhow::{Context, Result, ensure};
use ar_core::*;
use std::collections::BTreeSet;

/// Effective choices for a step, shared by discovery and dispatch. Installed
/// work/personal graphs historically selected both the lead and the team on
/// every branch, including the primary implementation and independent review.
pub struct Execution {
    pub lead: bool,
    pub skippable: bool,
}

/// For a managed workflow list the side branches where the user can enable
/// a reasoned skip. An empty list means all team assignments are required.
pub fn team_policy(c: &Catalog, workflow: &str) -> Option<&'static [&'static str]> {
    // Include direct launches of a member workflow and renamed public commands.
    // Unrelated custom graphs retain their configured choice of executors.
    let managed = ["work", "personal"].iter().any(|&set| {
        workflow == set
            || c.workflows
                .get(set)
                .is_some_and(|entry| entry.graph.workflows.iter().any(|id| id == workflow))
    });
    if !managed {
        return None;
    }
    Some(match workflow {
        "work-develop" => &["integration", "module", "tests"],
        "personal-develop" => &["tests"],
        "work-debug" => &["trace", "conditions", "cause", "regression"],
        "personal-debug" => &["cause", "regression"],
        "work-research" => &["dependencies", "hypotheses"],
        "personal-research" => &["design"],
        _ => &[],
    })
}

pub fn execution(c: &Catalog, workflow: &str, step: &Step) -> Execution {
    let policy = team_policy(c, workflow)
        .filter(|_| !step.routes.is_empty() || !step.participants.is_empty());
    Execution {
        lead: step.lead && policy.is_none(),
        skippable: step.lead
            && step.phase != "review"
            && policy.is_some_and(|ids| ids.contains(&step.id.as_str())),
    }
}

pub fn entry<'a>(c: &'a Catalog, command: &str) -> Result<(&'a str, &'a Entry)> {
    c.workflows
        .iter()
        .find(|(k, e)| e.conflict_name.as_ref().unwrap_or(k).as_str() == command)
        .map(|(k, e)| (k.as_str(), e))
        .context("unknown workflow")
}
pub fn check(c: &Catalog, g: &Graph) -> Result<()> {
    ensure!(
        g.limit != Some(0) && g.calls != Some(0) && !g.groups.values().any(|&v| v == 0),
        "invalid limits"
    );
    if g.kind == "multi" {
        ensure!(
            g.nodes.is_empty() && !g.workflows.is_empty() && unique(&g.workflows),
            "choose distinct workflows"
        );
        for k in &g.workflows {
            let e = c.workflows.get(k).context("missing workflow")?;
            ensure!(
                e.graph.kind == "workflow" && e.variants.is_empty(),
                "nested, cyclic or unresolved workflow"
            );
            check(c, &e.graph)?;
        }
        return Ok(());
    }
    ensure!(
        g.kind == "workflow" && g.workflows.is_empty() && (1..=100).contains(&g.nodes.len()),
        "invalid workflow"
    );
    let mut pending = BTreeSet::new();
    for n in &g.nodes {
        ensure!(
            slug(&n.id)
                && pending.insert(&n.id)
                && phase(&n.phase)
                && unique(&n.requires)
                && unique(&n.routes),
            "invalid or duplicate step"
        );
        ensure!(
            !n.outcome.trim().is_empty() && !n.acceptance.trim().is_empty(),
            "missing outcome or acceptance"
        );
        ensure!(
            n.lead || !n.participants.is_empty() || !n.routes.is_empty(),
            "choose executor for {}",
            n.id
        );
        ensure!(
            n.routes
                .iter()
                .all(|k| c.routes.get(k).is_some_and(|r| r.enabled))
                && n.participants
                    .iter()
                    .all(|p| c.targets.contains_key(&p.integration)),
            "missing or disabled reference"
        );
        ensure!(
            (!n.project_with_diff || n.reads.is_empty())
                && n.reads.iter().chain(&n.writes).all(|p| relative(p))
                && if n.phase == "implement" {
                    if n.host_paths {
                        n.writes.is_empty()
                    } else {
                        !n.writes.is_empty() || n.routes.is_empty() && n.participants.is_empty()
                    }
                } else {
                    n.writes.is_empty() && !n.host_paths
                },
            "invalid paths"
        );
        if let Some(review) = &n.reviews {
            ensure!(
                n.phase == "review" && n.requires.contains(review),
                "review requires input step"
            )
        }
    }
    let mut done = BTreeSet::new();
    while !pending.is_empty() {
        let prev = pending.len();
        for n in &g.nodes {
            if n.requires.iter().all(|k| done.contains(k)) {
                pending.remove(&n.id);
                done.insert(n.id.clone());
            }
        }
        ensure!(pending.len() < prev, "missing dependency or cycle");
    }
    Ok(())
}
pub fn unique(v: &[String]) -> bool {
    v.iter().collect::<BTreeSet<_>>().len() == v.len()
}
pub fn list(c: &Catalog) -> Value {
    let mut items:Vec<_>=c.routes.iter().filter(|(_,r)|r.enabled).map(|(k,r)|json!({"id":k,"name":r.name,"kind":"route","participants":r.participants.len()})).collect();
    for (k, e) in &c.workflows {
        items.push(json!({"id":e.conflict_name.as_ref().unwrap_or(k),"kind":e.graph.kind,"name":e.name,"description":e.graph.description,"ready":e.variants.is_empty()&&check(c,&e.graph).is_ok()}))
    }
    json!(items)
}
pub fn team<'a>(
    c: &'a Catalog,
    route: Option<&'a str>,
    step: Option<&'a Step>,
) -> Result<Vec<(&'a Participant, Option<&'a str>)>> {
    let mut result = vec![];
    if let Some(n) = step {
        result.extend(n.participants.iter().map(|p| (p, None)))
    }
    for k in route.into_iter().chain(
        step.into_iter()
            .flat_map(|n| n.routes.iter().map(String::as_str)),
    ) {
        let r = c
            .routes
            .get(k)
            .filter(|r| r.enabled)
            .context("route disabled or missing")?;
        result.extend(r.participants.iter().map(|p| (p, Some(k))));
    }
    Ok(result)
}
