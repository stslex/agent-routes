"""Per-process filesystem and PID isolation for ACP and JSON workers."""

import asyncio
import os
import tempfile
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path

import yaml

from . import clients, config, nix_runtime, relay, sandbox
from .config import HOME
from .discovery import binary
from .workspace import LINUX_WORKER_PREFIX, PROJECT_ROOT

REQUIRED_TOOLS = ("bwrap", "socat", "xdg-dbus-proxy")
# Each relayed worker has its own loopback namespace.
RELAY_URL = "http://127.0.0.1:8123/v1"


def relayed_command(client, args):
    script = (
        '"$1" TCP4-LISTEN:8123,bind=127.0.0.1,reuseaddr,fork UNIX-CONNECT:/model.sock &\n'
        'shift\nexec "$@"'
    )
    return [binary("bash"), "-c", script, "route", binary("socat"), binary(client), *args]


def hermes(directory, stack, target, level, credentials, emit):
    skills = clients.worker_skills(target, emit)
    socket = directory / "model.sock"
    stack.enter_context(relay.serve(socket, credentials, target.model, level, emit=emit))
    profile = directory / "profile"
    profile.mkdir()
    settings = clients.hermes_settings(
        target.model, level, RELAY_URL, responses=isinstance(credentials, relay.OpenAIResponses),
        skills=skills is not None,
    )
    (profile / "config.yaml").write_text(yaml.safe_dump(settings))
    mounts = [
        "--ro-bind",
        str(socket),
        "/model.sock",
        "--bind",
        str(profile),
        "/home/worker/.hermes/profiles/work",
        "--setenv",
        "ROUTE_KEY",
        "local-relay",
        "--setenv",
        "NO_PROXY",
        "localhost,127.0.0.1",
    ]
    if skills is not None and skills.is_dir():
        mounts += [
            "--ro-bind",
            str(skills),
            "/home/worker/.hermes/profiles/work/skills",
        ]
    return mounts, relayed_command("hermes", clients.HERMES_ARGS)


def network():
    mounts = ["--share-net"]
    for path in (
        "/etc/hosts",
        "/etc/resolv.conf",
        "/etc/nsswitch.conf",
        "/etc/machine-id",
        "/etc/ssl/certs/ca-certificates.crt",
        "/etc/ssl/certs/ca-bundle.crt",
    ):
        if Path(path).exists():
            mounts += ["--ro-bind", path, path]
    return mounts


def opencode(directory, stack, target, level, editable, credentials, emit):
    model = target.model.split("/", 1)[1]
    socket = directory / "model.sock"
    stack.enter_context(relay.serve(socket, credentials, model, level, emit=emit))
    settings = directory / "opencode.json"
    config.write_json(
        settings, clients.isolated_settings(model, editable, base=RELAY_URL, relay_key="local-relay")
    )
    mounts = [
        "--ro-bind",
        str(socket),
        "/model.sock",
        "--ro-bind",
        str(settings),
        "/home/worker/.config/opencode/opencode.json",
        "--setenv",
        "NO_PROXY",
        "localhost,127.0.0.1",
    ]
    return mounts, relayed_command("opencode", clients.opencode_args(model))


def codex(target, level, editable, login_fd):
    mounts = network() + ["--ro-bind-data", str(login_fd), "/home/worker/.codex/auth.json"]
    args = clients.codex_args(
        target, level, editable, auth_dir="/home/worker/.codex", project=PROJECT_ROOT
    )
    return mounts, [binary("codex"), *args]


async def antigravity(directory, stack):
    mounts = network()
    scope = HOME / ".config/antigravity/credential-user-scope"
    if scope.exists():
        mounts += [
            "--ro-bind",
            str(scope),
            "/home/worker/.config/antigravity/credential-user-scope",
        ]
    bus = Path(f"/run/user/{os.getuid()}/bus")
    if bus.exists():
        link = directory / "keyring"
        proxy = await asyncio.create_subprocess_exec(
            binary("xdg-dbus-proxy"),
            f"unix:path={bus}",
            str(link),
            "--filter",
            "--talk=org.freedesktop.secrets",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stack.callback(lambda: proxy.terminate() if proxy.returncode is None else None)
        for _ in range(100):
            if link.exists():
                break
            await asyncio.sleep(0.01)
        mounts += [
            "--ro-bind",
            str(link),
            "/keyring",
            "--setenv",
            "DBUS_SESSION_BUS_ADDRESS",
            "unix:path=/keyring",
        ]
    return mounts, [binary("agy"), *clients.ANTIGRAVITY_ARGS]


def _isolated_home():
    args = [
        binary("bwrap"),
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--tmpfs",
        "/home",
        "--dir",
        "/home/worker",
        "--dir",
        "/run/user",
        "--setenv",
        "XDG_RUNTIME_DIR",
        "/run/user",
        "--setenv",
        "HOME",
        "/home/worker",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "USER",
        "worker",
    ]
    for path in (str(nix_runtime.STORE), "/usr", "/bin", "/lib", "/lib64"):
        if Path(path).exists():
            args += ["--ro-bind", path, path]
    return args


async def _signed_in_account(mounts, executable):
    """Use the worker's keyring with no project mounts."""
    proc = await asyncio.create_subprocess_exec(
        *_isolated_home(), "--chdir", "/tmp", "--setenv", "AGY_CLI_DISABLE_AUTO_UPDATE", "true",
        *mounts, "--", executable, "login", "--status",
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=sandbox.LOGIN_STATUS_LIMIT,
    )
    try:
        return await sandbox.login_fingerprint(proc)
    finally:
        if proc.returncode is None:
            proc.kill()
        await proc.communicate()


async def verify_account():
    """Explicit local policy-editor action. Preview, listing and approval stay offline."""
    with tempfile.TemporaryDirectory(prefix=LINUX_WORKER_PREFIX, dir="/tmp") as directory, ExitStack() as stack:
        mounts, command = await antigravity(Path(directory), stack)
        return await _signed_in_account(mounts, command[0])


@asynccontextmanager
async def launch(job, target, level, editable, emit, *, credentials=None):
    with ExitStack() as stack:
        directory = Path(
            stack.enter_context(tempfile.TemporaryDirectory(prefix=LINUX_WORKER_PREFIX, dir="/tmp"))
        )
        args = _isolated_home() + [
            "--bind" if editable else "--ro-bind",
            str(job / "workspace"),
            PROJECT_ROOT,
            "--chdir",
            PROJECT_ROOT,
        ]
        paths = {
            str(Path(binary(name)).parent) for name in ("git", "bash", "env", "ls", "grep", "sed")
        }
        args += ["--setenv", "PATH", ":".join(sorted(paths)) + ":/usr/bin:/bin"]
        patch = job.parent / "changes.diff"
        if patch.exists():
            args += ["--ro-bind", str(patch), f"{PROJECT_ROOT}/.agent-routes.diff"]
        pass_fds = ()
        if target.kind == "hermes":
            mounts, command = hermes(directory, stack, target, level, credentials, emit)
        elif target.kind == "agy":
            mounts, command = await antigravity(directory, stack)
            if getattr(emit, "managed", False) is True:
                sandbox.require_account(await _signed_in_account(mounts, command[0]), credentials)
        elif target.kind == "codex":
            login = stack.enter_context(os.fdopen(os.memfd_create("codex-login"), "wb"))
            login.write(credentials)
            login.seek(0)
            pass_fds = (login.fileno(),)
            mounts, command = codex(target, level, editable, login.fileno())
        else:
            mounts, command = opencode(directory, stack, target, level, editable, credentials, emit)
        proc = await asyncio.create_subprocess_exec(
            *args,
            *mounts,
            "--",
            *command,
            pass_fds=pass_fds,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=32 * 1024**2,
        )
        try:
            yield proc
        finally:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
