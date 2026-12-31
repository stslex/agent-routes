use super::*;

pub(super) fn display<'a>(p: &'a Participant, t: &'a Integration) -> &'a str {
    if p.name.is_empty() { &t.name } else { &p.name }
}

pub(super) fn resolved(p: &Participant, t: &Integration, dest: &Value) -> Result<String> {
    Ok(label(
        display(p, t),
        &p.integration,
        field(dest, "provider")?,
        field(dest, "model")?,
    ))
}

pub(super) fn label(display: &str, integration: &str, provider: &str, model: &str) -> String {
    let mut out = String::new();
    let display = display.trim();
    if !display.is_empty() {
        push_field(&mut out, display);
        out.push_str(" → ");
    }

    push_field(&mut out, integration.trim());
    out.push_str(" / ");
    push_field(&mut out, provider.trim());
    out.push_str(" / ");
    push_field(&mut out, model.trim());
    out
}

fn push_field(out: &mut String, field: &str) {
    for ch in field.chars() {
        // Unicode Bidi_Control is separate from the control characters Rust detects.
        if ch.is_control()
            || matches!(
                ch,
                '\u{061c}' | '\u{200e}'..='\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2066}'..='\u{2069}' | '→' | '\\'
            )
        {
            out.extend(ch.escape_default());
        } else {
            out.push(ch);
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Choice {
    participant_id: String,
    model: Option<String>,
    effort: Option<String>,
}

// Labels are presentation only. The permission is bound to the exact
// participant, resolved destination and account that produced each label.
#[derive(Serialize, Deserialize)]
pub(super) struct Recipient {
    selection: String,
    label: String,
    details: String,
    binding: String,
}

impl Recipient {
    pub(super) fn check(&self, binding: &str) -> Result<()> {
        // Account bindings survive a login token refresh. The preview itself
        // is separately bound to the exact client and credential revision.
        ensure!(
            self.binding == binding,
            "approved account or recipient changed"
        );
        Ok(())
    }
}

#[derive(Serialize, Deserialize)]
pub struct FolderRecipients(Vec<Recipient>);

impl FolderRecipients {
    pub fn labels(&self) -> Vec<&str> {
        self.0.iter().map(|r| r.label.as_str()).collect()
    }

    pub fn confirmation(&self) -> String {
        self.0
            .iter()
            .map(|r| format!("{}\n  {}", r.label, r.details))
            .collect::<Vec<_>>()
            .join("\n")
    }

    pub(super) fn approved(&self, selection: &str) -> Result<&Recipient> {
        self.0
            .iter()
            .find(|r| r.selection == selection)
            .context("recipient not approved for this folder")
    }
}

impl Invocation {
    pub fn folder_recipients(
        &self,
        c: &Catalog,
        q: &Request,
        requested: &Value,
    ) -> Result<FolderRecipients> {
        self.check_authorization()?;
        let selection: Vec<Choice> = serde_json::from_value(requested.clone())?;
        ensure!(
            !selection.is_empty() && phase(&q.phase),
            "select recipients and phase"
        );
        let (step, _) = self.selection(c, q, false)?;
        let team = flow::team(c, step.is_none().then_some(self.command.as_str()), step)?;
        let mut checked = Vec::new();
        let mut seen = BTreeSet::new();
        for choice in selection {
            let id = choice.participant_id;
            ensure!(seen.insert(id.clone()), "duplicate recipient");
            let (p, _) = team
                .iter()
                .find(|(p, _)| p.id.0 == id)
                .context("participant outside command")?;
            let t = c
                .targets
                .get(&p.integration)
                .context("missing integration")?;
            let a = Assignment {
                model: choice.model,
                effort: choice.effort,
                ..Default::default()
            };
            choices(p, &a, &q.phase, &self.model)?;
            checked.push((p, t, a));
        }
        // Validate the entire selection before probing any account.
        let mut recipients = Vec::new();
        for (p, t, a) in checked {
            let (dest, binding) = effective(p, t, &a, &q.phase, &self.model)?;
            let mut details = String::new();
            for name in ["client", "profile", "funding"] {
                if let Some(value) = dest[name].as_str().filter(|s| !s.is_empty()) {
                    push_field(&mut details, value);
                    details.push_str(" · ");
                }
            }
            details.push_str(&format!("Account {}", access::short(&binding)));
            recipients.push(Recipient {
                selection: digest((p, t, &dest["model"], &dest["effort"])),
                label: resolved(p, t, &dest)?,
                details,
                binding,
            });
        }
        Ok(FolderRecipients(recipients))
    }
}
