//! Validate repository discovery once, then pin every read to that checkout.
use super::*;
use std::io::ErrorKind;

pub(super) struct Checkout {
    tree: PathBuf,
    dir: PathBuf,
    common: PathBuf,
}

fn metadata(path: &Path) -> Result<Option<fs::Metadata>> {
    match path.symlink_metadata() {
        Ok(m) => {
            ensure!(m.is_dir() || m.is_file(), "unsafe Git metadata");
            Ok(Some(m))
        }
        Err(e) if e.kind() == ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e.into()),
    }
}

fn pointer(dir: &Path, name: &str) -> Result<String> {
    let file = open(&File::open(dir)?, name)?;
    let meta = file.metadata()?;
    ensure!(meta.is_file() && meta.len() <= 8192, "invalid Git pointer");
    let mut value = String::new();
    file.take(8193).read_to_string(&mut value)?;
    let value = value.trim_end_matches(['\n', '\r']);
    ensure!(
        !value.is_empty() && value.len() <= 8192 && !value.contains(['\n', '\r']),
        "invalid Git pointer"
    );
    Ok(value.into())
}

fn check_location(dir: &Path) -> Result<()> {
    for excluded in protected() {
        let path = excluded.canonicalize().unwrap_or(excluded);
        ensure!(!dir.starts_with(path), "private Git directory");
    }
    for component in dir.ancestors().filter_map(Path::file_name) {
        let name = component.to_str().context("invalid Git directory")?;
        ensure!(
            name == ".git" || safe(name) || generated(&name.to_lowercase()),
            "private Git directory"
        );
    }
    Ok(())
}

fn check_storage(dir: &Path, uid: libc::uid_t) -> Result<()> {
    let meta = dir.symlink_metadata()?;
    ensure!(meta.is_dir(), "invalid Git directory");
    ensure!(meta.uid() == uid, "Git directory owned by another user");
    for name in [
        "HEAD",
        "config",
        "config.worktree",
        "index",
        "packed-refs",
        "shallow",
        "commondir",
        "gitdir",
    ] {
        if let Some(m) = metadata(&dir.join(name))? {
            ensure!(m.is_file(), "invalid Git metadata");
        }
    }
    // A symlink deeper in a loose ref or object fan-out can redirect Git just
    // as a link at the top level can. Do not follow links while walking.
    let mut pending = Vec::new();
    for name in ["objects", "refs", "reftable", "info"] {
        let path = dir.join(name);
        if let Some(m) = metadata(&path)? {
            ensure!(m.is_dir(), "invalid Git storage");
            pending.push(path);
        }
    }
    while let Some(path) = pending.pop() {
        for entry in fs::read_dir(path)? {
            let entry = entry?;
            let ty = entry.file_type()?;
            ensure!(ty.is_dir() || ty.is_file(), "unsafe Git storage");
            if ty.is_dir() {
                pending.push(entry.path());
            }
        }
    }
    ensure!(
        metadata(&dir.join("objects/info/alternates"))?.is_none(),
        "external Git object store"
    );
    Ok(())
}

impl Checkout {
    pub(super) fn worktree_root(&self) -> Result<Value> {
        // Check Git's own root before pinning GIT_WORK_TREE. Otherwise even
        // a bare repository placed in .git would claim its parent directory.
        let top = git(&self.tree, &["rev-parse", "--show-toplevel"])?;
        let top = std::str::from_utf8(&top)?.trim_end_matches(['\r', '\n']);
        ensure!(Path::new(top) == self.tree, "unexpected Git worktree");
        root(&self.tree)
    }

    pub(super) fn find(p: &Path) -> Result<Option<Self>> {
        // Explicit GIT_DIR skips Git's ownership check. Check before opening
        // a gitfile or consulting local config, including for linked worktrees.
        // SAFETY: geteuid has no preconditions.
        Self::find_owned(p, unsafe { libc::geteuid() })
    }

    fn find_owned(p: &Path, uid: libc::uid_t) -> Result<Option<Self>> {
        for tree in p.ancestors() {
            let marker = tree.join(".git");
            let Some(m) = metadata(&marker)? else {
                continue;
            };
            ensure!(
                tree.symlink_metadata()?.uid() == uid && m.uid() == uid,
                "Git checkout owned by another user"
            );
            let dir = if m.is_dir() {
                // An empty placeholder is not a repository. Like Git, keep
                // looking upwards, but never skip unreadable or partial stores.
                if fs::read_dir(&marker)?.next().transpose()?.is_none() {
                    continue;
                }
                marker.clone()
            } else {
                let gitfile = pointer(tree, ".git")?;
                let target = gitfile
                    .strip_prefix("gitdir: ")
                    .context("invalid gitfile")?;
                let resolved = tree.join(target).canonicalize()?;
                check_location(&resolved)?;
                resolved
            };
            check_storage(&dir, uid)?;
            let common = if metadata(&dir.join("commondir"))?.is_some() {
                ensure!(m.is_file(), "unexpected Git common directory");
                let common = dir.join(pointer(&dir, "commondir")?).canonicalize()?;
                check_location(&common)?;
                ensure!(
                    dir.parent() == Some(common.join("worktrees").as_path())
                        && dir.join(pointer(&dir, "gitdir")?).canonicalize()? == marker,
                    "unrelated Git worktree"
                );
                check_storage(&common, uid)?;
                common
            } else {
                if m.is_file() {
                    // A submodule's own config must point back to this root.
                    let value = git(
                        &dir,
                        &[
                            "config",
                            "--no-includes",
                            "--file",
                            "config",
                            "--path",
                            "--get",
                            "core.worktree",
                        ],
                    )?;
                    let worktree = std::str::from_utf8(&value)?.trim_end_matches(['\n', '\r']);
                    ensure!(
                        !worktree.is_empty() && dir.join(worktree).canonicalize()? == tree,
                        "unrelated Git directory"
                    );
                }
                dir.clone()
            };
            ensure!(
                dir.join("HEAD").is_file() && common.join("objects").is_dir(),
                "invalid Git repository"
            );
            return Ok(Some(Self {
                tree: tree.to_owned(),
                dir,
                common,
            }));
        }
        Ok(None)
    }

    pub(super) fn git(&self, p: &Path, args: &[&str]) -> Result<Vec<u8>> {
        run_git(p, args, Some(self))
    }

    pub(super) fn pin(&self, command: &mut Command) {
        command
            .env("GIT_DIR", &self.dir)
            .env("GIT_COMMON_DIR", &self.common)
            .env("GIT_WORK_TREE", &self.tree);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_empty_owned_git_directories_are_transparent() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let tree = temp.path().canonicalize()?;
        git(&tree, &["init", "--quiet", "--template="])?;
        let nested = tree.join("module");
        let marker = nested.join(".git");
        let child = nested.join("src");
        fs::create_dir_all(&marker)?;
        fs::create_dir_all(child.join(".git"))?;
        assert_eq!(Checkout::find(&child)?.unwrap().tree, tree);
        assert!(Checkout::find_owned(&child, tree.metadata()?.uid().wrapping_add(1)).is_err());
        assert!(fs::read_dir(&marker)?.next().is_none());

        fs::write(marker.join("config"), "")?;
        assert!(Checkout::find(&child).is_err());
        fs::remove_file(marker.join("config"))?;
        fs::remove_dir(&marker)?;
        fs::write(&marker, "broken gitfile")?;
        assert!(Checkout::find(&child).is_err());
        fs::remove_file(&marker)?;
        std::os::unix::fs::symlink(child.join(".git"), &marker)?;
        assert!(Checkout::find(&child).is_err());
        fs::remove_file(&marker)?;

        git(&nested, &["init", "--quiet", "--template="])?;
        assert_eq!(Checkout::find(&child)?.unwrap().tree, nested);
        Ok(())
    }

    #[test]
    fn ownership_is_required_for_the_checkout_and_each_git_directory() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let tree = temp.path().canonicalize()?;
        git(&tree, &["init", "--quiet", "--template="])?;
        let owner = tree.metadata()?.uid();
        let other = owner.wrapping_add(1);
        assert!(Checkout::find_owned(&tree, owner)?.is_some());
        assert!(Checkout::find_owned(&tree, other).is_err());
        assert!(check_storage(&tree.join(".git"), other).is_err());
        Ok(())
    }
}
