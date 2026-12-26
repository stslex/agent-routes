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
