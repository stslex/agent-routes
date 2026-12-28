//! Build a filtered manifest without following path components. The same bytes feed preview and staging.
use anyhow::{Context, Result, ensure};
use ar_core::*;
mod checkout;
use checkout::Checkout;
use std::{
    collections::BTreeSet,
    ffi::CString,
    fs::{self, File},
    io::{BufReader, Read, Write},
    os::fd::{AsRawFd, FromRawFd},
    os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt},
    path::{Path, PathBuf},
    process::{Command, Stdio},
};
const LIMIT: u64 = 16 * 1024 * 1024;
fn generated(name: &str) -> bool {
    matches!(
        name,
        "build" | "dist" | "target" | "__pycache__" | "node_modules" | ".venv"
    )
}
pub fn safe(p: &str) -> bool {
    relative(p)
        && !p.chars().any(char::is_control)
        && p.to_lowercase().split('/').all(|c| {
            !generated(c)
                && !matches!(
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
                        | ".gradle"
                )
                && ![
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
fn git_store(p: &Path) -> bool {
    p.join("HEAD").is_file() && p.join("objects").is_dir() && p.join("refs").is_dir()
}

fn protected() -> Vec<PathBuf> {
    let location = |name, default| std::env::var_os(name).map(PathBuf::from).unwrap_or(default);
    let cfg = config();
    let codex = location("CODEX_HOME", home().join(".codex"));
    let mut paths = vec![
        cfg.parent().unwrap().join("opencode"),
        location("XDG_DATA_HOME", home().join(".local/share")).join("opencode"),
        codex.join("auth.json"),
        codex.join("config.toml"),
        home().join(".config/antigravity"),
        home().join("Library/Application Support/Antigravity"),
        home().join("Library/Keychains"),
        cfg,
        state(),
    ];
    if let Some(path) = std::env::var_os("OPENCODE_CONFIG") {
        paths.push(PathBuf::from(path));
    }
    paths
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
    let private = protected();
    // Exclude both directions. Re-rooting above a private directory would
    // otherwise include the server's own state in full snapshots and diffs.
    let contains_root = |d: &Path| {
        let absolute = d.canonicalize().unwrap_or_else(|_| d.to_owned());
        absolute.starts_with(&path)
            || absolute
                .ancestors()
                .any(|a| a.metadata().is_ok_and(|m| identity(&m) == identity(&meta)))
    };
    ensure!(
        meta.is_dir()
            && path.parent().is_some()
            && !contains_root(&home())
            && !contains_root(Path::new("/tmp"))
            && !private
                .iter()
                .any(|d| path.starts_with(d) || contains_root(d)),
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
            let name = part.to_str().context("invalid folder")?;
            ensure!(
                (safe(name) || p != path && generated(&name.to_lowercase())) && !git_store(p),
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
/// An all-projects rule follows the invocation's own validated checkout.
/// A linked worktree uses its local tree, never the common Git directory.
pub fn git_root(here: &Value) -> Result<Option<Value>> {
    Checkout::find(&physical(here)?)?
        .map(|repo| repo.worktree_root())
        .transpose()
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
/// File interface for a Darwin worker that cannot start a second sandbox.
/// The caller's OS profile also confines every operation to the staged copy.
#[cfg(any(test, target_os = "macos"))]
pub fn staged_text(root: &Path, path: &str, offset: usize) -> Result<String> {
    // The generated UTF-8 diff combines many individually limited files.
    // Read a page without loading the complete diff into the helper.
    if path == ".agent-routes.diff" {
        use std::io::BufRead;
        let file = open(&File::open(root)?, path)?;
        let meta = file.metadata()?;
        ensure!(meta.is_file() && meta.nlink() == 1, "blocked diff");
        let mut reader = BufReader::new(file);
        let mut skip = offset;
        let mut remaining = 32_000;
        let mut page = String::new();
        let mut line = String::new();
        while remaining > 0 && reader.read_line(&mut line)? > 0 {
            let count = line.chars().count();
            if count > skip {
                page.extend(line.chars().skip(skip).take(remaining));
                remaining = remaining.saturating_sub(count - skip);
            }
            skip = skip.saturating_sub(count);
            line.clear();
        }
        return Ok(page);
    }
    ensure!(safe(path), "unsafe file");
    let data = bytes(&File::open(root)?, path)?.1;
    Ok(String::from_utf8_lossy(&data)
        .chars()
        .skip(offset)
        .take(32_000)
        .collect())
}

#[cfg(target_os = "macos")]
pub fn replace_staged(root: &Path, name: &str, allowed: &[String], content: &str) -> Result<()> {
    ensure!(
        safe(name)
            && content.len() as u64 <= LIMIT
            && allowed
                .iter()
                .any(|p| safe(p) && Path::new(name).starts_with(p)),
        "outside patch scope"
    );
    let dest = root.join(name);
    for part in dest.ancestors().take_while(|p| *p != root) {
        ensure!(!part.is_symlink(), "unsafe output");
    }
    let executable = dest.try_exists()? && bytes(&File::open(root)?, name)?.0;
    atomic(&dest, content.as_bytes())?;
    if executable {
        fs::set_permissions(dest, fs::Permissions::from_mode(0o700))?;
    }
    Ok(())
}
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
    run_git(p, args, None)
}
fn run_git(p: &Path, args: &[&str], checkout: Option<&Checkout>) -> Result<Vec<u8>> {
    let out = git_command(p, checkout).args(args).output()?;
    ensure!(out.status.success(), "git {} failed", args[0]);
    Ok(out.stdout)
}
fn git_command(p: &Path, checkout: Option<&Checkout>) -> Command {
    let mut command = Command::new("git");
    command.env_clear();
    if let Some(repository) = checkout {
        repository.pin(&mut command);
    }
    command
        .env("GIT_NO_LAZY_FETCH", "1")
        .env("PATH", std::env::var_os("PATH").unwrap_or_default())
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_OPTIONAL_LOCKS", "0")
        .env("GIT_LITERAL_PATHSPECS", "1")
        .args([
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.autocrlf=false",
            // Read only individual packs in the checked object directory.
            "-c",
            "core.multiPackIndex=false",
        ])
        .current_dir(p);
    command
}
fn walk(base: &Path, rel: &Path, names: &mut BTreeSet<String>) -> Result<()> {
    for e in fs::read_dir(base.join(rel))? {
        let e = e?;
        let part = rel.join(e.file_name());
        let name = part.to_str().context("non-UTF8 path")?;
        let t = e.file_type()?;
        ensure!(
            safe(name) && (t.is_file() || t.is_dir()),
            "unsafe output path"
        );
        if t.is_dir() {
            walk(base, &part, names)?
        } else {
            names.insert(name.into());
        }
    }
    Ok(())
}
// Cache the check per parent, including directories only present in the baseline.
fn inside_store(root: &Path, name: &str, cache: &mut Map<bool>) -> bool {
    Path::new(name)
        .ancestors()
        .skip(1)
        .filter_map(Path::to_str)
        .take_while(|d| !d.is_empty())
        .any(|d| {
            *cache
                .entry(d.to_owned())
                .or_insert_with(|| git_store(&root.join(d)))
        })
}
fn source_names(p: &Path, checkout: Option<&Checkout>) -> Result<Vec<u8>> {
    let args = [
        "ls-files",
        "-z",
        "--cached",
        "--others",
        "--exclude-standard",
        "--",
        ".",
    ];
    if let Some(repo) = checkout {
        return repo.git(p, &args);
    }
    // Use Git's per-directory ignore semantics without changing a standalone folder.
    let empty = tempfile::tempdir()?;
    git(empty.path(), &["init", "--quiet", "--template="])?;
    let metadata = format!("--git-dir={}", empty.path().join(".git").display());
    let mut options = vec![metadata.as_str(), "--work-tree=."];
    options.extend(args);
    git(p, &options)
}
fn scan(p: &Path, paths: &[String], candidates: Option<Vec<u8>>) -> Result<Tree> {
    let dir = File::open(p)?;
    let mut names = BTreeSet::new();
    let strict = candidates.is_none();
    if let Some(candidates) = candidates {
        let mut stores = Map::new();
        for name in candidates.split(|b| *b == 0) {
            if let Ok(n) = std::str::from_utf8(name)
                && safe(n)
                && !inside_store(p, n, &mut stores)
            {
                names.insert(n.to_string());
            }
        }
    } else {
        walk(p, Path::new(""), &mut names)?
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
        // Only fresh, disposable staging directories reach this helper.
        // No reader sees them before verification. Avoid syncing every
        // temporary file and directory to disk during a project preview.
        private(p.parent().context("missing parent")?)?;
        let mut file = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&p)?;
        file.write_all(data)?;
        if *exec {
            file.set_permissions(fs::Permissions::from_mode(0o700))?;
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
    // The disposable index must preserve the staged bytes even if a project
    // specifies text conversion. Force binary diffs for non-UTF-8 on either side.
    let mut attributes = String::from("* -text -ident -filter -working-tree-encoding\n");
    let binary = before
        .iter()
        .chain(after)
        .filter_map(|(name, (_, bytes))| std::str::from_utf8(bytes).is_err().then_some(name))
        .collect::<BTreeSet<_>>();
    for name in binary {
        // A leading slash anchors the pattern. Quote spaces and escape Git's
        // character classes so a route such as [id] only matches itself.
        let literal = name.replace('[', "\\[").replace(']', "\\]");
        attributes.push_str(&format!("{} -diff\n", json!(format!("/{literal}"))));
    }
    fs::create_dir_all(p.join(".git/info"))?;
    fs::write(p.join(".git/info/attributes"), attributes)?;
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
fn baseline(p: &Path, base: &str, paths: &[String], checkout: Option<&Checkout>) -> Result<Tree> {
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
    let Some(repo) = checkout else {
        ensure!(base == "HEAD", "no baseline");
        return Ok(result);
    };
    if base == "HEAD" && repo.git(p, &["rev-parse", "--verify", "HEAD"]).is_err() {
        return Ok(result);
    }
    let tree = String::from_utf8(repo.git(
        p,
        &[
            "rev-parse",
            "--verify",
            "--end-of-options",
            &format!("{base}^{{tree}}"),
        ],
    )?)?;
    let mut stores = Map::new();
    let listing = repo.git(p, &["ls-tree", "-rlz", tree.trim(), "--", "."])?;
    let mut blobs = Vec::new();
    for row in listing.split(|b| *b == 0) {
        if row.is_empty() {
            continue;
        }
        let Ok(row) = std::str::from_utf8(row) else {
            continue;
        };
        let (header, name) = row.split_once('\t').context("git entry")?;
        let info = header.split_whitespace().collect::<Vec<_>>();
        if info.len() != 4
            || !matches!(info[0], "100644" | "100755")
            || !safe(name)
            || inside_store(p, name, &mut stores)
            || info[3].parse::<u64>()? > LIMIT
            || !paths.is_empty() && !paths.iter().any(|s| Path::new(name).starts_with(s))
        {
            continue;
        }
        blobs.push((
            name,
            info[0] == "100755",
            info[2],
            info[3].parse::<usize>()?,
        ));
    }
    if blobs.is_empty() {
        return Ok(result);
    }
    // Keep a single pinned Git process for a project-wide diff. Send one
    // object ID at a time so neither pipe can fill while the other waits.
    let mut child = git_command(p, Some(repo))
        .args(["cat-file", "--batch"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()?;
    let read = (|| -> Result<()> {
        let mut input = child.stdin.take().unwrap();
        let mut output = BufReader::new(child.stdout.take().unwrap());
        for (name, executable, oid, size) in blobs {
            writeln!(input, "{oid}")?;
            let header = format!("{oid} blob {size}\n");
            let mut actual = vec![0; header.len()];
            output.read_exact(&mut actual)?;
            ensure!(actual == header.as_bytes(), "unexpected git blob header");
            let mut bytes = vec![0; size + 1];
            output.read_exact(&mut bytes)?;
            ensure!(bytes.pop() == Some(b'\n'), "truncated git blob");
            result.insert(name.to_owned(), (executable, bytes));
        }
        Ok(())
    })();
    let status = child.wait()?;
    read?;
    ensure!(status.success(), "git cat-file failed");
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
    snapshot_into(r, files, full, diff, base, dest.as_slice())
}

pub fn snapshot_into(
    r: &Value,
    files: &[String],
    full: bool,
    diff: bool,
    base: &str,
    destinations: &[&Path],
) -> Result<Value> {
    let p = physical(r)?;
    ensure!(
        (!full || files.is_empty()) && files.iter().all(|f| safe(f)),
        "invalid selection"
    );
    let inspect = full || diff || !files.is_empty();
    let repo = if inspect { Checkout::find(&p)? } else { None };
    let mut t = if inspect {
        scan(&p, files, Some(source_names(&p, repo.as_ref())?))?
    } else {
        Map::new()
    };
    let mut delta = String::new();
    let mut all_added = false;
    if diff {
        let old = baseline(&p, base, files, repo.as_ref())?;
        // With no baseline (including an unborn HEAD) the patch itself can
        // contain every source file, even when no file copies are requested.
        all_added = files.is_empty() && !t.is_empty() && old.is_empty();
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
    for folder in destinations {
        write(folder, &t)?;
        ensure!(scan(folder, &[], None)? == t, "copy differs from preview");
        if diff {
            atomic(&folder.join(".agent-routes.diff"), delta.as_bytes())?
        }
    }
    let mut info = json!({"digest":digest_tree(&t),"files":t.len(),"diff":hash(&delta),"diff_bytes":delta.len()});
    if all_added {
        info["diff_includes_all_files"] = json!(true);
    }
    Ok(info)
}
pub fn finish(source: &Path, work: &Path, allowed: &[String]) -> Result<Value> {
    let before = scan(source, &[], None)?;
    let after = scan(work, &[], None)?;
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
    fn generated_diff_pages_can_pass_the_single_file_limit() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let name = ".agent-routes.diff";
        let mut file = File::create(tmp.path().join(name))?;
        let line = "x".repeat(8191) + "\n";
        for _ in 0..2048 {
            file.write_all(line.as_bytes())?;
        }
        file.write_all("я\n✓".as_bytes())?;
        drop(file);
        assert_eq!(staged_text(tmp.path(), name, LIMIT as usize + 1)?, "\n✓");
        assert_eq!(staged_text(tmp.path(), name, 5)?.chars().count(), 32_000);
        Ok(())
    }
    #[test]
    fn snapshot_git_disables_the_multi_pack_index() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let p = temp.path().canonicalize()?;
        git(&p, &["init", "--quiet", "--template="])?;
        git(&p, &["config", "core.multiPackIndex", "true"])?;
        let repo = Checkout::find(&p)?.unwrap();
        assert_eq!(
            repo.git(&p, &["config", "--bool", "--get", "core.multiPackIndex"])?,
            b"false\n"
        );
        Ok(())
    }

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
