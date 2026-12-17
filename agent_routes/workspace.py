"""Sanitized workspaces. Git object stores never enter a worker mount."""

import contextvars
import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import discovery

# Virtual path inside worker isolation, independent of the host checkout.
PROJECT_ROOT = "/project"
worker_root = contextvars.ContextVar("worker_root", default=PROJECT_ROOT)

PRIVATE = {
    ".agent-routes.diff",
    ".git",
    ".hg",
    ".svn",
    ".aws",
    ".ssh",
    ".gnupg",
    ".codex",
    ".opencode",
    "opencode.json",
    "opencode.jsonc",
    ".zcode",
    "zcode.json",
    ".gemini",
    ".agents",
    ".claude",
    ".hermes",
    ".mcp.json",
    ".idea",
    ".vscode",
    ".gradle",
    "local.properties",
    ".npmrc",
    ".netrc",
    ".pypirc",
    "credentials",
    "credentials.json",
    "google-services.json",
    "secrets",
    "node_modules",
    ".venv",
    "build",
    "dist",
    "__pycache__",
    "id_rsa",
    "id_ed25519",
}
SENSITIVE = re.compile(
    r"(?i)(^\.env|^secrets?\.|^service.account|^keystore\.|\.(key|pem|pfx|p12|jks|keystore|kdbx|der|crt|gpg)$)"
)
MAX_FILE = 16 * 1024**2


def safe(name: str):
    p = Path(name)
    return (
        bool(p.parts)
        and not p.is_absolute()
        and ".." not in p.parts
        and not any(ord(c) < 32 for c in name)
        and all(s.lower() not in PRIVATE and not SENSITIVE.search(s) for s in p.parts)
    )


def git(cwd, *args, env=None, data=None):
    opts = {
        "PATH": os.environ["PATH"],
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_OPTIONAL_LOCKS": "0",
        "LC_ALL": "C",
        **(env or {}),
    }
    p = subprocess.run(
        [discovery.command("git"), "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *args],
        input=data,
        capture_output=True,
        timeout=120,
        check=False,
        env=opts,
        cwd=cwd,
    )
    if p.returncode:
        raise ValueError(f"Git {args[0]} failed. Check the repository root and review base.")
    return p.stdout


def snapshot(project: Path, dest: Path):
    if Path(os.fsdecode(git(project, "rev-parse", "--show-toplevel")).strip()).resolve() != project:
        raise ValueError("Select the Git repository root")
    names = git(project, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    dest.mkdir()
    for name in set(names.decode().split("\0")):
        if not safe(name):
            continue
        src = project / name
        if not src.is_file() or src.resolve() != src or src.stat().st_size > MAX_FILE:
            continue
        out = dest / name
        out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(src, out)
        out.chmod(0o700 if src.stat().st_mode & 0o111 else 0o600)


def split(raw):
    return [s for s in raw.decode().split("\0") if s]


def index(root: Path, tree: Path):
    repo = root / "index.git"
    if not repo.exists():
        git(root, "init", "--bare", "--template=", str(repo))
    env = {"GIT_DIR": str(repo), "GIT_WORK_TREE": str(tree)}
    names = []
    for folder, dirs, files in os.walk(tree):
        for name in dirs + files:
            p = Path(folder) / name
            rel = str(p.relative_to(tree))
            if not safe(rel) or p.is_symlink() or not (p.is_dir() or p.is_file()):
                raise ValueError("Worker created a prohibited path or link")
            if p.is_file():
                if p.stat().st_size > MAX_FILE:
                    raise ValueError("Worker produced an oversized file")
                names.append(rel.encode())
    git(root, "read-tree", "--empty", env=env)
    if names:
        git(root, "update-index", "--add", "-z", "--stdin", env=env, data=b"\0".join(names) + b"\0")
    return git(root, "write-tree", env=env).decode().strip()


def prepare(batch, project, review_base):
    src = batch / "source"
    snapshot(project, src)
    start = index(batch, src)
    if review_base:
        (src / ".agent-routes.diff").touch(exist_ok=False)
        commit = (
            git(project, "rev-parse", "--verify", "--end-of-options", review_base + "^{tree}")
            .decode()
            .strip()
        )
        objects = (
            git(project, "rev-parse", "--path-format=absolute", "--git-path", "objects").decode().strip()
        )
        env = {"GIT_DIR": str(batch / "index.git"), "GIT_ALTERNATE_OBJECT_DIRECTORIES": objects}
        changed = split(git(batch, "diff", "--name-only", "--no-renames", "-z", commit, start, env=env))
        names = [
            name
            for name in changed
            if safe(name)
            and (
                (src / name).is_file()
                or not (project / name).exists()
                and not (project / name).is_symlink()
            )
        ]
        if not names:
            raise ValueError("No reviewable changes. Select a different review base.")
        with (batch / "changes.diff").open("wb") as out:
            for n in range(0, len(names), 80):
                paths = [":(literal)" + k for k in names[n : n + 80]]
                out.write(
                    git(
                        batch,
                        "diff",
                        "--no-ext-diff",
                        "--no-textconv",
                        "--no-renames",
                        commit,
                        start,
                        "--",
                        *paths,
                        env=env,
                    )
                )
    return start


def finish(batch, job, start, paths):
    end = index(batch, job / "workspace")
    env = {"GIT_DIR": str(batch / "index.git")}
    files = split(git(batch, "diff", "--no-renames", "--name-only", "-z", start, end, env=env))
    outside = [p for p in files if paths and not any(Path(p).is_relative_to(q) for q in paths)]
    if outside:
        raise ValueError("Changes outside assigned paths: " + ", ".join(outside[:5]))
    diff = git(batch, "diff", "--no-renames", "--binary", start, end, env=env)
    (job / "changes.patch").write_bytes(diff)
    return files, hashlib.sha256(diff).hexdigest()
