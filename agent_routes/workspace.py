"""Sanitized workspaces. Git object stores never enter a worker mount."""

import contextvars
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from functools import cache
from pathlib import Path

from . import config, discovery, history
from .config import write_json

# Virtual path inside worker isolation, independent of the host checkout.
PROJECT_ROOT = "/project"
worker_root = contextvars.ContextVar("worker_root", default=PROJECT_ROOT)

GENERATED = {"node_modules", ".venv", "build", "dist", "__pycache__", ".gradle"}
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
    "local.properties",
    ".npmrc",
    ".netrc",
    ".pypirc",
    "credentials",
    "credentials.json",
    "google-services.json",
    "secrets",
    "id_rsa",
    "id_ed25519",
}
SENSITIVE = re.compile(
    r"(?i)(^\.env|^secrets?\.|^service.account|^keystore\.|\.(key|pem|pfx|p12|jks|keystore|kdbx|der|crt|gpg)$)"
)
MAX_FILE = 16 * 1024**2
PREPARED_INPUTS = Path("index.git") / "prepared-inputs.json"
FULL_REVIEW = ":snapshot"
MAC_WORKER_PREFIX = "ar-"
LINUX_WORKER_PREFIX = "routes-"


def safe(name: str):
    p = Path(name)
    return (
        bool(p.parts)
        and not p.is_absolute()
        and ".." not in p.parts
        and not any(ord(c) < 32 for c in name)
        and all(s.lower() not in PRIVATE and s.lower() not in GENERATED and not SENSITIVE.search(s)
                for s in p.parts)
    )


def git(cwd, *args, env=None, data=None, strict=False):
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
    if p.returncode or (strict and p.stderr):
        raise ValueError(f"Git {args[0]} failed. Check the repository root and review base.")
    return p.stdout


def _git_store(folder):
    # Bare mirrors have no .git child, and need not have a .git suffix.
    return ((folder / "HEAD").is_file() and (folder / "objects").is_dir()
            and (folder / "refs").is_dir())


def _location(path):
    """Compare protected directories including case and Unicode aliases on macOS."""
    path = path.resolve()
    if sys.platform == "darwin":
        return Path(unicodedata.normalize("NFC", str(path)).casefold())
    return path


def _private_source(root):
    home = config.HOME
    root = _location(root)
    temp = _location(Path("/tmp"))
    if _location(home).is_relative_to(root) or temp.is_relative_to(root):
        return True
    if root.is_relative_to(temp) and root.relative_to(temp).parts[0].lower().startswith(
        (MAC_WORKER_PREFIX, LINUX_WORKER_PREFIX)
    ):
        return True
    # Check actual login stores, including XDG paths and aliases. The usual
    # relative snapshot filters alone cannot protect a re-rooted directory.
    protected = (
        history.STATE, history.RUNS, config.CONFIG,
        discovery.codex_home(home) / "auth.json",
        discovery.codex_home(home) / "config.toml",
        discovery.data_home(home) / "opencode",
        discovery.config_home(home) / "opencode",
        *discovery.host_files("opencode", home),
        home / ".config/antigravity", home / "Library/Application Support/Antigravity",
        home / "Library/Keychains",
    )
    for path in protected:
        if path is not None:
            path = _location(path)
            if root.is_relative_to(path) or path.is_relative_to(root):
                return True
    # A generated directory can contain a real checkout. Codex also keeps
    # separate checkouts under its worktrees directory.
    worktrees = _location(discovery.codex_home(home)) / "worktrees"
    parts = root.relative_to(worktrees).parts if root.is_relative_to(worktrees) else root.parts
    return any(part.lower() in PRIVATE or SENSITIVE.search(part) for part in parts)


def containing_repo(root):
    for parent in root.parents:
        marker = parent / ".git"
        if not os.path.lexists(marker):
            continue
        # Some sandboxes mask an ancestor's .git with an empty mount. Keep
        # looking for an enclosing checkout so its ignore rules still apply.
        if not marker.is_symlink() and marker.is_dir() and not any(marker.iterdir()):
            continue
        return parent
    return None


def _verify_checkout(root):
    try:
        if not (root / ".git").is_symlink():
            path = git(root, "rev-parse", "--show-toplevel").removesuffix(b"\n")
            if Path(os.fsdecode(path)).resolve() == root:
                return
    except (ValueError, OSError):
        pass
    raise ValueError("Invalid Git metadata. Check the repository root or repair the worktree before retrying.")


def source_kind(project):
    """Verify repository boundaries before accepting an Allow all preview."""
    if project == "":
        return "prompt"
    root = Path(project)
    if not root.is_absolute() or not root.is_dir() or root.resolve() != root:
        raise ValueError("Choose an existing absolute folder.")
    if _private_source(root) or any(_git_store(p) for p in (root, *root.parents)):
        raise ValueError("Choose a code folder outside private paths, or use an empty project for no files.")
    if os.path.lexists(root / ".git"):
        _verify_checkout(root)
        return "git"
    if parent := containing_repo(root):
        if not safe(str(root.relative_to(parent))):
            raise ValueError("Choose a code folder outside private or generated paths.")
        _verify_checkout(parent)
        return "subfolder"
    if not safe(root.name):
        raise ValueError("Choose a code folder outside private or generated paths.")
    return "folder"


def command_source(project):
    """Only explicit any-project commands can use a standalone snapshot."""
    kind = source_kind(project)
    if kind == "git":
        try:
            git(project, "rev-parse", "--verify", "HEAD^{commit}")
        except ValueError:
            # A new repository has a symbolic HEAD but no commits. Do not
            # silently switch a damaged checkout to a full-tree review.
            ref = git(project, "symbolic-ref", "-q", "HEAD").strip()
            if not ref.startswith(b"refs/heads/") or git(project, "rev-list", "--all", "--max-count=1").strip():
                raise ValueError("Check the Git repository and current branch.") from None
            return "unborn"
    if kind not in ("git", "folder"):
        raise ValueError("Select the Git repository root")
    return kind


def _index_repo(root):
    repo = root / "index.git"
    if not repo.exists():
        git(root, "init", "--bare", "--template=", str(repo))
    return str(repo)


@cache
def _empty_tree():
    # The per-run index is removed before the host accepts a review. Recreate
    # its empty base using the same private repository format, outside the project.
    with tempfile.TemporaryDirectory() as tmp:
        return git(tmp, "mktree", data=b"", env={"GIT_DIR": _index_repo(Path(tmp))}).decode().strip()


def review_tree(project, base):
    if base == FULL_REVIEW:
        return _empty_tree()
    return git(project, "rev-parse", "--verify", "--end-of-options", base + "^{tree}").decode().strip()


def listed_files(project, *, source="git", paths=(), index_root=None):
    """Share ignore rules across preview, snapshot and integration checks."""
    args = ["ls-files", "--cached", "--others", "--exclude-standard", "-z"]
    if paths:
        args.extend(["--", *(":(literal)" + path for path in paths)])
    if source == "folder":
        if index_root is None:
            with tempfile.TemporaryDirectory() as tmp:
                return listed_files(project, source=source, paths=paths, index_root=Path(tmp))
        env = {"GIT_DIR": _index_repo(index_root), "GIT_WORK_TREE": str(project)}
        return set(split(git(project, *args, env=env)))
    return set(split(git(project, *args)))


def snapshot(project: Path | None, dest: Path, *, source="git"):
    dest.mkdir()
    if source == "prompt":
        return
    if source == "git":
        if Path(os.fsdecode(git(project, "rev-parse", "--show-toplevel")).strip()).resolve() != project:
            raise ValueError("Select the Git repository root")
    elif source not in ("subfolder", "folder"):
        raise ValueError("Unknown snapshot source.")
    # From a subfolder Git lists only that subtree and honors ancestor exclusions.
    names = listed_files(project, source=source, index_root=dest.parent)
    in_store = _store_filter(project)
    for name in names:
        if not safe(name):
            continue
        src = project / name
        if in_store(src.parent) or not _included(src):
            continue
        out = dest / name
        out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(src, out)
        out.chmod(0o700 if src.stat().st_mode & 0o111 else 0o600)


def split(raw):
    return [s for s in raw.decode().split("\0") if s]


def index(root: Path, tree: Path, *, raw_digest=None):
    env = {"GIT_DIR": _index_repo(root), "GIT_WORK_TREE": str(tree)}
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
    if raw_digest is not None:
        # Git may normalize line endings via .gitattributes. Bind the actual
        # worker bytes independently, with unambiguous per-path framing.
        _raw(tree, names, raw_digest)
    git(root, "read-tree", "--empty", env=env)
    if names:
        git(root, "update-index", "--add", "-z", "--stdin", env=env, data=b"\0".join(names) + b"\0")
    return git(root, "write-tree", env=env).decode().strip()


def prepare(batch, project, review_base, *, source="git"):
    src = batch / "source"
    snapshot(project, src, source=source)
    raw_digest = hashlib.sha256()
    start = index(batch, src, raw_digest=raw_digest)
    base_tree = diff_sha256 = None
    if review_base and source != "prompt":
        (src / ".agent-routes.diff").touch(exist_ok=False)
        env = {"GIT_DIR": str(batch / "index.git")}
        if source != "git" or review_base == FULL_REVIEW:
            base_tree = git(batch, "mktree", data=b"", env=env).decode().strip()
        else:
            base_tree = review_tree(project, review_base)
            env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = (
                git(project, "rev-parse", "--path-format=absolute", "--git-path", "objects").decode().strip()
            )
        changed = split(
            git(batch, "diff", "--name-only", "--no-renames", "-z", base_tree, start, env=env)
        )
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
            if source != "git" or review_base == FULL_REVIEW:
                raise ValueError("No reviewable files in this folder.")
            raise ValueError("No reviewable changes. Select a different review base.")
        digest = hashlib.sha256()
        with (batch / "changes.diff").open("wb") as out:
            for n in range(0, len(names), 80):
                paths = [":(literal)" + k for k in names[n : n + 80]]
                chunk = git(
                    batch,
                    "diff",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--no-renames",
                    base_tree,
                    start,
                    "--",
                    *paths,
                    env=env,
                )
                out.write(chunk)
                digest.update(chunk)
        diff_sha256 = digest.hexdigest()
    write_json(
        batch / PREPARED_INPUTS,
        {"snapshot": start, "source_sha256": raw_digest.hexdigest(),
         "base_tree": base_tree, "diff_sha256": diff_sha256},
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


def _raw(tree, names, digest=None):
    if digest is None:
        digest = hashlib.sha256()
    for name in sorted(names):
        path = tree / os.fsdecode(name)
        digest.update(name + b"\0")
        digest.update(b"x" if path.stat().st_mode & 0o111 else b"-")
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def inputs(project, base="HEAD", review=False, *, tree=None, source=None):
    """Fingerprint exactly what snapshot can copy, without staging or running filters."""
    from .permissions import PlanError

    source = source or (tree or {}).get("source")
    if source in ("folder", "unborn"):
        if base not in ("HEAD", FULL_REVIEW):
            raise PlanError("This project has no Git base. Review the filtered snapshot.")
        if command_source(str(project)) != source:
            raise PlanError("Project source changed. Preview again.")
        if tree:
            return tree
        # Match snapshot() including nested ignore rules, without copying files
        # or creating Git metadata in the selected directory.
        names = listed_files(project, source=source)
        return {**_fingerprint(project, names), "head": FULL_REVIEW, "base": FULL_REVIEW, "source": source}
    try:
        root = Path(os.fsdecode(git(project, "rev-parse", "--show-toplevel").removesuffix(b"\n"))).resolve()
    except (OSError, ValueError) as exc:
        raise PlanError("Cannot open the Git repository. Check the folder and read access.") from exc
    if root != project:
        raise PlanError("Select the Git repository root")
    try:
        head = tree["head"] if tree else git(project, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    except ValueError as exc:
        raise PlanError("Git HEAD is unavailable. Check that the current branch has at least one commit.") from exc
    try:
        commit = head if base == "HEAD" and not tree else git(
            project, "rev-parse", "--verify", "--end-of-options", base + "^{commit}"
        ).decode().strip()
    except ValueError as exc:
        raise PlanError("The Git base does not resolve to a commit. Check the branch or commit ID.") from exc
    names = listed_files(project)
    if review:
        # A symlink replacing a deleted base file also changes diff inclusion.
        names.update(split(git(project, "ls-tree", "-r", "--name-only", "-z", commit)))
    return {"head": head, "base": commit, **_fingerprint(project, names, tree)}


def _fingerprint(project, names, tree=None):
    files = []
    skipped = hashlib.sha256()
    in_store = _store_filter(project)
    for name in sorted(names):
        if not safe(name):
            continue
        path = project / name
        if _included(path) and not in_store(path.parent):
            files.append(name.encode())
        else:
            kind = ("link" if path.is_symlink() or path.resolve() != path else
                    "directory" if path.is_dir() else "other" if path.exists() else "missing")
            skipped.update(name.encode() + b"\0" + kind.encode() + b"\0")
    return {"source_sha256": tree["source_sha256"] if tree else _raw(project, files), "exclusions": skipped.hexdigest()}


def _store_filter(project):
    """Check each directory once, including when a mirror ignores its own HEAD."""
    @cache
    def in_store(folder):
        return folder != project and (_git_store(folder) or in_store(folder.parent))

    return in_store


def _included(path):
    return path.is_file() and path.resolve() == path and path.stat().st_size <= MAX_FILE


def verify_copy(tree, expected, diff=None):
    names = []
    for path in tree.rglob("*"):
        name = str(path.relative_to(tree))
        if path.is_symlink():
            raise ValueError("Unexpected link in worker copy")
        if path.is_dir():
            continue
        if name == ".agent-routes.diff" and diff is not None and path.stat().st_size == 0:
            continue
        if not safe(name) or not path.is_file():
            raise ValueError("Unexpected worker input")
        names.append(name.encode())
    if _raw(tree, names) != expected:
        raise ValueError("Worker copy differs from preview")
