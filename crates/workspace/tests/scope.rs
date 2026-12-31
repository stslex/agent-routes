use ar_workspace::{finish, root, snapshot, verify};
use std::fs;
use std::os::unix::fs::symlink;
use std::path::Path;
use std::process::Command;

fn git(p: &Path, args: &[&str]) {
    assert!(
        Command::new("git")
            .args([
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                "-c",
                "commit.gpgSign=false"
            ])
            .args(args)
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .current_dir(p)
            .status()
            .unwrap()
            .success()
    )
}

#[test]
fn snapshot_rejects_redirected_git_metadata() {
    let tmp = tempfile::tempdir().unwrap();
    let outside = tmp.path().join("outside");
    let project = tmp.path().join("project");
    fs::create_dir(&outside).unwrap();
    fs::create_dir(&project).unwrap();
    git(&outside, &["init", "--quiet"]);
    fs::write(outside.join("notes"), "outside fixture").unwrap();
    git(&outside, &["add", "."]);
    git(&outside, &["commit", "--quiet", "-m", "fixture"]);
    let external = outside.join(".git");
    let marker = project.join(".git");
    let stage = tmp.path().join("stage");
    let reject = || {
        let scope = root(&project).unwrap();
        assert!(snapshot(&scope, &[], false, true, "HEAD", Some(&stage)).is_err());
        assert!(!stage.exists());
    };
    symlink(&external, &marker).unwrap();
    reject();
    fs::remove_file(&marker).unwrap();
    fs::write(&marker, format!("gitdir: {}\n", external.display())).unwrap();
    reject();
    fs::remove_file(&marker).unwrap();
    git(&project, &["init", "--quiet"]);
    for name in ["HEAD", "objects", "refs", "config", "refs/heads"] {
        let path = marker.join(name);
        let saved = tmp.path().join("saved");
        fs::rename(&path, &saved).unwrap();
        symlink(external.join(name), &path).unwrap();
        reject();
        fs::remove_file(&path).unwrap();
        fs::rename(&saved, &path).unwrap();
    }
    fs::write(
        marker.join("objects/info/alternates"),
        external.join("objects").as_os_str().as_encoded_bytes(),
    )
    .unwrap();
    reject();
}

#[test]
fn submodule_gitfile_requires_a_matching_worktree() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = tmp.path().join("repo");
    let child = repo.join("child");
    fs::create_dir_all(&child).unwrap();
    git(&repo, &["init", "--quiet"]);
    let store = repo.join(".git/modules/child");
    fs::create_dir_all(store.parent().unwrap()).unwrap();
    git(
        &child,
        &[
            "init",
            "--quiet",
            &format!("--separate-git-dir={}", store.display()),
        ],
    );
    git(&child, &["config", "core.worktree", "../../../child"]);
    fs::write(child.join("one"), "before").unwrap();
    git(&child, &["add", "."]);
    git(&child, &["commit", "--quiet", "-m", "fixture"]);
    fs::write(child.join("one"), "after").unwrap();
    let scope = root(&child).unwrap();
    let stage = tmp.path().join("stage");
    snapshot(&scope, &[], false, true, "HEAD", Some(&stage)).unwrap();
    assert!(
        fs::read_to_string(stage.join(".agent-routes.diff"))
            .unwrap()
            .contains("-before")
    );
    git(&child, &["config", "core.worktree", "../../.."]);
    assert!(snapshot(&scope, &[], false, true, "HEAD", None).is_err());
}

#[test]
fn linked_worktree_requires_a_matching_backlink() {
    let tmp = tempfile::tempdir().unwrap();
    let main = tmp.path().join("main");
    let work = tmp.path().join("linked");
    fs::create_dir(&main).unwrap();
    git(&main, &["init", "--quiet"]);
    fs::write(main.join("one"), "before").unwrap();
    git(&main, &["add", "."]);
    git(&main, &["commit", "--quiet", "-m", "fixture"]);
    git(
        &main,
        &[
            "worktree",
            "add",
            "--detach",
            work.to_str().unwrap(),
            "HEAD",
        ],
    );
    fs::write(work.join("one"), "after").unwrap();
    let stage = tmp.path().join("stage");
    let scope = root(&work).unwrap();
    snapshot(&scope, &[], false, true, "HEAD", Some(&stage)).unwrap();
    assert!(
        fs::read_to_string(stage.join(".agent-routes.diff"))
            .unwrap()
            .contains("-before")
    );
    let other = tmp.path().join("other");
    fs::create_dir(&other).unwrap();
    fs::copy(work.join(".git"), other.join(".git")).unwrap();
    assert!(snapshot(&root(&other).unwrap(), &[], false, true, "HEAD", None).is_err());
    git(
        &main,
        &["worktree", "remove", "--force", work.to_str().unwrap()],
    );
}

#[cfg(target_os = "linux")]
#[test]
fn baseline_skips_non_unicode_names_like_the_snapshot() {
    use std::os::unix::ffi::OsStrExt;
    let tmp = tempfile::tempdir().unwrap();
    let repo = tmp.path().join("repo");
    fs::create_dir(&repo).unwrap();
    git(&repo, &["init", "--quiet"]);
    fs::write(
        repo.join(std::ffi::OsStr::from_bytes(b"bad-\xff")),
        "hidden",
    )
    .unwrap();
    fs::write(repo.join("valid"), "before\n").unwrap();
    git(&repo, &["add", "."]);
    git(&repo, &["commit", "--quiet", "-m", "fixture"]);
    fs::write(repo.join("valid"), "after\n").unwrap();
    let stage = tmp.path().join("stage");
    snapshot(&root(&repo).unwrap(), &[], true, true, "HEAD", Some(&stage)).unwrap();
    let patch = fs::read_to_string(stage.join(".agent-routes.diff")).unwrap();
    assert!(patch.contains("+after") && !patch.contains("hidden"));
}

#[test]
fn generated_parent_and_literal_brackets_keep_private_filters() {
    let tmp = tempfile::tempdir().unwrap();
    for parent in ["build", "dist", "target"] {
        let project = tmp.path().join(parent).join("site");
        let name = "app/users/[id]/page.tsx";
        fs::create_dir_all(project.join("app/users/[id]")).unwrap();
        fs::create_dir_all(project.join("app/users/i")).unwrap();
        fs::create_dir_all(project.join("dist")).unwrap();
        fs::write(project.join(name), "route").unwrap();
        fs::write(project.join("app/users/i/page.tsx"), "sibling").unwrap();
        fs::write(project.join("dist/generated"), "generated").unwrap();
        let scope = root(&project).unwrap();
        let stage = tmp.path().join(format!("stage-{parent}"));
        let info = snapshot(&scope, &[name.into()], false, true, "HEAD", Some(&stage)).unwrap();
        assert_eq!(info["files"], 1);
        assert_eq!(fs::read_to_string(stage.join(name)).unwrap(), "route");
        assert_eq!(
            snapshot(&scope, &[], true, false, "HEAD", None).unwrap()["files"],
            2
        );
        assert!(
            snapshot(
                &scope,
                &["dist/generated".into()],
                false,
                false,
                "HEAD",
                None
            )
            .is_err()
        );
    }
    for base in [".ssh", ".codex", ".git", ".aws", ".gradle"] {
        let private = tmp.path().join(base).join("build/project");
        fs::create_dir_all(&private).unwrap();
        assert!(root(&private).is_err());
    }
}

#[test]
fn non_utf8_changes_apply_byte_for_byte() {
    let tmp = tempfile::tempdir().unwrap();
    let (a, b) = (tmp.path().join("source"), tmp.path().join("copy"));
    let file = "app/#name [id].txt";
    for dir in [&a, &b] {
        fs::create_dir_all(dir.join("app")).unwrap();
        fs::write(dir.join(".gitattributes"), "*.txt text diff\n").unwrap();
    }
    git(&a, &["init", "--quiet"]);
    fs::write(a.join(file), b"\xe9\r\n").unwrap();
    git(&a, &["add", "."]);
    git(&a, &["commit", "--quiet", "-m", "fixture"]);
    fs::write(a.join(file), b"\xf1\n").unwrap();
    let stage = tmp.path().join("stage");
    snapshot(&root(&a).unwrap(), &[], true, true, "HEAD", Some(&stage)).unwrap();
    assert!(
        fs::read_to_string(stage.join(".agent-routes.diff"))
            .unwrap()
            .contains("GIT binary patch")
    );
    let base = tmp.path().join("base");
    fs::create_dir_all(base.join("app")).unwrap();
    fs::copy(a.join(".gitattributes"), base.join(".gitattributes")).unwrap();
    fs::write(base.join(file), b"\xe9\r\n").unwrap();
    fs::write(b.join(file), b"\xf1\n").unwrap();
    let delta = finish(&base, &b, &["app".into()]).unwrap();
    let patch = tmp.path().join("delta.patch");
    fs::write(&patch, delta["patch"].as_str().unwrap()).unwrap();
    git(&base, &["apply", patch.to_str().unwrap()]);
    assert_eq!(fs::read(base.join(file)).unwrap(), b"\xf1\n");
}

#[test]
fn standalone_filters_nested_ignores_and_git_stores() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = tmp.path().join("repo");
    let sub = repo.join("src");
    fs::create_dir_all(&sub).unwrap();
    fs::write(repo.join(".gitignore"), "*.private\n").unwrap();
    fs::write(sub.join(".gitignore"), "ignored\n").unwrap();
    fs::write(sub.join("code"), "public").unwrap();
    fs::write(sub.join("data.private"), "sensitive").unwrap();
    fs::write(sub.join("ignored"), "sensitive").unwrap();
    git(&repo, &["init", "--quiet", "--bare", "mirror"]);
    for pass in ["standalone", "checkout"] {
        let stage = tmp.path().join(pass);
        let scope = root(&repo).unwrap();
        let info = snapshot(&scope, &[], true, true, "HEAD", Some(&stage)).unwrap();
        assert_eq!(info["files"], 3);
        assert!(stage.join("src/code").is_file());
        assert!(!stage.join("mirror").exists());
        let diff = fs::read_to_string(stage.join(".agent-routes.diff")).unwrap();
        assert!(!diff.contains("sensitive") && !diff.contains("mirror/"));
        if pass == "standalone" {
            assert!(!repo.join(".git").exists());
            git(&repo, &["init", "--quiet"]);
            git(&repo, &["add", "."]);
            git(&repo, &["commit", "--quiet", "-m", "fixture"]);
            fs::write(repo.join("mirror/HEAD"), "sensitive").unwrap();
        }
    }
}

#[test]
fn nested_git_diff_stays_in_the_subtree() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = tmp.path().join("repo");
    let sub = repo.join("module");
    fs::create_dir_all(&sub).unwrap();
    fs::write(repo.join("sibling"), "foreign-secret").unwrap();
    fs::write(sub.join("code"), "old\n").unwrap();
    fs::write(sub.join(".env"), "sensitive").unwrap();
    git(&repo, &["init", "--quiet"]);
    git(&repo, &["add", "."]);
    git(&repo, &["commit", "--quiet", "-m", "fixture"]);
    git(&repo, &["repack", "-ad"]);
    git(&repo, &["multi-pack-index", "write"]);
    fs::write(repo.join("sibling"), "changed-secret").unwrap();
    fs::write(sub.join("code"), "new\n").unwrap();
    fs::write(sub.join(".env"), "private-secret").unwrap();
    let scope = root(&sub).unwrap();
    let stage = tmp.path().join("copy");
    let info = snapshot(&scope, &[], true, true, "HEAD", Some(&stage)).unwrap();
    assert_eq!(info["files"], 1);
    let diff = fs::read_to_string(stage.join(".agent-routes.diff")).unwrap();
    assert!(
        diff.contains("a/code") && diff.contains("-old") && diff.contains("+new"),
        "{diff}"
    );
    assert!(!diff.contains("secret") && !diff.contains("sibling") && !diff.contains(".env"));
    assert!(snapshot(&scope, &[], false, true, "HEAD:other", None).is_err());
}

#[test]
fn links_and_root_replacement_are_rejected() {
    let tmp = tempfile::tempdir().unwrap();
    let folder = tmp.path().join("code");
    fs::create_dir(&folder).unwrap();
    let other = tmp.path().join("out");
    fs::write(&other, "secret").unwrap();
    symlink(&other, folder.join("link")).unwrap();
    fs::hard_link(&other, folder.join("alias")).unwrap();
    let scope = root(&folder).unwrap();
    for file in [
        "link",
        "alias",
        "../out",
        "/etc/passwd",
        ".ENV",
        "build/secret",
    ] {
        assert!(snapshot(&scope, &[file.into()], false, false, "HEAD", None).is_err());
    }
    fs::rename(&folder, tmp.path().join("old")).unwrap();
    fs::create_dir(&folder).unwrap();
    assert!(snapshot(&scope, &[], true, false, "HEAD", None).is_err());
}

#[test]
fn patch_scope_and_postimage_are_separate_from_reads() {
    let tmp = tempfile::tempdir().unwrap();
    let (a, b) = (tmp.path().join("source"), tmp.path().join("copy"));
    fs::create_dir(&a).unwrap();
    fs::create_dir(&b).unwrap();
    fs::write(a.join("one"), "base").unwrap();
    fs::write(b.join("one"), "result").unwrap();
    assert!(finish(&a, &b, &["two".into()]).is_err());
    let patch = finish(&a, &b, &["one".into()]).unwrap();
    let scope = root(&a).unwrap();
    assert!(verify(&scope, &patch["postimage"]).is_err());
    fs::write(a.join("one"), "result").unwrap();
    verify(&scope, &patch["postimage"]).unwrap();
}

fn lfs_pointer(bytes: &[u8]) -> String {
    format!(
        "version https://git-lfs.github.com/spec/v1\noid sha256:{}\nsize {}\n",
        ar_core::hash(bytes),
        bytes.len()
    )
}

fn git_no_lfs(p: &Path, args: &[&str]) {
    let mut cmd = vec![
        "-c",
        "filter.lfs.process=",
        "-c",
        "filter.lfs.clean=",
        "-c",
        "filter.lfs.smudge=",
        "-c",
        "filter.lfs.required=false",
    ];
    cmd.extend_from_slice(args);
    git(p, &cmd);
}

fn lfs_repo(files: &[(&str, &[u8])]) -> (tempfile::TempDir, std::path::PathBuf) {
    let tmp = tempfile::tempdir().unwrap();
    let repo = tmp.path().join("repo");
    fs::create_dir(&repo).unwrap();
    fs::write(
        repo.join(".gitattributes"),
        "*.bin filter=lfs diff=lfs merge=lfs -text\n",
    )
    .unwrap();
    for (name, content) in files {
        fs::write(repo.join(name), content).unwrap();
    }
    git(&repo, &["init", "--quiet"]);
    git_no_lfs(&repo, &["add", "."]);
    git_no_lfs(&repo, &["commit", "--quiet", "-m", "fixture"]);
    (tmp, repo)
}

fn lfs_snapshot(repo: &Path, stage: &Path, files: usize) -> String {
    let scope = root(repo).unwrap();
    let preview = snapshot(&scope, &[], true, true, "HEAD", None).unwrap();
    let staged = snapshot(&scope, &[], true, true, "HEAD", Some(stage)).unwrap();
    assert_eq!(preview, staged);
    assert_eq!(staged["files"], files);
    assert_eq!(staged["filtered"], true);
    fs::read_to_string(stage.join(".agent-routes.diff")).unwrap()
}

#[test]
fn snapshot_lfs_hydrated_diff_and_preview_metadata() {
    let original = b"hydrated-alpha-1";
    let modified = b"hydrated-bravo-2";
    let old_hash = ar_core::hash(original);
    let new_hash = ar_core::hash(modified);
    let base_ptr = lfs_pointer(original);
    let (tmp, repo) = lfs_repo(&[("asset.bin", base_ptr.as_bytes())]);

    fs::write(repo.join("asset.bin"), original).unwrap();
    let stage_match = tmp.path().join("stage-match");
    let diff = lfs_snapshot(&repo, &stage_match, 2);
    assert!(diff.is_empty(), "{diff}");
    assert_eq!(fs::read(stage_match.join("asset.bin")).unwrap(), original);

    fs::write(repo.join("asset.bin"), modified).unwrap();
    let stage_changed = tmp.path().join("stage-changed");
    let diff = lfs_snapshot(&repo, &stage_changed, 2);
    assert!(
        diff.contains(&format!("-oid sha256:{old_hash}"))
            && diff.contains(&format!("+oid sha256:{new_hash}")),
        "{diff}"
    );
    assert!(!diff.contains("hydrated-alpha-1") && !diff.contains("hydrated-bravo-2"));
    assert_eq!(fs::read(stage_changed.join("asset.bin")).unwrap(), modified);
}

#[test]
fn snapshot_lfs_existing_pointer_and_unmarked_file() {
    let old_bytes = b"existing-alpha-1";
    let new_bytes = b"existing-bravo-2";
    let old_ptr = lfs_pointer(old_bytes);
    let new_ptr = lfs_pointer(new_bytes);
    let old_hash = ar_core::hash(old_bytes);
    let new_hash = ar_core::hash(new_bytes);
    let ext_ptr = format!(
        concat!(
            "version https://git-lfs.github.com/spec/v1\n",
            "ext-0-Encrypt sha256:{}\n",
            "oid sha256:{}\n",
            "size {}\n",
        ),
        ar_core::hash(b"ext-meta"),
        old_hash,
        old_bytes.len()
    );
    let (tmp, repo) = lfs_repo(&[
        ("pointer.bin", old_ptr.as_bytes()),
        ("ext.bin", ext_ptr.as_bytes()),
        ("plain.txt", b"plain-old\n"),
    ]);

    let stage_same = tmp.path().join("stage-same");
    let diff = lfs_snapshot(&repo, &stage_same, 4);
    assert!(diff.is_empty(), "{diff}");
    assert_eq!(
        fs::read_to_string(stage_same.join("pointer.bin")).unwrap(),
        old_ptr
    );
    assert_eq!(
        fs::read_to_string(stage_same.join("ext.bin")).unwrap(),
        ext_ptr
    );

    fs::write(repo.join("pointer.bin"), &new_ptr).unwrap();
    fs::write(repo.join("plain.txt"), "plain-new\n").unwrap();
    let stage_changed = tmp.path().join("stage-changed");
    let diff = lfs_snapshot(&repo, &stage_changed, 4);
    assert!(
        diff.contains(&format!("-oid sha256:{old_hash}"))
            && diff.contains(&format!("+oid sha256:{new_hash}")),
        "{diff}"
    );
    assert!(
        diff.contains("a/plain.txt") && diff.contains("-plain-old") && diff.contains("+plain-new"),
        "{diff}"
    );
    assert!(!diff.contains("ext.bin"), "{diff}");
    assert_eq!(
        fs::read_to_string(stage_changed.join("pointer.bin")).unwrap(),
        new_ptr
    );
    assert_eq!(
        fs::read_to_string(stage_changed.join("ext.bin")).unwrap(),
        ext_ptr
    );
    assert_eq!(
        fs::read_to_string(stage_changed.join("plain.txt")).unwrap(),
        "plain-new\n"
    );
}

#[test]
fn snapshot_lfs_sparse_file_excluded_until_deleted() {
    let base_bytes = b"big-asset-base";
    let base_ptr = lfs_pointer(base_bytes);
    let base_hash = ar_core::hash(base_bytes);
    let (tmp, repo) = lfs_repo(&[("big.bin", base_ptr.as_bytes())]);

    fs::File::create(repo.join("big.bin"))
        .unwrap()
        .set_len(16 * 1024 * 1024 + 1)
        .unwrap();
    let stage_excluded = tmp.path().join("stage-excluded");
    let diff = lfs_snapshot(&repo, &stage_excluded, 1);
    assert!(!stage_excluded.join("big.bin").exists());
    assert!(diff.is_empty(), "{diff}");

    fs::remove_file(repo.join("big.bin")).unwrap();
    let stage_deleted = tmp.path().join("stage-deleted");
    let diff = lfs_snapshot(&repo, &stage_deleted, 1);
    assert!(!stage_deleted.join("big.bin").exists());
    assert!(
        diff.contains("deleted file mode")
            && diff.contains("a/big.bin")
            && diff.contains(&format!("-oid sha256:{base_hash}")),
        "{diff}"
    );
}

#[test]
fn snapshot_oversized_regular_file_excluded_until_deleted() {
    const LIMIT: u64 = 16 * 1024 * 1024;
    let tmp = tempfile::tempdir().unwrap();
    let repo = tmp.path().join("repo");
    fs::create_dir(&repo).unwrap();
    fs::write(repo.join("data.txt"), "base content\n").unwrap();
    fs::write(repo.join("keep.txt"), "old\n").unwrap();
    git(&repo, &["init", "--quiet"]);
    git(&repo, &["add", "."]);
    git(&repo, &["commit", "--quiet", "-m", "fixture"]);

    // Exact 16 MiB boundary stays included.
    fs::File::create(repo.join("data.txt"))
        .unwrap()
        .set_len(LIMIT)
        .unwrap();
    let stage_limit = tmp.path().join("stage-limit");
    let scope = root(&repo).unwrap();
    let info_limit = snapshot(&scope, &[], true, true, "HEAD", Some(&stage_limit)).unwrap();
    assert_eq!(info_limit["files"], 2);
    assert!(stage_limit.join("data.txt").exists());

    // Growing above 16 MiB excludes the file from both sides of the diff.
    fs::File::create(repo.join("data.txt"))
        .unwrap()
        .set_len(LIMIT + 1)
        .unwrap();
    fs::write(repo.join("keep.txt"), "new\n").unwrap();
    let stage_excluded = tmp.path().join("stage-excluded");
    let preview = snapshot(&scope, &[], true, true, "HEAD", None).unwrap();
    let staged = snapshot(&scope, &[], true, true, "HEAD", Some(&stage_excluded)).unwrap();
    assert_eq!(preview, staged);
    assert_eq!(staged["files"], 1);
    assert!(!stage_excluded.join("data.txt").exists());
    let diff = fs::read_to_string(stage_excluded.join(".agent-routes.diff")).unwrap();
    assert!(
        diff.contains("a/keep.txt") && diff.contains("-old") && diff.contains("+new"),
        "{diff}"
    );
    assert!(
        !diff.contains("data.txt") && !diff.contains("deleted file mode"),
        "{diff}"
    );

    // A true deletion remains visible in the diff.
    fs::remove_file(repo.join("data.txt")).unwrap();
    let stage_deleted = tmp.path().join("stage-deleted");
    let deleted = snapshot(&scope, &[], true, true, "HEAD", Some(&stage_deleted)).unwrap();
    assert_eq!(deleted["files"], 1);
    let diff = fs::read_to_string(stage_deleted.join(".agent-routes.diff")).unwrap();
    assert!(
        diff.contains("deleted file mode")
            && diff.contains("a/data.txt")
            && diff.contains("-base content"),
        "{diff}"
    );
}
