use super::*;
use std::{
    env,
    io::{ErrorKind, Read},
    os::unix::fs::OpenOptionsExt,
};

fn snapshot(path: &Path) -> Result<Option<String>> {
    let file = match fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW)
        .open(path)
    {
        Ok(f) => f,
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(e.into()),
    };
    ensure!(
        file.metadata()?.is_file(),
        "not a regular configuration file"
    );
    let mut text = String::new();
    file.take(16 * 1024 * 1024 + 1).read_to_string(&mut text)?;
    ensure!(text.len() <= 16 * 1024 * 1024, "configuration too large");
    Ok(Some(text))
}

pub const HOSTS: [&str; 4] = ["codex", "opencode", "agy", "zcode"];
pub fn install(host: &str, apply: bool) -> Result<Value> {
    let bin = env::var_os("AGENT_ROUTES_BIN")
        .map(PathBuf::from)
        .unwrap_or(env::current_exe()?);
    ensure!(bin.is_absolute(), "require absolute launcher");
    let (path, key) = match host {
        "codex" => (
            env::var_os("CODEX_HOME")
                .map(PathBuf::from)
                .unwrap_or(home().join(".codex"))
                .join("config.toml"),
            "mcp_servers",
        ),
        "opencode" => (
            env::var_os("OPENCODE_CONFIG")
                .map(PathBuf::from)
                .unwrap_or_else(|| config().parent().unwrap().join("opencode/opencode.json")),
            "mcp",
        ),
        "agy" => (home().join(".gemini/config/mcp_config.json"), "mcpServers"),
        "zcode" => (home().join(".zcode/cli/config.json"), "mcp"),
        _ => anyhow::bail!("unknown client"),
    };
    ensure!(
        path.is_absolute()
            && !path.starts_with("/nix/store")
            && !path.ancestors().any(|a| a.is_symlink()),
        "managed or unsafe configuration"
    );
    if host == "opencode" {
        ensure!(
            !path.with_extension("jsonc").exists(),
            "preserve JSONC, configure manually"
        )
    }
    let original = snapshot(&path)?;
    let before = original.as_deref().unwrap_or_default();
    let mut first_native = false;
    let desired = |exe: &str| match host {
        "codex" => json!({"command":exe,"args":["mcp"]}),
        "opencode" => json!({"type":"local","command":[exe,"mcp","--host",host]}),
        _ => json!({"command":exe,"args":["mcp","--host",host]}),
    };
    let launcher = bin.to_string_lossy();
    let state_of = |existing: &Value| {
        if existing.is_null() {
            return "available";
        }
        if existing == &desired(&launcher) {
            return "existing";
        }
        if let Some(old) = existing["command"]
            .as_str()
            .or_else(|| existing["command"][0].as_str())
            && Path::new(old)
                .file_name()
                .is_some_and(|k| k == "agent-routes")
            && existing == &desired(old)
        {
            if Path::new(old).is_absolute()
                && let (Ok(a), Ok(b)) = (Path::new(old).canonicalize(), bin.canonicalize())
                && a == b
            {
                return "existing";
            }
            return "outdated";
        }
        "conflict"
    };
    let (state, after) = if host == "codex" {
        let mut d = before.parse::<toml_edit::DocumentMut>()?;
        let mut state = "available";
        if let Some(servers) = d.get(key) {
            ensure!(servers.is_table_like(), "invalid mcp_servers");
            if let Some(item) = servers.get("agent-routes") {
                state = "conflict";
                if let Some(table) = item.as_table_like()
                    && table.len() == 2
                    && let Some(args) = table.get("args").and_then(|v| v.as_array())
                    && args.len() == 1
                    && args.get(0).and_then(|x| x.as_str()) == Some("mcp")
                    && let Some(old) = table.get("command").and_then(|v| v.as_str())
                {
                    state = state_of(&desired(old));
                }
            }
        }
        if matches!(state, "available" | "outdated") {
            d[key]["agent-routes"]["command"] = toml_edit::value(launcher.as_ref());
            d[key]["agent-routes"]["args"] =
                toml_edit::value(["mcp"].into_iter().collect::<toml_edit::Array>());
        }
        (state, d.to_string())
    } else {
        let mut doc: Value = if before.is_empty() {
            json!({})
        } else {
            serde_json::from_str(before)?
        };
        ensure!(
            doc.is_object() && (doc[key].is_null() || doc[key].is_object()),
            "invalid configuration"
        );
        let mut dir = &mut doc[key];
        ensure!(
            host != "opencode" || dir["agent-routes"].is_null(),
            "ambiguous OpenCode entry"
        );
        if key == "mcp" {
            ensure!(
                dir["servers"].is_null() || dir["servers"].is_object(),
                "invalid configuration"
            );
            dir = &mut dir["servers"];
        }
        first_native = host == "zcode" && dir.as_object().is_none_or(|o| o.is_empty());
        let state = state_of(&dir["agent-routes"]);
        if matches!(state, "available" | "outdated") {
            dir["agent-routes"] = desired(&launcher)
        }
        (state, serde_json::to_string_pretty(&doc)?)
    };
    let update = apply && matches!(state, "available" | "outdated");
    if update {
        ensure!(snapshot(&path)? == original, "configuration changed");
    }
    // ZCode stops consulting shared servers once its first native server is added.
    if first_native
        && !matches!(fs::symlink_metadata(home().join(".agents/mcp.json")), Err(e) if e.kind() == ErrorKind::NotFound)
    {
        return Ok(json!({"host":host,"path":path,"state":"conflict","reason":"shared_servers"}));
    }
    if update {
        atomic(&path, after.as_bytes())?
    }
    Ok(json!({"host":host,"path":path,"state":if update{"installed"}else{state}}))
}
pub fn list() -> Value {
    json!(HOSTS.map(|h| install(h, false).unwrap_or_else(|_| json!({"host":h,"state":"conflict"}))))
}
