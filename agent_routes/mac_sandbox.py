"""Seatbelt boundary for local Mac clients. Never fall back to an unconfined CLI."""

import asyncio
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
from contextlib import ExitStack, asynccontextmanager, suppress
from pathlib import Path

import yaml

from . import clients, config, discovery, relay, workspace

REQUIRED_TOOLS = ("sandbox-exec",)
SANDBOX = "/usr/bin/sandbox-exec"


def preflight(jobs):
    if not os.access(SANDBOX, os.X_OK):
        raise ValueError("Worker isolation requires /usr/bin/sandbox-exec")
    check = subprocess.run(
        [
            SANDBOX,
            "-p",
            "(version 1)(deny default)(allow process-exec file-read* sysctl-read)",
            "/usr/bin/true",
        ],
        check=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=5,
    )
    if check.returncode:
        raise ValueError("Worker isolation is unavailable. Check the MCP host sandbox.")
    for spec in jobs:
        kind = spec["target"]["kind"]
        discovery.command("opencode" if kind == "zai" else kind)
        if kind == "agy" and not os.getenv("GEMINI_API_KEY"):
            raise ValueError(
                "Antigravity on Mac needs GEMINI_API_KEY in the MCP environment"
            )
        if kind == "codex":
            auth = clients.codex_home() / "auth.json"
            if not auth.is_file() or auth.is_symlink():
                raise ValueError("Codex on Mac requires a file-backed login")


def profile(
    home,
    project,
    executable,
    editable,
    *,
    port=None,
    reads=(),
    helpers=(),
    immutable=(),
):
    # Parameters are data, never interpolated Scheme. Do not mount the job store or user home.
    params = []

    def path(value, mode="subpath"):
        name = f"R{len(params)}"
        params.append(f"-D{name}={value}")
        return f'({mode} (param "{name}"))'

    exe = path(executable, "literal")
    tools = " ".join(path(p, "literal") for p in helpers)
    private = path(home)
    source = path(project)
    allow = " ".join(path(p) for p in reads)
    locked = " ".join(path(p) for p in immutable)
    ancestors = {
        parent
        for item in (home, project, executable, *helpers, *reads)
        for parent in Path(item).parents
    }
    metadata = " ".join(path(parent, "literal") for parent in sorted(ancestors))
    policy = f"""
(version 1)
(deny default)
(allow process-fork sysctl-read)
(allow mach-lookup (global-name "com.apple.system.logger"))
(allow process-exec {exe} {tools})
(allow file-read-metadata {metadata} (literal "/var") (literal "/etc") (literal "/tmp"))
(allow file-read* (literal "/") {exe} {tools} {allow} {source} {private}
    (subpath "/System") (subpath "/usr/lib") (subpath "/usr/share")
    (subpath "/usr/bin") (subpath "/bin") (subpath "/dev/fd")
    (literal "/dev/null") (literal "/dev/urandom") (literal "/dev/random")
    (literal "/private/etc/localtime") (subpath "/private/var/db/timezone"))
(allow file-write* {private} {source if editable else ""} (literal "/dev/null"))
(allow file-ioctl (literal "/dev/null"))
"""
    if locked:
        policy += f"(deny file-write* {locked})\n"
    if port is not None:
        policy += f'(allow network-outbound (remote tcp "localhost:{int(port)}"))\n'
    else:
        policy += """
(allow network-outbound (remote tcp "*:443")
    (literal "/private/var/run/mDNSResponder"))
(allow file-read* (subpath "/private/etc/ssl") (literal "/private/etc/hosts")
    (literal "/private/etc/resolv.conf") (literal "/private/var/run/resolv.conf")
    (subpath "/Library/Keychains/System.keychain") (subpath "/Library/Security"))
(allow mach-lookup (global-name "com.apple.trustd.agent")
    (global-name "com.apple.trustd") (global-name "com.apple.dnssd.service")
    (global-name "com.apple.SystemConfiguration.configd"))
"""
    return [*params, "-p", policy]


def hermes_runtime(exe):
    """Support the standard Hermes installer and Python venv console scripts."""
    root = config.HOME / ".hermes/hermes-agent"
    runtime = Path(exe).parent.parent
    if (
        Path(exe) == config.HOME / ".local/bin/hermes"
        and (root / "venv/bin/python").exists()
    ):
        runtime = root / "venv"
    python = runtime / "bin/python"
    if not (runtime / "pyvenv.cfg").is_file() or not python.exists():
        return [], []
    reads = [runtime.resolve(), python.resolve().parent.parent]
    if python.is_symlink():
        bridge = python.readlink().parent.parent
        if (
            bridge.is_absolute()
            and bridge.is_symlink()
            and bridge.resolve() == reads[1]
        ):
            reads.append(bridge)
    if runtime == root / "venv":
        reads.append(root.resolve())
    return reads, [python.resolve(), "/bin/bash", "/usr/bin/env"]


def file_tools(project):
    frozen = getattr(sys, "frozen", False)
    args = ["_files"] if frozen else ["-I", "-m", "agent_routes", "_files"]
    command = Path(sys.executable)
    definition = (
        "mcp_servers.snapshot={command="
        + json.dumps(str(command), ensure_ascii=False)
        + ",args="
        + json.dumps(args)
        + ",cwd="
        + json.dumps(str(project))
        + ',required=true,enabled_tools=["list_files","read_file","write_file"]}'
    )
    paths = (
        [command.parent]
        if frozen
        else [
            command.parent.parent,
            command.resolve().parent.parent,
            Path(__file__).parent,
        ]
    )
    return definition, paths, command.resolve()


@asynccontextmanager
async def guarded(arguments, env, cwd):
    entry = (
        ["_guard"]
        if getattr(sys, "frozen", False)
        else ["-I", "-S", str(Path(__file__).with_name("mac_guard.py")), "_guard"]
    )
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        *entry,
        str(os.getpid()),
        *arguments,
        env=env,
        cwd=cwd,
        start_new_session=True,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=32 * 1024**2,
    )
    try:
        yield proc
    finally:
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()


@asynccontextmanager
async def launch(job, target, level, editable, emit):
    with ExitStack() as stack:
        root = Path(
            stack.enter_context(
                tempfile.TemporaryDirectory(dir="/private/tmp", prefix="ar-")
            )
        )
        home = root / "home"
        home.mkdir(mode=0o700)
        project = root / "project"
        tree = job / "workspace"
        if editable:
            shutil.move(tree, project)
        else:
            shutil.copytree(tree.resolve(), project)
            if (diff := job.parent / "changes.diff").exists():
                shutil.copyfile(diff, project / ".agent-routes.diff")
        token = workspace.worker_root.set(str(project))
        stack.callback(workspace.worker_root.reset, token)
        scratch = home / "tmp"
        scratch.mkdir()
        env = {
            "HOME": str(home),
            "TMPDIR": str(scratch),
            "USER": "worker",
            "LANG": "en_US.UTF-8",
            "PATH": "/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        kind = target.kind
        exe = discovery.binary("opencode" if kind == "zai" else kind)
        reads, helpers, immutable = [], [], []
        port = None
        if kind == "codex":
            login = clients.codex_home() / "auth.json"
            if login.is_symlink() or not login.is_file():
                raise ValueError("Check file-backed Codex login")
            codex = home / ".codex"
            codex.mkdir()
            (codex / "auth.json").symlink_to(login.resolve())
            reads.append(login.resolve())
            immutable.append(codex / "auth.json")
            env["CODEX_HOME"] = str(codex)
            args = clients.codex_args(
                target, level, editable, auth_dir=str(codex), project=str(project)
            )
            definition, runtime, helper = file_tools(project)
            args[-1:-1] = ["--disable", "shell_tool", "-c", definition]
            reads.extend(runtime)
            helpers.append(helper)
        elif kind == "agy":
            env["GEMINI_API_KEY"] = os.environ["GEMINI_API_KEY"]
            settings = home / ".gemini/antigravity-cli/settings.json"
            config.write_json(settings, {"modelProvider": "gemini"})
            immutable.append(settings)
            args = clients.ANTIGRAVITY_ARGS
        else:
            if kind == "hermes":
                original = discovery.hermes_profile(config.HOME, target.profile)
                model = target.model
                credentials = relay.provider(original, model)
                reads, helpers = hermes_runtime(exe)
            else:
                model = target.model.split("/", 1)[1]
                credentials = await asyncio.to_thread(clients.credentials, target)
            key = secrets.token_urlsafe(32)
            port = stack.enter_context(relay.local(credentials, model, level, key))
            base = f"http://127.0.0.1:{port}/v1"
            env["NO_PROXY"] = "localhost,127.0.0.1"
            if kind == "hermes":
                env["ROUTE_KEY"] = key
                settings = home / ".hermes/profiles/work/config.yaml"
                config.atomic(
                    settings,
                    yaml.safe_dump(clients.hermes_settings(model, level, base)),
                )
                skills = original / "skills"
                if skills.is_dir() and not skills.is_symlink():
                    (settings.parent / "skills").symlink_to(skills)
                    reads.append(skills.resolve())
                args = clients.HERMES_ARGS
            else:
                settings = home / ".config/opencode/opencode.json"
                config.write_json(
                    settings,
                    clients.isolated_settings(
                        model, editable, base=base, relay_key=key
                    ),
                )
                env["OPENCODE_CONFIG"] = str(settings)
                args = clients.opencode_args(model)
            immutable.append(settings)
        policy = profile(
            home,
            project,
            exe,
            editable,
            port=port,
            reads=reads,
            helpers=helpers,
            immutable=immutable,
        )
        async with guarded([*policy, exe, *args], env, project) as proc:
            yield proc
        if editable:
            shutil.move(project, tree)
