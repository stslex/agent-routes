//! Exercise the real guard, including the executable and its interpreter, with no user credentials.
#![cfg(target_os = "macos")]

use ar_sandbox::{Launch, command};
use std::fs;
use std::os::unix::{fs::PermissionsExt, process::CommandExt};
use std::process::Command;

#[test]
fn guarded_script_can_only_edit_the_staged_copy_when_allowed() -> anyhow::Result<()> {
    let lab = tempfile::tempdir()?;
    let root = lab.path().canonicalize()?;
    let home = root.join("private home");
    let work = root.join("work");
    let exe = root.join("offline provider");
    fs::create_dir(&home)?;
    fs::create_dir(&work)?;
    fs::write(root.join("outside"), "private")?;
    fs::write(work.join("file"), "input\n")?;
    fs::write(
        &exe,
        r#"#!/bin/bash
set -eu
read -r line < file
[[ "$line" == input ]]
if cat ../outside 2>/dev/null; then exit 31; fi
if [[ "$1" == edit ]]; then
    echo output >file
elif (echo output >file) 2>/dev/null; then
    exit 32
fi
echo done
"#,
    )?;
    fs::set_permissions(&exe, fs::Permissions::from_mode(0o700))?;
    for edit in [false, true] {
        let spec = command(Launch {
            home: &home,
            work: &work,
            exe: &exe,
            edit,
            args: vec![if edit { "edit" } else { "read" }.into()],
            env: Default::default(),
            relay: None,
            port: None,
            skills: None,
            snapshot_helper: None,
            google_login: false,
            keyring: None,
        })?;
        // current_exe() in an integration test is the test harness. Use the actual CLI.
        let out = Command::new(env!("CARGO_BIN_EXE_agent-routes"))
            .args(spec.get_args())
            .env_clear()
            .envs(
                spec.get_envs()
                    .filter_map(|(k, v)| v.map(|value| (k, value))),
            )
            .current_dir(&work)
            .process_group(0)
            .output()?;
        assert!(
            out.status.success(),
            "guard exited with {}: {}",
            out.status,
            String::from_utf8_lossy(&out.stderr)
        );
        assert_eq!(out.stdout, b"done\n");
        assert_eq!(
            fs::read_to_string(work.join("file"))?,
            if edit { "output\n" } else { "input\n" }
        );
    }
    Ok(())
}
