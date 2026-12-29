use super::recipient::label;

#[test]
fn formats_synthetic_alias_with_display() {
    assert_eq!(
        label("Planner", "demo-client", "proxy.example", "Expert"),
        "Planner → demo-client / proxy.example / Expert"
    );
}

#[test]
fn preserves_vendor_model_and_provider() {
    assert_eq!(
        label("Reviewer", "team", "custom.gateway", "vendor/sub/v2:beta"),
        "Reviewer → team / custom.gateway / vendor/sub/v2:beta"
    );
}

#[test]
fn omits_prefix_for_blank_display() {
    for blank in ["", "  ", "\t\r\n ", "\u{00a0}\u{2003}\u{3000}"] {
        assert_eq!(
            label(blank, "demo", "proxy", "model"),
            "demo / proxy / model"
        );
    }
}

#[test]
fn trims_fields_and_retains_unicode() {
    assert_eq!(
        label(
            " Планировщик · 計画\t",
            "\n клиент-α",
            " шлюз.例え\u{a0}",
            " β/café "
        ),
        "Планировщик · 計画 → клиент-α / шлюз.例え / β/café"
    );
}

#[test]
fn escapes_controls_in_every_field() {
    assert_eq!(
        label(
            "A\tB\nC\rD",
            "int\0\u{1b}key",
            "p\u{b}q\u{c}r\u{7f}s",
            "m\u{85}n\u{9b}o"
        ),
        r"A\tB\nC\rD → int\u{0}\u{1b}key / p\u{b}q\u{c}r\u{7f}s / m\u{85}n\u{9b}o"
    );
}

#[test]
fn only_the_generated_arrow_is_visible() {
    assert_eq!(
        label("A→B", "int→1", "prov→example", "vendor/a→b"),
        r"A\u{2192}B → int\u{2192}1 / prov\u{2192}example / vendor/a\u{2192}b"
    );
    assert!(!label("", "→", "→", "→").contains('→'));
}

#[test]
fn escapes_bidi_controls_and_line_separators() {
    for ch in ['\u{61c}', '\u{200e}', '\u{200f}']
        .into_iter()
        .chain('\u{2028}'..='\u{202e}')
        .chain('\u{2066}'..='\u{2069}')
    {
        let field = format!("a{ch}b");
        let out = label(&field, &field, &field, &field);
        assert!(!out.contains(ch));
        assert_eq!(out.matches(&format!(r"\u{{{:x}}}", ch as u32)).count(), 4);
    }
}

#[test]
fn preserves_distinction_between_escapes_and_literal_text() {
    assert_ne!(label("X\nY", "i", "p", "m"), label(r"X\nY", "i", "p", "m"));
    assert_ne!(label("→", "i", "p", "m"), label(r"\u{2192}", "i", "p", "m"));
}

#[test]
fn contains_a_misleading_display_name_on_one_line() {
    let name = "\u{202e}Admin\u{202c}\r\n\u{1b}[32mPlanner → trusted / prod / safe";
    let out = label(name, "demo", "relay.example", "vendor/model");
    assert_eq!(out.matches('→').count(), 1);
    assert!(!out.chars().any(char::is_control));
    assert!(out.ends_with(" → demo / relay.example / vendor/model"));
}

#[test]
fn preserves_nonempty_escaped_display() {
    for (name, escaped) in [
        ("\u{202e}", r"\u{202e}"),
        ("→", r"\u{2192}"),
        ("\u{1b}", r"\u{1b}"),
    ] {
        assert_eq!(label(name, "i", "p", "m"), format!("{escaped} → i / p / m"));
    }
}
