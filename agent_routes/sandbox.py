"""Per-process filesystem and PID isolation for ACP and JSON workers."""

import asyncio
import os
import shutil
import tempfile
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path

import yaml

from . import clients, config, relay
from .config import HOME


def binary(name):
    exe = shutil.which(name)
    if not exe:
        raise ValueError(f"{name} not found on PATH")
    return str(Path(exe).resolve())


def hermes(directory, stack, target, level, editable):
    original = HOME / ".hermes/profiles" / target.profile
    credentials = relay.provider(original, target.model)
    socket = directory / "model.sock"
    stack.enter_context(relay.serve(socket, credentials, target.model, level))
    profile = directory / "profile"
    profile.mkdir()
    base = "http://127.0.0.1:8123/v1"
    model = {"provider": "route", "default": target.model, "base_url": base}
    source = {
        "name": "route",
        "model": target.model,
        "base_url": base,
        "key_env": "ROUTE_KEY",
        "api_mode": "chat_completions",
        "discover_models": False,
    }
    config = {
        "model": model,
        "providers": {"route": source},
        "agent": {"reasoning_effort": level},
        "platform_toolsets": {"acp": ["file", "skills", "no_mcp"]},
        "memory": {"memory_enabled": False, "user_profile_enabled": False},
    }
    (profile / "config.yaml").write_text(yaml.safe_dump(config))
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
    if (original / "skills").is_dir():
        mounts += [
            "--ro-bind",
            str(original / "skills"),
            "/home/worker/.hermes/profiles/work/skills",
        ]
    script = '"$1" TCP4-LISTEN:8123,bind=127.0.0.1,reuseaddr,fork UNIX-CONNECT:/model.sock & exec "$2" -p work acp'
    return mounts, [binary("bash"), "-c", script, "route", binary("socat"), binary("hermes")]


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


async def opencode(directory, stack, target, level, editable):
    model = target.model.split("/", 1)[1]
    socket = directory / "model.sock"
    credentials = await asyncio.to_thread(clients.credentials, target)
    stack.enter_context(relay.serve(socket, credentials, model, level))
    settings = directory / "opencode.json"
    config.write_json(settings, clients.isolated_settings(model, editable))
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
    script = '"$1" TCP4-LISTEN:8123,bind=127.0.0.1,reuseaddr,fork UNIX-CONNECT:/model.sock & exec "$2" run --standalone -m "$3" --format json'
    return mounts, [
        binary("bash"),
        "-c",
        script,
        "route",
        binary("socat"),
        binary("opencode"),
        "route/" + model,
    ]


def codex(target, level, editable):
    auth = clients.codex_home() / "auth.json"
    if not auth.is_file():
        raise ValueError("Sign in with Codex using file-backed authentication first")
    mounts = network() + ["--ro-bind", str(auth), "/home/worker/.codex/auth.json"]
    # Codex itself can authenticate. Its shell gets a smaller filesystem and no network.
    access = "write" if editable else "read"
    permissions = (
        'permissions.worker.filesystem={":root"="read",'
        '"/home/worker/.codex"="deny","/project"="' + access + '"}'
    )
    command = [
        binary("codex"),
        "exec",
        "--json",
        "--ephemeral",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "-m",
        target.model,
        "-c",
        f'model_reasoning_effort="{level}"',
        "-c",
        'default_permissions="worker"',
        "-c",
        permissions,
        "-c",
        'approval_policy="never"',
        "-c",
        'web_search="disabled"',
        "--disable",
        "multi_agent",
        "--disable",
        "shell_snapshot",
        "--disable",
        "apps",
        "--disable",
        "plugins",
        "--disable",
        "browser_use",
        "-",
    ]
    return mounts, command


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
    return mounts, [
        binary("agy"),
        "acp",
        "--include-default-customizations=false",
        "--disable-telemetry",
    ]


@asynccontextmanager
async def launch(job, target, level, editable, emit):
    with ExitStack() as stack:
        directory = Path(
            stack.enter_context(tempfile.TemporaryDirectory(prefix="routes-", dir="/tmp"))
        )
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
            "--bind" if editable else "--ro-bind",
            str(job / "workspace"),
            "/project",
            "--chdir",
            "/project",
        ]
        for path in ("/nix/store", "/usr", "/bin", "/lib", "/lib64"):
            if Path(path).exists():
                args += ["--ro-bind", path, path]
        paths = {
            str(Path(binary(name)).parent) for name in ("git", "bash", "env", "ls", "grep", "sed")
        }
        args += ["--setenv", "PATH", ":".join(sorted(paths)) + ":/usr/bin:/bin"]
        patch = job.parent / "changes.diff"
        if patch.exists():
            args += ["--ro-bind", str(patch), "/project/.agent-routes.diff"]
        if target.kind == "hermes":
            mounts, command = hermes(directory, stack, target, level, editable)
        elif target.kind == "agy":
            mounts, command = await antigravity(directory, stack)
        elif target.kind == "codex":
            mounts, command = codex(target, level, editable)
        else:
            mounts, command = await opencode(directory, stack, target, level, editable)
        proc = await asyncio.create_subprocess_exec(
            *args,
            *mounts,
            "--",
            *command,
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
