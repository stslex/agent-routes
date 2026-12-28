//! OS boundaries. There is deliberately no unconfined worker mode.
use anyhow::{Context, Result, ensure};
use ar_core::Map;
#[cfg(target_os = "macos")]
mod hermes;
#[cfg(target_os = "macos")]
pub use hermes::Hermes;
use std::{
    env,
    path::{Path, PathBuf},
    process::Command,
};
pub fn which(name: &str) -> Result<PathBuf> {
    use std::os::unix::fs::PermissionsExt;
    ensure!(!name.contains('/'), "binary name required");
    let executable = |p: &PathBuf| {
        p.metadata()
            .is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
    };
    let p = env::split_paths(&env::var_os("PATH").unwrap_or_default())
        .filter(|p| p.is_absolute())
        .map(|p| p.join(name))
        .find(executable);
    #[cfg(target_os = "macos")]
    let p = p.or_else(|| {
        if env::var_os("AGENT_ROUTES_PATH_ONLY").is_some() { return None; }
        let mut paths = vec![
            ar_core::home().join(".local/bin").join(name),
            Path::new("/opt/homebrew/bin").join(name),
            Path::new("/usr/local/bin").join(name),
        ];
        if name == "codex" {
            paths.extend([
                PathBuf::from("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"),
                PathBuf::from("/Applications/Codex.app/Contents/Resources/codex"),
            ]);
        }
        paths.into_iter().find(executable)
    });
    p.with_context(|| format!("{name} unavailable"))
}
pub struct Launch<'a> {
    pub home: &'a Path,
    pub work: &'a Path,
    pub exe: &'a Path,
    pub args: Vec<String>,
    pub env: Map<String>,
    pub edit: bool,
    pub relay: Option<&'a Path>,
    pub port: Option<u16>,
    pub skills: Option<&'a Path>,
    pub snapshot_helper: Option<&'a Path>,
    pub keyring: Option<&'a Path>,
    pub google_login: bool,
}
pub fn preflight() -> Result<()> {
    #[cfg(target_os = "linux")]
    {
        which("bwrap")?;
    }
    #[cfg(target_os = "macos")]
    ensure!(
        Path::new("/usr/bin/sandbox-exec").is_file(),
        "sandbox-exec unavailable"
    );
    Ok(())
}

/// Bound the entire status operation, including the pipe. A child process may
/// leave stdout open in a descendant or fill it before the parent exits.
pub fn probe_output(command: &mut Command, limit: u64) -> Result<Vec<u8>> {
    capture_probe(command, limit, std::process::Stdio::null())
}

fn capture_probe(
    command: &mut Command,
    limit: u64,
    stderr: std::process::Stdio,
) -> Result<Vec<u8>> {
    use std::{
        io::{ErrorKind, Read},
        os::fd::AsRawFd,
        process::Stdio,
        time::{Duration, Instant},
    };
    #[cfg(target_os = "macos")]
    {
        use std::os::unix::process::CommandExt;
        command.process_group(0);
    }
    let mut child = command
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(stderr)
        .spawn()?;
    #[cfg(target_os = "macos")]
    let _group = ProcessGroup(child.id());
    let result = (|| {
        let out = child.stdout.take().context("missing account status")?;
        // SAFETY: the pipe stays owned by out until the read loop exits.
        ensure!(
            unsafe { libc::fcntl(out.as_raw_fd(), libc::F_SETFL, libc::O_NONBLOCK) } != -1,
            "cannot poll account status"
        );
        let mut reader = out.take(limit + 1);
        let mut data = Vec::new();
        let deadline = Instant::now() + Duration::from_secs(15);
        loop {
            let done = match reader.read_to_end(&mut data) {
                Ok(_) => true,
                Err(e) if e.kind() == ErrorKind::WouldBlock => false,
                Err(e) => return Err(e.into()),
            };
            ensure!(data.len() as u64 <= limit, "oversized account status");
            if let Some(status) = child.try_wait()? {
                ensure!(status.success(), "check provider sign-in");
                if done {
                    return Ok(data);
                }
                // Drain buffered bytes, but do not wait indefinitely for descendants.
                match reader.read_to_end(&mut data) {
                    Ok(_) => {}
                    Err(e) if e.kind() == ErrorKind::WouldBlock => {}
                    Err(e) => return Err(e.into()),
                }
                ensure!(data.len() as u64 <= limit, "oversized account status");
                return Ok(data);
            }
            ensure!(Instant::now() < deadline, "account verification timed out");
            std::thread::sleep(Duration::from_millis(20));
        }
    })();
    if result.is_err() {
        let _ = child.kill();
        let _ = child.wait();
    }
    result
}

/// Test the OS boundary before reserving a paid attempt, including the
/// staging filesystem used by the selected client.
pub fn probe_worker(memory_home: bool) -> Result<()> {
    check_launch(memory_home, std::process::Stdio::null())
}

/// Only the local diagnostic command can display the sandbox tool's stderr.
/// Provider account probes and the MCP server keep their stderr private.
pub fn diagnose_worker(memory_home: bool) -> Result<()> {
    check_launch(memory_home, std::process::Stdio::inherit())
}

fn check_launch(memory_home: bool, stderr: std::process::Stdio) -> Result<()> {
    let temp = tempfile::Builder::new()
        .prefix("routes-check-")
        .tempdir_in(if memory_home { "/dev/shm" } else { "/tmp" })?;
    let home = temp.path().join("home");
    let work = temp.path().join("work");
    ar_core::private(&home)?;
    ar_core::private(&work)?;
    #[cfg(target_os = "linux")]
    // Resolving a coreutils applet symlink can change its argv[0]. Exercise
    // the same shell and bind mounts the worker uses, with a positive witness.
    let (exe, args) = (
        which("bash")?,
        vec![
            "--noprofile".into(),
            "--norc".into(),
            "-ec".into(),
            r#"[[ "$PWD" == /project && "$HOME" == /home/worker ]]
               printf ready > "$HOME/ready"
               if (: > /project/forbidden) 2>/dev/null; then exit 1; fi"#
                .into(),
        ],
    );
    #[cfg(target_os = "macos")]
    let (exe, args) = (PathBuf::from("/usr/bin/true"), vec![]);
    let mut cmd = command(Launch {
        home: &home,
        work: &work,
        exe: &exe,
        args,
        env: Map::new(),
        edit: false,
        relay: None,
        port: None,
        skills: None,
        snapshot_helper: None,
        keyring: None,
        google_login: false,
    })?;
    capture_probe(&mut cmd, 1024, stderr).context("cannot start isolated worker")?;
    #[cfg(target_os = "linux")]
    ensure!(
        home.join("ready").is_file() && !work.join("forbidden").try_exists()?,
        "worker mount check failed"
    );
    Ok(())
}
const IMMUTABLE: &[&str] = &[
    ".codex/auth.json",
    ".gemini/antigravity-cli/settings.json",
    ".config/opencode/opencode.json",
    ".hermes/profiles/work/auth.json",
    ".hermes/profiles/work/config.yaml",
];

#[cfg(target_os = "linux")]
pub fn command(l: Launch<'_>) -> Result<Command> {
    let mut c = Command::new(which("bwrap")?);
    c.env_clear().args([
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--tmpfs",
        "/home",
        "--dir",
        "/run/user",
        "--setenv",
        "XDG_RUNTIME_DIR",
        "/run/user",
        "--setenv",
        "HOME",
        "/home/worker",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "USER",
        "worker",
    ]);
    for dir in ["/nix/store", "/usr", "/bin", "/lib", "/lib64"] {
        if Path::new(dir).is_dir() {
            c.args(["--ro-bind", dir, dir]);
        }
    }
    let mut path = vec!["/usr/bin".to_string(), "/bin".to_string()];
    for name in ["git", "bash", "env", "ls", "grep", "sed", "socat"] {
        if let Ok(p) = which(name) {
            path.push(p.canonicalize()?.parent().unwrap().display().to_string())
        }
    }
    c.args(["--setenv", "PATH", &path.join(":"), "--bind"])
        .arg(l.home)
        .arg("/home/worker")
        .arg(if l.edit { "--bind" } else { "--ro-bind" })
        .arg(l.work)
        .args(["/project", "--chdir", "/project"]);
    for (k, v) in l.env {
        c.args(["--setenv", &k, &v]);
    }
    let mut mounts = Vec::new();
    for &name in IMMUTABLE {
        let file = l.home.join(name);
        if file.try_exists()? {
            mounts.push((file, name));
        }
    }
    if let Some(skills) = l.skills {
        mounts.push((skills.to_owned(), ".hermes/profiles/work/skills"));
    }
    if let Some(keyring) = l.keyring {
        let dest = ".config/antigravity/credential-user-scope";
        let scope = ar_core::home().join(dest);
        if scope.try_exists()? {
            ensure!(
                scope.is_file() && scope.canonicalize()? == scope,
                "invalid Antigravity scope"
            );
            mounts.push((scope, dest));
        }
        c.arg("--ro-bind").arg(keyring).args([
            "/keyring",
            "--setenv",
            "DBUS_SESSION_BUS_ADDRESS",
            "unix:path=/keyring",
        ]);
    }
    // A read-only file mount alone does not prevent renaming its parent.
    // Bind ancestors in path order, keeping sibling files writable.
    let mut parents = std::collections::BTreeSet::new();
    for (_, name) in &mounts {
        parents.extend(
            Path::new(name)
                .ancestors()
                .skip(1)
                .filter(|p| !p.as_os_str().is_empty()),
        );
    }
    let worker_home = Path::new("/home/worker");
    for parent in parents {
        let source = l.home.join(parent);
        ar_core::private(&source)?;
        c.arg("--bind").arg(source).arg(worker_home.join(parent));
    }
    for (source, name) in mounts {
        c.arg("--ro-bind").arg(source).arg(worker_home.join(name));
    }
    let exe = l.exe.canonicalize()?;
    // Single-file clients outside system paths get just their executable, never its parent.
    let bin = if ["/usr", "/bin", "/nix/store"]
        .iter()
        .any(|d| exe.starts_with(d))
    {
        exe
    } else {
        c.arg("--ro-bind").arg(exe).arg("/client");
        PathBuf::from("/client")
    };
    if let Some(sock) = l.relay {
        which("socat")?;
        // The network namespace is private. Observe LISTEN without sending
        // an empty connection to the HTTP server. 0x141B is port 5147.
        let start = r#"
            socat TCP4-LISTEN:5147,bind=127.0.0.1,reuseaddr,fork UNIX-CONNECT:/model.sock &
            relay=$!
            for ((i=0; i<100; i++)); do
                kill -0 "$relay" 2>/dev/null || exit 1
                ready=0
                while read -r slot addr remote state rest; do
                    if [[ "$addr" == 0100007F:141B && "$state" == 0A ]]; then
                        ready=1
                        break
                    fi
                done < /proc/net/tcp
                # Only exec after the loop has restored the client's stdin.
                if ((ready)); then exec "$@"; fi
                sleep 0.02 || exit 1
            done
            exit 1
        "#;
        c.arg("--ro-bind")
            .arg(sock)
            .args(["/model.sock", "--", "bash", "-c", start, "worker"]);
    } else {
        c.arg("--share-net");
        for file in [
            "/etc/resolv.conf",
            "/etc/hosts",
            "/etc/ssl/certs",
            // NixOS links its CA bundles through /etc/static before /nix/store.
            "/etc/static/ssl/certs",
            "/etc/nsswitch.conf",
        ] {
            if Path::new(file).exists() {
                c.args(["--ro-bind", file, file]);
            }
        }
        c.arg("--");
    }
    c.arg(bin).args(l.args);
    Ok(c)
}

// Both "login --status" and ACP stat this optional marker to select the
// Google session. Denying stat fails sign-in, even with a private --gemini-dir.
#[cfg(target_os = "macos")]
fn google_session_marker(cmd: &mut Command, profile: &mut String, account: &Path) {
    let marker = account.join(".gemini/antigravity-unified-session");
    cmd.arg(format!("-DAGY_SESSION_MARKER={}", marker.display()));
    profile.push_str(r#"(allow file-read-metadata (literal (param "AGY_SESSION_MARKER")))"#);
}

#[cfg(all(test, target_os = "macos"))]
#[test]
fn google_login_can_stat_only_the_unified_session_marker() -> Result<()> {
    let temp = tempfile::tempdir()?;
    let account = temp.path().canonicalize()?;
    let gemini = account.join(".gemini");
    std::fs::create_dir(&gemini)?;
    let marker = gemini.join("antigravity-unified-session");
    let sibling = gemini.join("settings.json");
    std::fs::write(&marker, "private")?;
    std::fs::write(&sibling, "{}")?;

    // Exercise the real Seatbelt rule with a synthetic home and no Google login.
    let mut cmd = Command::new("/usr/bin/sandbox-exec");
    cmd.env_clear()
        .arg(format!("-DTEST_HOME={}", account.display()));
    let mut profile = String::from(
        r#"(version 1) (allow default) (deny file-read* (subpath (param "TEST_HOME")))"#,
    );
    google_session_marker(&mut cmd, &mut profile, &account);
    let status = cmd
        .args(["-p", &profile, "/bin/sh", "-c"])
        .arg(r#"test -f "$1" && ! ( : < "$1" ) 2>/dev/null && ! test -e "$2""#)
        .arg("probe")
        .arg(marker)
        .arg(sibling)
        .status()?;
    ensure!(status.success(), "unexpected Google session marker access");
    Ok(())
}

#[cfg(target_os = "macos")]
pub fn command(l: Launch<'_>) -> Result<Command> {
    darwin_command(l, None)
}

#[cfg(target_os = "macos")]
fn darwin_command(l: Launch<'_>, hermes: Option<&Hermes>) -> Result<Command> {
    use std::os::unix::process::CommandExt;
    preflight()?;
    let mut c = Command::new(env::current_exe()?);
    c.arg("_guard")
        .arg("/usr/bin/sandbox-exec")
        .env_clear()
        .env("HOME", l.home)
        .env("TMPDIR", l.home)
        .env("PATH", "/usr/bin:/bin")
        .envs(l.env);
    let mut profile = String::from(
        r#"(version 1)
 (deny default)
 (allow process-fork sysctl-read)
 (allow mach-lookup (global-name "com.apple.system.logger"))
 (allow process-exec (literal (param "EXE")) (subpath "/usr/bin") (subpath "/bin"))
 ; dyld opens the mount point itself during startup. This is not a subpath.
 (allow file-read-metadata file-read-data (literal "/"))
 (allow file-read-metadata (literal "/var") (literal "/etc") (literal "/tmp"))
 (allow file-read* (literal (param "EXE")) (subpath (param "WORK")) (subpath (param "PRIVATE"))
 (subpath "/System") (subpath "/usr/lib") (subpath "/usr/share") (subpath "/usr/bin") (subpath "/bin")
 (subpath "/dev/fd") (literal "/dev/null") (literal "/dev/urandom") (literal "/dev/random")
 (literal "/private/etc/ssl/openssl.cnf")
 (literal "/private/etc/localtime") (subpath "/private/var/db/timezone"))
 (allow file-write* (subpath (param "PRIVATE")) (literal "/dev/null"))
 (allow file-ioctl (literal "/dev/null"))
 "#,
    );
    let mut parents = std::collections::BTreeSet::new();
    // Pin the executable resolved at preview verification, while launching
    // through the venv link so Python can locate its installed dependencies.
    let exe = hermes.map_or(l.exe, Hermes::python);
    for (k, v) in [("PRIVATE", l.home), ("WORK", l.work), ("EXE", exe)] {
        let path = v.canonicalize()?;
        parents.extend(path.ancestors().skip(1).map(Path::to_owned));
        c.arg(format!("-D{k}={}", path.display()));
    }
    if let Some(h) = hermes {
        h.permissions(&mut c, &mut profile, &mut parents);
    }
    if l.google_login {
        let status=Command::new("/usr/bin/codesign").args(["--verify","--strict",r#"-R=anchor apple generic and certificate leaf[subject.OU] = EQHXZ8M8AV and identifier "cli""#])
            .arg(l.exe).output()?;
        ensure!(
            status.status.success(),
            "Google login requires a signed Antigravity client"
        );
        let account = ar_core::home();
        c.env("HOME", &account);
        google_session_marker(&mut c, &mut profile, &account);
        for (k, name) in [
            (
                "SCOPE",
                "Library/Application Support/Antigravity/credential-user-scope",
            ),
            ("LOGIN", "Library/Keychains/login.keychain-db"),
        ] {
            let p = account.join(name);
            ensure!(
                p.is_file() && p.canonicalize()? == p,
                "verify Antigravity login"
            );
            c.arg(format!("-D{k}={}", p.display()));
            parents.extend(p.ancestors().skip(1).map(Path::to_owned));
        }
        profile.push_str(
            r#"
        (allow file-read* (literal (param "SCOPE")))
        (with-filter (process-path "/usr/bin/security")
         (allow mach-lookup (global-name "com.apple.SecurityServer"))
         (allow file-read* (literal (param "LOGIN"))))
        "#,
        )
    }
    if l.args.first().is_some_and(|s| s == "acp") {
        profile.push_str(r#"(allow network-bind network-inbound (local tcp "localhost:*"))"#);
    }
    if l.port.is_none() {
        profile.push_str(r#"
        (allow file-read* (subpath "/private/etc/ssl") (literal "/private/etc/hosts")
          (literal "/private/etc/resolv.conf") (literal "/private/var/run/resolv.conf"))
        (allow file-read* (subpath "/Library/Keychains/System.keychain") (subpath "/Library/Security"))
        (allow mach-lookup (global-name "com.apple.trustd.agent") (global-name "com.apple.trustd")
          (global-name "com.apple.dnssd.service") (global-name "com.apple.SystemConfiguration.configd"))
        "#)
    }
    if l.edit {
        profile.push_str("(allow file-write* (subpath (param \"WORK\")))\n")
    }
    // Protect both the file and its directory chain against replacement.
    let mut locked_dirs = std::collections::BTreeSet::new();
    for (i, name) in IMMUTABLE.iter().enumerate() {
        let file = l.home.join(name);
        if file.try_exists()? {
            c.arg(format!("-DLOCK{i}={}", file.canonicalize()?.display()));
            profile.push_str(&format!(
                "(deny file-write* (literal (param \"LOCK{i}\")))\n"
            ));
            locked_dirs.extend(
                file.ancestors()
                    .skip(1)
                    .take_while(|p| p.starts_with(l.home))
                    .map(Path::to_owned),
            );
        }
    }
    for (i, dir) in locked_dirs.iter().enumerate() {
        c.arg(format!("-DLOCKDIR{i}={}", dir.canonicalize()?.display()));
        profile.push_str(&format!(
            "(deny file-write-unlink (literal (param \"LOCKDIR{i}\")))\n"
        ));
    }
    if let Some(helper) = l.snapshot_helper {
        let helper = helper.canonicalize()?;
        profile.push_str("(allow file-read* process-exec (literal (param \"SNAPSHOT\")))\n");
        c.arg(format!("-DSNAPSHOT={}", helper.display()));
        parents.extend(helper.ancestors().skip(1).map(Path::to_owned));
    }
    if let Some(p) = l.skills {
        profile.push_str("(allow file-read* (subpath (param \"SKILLS\")))\n");
        c.arg(format!("-DSKILLS={}", p.display()));
        parents.extend(p.ancestors().skip(1).map(Path::to_owned));
    }
    // Let clients traverse the staging paths without exposing unrelated metadata.
    for (i, parent) in parents.iter().enumerate() {
        c.arg(format!("-DPARENT{i}={}", parent.display()));
        profile.push_str(&format!(
            "(allow file-read-metadata (literal (param \"PARENT{i}\")))\n"
        ));
    }
    if let Some(p) = l.port {
        profile.push_str(&format!(
            "(allow network-outbound (remote tcp \"localhost:{p}\"))"
        ))
    } else {
        profile.push_str("(allow network-outbound (remote tcp \"*:443\") (literal \"/private/var/run/mDNSResponder\"))")
    }
    c.arg("-p")
        .arg(profile)
        .arg(l.exe)
        .args(l.args)
        .current_dir(l.work)
        .process_group(0);
    Ok(c)
}
#[cfg(target_os = "macos")]
pub fn guard(args: Vec<String>) -> Result<()> {
    use std::time::Duration;
    ensure!(
        args.first().is_some_and(|a| a == "/usr/bin/sandbox-exec"),
        "invalid helper"
    );
    // Both the guard and sandboxed process must stay in the same private group.
    let group = unsafe { libc::getpgrp() };
    ensure!(
        group == std::process::id() as i32,
        "guard requires a private process group"
    );
    let parent = unsafe { libc::getppid() };
    let mut c = Command::new(&args[0]).args(&args[1..]).spawn()?;
    loop {
        if let Some(status) = c.try_wait()? {
            std::process::exit(status.code().unwrap_or(1))
        }
        if parent == 1 || unsafe { libc::getppid() } != parent {
            unsafe {
                libc::kill(-group, libc::SIGKILL);
            }
            let _ = c.wait();
            break;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    Ok(())
}

#[cfg(target_os = "macos")]
pub struct ProcessGroup(pub u32);
#[cfg(target_os = "macos")]
impl Drop for ProcessGroup {
    fn drop(&mut self) {
        // Group is created with process_group(0) before exec. Reap descendants on
        // cancellation, timeout, protocol failure and normal ACP disconnect alike.
        if self.0 > 1 {
            unsafe {
                libc::kill(-(self.0 as i32), libc::SIGKILL);
            }
        }
    }
}
