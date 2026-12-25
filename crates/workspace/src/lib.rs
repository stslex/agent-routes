//! Build a filtered manifest without following path components. The same bytes feed preview and staging.
use anyhow::{Context, Result, ensure};
use ar_core::*;
use std::{
    collections::BTreeSet,
    ffi::CString,
    fs::{self, File},
    io::Read,
    os::fd::{AsRawFd, FromRawFd},
    os::unix::fs::{MetadataExt, PermissionsExt},
    path::{Path, PathBuf},
    process::Command,
};
const LIMIT: u64 = 16 * 1024 * 1024;
pub fn safe(p: &str) -> bool {
    relative(p)
        && !p.chars().any(char::is_control)
        && p.to_lowercase().split('/').all(|c| {
            !matches!(
                c,
                ".agent-routes.diff"
                    | ".git"
                    | ".svn"
                    | ".hg"
                    | ".aws"
                    | ".ssh"
                    | ".gnupg"
                    | ".codex"
                    | ".opencode"
                    | "opencode.json"
                    | "opencode.jsonc"
                    | ".zcode"
                    | "zcode.json"
                    | ".gemini"
                    | ".agents"
                    | ".claude"
                    | ".hermes"
                    | ".mcp.json"
                    | ".idea"
                    | ".vscode"
                    | "local.properties"
                    | ".npmrc"
                    | ".netrc"
                    | ".pypirc"
                    | "credentials"
                    | "credentials.json"
                    | "google-services.json"
                    | "secrets"
                    | "id_rsa"
                    | "id_ed25519"
                    | "node_modules"
                    | ".venv"
                    | "build"
                    | "dist"
                    | "__pycache__"
                    | ".gradle"
                    | "target"
            ) && ![
                ".env",
                "secret.",
                "secrets.",
                "service-account",
                "service_account",
                "service.account",
                "keystore.",
            ]
            .iter()
            .any(|s| c.starts_with(s))
                && ![
                    ".key",
                    ".pem",
                    ".pfx",
                    ".p12",
                    ".jks",
                    ".keystore",
                    ".kdbx",
                    ".der",
                    ".crt",
                    ".gpg",
                ]
                .iter()
                .any(|s| c.ends_with(s))
        })
}
pub fn root(dir: &Path) -> Result<Value> {
    ensure!(
        dir.is_absolute()
            && !dir
                .components()
                .any(|x| x == std::path::Component::ParentDir),
        "absolute folder required"
    );
    let path = dir.canonicalize()?;
    let meta = path.metadata()?;
    // HOME and XDG paths may use symlinks, case aliases or Darwin's data volume.
    // Compare directory identities as well as the spelling of protected paths.
    let identity = |m: &fs::Metadata| (m.dev(), m.ino());
    let is_home = home()
        .metadata()
        .is_ok_and(|m| identity(&m) == identity(&meta));
    let private = [config(), state()];
    ensure!(
        meta.is_dir()
            && path.parent().is_some()
            && path != home()
            && !is_home
            && !private.iter().any(|d| path.starts_with(d)),
        "choose a code folder"
    );
    let excluded: Vec<_> = private
        .iter()
        .filter_map(|d| d.metadata().ok().map(|m| identity(&m)))
        .collect();
    for p in path.ancestors() {
        if let Some(part) = p.file_name() {
            ensure!(
                !excluded.contains(&identity(&p.metadata()?)),
                "choose a code folder"
            );
            ensure!(
                (p == Path::new("/build") && p != path
                    || safe(part.to_str().context("invalid folder")?))
                    && !((p.join("HEAD").is_file())
                        && p.join("objects").is_dir()
                        && p.join("refs").is_dir()),
                "private or generated path"
            );
        }
    }
    Ok(json!({"path":path,"dev":meta.dev(),"ino":meta.ino()}))
}
pub fn physical(r: &Value) -> Result<PathBuf> {
    let p = PathBuf::from(r["path"].as_str().context("folder")?);
    ensure!(root(&p)? == *r, "folder changed");
    Ok(p)
}
fn open(dir: &File, name: &str) -> Result<File> {
    let mut file = dir.try_clone()?;
    for part in name.split('/') {
        let c = CString::new(part)?;
        // SAFETY: openat gets a live parent fd and C string. Only a new owned fd is adopted.
        let fd = unsafe {
            libc::openat(
                file.as_raw_fd(),
                c.as_ptr(),
                libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_CLOEXEC | libc::O_NONBLOCK,
            )
        };
        if fd < 0 {
            return Err(std::io::Error::last_os_error().into());
        }
        file = unsafe { File::from_raw_fd(fd) };
    }
    Ok(file)
}
type Tree = Map<(bool, Vec<u8>)>;
fn bytes(dir: &File, name: &str) -> Result<(bool, Vec<u8>)> {
    let file = open(dir, name)?;
    let m = file.metadata()?;
    ensure!(
        m.is_file() && m.nlink() == 1 && m.len() <= LIMIT,
        "blocked file {name}"
    );
    let mut data = vec![];
    file.take(LIMIT + 1).read_to_end(&mut data)?;
    ensure!(data.len() as u64 <= LIMIT, "oversize file");
    Ok((m.mode() & 0o111 != 0, data))
}
fn git(p: &Path, args: &[&str]) -> Result<Vec<u8>> {
    let out = Command::new("git")
        .env_clear()
        .env("PATH", std::env::var_os("PATH").unwrap_or_default())
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_OPTIONAL_LOCKS", "0")
        .args([
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.autocrlf=false",
        ])
        .current_dir(p)
        .args(args)
        .output()?;
    ensure!(out.status.success(), "git {} failed", args[0]);
    Ok(out.stdout)
}
fn walk(base: &Path, rel: &Path, names: &mut BTreeSet<String>, strict: bool) -> Result<()> {
    for e in fs::read_dir(base.join(rel))? {
        let e = e?;
        let part = rel.join(e.file_name());
        let name = part.to_str().context("non-UTF8 path")?;
        let t = e.file_type()?;
        if !safe(name) || t.is_symlink() || !(t.is_file() || t.is_dir()) {
            ensure!(!strict, "unsafe output path");
            continue;
        }
        if t.is_dir() {
            walk(base, &part, names, strict)?
        } else {
            names.insert(name.into());
        }
    }
    Ok(())
}
fn scan(p: &Path, paths: &[String], strict: bool) -> Result<Tree> {
    let dir = File::open(p)?;
    let mut names = BTreeSet::new();
    if !strict
        && p.ancestors()
            .any(|d| d.join(".git/HEAD").is_file() || d.join(".git").is_file())
    {
        for name in git(
            p,
            &[
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                "--",
                ".",
            ],
        )?
        .split(|b| *b == 0)
        {
            if let Ok(n) = std::str::from_utf8(name)
                && safe(n)
            {
                names.insert(n.to_string());
            }
        }
    } else {
        walk(p, Path::new(""), &mut names, strict)?
    }
    let mut tree = Map::new();
    for name in names {
        if !paths.is_empty() && !paths.iter().any(|s| Path::new(&name).starts_with(s)) {
            continue;
        }
        let Ok(m) = p.join(&name).symlink_metadata() else {
            continue;
        };
        if !strict && (!m.is_file() || m.nlink() != 1 || m.len() > LIMIT) {
            continue;
        }
        let data = bytes(&dir, &name)?;
        tree.insert(name, data);
    }
    Ok(tree)
}
fn write(dest: &Path, t: &Tree) -> Result<()> {
    private(dest)?;
    for (name, (exec, data)) in t {
        let p = dest.join(name);
        atomic(&p, data)?;
        if *exec {
            fs::set_permissions(p, fs::Permissions::from_mode(0o700))?
        }
    }
    Ok(())
}
fn digest_tree(t: &Tree) -> String {
    digest(
        t.iter()
            .map(|(k, (mode, data))| (k, mode, hash(data)))
            .collect::<Vec<_>>(),
    )
}
fn patch(before: &Tree, after: &Tree) -> Result<String> {
    let tmp = tempfile::tempdir()?;
    let p = tmp.path();
    git(p, &["init", "--quiet", "--template="])?;
    write(p, before)?;
    git(p, &["add", "-f", "--all"])?;
    let first = String::from_utf8(git(p, &["write-tree"])?)?;
    // Also remove emptied directories so a file can take a former directory's name.
    git(p, &["rm", "-rfq", "--ignore-unmatch", "--", "."])?;
    write(p, after)?;
    git(p, &["add", "-f", "--all"])?;
    Ok(String::from_utf8(git(
        p,
        &[
            "diff",
            "--cached",
            "--binary",
            "--no-ext-diff",
            "--no-textconv",
            first.trim(),
            "--",
        ],
    )?)?)
}
fn baseline(p: &Path, base: &str, paths: &[String]) -> Result<Tree> {
    let mut result = Map::new();
    ensure!(
        !base.is_empty()
            && !base.starts_with('-')
            && !base.contains("..")
            && base.len() <= 200
            && base
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._/^~-".contains(&b)),
        "invalid base"
    );
    if !p
        .ancestors()
        .any(|d| d.join(".git/HEAD").is_file() || d.join(".git").is_file())
        || base == "HEAD" && git(p, &["rev-parse", "--verify", "HEAD"]).is_err()
    {
        ensure!(base == "HEAD", "no baseline");
        return Ok(result);
    }
    let tree = String::from_utf8(git(
        p,
        &[
            "rev-parse",
            "--verify",
            "--end-of-options",
            &format!("{base}^{{tree}}"),
        ],
    )?)?;
    for row in git(p, &["ls-tree", "-rlz", tree.trim(), "--", "."])?.split(|b| *b == 0) {
        if row.is_empty() {
            continue;
        }
        let (header, name) = std::str::from_utf8(row)?
            .split_once('\t')
            .context("git entry")?;
        let info = header.split_whitespace().collect::<Vec<_>>();
        if info.len() != 4
            || !matches!(info[0], "100644" | "100755")
            || !safe(name)
            || info[3].parse::<u64>()? > LIMIT
            || !paths.is_empty() && !paths.iter().any(|s| Path::new(name).starts_with(s))
        {
            continue;
        }
        result.insert(
            name.into(),
            (info[0] == "100755", git(p, &["cat-file", "blob", info[2]])?),
        );
    }
    Ok(result)
}
pub fn snapshot(
    r: &Value,
    files: &[String],
    full: bool,
    diff: bool,
    base: &str,
    dest: Option<&Path>,
) -> Result<Value> {
    let p = physical(r)?;
    ensure!(
        (!full || files.is_empty()) && files.iter().all(|f| safe(f)),
        "invalid selection"
    );
    let mut t = if full || diff || !files.is_empty() {
        scan(&p, files, false)?
    } else {
        Map::new()
    };
    let mut delta = String::new();
    if diff {
        let old = baseline(&p, base, files)?;
        delta = patch(&old, &t)?;
        if !full && files.is_empty() {
            t.clear()
        }
    }
    for f in files {
        ensure!(
            t.keys().any(|k| Path::new(k).starts_with(f)) || diff,
            "missing or excluded file {f}"
        )
    }
    physical(r)?;
    if let Some(folder) = dest {
        write(folder, &t)?;
        ensure!(scan(folder, &[], true)? == t, "copy differs from preview");
        if diff {
            atomic(&folder.join(".agent-routes.diff"), delta.as_bytes())?
        }
    }
    Ok(
        json!({"digest":digest_tree(&t),"files":t.len(),"diff":hash(&delta),"diff_bytes":delta.len()}),
    )
}
pub fn finish(source: &Path, work: &Path, allowed: &[String]) -> Result<Value> {
    let before = scan(source, &[], true)?;
    let after = scan(work, &[], true)?;
    let paths = before
        .keys()
        .chain(after.keys())
        .filter(|k| before.get(*k) != after.get(*k))
        .collect::<BTreeSet<_>>();
    ensure!(
        paths
            .iter()
            .all(|p| allowed.iter().any(|a| Path::new(p).starts_with(a))),
        "patch exceeds assigned paths"
    );
    let proof: Map<_> = paths
        .iter()
        .map(|k| ((*k).clone(), after.get(*k).map(|(m, b)| (*m, hash(b)))))
        .collect();
    Ok(json!({"patch":patch(&before,&after)?,"files":paths,"postimage":proof}))
}
pub fn verify(r: &Value, proof: &Value) -> Result<()> {
    let path = physical(r)?;
    let dir = File::open(&path)?;
    let files = proof.as_object().context("postimage")?;
    for (k, v) in files {
        ensure!(safe(k), "unsafe file");
        if v.is_null() {
            match path.join(k).symlink_metadata() {
                Err(e)
                    if matches!(
                        e.kind(),
                        std::io::ErrorKind::NotFound | std::io::ErrorKind::NotADirectory
                    ) => {}
                Ok(meta)
                    if meta.is_dir()
                        && files
                            .iter()
                            .any(|(p, v)| !v.is_null() && Path::new(p).starts_with(k)) => {}
                _ => anyhow::bail!("deletion not integrated"),
            }
        } else {
            let (m, b) = bytes(&dir, k)?;
            ensure!(json!([m, hash(b)]) == *v, "patch not integrated");
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn directory_file_transitions() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let source = temp.path().join("source");
        let work = temp.path().join("work");
        atomic(&source.join("docs/nested/old.md"), b"old")?;
        atomic(&work.join("docs"), b"new")?;
        for (before, after) in [(&source, &work), (&work, &source)] {
            let change = finish(before, after, &["docs".into()])?;
            assert!(
                change["patch"]
                    .as_str()
                    .unwrap()
                    .contains("docs/nested/old.md")
            );
            let proof = &change["postimage"];
            verify(&root(after)?, proof)?;
            assert!(verify(&root(before)?, proof).is_err());
        }
        Ok(())
    }
}
