//! Private Codex stdio endpoint. Only the staged directory is visible to
//! these tools. This server has no catalog, account or dispatch capability.
use super::*;
use ar_workspace as workspace;
use std::fs;

struct Files {
    root: PathBuf,
    writes: Vec<String>,
}
impl Files {
    fn execute(&self, name: &str, args: Value) -> Result<Value> {
        let offset = args
            .get("offset")
            .filter(|v| !v.is_null())
            .map(|v| v.as_u64().context("invalid offset"))
            .transpose()?
            .unwrap_or(0) as usize;
        match name {
            "list_files" => {
                let key = if args["directory"].is_null() {
                    "."
                } else {
                    args["directory"].as_str().context("invalid directory")?
                };
                ensure!(key == "." || workspace::safe(key), "unsafe directory");
                let dir = self.root.join(key);
                ensure!(dir.canonicalize()? == dir, "unsafe directory");
                let mut names = Vec::new();
                for child in fs::read_dir(dir)? {
                    let child = child?;
                    let kind = child.file_type()?;
                    let Ok(name) = child.file_name().into_string() else {
                        continue;
                    };
                    if !workspace::safe(&name) && name != ".agent-routes.diff" {
                        continue;
                    }
                    if kind.is_dir() {
                        names.push(format!("{name}/"));
                    } else if kind.is_file() {
                        names.push(name);
                    }
                }
                names.sort();
                Ok(json!({"files":names.into_iter().skip(offset).take(500).collect::<Vec<_>>()}))
            }
            "read_file" => {
                Ok(json!({"text":workspace::staged_text(&self.root,field(&args,"path")?,offset)?}))
            }
            "write_file" if !self.writes.is_empty() => {
                workspace::replace_staged(
                    &self.root,
                    field(&args, "path")?,
                    &self.writes,
                    args["content"].as_str().context("text required")?,
                )?;
                Ok(json!({"saved":true}))
            }
            _ => anyhow::bail!("unavailable snapshot tool"),
        }
    }
}

impl ServerHandler for Files {
    fn get_info(&self) -> ServerInfo {
        ServerInfo::new(ServerCapabilities::builder().enable_tools().build())
            .with_instructions("Files in an isolated snapshot. Use relative paths.")
    }
    async fn list_tools(
        &self,
        _: Option<PaginatedRequestParams>,
        _: Ctx,
    ) -> Result<ListToolsResult, rmcp::ErrorData> {
        let offset = json!({"type":"integer","minimum":0});
        let string = json!({"type":"string"});
        let build = |name, effect: Effect, description, props, required| {
            let schema = json!({
                "type":"object","properties":props,"required":required,"additionalProperties":false
            });
            Tool::new(name, description, schema.as_object().unwrap().clone())
                .with_annotations(effect.annotations())
        };
        let mut tools = vec![
            build(
                "list_files",
                Effect::Read,
                "List a directory, 500 names per page.",
                json!({"directory":string,"offset":offset}),
                json!([]),
            ),
            build(
                "read_file",
                Effect::Read,
                "Read 32000 characters from a file or .agent-routes.diff.",
                json!({"path":string,"offset":offset}),
                json!(["path"]),
            ),
        ];
        if !self.writes.is_empty() {
            tools.push(build(
                "write_file",
                Effect::Update,
                "Replace UTF-8 text in an allowed patch path.",
                json!({"path":string,"content":string}),
                json!(["path", "content"]),
            ));
        }
        Ok(ListToolsResult::with_all_items(tools))
    }
    async fn call_tool(
        &self,
        q: CallToolRequestParams,
        _: Ctx,
    ) -> Result<CallToolResult, rmcp::ErrorData> {
        Ok(
            match self.execute(&q.name, Value::Object(q.arguments.unwrap_or_default())) {
                Ok(data) => CallToolResult::structured(data),
                Err(error) => CallToolResult::structured_error(json!({"error":error.to_string()})),
            },
        )
    }
}

pub async fn serve_snapshot(writes: Vec<String>) -> Result<()> {
    let root = std::env::current_dir()?.canonicalize()?;
    ensure!(
        root.ends_with("workspace")
            && root
                .parent()
                .and_then(Path::file_name)
                .is_some_and(|s| s.to_string_lossy().starts_with("stage-"))
            && writes.iter().all(|p| workspace::safe(p)),
        "expected staged workspace"
    );
    Files { root, writes }
        .serve(rmcp::transport::stdio())
        .await?
        .waiting()
        .await?;
    Ok(())
}

#[test]
fn optional_file_arguments_are_strict_unless_null() {
    let dir = tempfile::tempdir().unwrap();
    let files = Files {
        root: dir.path().canonicalize().unwrap(),
        writes: vec![],
    };
    fs::write(files.root.join("file"), "text").unwrap();
    assert_eq!(
        files
            .execute("list_files", json!({"offset":null,"directory":null}))
            .unwrap()["files"],
        json!(["file"])
    );
    assert_eq!(
        files
            .execute("read_file", json!({"path":"file","offset":null}))
            .unwrap()["text"],
        "text"
    );
    for invalid in [
        json!({"directory":1}),
        json!({"directory":[]}),
        json!({"offset":-1}),
        json!({"offset":"0"}),
    ] {
        assert!(files.execute("list_files", invalid).is_err());
    }
}
