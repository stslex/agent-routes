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
