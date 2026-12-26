//! Evidence is local. Worker statements alone never make a check pass.
use super::*;
use std::collections::BTreeSet;

pub const REVIEW_FORMAT: &str = "Report findings as a JSON array, or [] when no issues are found. Each finding has exactly severity (critical, high, medium or low), path (relative), line (positive integer), risk, evidence and reproduction. Do not edit files.";
#[derive(serde::Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
struct Finding {
    severity: String,
    path: String,
    line: u32,
    risk: String,
    evidence: String,
    reproduction: String,
}

pub fn findings(raw: &str) -> Result<Value> {
    ensure!(raw.len() <= 256000, "review too large");
    let values: Vec<Finding> = serde_json::from_str(raw)?;
    ensure!(values.len() <= 1000, "too many findings");
    let mut list = vec![];
    for v in values {
        ensure!(
            matches!(v.severity.as_str(), "critical" | "high" | "medium" | "low")
                && v.path.len() <= 512
                && ar_workspace::safe(&v.path)
                && !v.path.contains(':')
                && (1..=10_000_000).contains(&v.line)
                && v.risk.len() <= 500
                && [&v.risk, &v.evidence, &v.reproduction]
                    .iter()
                    .all(|s| !s.trim().is_empty() && s.len() <= 2000),
            "invalid finding"
        );
        let mut item = json!(v);
        item["id"] = json!(digest(&v));
        list.push(item)
    }
    Ok(json!(list))
}

pub fn report(bytes: &[u8]) -> Result<Value> {
    ensure!(bytes.len() <= 16 * 1024 * 1024, "oversized report");
    let mut cases = Map::new();
    let mut insert = |name: String, passed: bool| -> Result<()> {
        ensure!(
            !name.trim().is_empty()
                && name.len() <= 1000
                && cases.len() < 100_000
                && cases.insert(name, passed).is_none(),
            "missing, duplicate or invalid test identifier"
        );
        Ok(())
    };
    let format = if bytes.iter().find(|c| !c.is_ascii_whitespace()) == Some(&b'<') {
        let doc = roxmltree::Document::parse_with_options(
            std::str::from_utf8(bytes)?,
            roxmltree::ParsingOptions {
                allow_dtd: false,
                nodes_limit: 400_000,
                ..Default::default()
            },
        )?;
        let root = doc.root_element();
        ensure!(
            matches!(root.tag_name().name(), "testsuite" | "testsuites"),
            "expected JUnit root"
        );
        for case in root.descendants().filter(|n| n.has_tag_name("testcase")) {
            let name = case.attribute("name").context("missing testcase name")?;
            let label = case
                .attribute("classname")
                .filter(|s| !s.is_empty())
                .map_or_else(|| name.into(), |c| format!("{c}.{name}"));
            let ok = !case.children().any(|n| {
                n.is_element() && matches!(n.tag_name().name(), "failure" | "error" | "skipped")
            }) && case
                .attribute("status")
                .is_none_or(|v| matches!(v, "run" | "passed" | "success"));
            insert(label, ok)?;
        }
        "junit"
    } else {
        let doc: Value = serde_json::from_slice(bytes)?;
        for item in doc["results"]["tests"]
            .as_array()
            .context("missing CTRF tests")?
        {
            let name = item["name"].as_str().context("missing test name")?;
            let label = item["suite"]
                .as_str()
                .filter(|s| !s.is_empty())
                .map_or_else(|| name.into(), |s| format!("{s}.{name}"));
            insert(label, item["status"] == "passed")?;
        }
        "ctrf"
    };
    ensure!(!cases.is_empty(), "empty report");
    Ok(
        json!({"format":format,"sha256":hash(bytes),"count":cases.len(),"passed":cases.values().all(|v|*v),"tests":cases}),
    )
}

pub fn propose(file: &Path) -> Result<Value> {
    let root = std::env::current_dir()?.canonicalize()?;
    // An absolute path can name the invocation directory through an alias.
    // Resolve only the prefix, keeping all components below it for validation.
    let relative = if file.is_absolute() {
        let prefix = file
            .ancestors()
            .find(|p| {
                p.file_name().is_some_and(|s| s == "openspec")
                    && p.parent()
                        .is_some_and(|p| p.canonicalize().is_ok_and(|base| base == root))
            })
            .and_then(Path::parent)
            .context("choose a local OpenSpec capability")?;
        file.strip_prefix(prefix)?
    } else {
        file
    };
    let name = relative.to_str().context("invalid spec path")?;
    let parts: Vec<_> = name.split('/').collect();
    ensure!(
        ar_workspace::safe(name)
            && matches!(
                parts.as_slice(),
                ["openspec", "specs", _, "spec.md"]
                    | ["openspec", "changes", _, "specs", _, "spec.md"]
            ),
        "choose a local OpenSpec capability"
    );
    let source = root.join(relative);
    ensure!(
        source.canonicalize()? == source
            && source.is_file()
            && source.metadata()?.len() <= 512 * 1024,
        "unexpected OpenSpec source"
    );
    let body = std::fs::read_to_string(source)?;
    let mut rows = vec![];
    let mut fenced = false;
    let mut operation = "BASE";
    let mut seen = BTreeSet::new();
    let mut current = None;
    for line in body.lines() {
        if line.trim_start().starts_with("~~~") || line.trim_start().starts_with("```") {
            fenced = !fenced;
            continue;
        }
        if fenced {
            continue;
        }
        if let Some(heading) = line.strip_prefix("## ") {
            current = None;
            operation = heading.strip_suffix(" Requirements").unwrap_or("BASE");
            continue;
        }
        if let Some(title) = line.strip_prefix("### Requirement:") {
            let title = title.trim();
            ensure!(
                !title.is_empty() && seen.insert(title),
                "ambiguous requirement"
            );
            current = Some(rows.len());
            rows.push(json!({"id":format!("requirement-{}",rows.len()+1),"operation":operation,"text":title,"source":name,"spec_hash":hash(&body),"scenarios":[]}));
        } else if let Some(title) = line.strip_prefix("#### Scenario:")
            && let Some(i) = current
        {
            rows[i]["scenarios"]
                .as_array_mut()
                .unwrap()
                .push(json!(title.trim()));
        }
    }
    ensure!(!rows.is_empty() && !fenced, "incomplete specification");
    Ok(json!({"proposals":rows,"sha256":hash(&body)}))
}

pub fn define(db: &Db, run: &str, request: &Value) -> Result<Value> {
    db.status(None, run)?;
    let criteria = request["criteria"].as_array().context("missing criteria")?;
    let mut used = BTreeSet::new();
    ensure!(
        !criteria.is_empty() && criteria.len() <= 200,
        "invalid criterion count"
    );
    for item in criteria {
        let k = item["id"].as_str().context("criterion id")?;
        ensure!(
            slug(k)
                && used.insert(k)
                && item["text"]
                    .as_str()
                    .is_some_and(|s| !s.trim().is_empty() && s.len() <= 2000),
            "invalid criterion"
        );
        if !item["tests"].is_null() {
            let checks = item["tests"].as_array().context("tests must be an array")?;
            ensure!(
                checks
                    .iter()
                    .all(|c| c.as_str().is_some_and(|s| !s.is_empty())),
                "invalid selector"
            );
        }
        if !item["source"].is_null() || !item["spec_hash"].is_null() {
            let hash = item["spec_hash"].as_str().context("missing spec hash")?;
            ensure!(
                propose(Path::new(
                    item["source"].as_str().context("missing source")?
                ))?["sha256"]
                    == hash,
                "spec changed"
            )
        }
    }
    let version = digest(criteria);
    db.mark(run, &format!("criteria/{version}"), &json!(criteria))?;
    db.mark(run, "criteria_version", &json!(version))?;
    Ok(json!({"version":version,"count":criteria.len()}))
}

pub fn delivery(db: &Db, run: &str) -> Result<Value> {
    let status = db.status(None, run)?;
    let checks = db.marks(run)?;
    let version = checks["criteria_version"].as_str().unwrap_or("");
    let src = &checks[format!("criteria/{version}")];
    let mut rows = vec![];
    for criterion in src.as_array().into_iter().flatten() {
        let tests = criterion["tests"].as_array();
        let covered = tests.is_some_and(|a| {
            !a.is_empty()
                && a.iter()
                    .all(|t| checks["report"]["tests"][t.as_str().unwrap_or("")] == true)
        });
        rows.push(json!({"id":criterion["id"],"text":criterion["text"],"tests_passed":covered,"required":criterion["required"]!=false}));
    }
    Ok(json!({"run":status,"checks":checks,"criteria":rows}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn junit_and_ctrf_preserve_skips() {
        let v=report(br#"<testsuite><testcase name="first"/><testcase name="second"><skipped/></testcase></testsuite>"#).unwrap();
        assert_eq!(v["passed"], false);
        assert!(
            report(br#"{"results":{"tests":[{"name":"a","status":"passed"}]}}"#).unwrap()["passed"]
                == true
        );
        assert!(report(b"<testsuite/>").is_err());
    }
    #[test]
    fn unstructured_review_is_not_a_clean_review() {
        assert_eq!(findings("[]").unwrap(), json!([]));
        assert!(findings("looks good").is_err());
        assert!(findings(r#"[{"path":"../private","line":1,"severity":"low","risk":"x","reproduction":"x","evidence":"x"}]"#).is_err());
    }
}
