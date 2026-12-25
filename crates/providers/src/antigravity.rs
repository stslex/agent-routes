//! Resolve the local account without opening a project or sending a prompt.
use super::*;
use std::process::{Child, Command};
use std::time::{Duration, Instant};

pub struct Bus(Child);
impl Drop for Bus {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

pub fn bus(socket: &Path) -> Result<Option<Bus>> {
    if !cfg!(target_os = "linux") {
        return Ok(None);
    }
    use std::os::unix::fs::MetadataExt;
    let addr = format!("unix:path=/run/user/{}/bus", home().metadata()?.uid());
    let proxy = Bus(Command::new(which("xdg-dbus-proxy")?)
        .arg(addr)
        .arg(socket)
        .args(["--filter", "--talk=org.freedesktop.secrets"])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?);
    for _ in 0..100 {
        if socket.exists() {
            return Ok(Some(proxy));
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    bail!("keyring unavailable")
}

pub fn executable(path: PathBuf) -> Result<PathBuf> {
    #[cfg(target_os = "macos")]
    if let Some(dir) = path.parent()
        && dir.ends_with(".homebrew-command-wrappers")
    {
        let exe = dir
            .parent()
            .context("missing Antigravity")?
            .join("antigravity");
        ensure!(
            exe.is_file() && !exe.is_symlink(),
            "missing native Antigravity client"
        );
        return Ok(exe);
    }
    Ok(path)
}

pub fn account(exe: &Path, t: &Integration) -> Result<String> {
    let temp = tempfile::Builder::new()
        .prefix("routes-check-")
        .tempdir_in("/tmp")?;
    let dir = temp.path().canonicalize()?;
    let empty = dir.join("empty");
    let private_home = dir.join("home");
    private(&empty)?;
    private(&private_home)?;
    let socket = dir.join("keyring");
    let proxy = bus(&socket)?;
    let mut cmd = ar_sandbox::command(Launch {
        home: &private_home,
        work: &empty,
        exe,
        args: vec!["login".into(), "--status".into()],
        env: Map::new(),
        relay: None,
        port: None,
        skills: None,
        edit: false,
        keyring: proxy.as_ref().map(|_| socket.as_path()),
        google_login: t.google_login,
    })?;
    let mut child = cmd
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()?;
    #[cfg(target_os = "macos")]
    let _group = ar_sandbox::ProcessGroup(child.id());
    let start = Instant::now();
    loop {
        if let Some(status) = child.try_wait()? {
            ensure!(status.success(), "check agy login --status");
            break;
        }
        if start.elapsed() > Duration::from_secs(15) {
            let _ = child.kill();
            let _ = child.wait();
            bail!("account verification timed out")
        }
        std::thread::sleep(Duration::from_millis(40));
    }
    // A descendant can outlive the status command and retain its stdout.
    #[cfg(target_os = "macos")]
    drop(_group);
    use std::io::Read;
    let mut output = Vec::new();
    child
        .stdout
        .take()
        .context("missing account status")?
        .take(8193)
        .read_to_end(&mut output)?;
    ensure!(output.len() <= 8192, "oversized account status");
    let value = fingerprint(&output)?;
    ensure!(
        t.keyring_account.as_ref().is_none_or(|pin| pin == &value),
        "account changed"
    );
    Ok(value)
}
fn fingerprint(bytes: &[u8]) -> Result<String> {
    let status = std::str::from_utf8(bytes)?.trim();
    let re = regex::Regex::new(
        r"^Signed in as ([a-zA-Z0-9_.+-]+@[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)+)(?: \(Google [a-zA-Z0-9_ -]+\))?\.?$",
    )?;
    let captures = re.captures(status).context("cannot verify agy account")?;
    Ok(digest(("agy-login-v1", captures[1].to_ascii_lowercase())))
}

#[test]
fn account_is_unambiguous_and_private() {
    let a = fingerprint(b"Signed in as a@b.test (Google AI)\n").unwrap();
    assert_eq!(a, fingerprint(b"Signed in as A@B.test").unwrap());
    assert!(!a.contains('@'));
    assert!(fingerprint(b"Signed in as a@b.test\nSecond account").is_err());
}
