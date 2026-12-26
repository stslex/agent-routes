use ar_core::*;
use ar_workflows::{check, team};

#[test]
fn joins_live_references_and_cycles() {
    let mut catalog:Catalog=serde_json::from_value(json!({"version":2,"name":"test","timeout_minutes":20,"tray":false,
       "targets":{"one":{"kind":"codex"}},"routes":{"team":{"participants":[{"integration":"one"}]}},"workflows":{}})).unwrap();
    let mut graph:Graph=serde_json::from_value(json!({"kind":"workflow","nodes":[
        {"id":"left","outcome":"test","acceptance":"report","phase":"review","lead":true},
        {"id":"right","outcome":"test","acceptance":"report","phase":"investigate","participants":[{"integration":"one"}]},
        {"id":"join","outcome":"test","acceptance":"report","phase":"investigate","requires":["left","right"],"routes":["team"]}
    ]})).unwrap();
    check(&catalog, &graph).unwrap();
    let route = catalog.routes.get_mut("team").unwrap();
    route.participants[0].model = Some("model-b".into());
    let found = team(&catalog, None, Some(&graph.nodes[2])).unwrap();
    assert_eq!(found[0].0.model.as_deref(), Some("model-b"));
    graph.nodes[0].requires.push("join".into());
    assert!(check(&catalog, &graph).is_err());
    graph.nodes[0].requires.clear();
    graph.nodes[1].participants.clear();
    graph.nodes[1].legacy_native = true;
    assert!(check(&catalog, &graph).is_err());
}

#[test]
fn implementation_needs_one_patch_policy() {
    let c: Catalog = serde_json::from_value(
        json!({"version":2,"name":"test","timeout_minutes":10,"tray":false,
        "targets":{"one":{"kind":"codex"}},"routes":{},"workflows":{}}),
    )
    .unwrap();
    let mut g: Graph = serde_json::from_value(json!({"kind":"workflow","nodes":[
        {"id":"edit","outcome":"code","acceptance":"tests","phase":"implement","participants":[{"integration":"one"}]}
    ]})).unwrap();
    assert!(check(&c, &g).is_err());
    g.nodes[0].host_paths = true;
    check(&c, &g).unwrap();
    g.nodes[0].writes = vec!["src".into()];
    assert!(check(&c, &g).is_err());
    g.nodes[0].host_paths = false;
    check(&c, &g).unwrap();
    g.nodes[0].phase = "review".into();
    assert!(check(&c, &g).is_err());
}

#[test]
fn canonical_model_names_ignore_harness_and_effort_aliases() {
    for name in [
        "openai/gpt-sample-2026-10-12",
        "OPENAI:GPT-SAMPLE",
        "provider/gpt-sample-latest",
        "openai-codex:gpt-sample",
        "custom:route:gpt-sample-2026-10-12",
        "custom:gpt-sample",
    ] {
        assert_eq!(model_key(name), "gpt-sample")
    }
    assert_ne!(model_key("gpt-sample-mini"), model_key("gpt-sample"));
}
