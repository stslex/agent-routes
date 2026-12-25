//! Only the explicit local CLI refresh runs the account RPC.
use super::*;
use std::time::Duration;
use tokio::io::Lines;
use tokio::process::ChildStdout;

fn scope(auth: &Value) -> Result<String> {
    Ok(digest((
        "openai",
        "chatgpt",
        text(&auth["tokens"]["account_id"])?,
    )))
}
fn path(id: &str) -> PathBuf {
    state().join("quota-v2").join(format!("{id}.json"))
}
fn windows(result: &Value) -> Result<Vec<Value>> {
    let mut list = vec![];
    let mut buckets = result["rateLimitsByLimitId"]
        .as_object()
        .cloned()
        .unwrap_or_default();
    if buckets.is_empty() {
        let r = &result["rateLimits"];
        buckets.insert(r["limitId"].as_str().unwrap_or("codex").into(), r.clone());
    }
    ensure!(buckets.len() <= 50, "invalid rate limits");
    for (id, bucket) in buckets {
        ensure!(
            !id.is_empty()
                && id.len() <= 100
                && id
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || b"._:-".contains(&c))
                && (bucket["limitId"].is_null() || bucket["limitId"] == id),
            "invalid quota bucket"
        );
        for key in ["primary", "secondary"] {
            let item = &bucket[key];
            if item.is_null() {
                continue;
            }
            let used = item["usedPercent"]
                .as_f64()
                .filter(|v| (0.0..=100.0).contains(v))
                .context("invalid quota")?;
            ensure!(
                item["resetsAt"].is_null() || item["resetsAt"].as_i64().is_some_and(|r| r > 0),
                "invalid reset"
            );
            list.push(json!({"bucket":id,"window":key,"remaining_percent":100.0-used,"minutes":item["windowDurationMins"],"resets_at":item["resetsAt"]}));
        }
    }
    ensure!(!list.is_empty(), "no measured windows");
    Ok(list)
}
pub fn cached(t: &Integration) -> Value {
    if t.kind != "codex" && !t.codex_login {
        return Value::Null;
    }
    let Ok(key) = login().and_then(|a| scope(&a)) else {
        return Value::Null;
    };
    let mut doc = read(&path(&key))
        .ok()
        .filter(|v| {
            v["windows"].as_array().is_some_and(|a| !a.is_empty()) && v["observed"].is_i64()
        })
        .unwrap_or_else(|| json!({"state":"unknown"}));
    if let Some(at) = doc["observed"].as_i64() {
        let age = (now() / 1000).saturating_sub(at);
        let stale = !(0..300).contains(&age)
            || doc["windows"]
                .as_array()
                .into_iter()
                .flatten()
                .any(|w| w["resets_at"].as_i64().is_some_and(|t| t <= now() / 1000));
        doc["state"] = json!(if stale { "stale" } else { "fresh" });
    }
    doc["account_ref"] = json!(&key[..12]);
    doc
}
async fn reply(lines: &mut Lines<BufReader<ChildStdout>>, id: i32) -> Result<Value> {
    for _ in 0..100 {
        let line = lines
            .next_line()
            .await?
            .context("missing app server reply")?;
        ensure!(line.len() <= 1024 * 1024, "oversized account reply");
        let v: Value = serde_json::from_str(&line)?;
        if v["id"] == id && v["method"].is_null() {
            ensure!(v["result"].is_object(), "unsupported account call");
            return Ok(v["result"].clone());
        }
    }
    bail!("missing response")
}
pub async fn refresh(t: &Integration) -> Result<Value> {
    ensure!(
        t.kind == "codex" || t.codex_login,
        "quota unavailable for this integration"
    );
    let auth = login()?;
    let key = scope(&auth)?;
    let dir = tempfile::Builder::new()
        .prefix("routes-quota-")
        .tempdir_in(if cfg!(target_os = "linux") {
            "/dev/shm"
        } else {
            "/tmp"
        })?;
    let isolated = dir.path().join(".codex");
    save(&isolated.join("auth.json"), &auth)?;
    let mut child = Command::new(which("codex")?)
        .arg("app-server")
        .current_dir(dir.path())
        .env_clear()
        .env("PATH", env::var_os("PATH").unwrap_or_default())
        .env("HOME", dir.path())
        .env("CODEX_HOME", &isolated)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()?;
    let mut input = child.stdin.take().unwrap();
    let mut lines = BufReader::new(child.stdout.take().unwrap()).lines();
    let result=tokio::time::timeout(Duration::from_secs(20),async{
        input.write_all(b"{\"id\":1,\"method\":\"initialize\",\"params\":{\"clientInfo\":{\"name\":\"agent-routes\",\"version\":\"1\"}}}\n").await?;
        reply(&mut lines,1).await?;
        input.write_all(b"{\"method\":\"initialized\",\"params\":{}}\n{\"id\":2,\"method\":\"account/rateLimits/read\",\"params\":{\"excludeResetCreditDetails\":true}}\n").await?;
        reply(&mut lines,2).await
    }).await;
    let _ = child.kill().await;
    let result = result??;
    ensure!(
        result["accountId"] == auth["tokens"]["account_id"] && scope(&login()?)? == key,
        "account changed"
    );
    save(
        &path(&key),
        json!({"windows":windows(&result)?,"observed":now()/1000}),
    )?;
    Ok(cached(t))
}
#[test]
fn no_inferred_remaining_credits() {
    assert!(windows(&json!({"rateLimits":{}})).is_err());
    let data = windows(&json!({"rateLimits":{"primary":{"usedPercent":73}}})).unwrap();
    assert_eq!(data[0]["remaining_percent"], 27.0);
    assert!(windows(&json!({"rateLimits":{"primary":{"usedPercent":-1}}})).is_err())
}
