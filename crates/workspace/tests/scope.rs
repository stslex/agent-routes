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
