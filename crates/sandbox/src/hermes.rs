//! Managed Hermes installs launch via a shell trampoline, a repair script and a
//! shared gateway. Resolve the active environment without running any of them.
use super::*;
use ar_core::{digest, hash, home, read};

pub struct Hermes {
    source: PathBuf,
    venv: PathBuf,
    runtime: PathBuf,
    interpreter: PathBuf,
    python: PathBuf,
}

impl Hermes {
    pub fn resolve(launcher: &Path) -> Result<Option<Self>> {
        let base = home().join(".hermes");
        let source = base.join("hermes-agent");
        let entry = source.join(".hermes/bin/hermes");
        // Do not redirect a standalone client or another installation on PATH.
        if launcher != entry {
            if launcher != home().join(".local/bin/hermes") || launcher.metadata()?.len() > 4096 {
                return Ok(None);
            }
            let script = std::fs::read(launcher)?;
            if ![
                format!("exec {} \"$@\"", entry.display()),
                format!("exec \"{}\" \"$@\"", entry.display()),
            ]
            .iter()
            .any(|line| script.split(|b| *b == b'\n').any(|s| s == line.as_bytes()))
            {
                return Ok(None);
            }
        }
        let key = hash(source.as_os_str().as_encoded_bytes());
        let install = base.join("installs").join(&key[..16]);
        let facts = install.join("facts.json");
        ensure!(
            facts.canonicalize()? == facts && source.canonicalize()? == source,
            "invalid Hermes installation"
        );
        let doc = read(&facts)?;
        let venv = PathBuf::from(
            doc["packages"]["venv"]["environment"]
                .as_str()
                .context("missing Hermes environment")?,
        );
        let generation = venv.parent().context("invalid Hermes environment")?;
        ensure!(
            generation.parent() == Some(install.join("environments").as_path())
                && generation.file_name().is_some_and(
                    |s| s.len() == 32 && s.as_encoded_bytes().iter().all(u8::is_ascii_hexdigit)
                )
                && venv.ends_with("venv")
                && venv.canonicalize()? == venv,
            "invalid Hermes environment"
        );
        let interpreter = venv.join("bin/python");
        let python = interpreter.canonicalize()?;
        let bin = python.parent().context("invalid Hermes Python")?;
        let runtime = bin.parent().context("missing Hermes Python")?.to_owned();
        ensure!(
            runtime.parent() == Some(base.join("tools").as_path())
                && runtime
                    .file_name()
                    .unwrap()
                    .as_encoded_bytes()
                    .starts_with(b"python-")
                && bin.ends_with("bin")
                && python
                    .file_name()
                    .unwrap()
                    .as_encoded_bytes()
                    .starts_with(b"python3")
                && python.is_file(),
            "invalid Hermes Python"
        );
        Ok(Some(Self {
            source,
            venv,
            runtime,
            interpreter,
            python,
        }))
    }

    pub fn identity(&self) -> Result<String> {
        let path = &self.python;
        Ok(digest((
            &self.venv,
            path,
            path.metadata()?.modified()?,
            self.source.join("run_agent.py").metadata()?.modified()?,
        )))
    }

    pub(super) fn python(&self) -> &Path {
        &self.python
    }

    pub fn source(&self) -> &Path {
        &self.source
    }

    pub fn command<'a>(&'a self, mut l: Launch<'a>) -> Result<Command> {
        ensure!(
            l.port.is_some() && !l.google_login,
            "Hermes requires its private relay"
        );
        l.exe = &self.interpreter;
        darwin_command(l, Some(self))
    }

    pub(super) fn permissions(
        &self,
        c: &mut Command,
        profile: &mut String,
        parents: &mut std::collections::BTreeSet<PathBuf>,
    ) {
        for (key, path) in [
            ("SRC", &self.source),
            ("VENV", &self.venv),
            ("PY", &self.runtime),
        ] {
            c.arg(format!("-D{key}={}", path.display()));
            parents.extend(path.ancestors().skip(1).map(Path::to_owned));
        }
        // Import source modules without granting blanket access to checkout
        // data (.env, Git, etc.), other installations, or the user's profile.
        profile.push_str(
            r##"
        (allow file-read* (subpath (param "VENV")) (subpath (param "PY")))
        (allow file-read* (require-all (subpath (param "SRC"))
            (require-any (vnode-type DIRECTORY) (regex #"\.py$"))))
        "##,
        );
    }
}
