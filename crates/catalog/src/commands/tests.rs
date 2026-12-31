use super::*;

#[test]
fn auto_guidance_is_scoped_and_preserves_guardrails() {
    let auto = command("auto");
    let lower = AUTO_PROVIDERS.to_lowercase();
    assert_eq!(auto.matches(AUTO_PROVIDERS).count(), 1);
    assert!(auto.contains(&format!(
        "{AUTO_PROVIDERS}Open routes_open with command_id="
    )));
    for phrase in ["prior chat approvals", "current"] {
        assert!(lower.contains(phrase), "missing phrase: {phrase}");
    }
    for tool in ["routes_open", "routes_workflow", "routes_preview"] {
        assert!(AUTO_PROVIDERS.contains(tool), "missing tool: {tool}");
    }
    for other in ["work", "review"] {
        assert!(!command(other).contains(AUTO_PROVIDERS));
    }
    assert!(!auto.contains(WORK_PROJECT));
    let guardrails = [
        LOCAL_ONLY,
        LEAD_START,
        RECIPIENTS,
        SELECTION,
        LOCAL_SESSION,
        ACCESS,
        DISPATCH,
        EXECUTION,
        PROJECT_SCOPE,
    ];
    for block in guardrails {
        assert!(auto.contains(block));
    }
}

#[test]
fn generated_command_accepts_previous_auto_and_rejects_edits() {
    let auto = command("auto");
    let previous = auto.replacen(AUTO_PROVIDERS, "", 1);
    assert_ne!(previous, auto);
    assert!(generated_command(&auto, "auto"));
    assert!(generated_command(&previous, "auto"));
    let word = AUTO_PROVIDERS.split_whitespace().next().unwrap();
    let partial = auto.replacen(AUTO_PROVIDERS, &AUTO_PROVIDERS.replacen(word, "", 1), 1);
    assert_ne!(partial, auto);
    assert!(!generated_command(&partial, "auto"));
    assert!(!generated_command(
        &format!("{previous}\nPersonal note\n"),
        "auto"
    ));
}
