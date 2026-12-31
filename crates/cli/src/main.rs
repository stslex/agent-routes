use anyhow::{Context, Result, ensure};
use ar_catalog as catalog;
use ar_core::*;
use ar_storage::Db;
use clap::{Parser, Subcommand};
use std::path::PathBuf;
#[derive(Parser)]
#[command(version, about = "Local caller-led workflows and worker isolation")]
struct Args {
    #[command(subcommand)]
    action: Action,
}
#[derive(Subcommand)]
enum Action {
    Init,
    Sync,
    Hosts,
    Register {
        #[arg(long)]
        host: String,
    },
    Migrate {
        #[arg(long, conflicts_with = "restore")]
        preview: bool,
        #[arg(long)]
        restore: bool,
    },
    Mcp {
        #[arg(long)]
        host: Option<String>,
        #[arg(long)]
        lead_model: Option<String>,
    },
    #[command(name = "_mcp-handoff", hide = true)]
    McpHandoff,
    #[command(name = "_panel", hide = true)]
    PanelPipe,
    #[cfg(target_os = "macos")]
    #[command(name = "_files", hide = true)]
    Snapshot {
        paths: String,
    },
    #[command(name = "_worker", hide = true)]
    Worker {
        run: String,
        fingerprint: String,
    },
    #[cfg(target_os = "macos")]
    #[command(name = "_guard", hide = true)]
    Guard {
        #[arg(trailing_var_arg = true, allow_hyphen_values = true)]
        args: Vec<String>,
    },
    Panel {
        #[arg(long)]
        routes: bool,
    },
    Tray,
    Preview {
        command: String,
        #[arg(long)]
        lead_model: Option<String>,
        #[arg(long)]
        json: Option<String>,
    },
    Doctor {
        #[arg(long)]
        json: bool,
    },
    Quota {
        integration: String,
        #[arg(long)]
        refresh: bool,
    },
    Models {
        integration: String,
        /// Query the Antigravity catalog over ACP without sending a prompt.
        #[arg(long)]
        refresh: bool,
    },
    Status {
        run: Option<String>,
    },
    Cancel {
        run: String,
        worker: Option<usize>,
    },
    Analytics {
        #[arg(long)]
        json: bool,
    },
    Bar {
        #[arg(long)]
        watch: bool,
        #[arg(long)]
        details: bool,
    },
    Findings {
        run: String,
        worker: usize,
        #[arg(long, num_args = 2)]
        set: Vec<String>,
    },
    Coordinate {
        operation: String,
        #[arg(long)]
        run: Option<String>,
        #[arg(long)]
        input: Option<PathBuf>,
        #[arg(long, default_value = "{}")]
        json: String,
    },
}
fn panel(tray: bool, routes: bool) -> Result<()> {
    let path = std::env::current_exe()?;
    #[cfg(target_os = "linux")]
    let exe = path.with_file_name("agent-routes-panel");
    #[cfg(target_os = "macos")]
    let exe = path.parent().unwrap().join("../../MacOS/AgentRoutes");
    let mut cmd = std::process::Command::new(exe);
    if tray {
        cmd.arg("--tray");
    }
    if routes {
        cmd.arg("--routes");
    }
    cmd.spawn()?;
    Ok(())
}
#[tokio::main(flavor = "multi_thread", worker_threads = 2)]
async fn main() -> Result<()> {
    let value = match Args::parse().action {
        Action::Mcp { host, lead_model } => return ar_mcp::serve(host, lead_model).await,
        Action::McpHandoff => return ar_mcp::handoff().await,
        Action::PanelPipe => return ar_desktop_api::serve().await,
        #[cfg(target_os = "macos")]
        Action::Snapshot { paths } => {
            return ar_mcp::serve_snapshot(serde_json::from_str(&paths)?).await;
        }
        Action::Worker { run, fingerprint } => {
            return ar_runtime::supervise(&run, &fingerprint).await;
        }
        #[cfg(target_os = "macos")]
        Action::Guard { args } => return ar_sandbox::guard(args),
        Action::Panel { routes } => return panel(false, routes),
        Action::Tray => return panel(true, false),
        Action::Sync => json!(catalog::sync()?.notices),
        Action::Init => json!(catalog::upgrade()?.notices),
        Action::Migrate { preview, restore } => {
            if restore {
                catalog::restore()?;
                json!({"restored":true})
            } else if preview {
                json!(catalog::preview()?)
            } else {
                json!(catalog::upgrade()?)
            }
        }
        Action::Hosts => catalog::hosts::list(),
        Action::Register { host } => catalog::hosts::install(&host, true)?,
        Action::Quota {
            integration,
            refresh,
        } => {
            let c = catalog::load()?;
            let t = c.targets.get(&integration).context("unknown connection")?;
            if refresh {
                ar_providers::quota::refresh(t).await?
            } else {
                ar_providers::quota::cached(t)
            }
        }
        Action::Models {
            integration,
            refresh,
        } => {
            let c = catalog::load()?;
            let t = c.targets.get(&integration).context("unknown integration")?;
            let request = if refresh {
                ar_providers::ModelRequest::Refresh
            } else {
                ar_providers::ModelRequest::Cached
            };
            ar_providers::model_suggestions(t, request).await
        }
        Action::Doctor { json: _ } => {
            let installed = ar_sandbox::preflight().is_ok();
            let ready = installed && ar_sandbox::diagnose_worker(false).is_ok();
            let mut value = json!({
                "version": 2,
                "config": catalog::load().is_ok(),
                "sandbox_installed": installed,
                "sandbox": ready,
                "codex_sandbox": ready && (!cfg!(target_os = "linux") || ar_sandbox::diagnose_worker(true).is_ok()),
            });
            for exe in [
                "git",
                "bwrap",
                "socat",
                "xdg-dbus-proxy",
                "codex",
                "hermes",
                "agy",
                "opencode",
            ] {
                value[exe] = json!(ar_sandbox::which(exe).is_ok())
            }
            value
        }
        Action::Status { run } => {
            if let Some(id) = run {
                let db = Db::open()?;
                db.reconcile()?;
                if id.len() == 16 {
                    ar_storage::legacy_status(&id)?
                } else {
                    db.status(None, &id)?
                }
            } else {
                ar_insights::activity(200)?
            }
        }
        Action::Cancel { run, worker } => Db::open()?.cancel(None, &run, worker)?,
        Action::Analytics { .. } => ar_insights::analytics()?,
        Action::Bar { watch, details } => loop {
            let v = ar_insights::bar(details)?;
            if !watch {
                break v;
            }
            println!("{v}");
            tokio::time::sleep(std::time::Duration::from_secs(1)).await;
        },
        Action::Preview {
            command,
            lead_model,
            json,
        } => {
            let mut s = ar_runtime::Session::new("CLI".into(), lead_model);
            let view = s.open(
                &catalog::load()?,
                &json!({"command_id":command,"goal":"Preview","preview_only":true}),
                Some(ar_workspace::root(&std::env::current_dir()?)?),
            )?;
            if let Some(args) = json {
                let mut v: Value = serde_json::from_str(&args)?;
                ensure!(v.is_object(), "preview object required");
                v["invocation_id"] = view["invocation_id"].clone();
                s.call("routes_preview", v)?
            } else {
                view
            }
        }
        Action::Findings { run, worker, set } => {
            let db = Db::open()?;
            let result = ar_insights::result(&run, worker)?;
            if !set.is_empty() {
                let updates = set
                    .chunks_exact(2)
                    .map(|pair| (pair[0].as_str(), pair[1].as_str()));
                ar_insights::mark_findings(&db, &run, worker, updates)?;
            }
            json!({"report":result["report"],"decisions":db.marks(&run)?})
        }
        Action::Coordinate {
            operation,
            run,
            input,
            json,
        } => {
            let mut v: Value = serde_json::from_str(&json)?;
            ensure!(v.is_object(), "object required");
            if operation == "propose" {
                ar_insights::propose(&input.context("--input")?)?
            } else if operation == "define" {
                ar_insights::define(&Db::open()?, &run.context("--run")?, &v)?
            } else if operation == "import-report" {
                ar_insights::import_report(&run.context("--run")?, &input.context("--input")?)?
            } else {
                v["version"] = json!(2);
                v["action"] = json!(operation);
                if let Some(id) = run {
                    v["run_id"] = json!(id)
                }
                ar_desktop_api::handle(&v).await?
            }
        }
    };
    println!("{value}");
    Ok(())
}
