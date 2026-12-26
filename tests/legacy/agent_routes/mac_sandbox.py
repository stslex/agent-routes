"""Seatbelt boundary for local Mac clients. Never fall back to an unconfined CLI."""

import asyncio
import hashlib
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

from . import clients, config, discovery, relay, sandbox, workspace

REQUIRED_TOOLS = ("sandbox-exec",)
SANDBOX = "/usr/bin/sandbox-exec"
SECURITY = "/usr/bin/security"
GOOGLE_CLI = 'anchor apple generic and certificate leaf[subject.OU] = EQHXZ8M8AV and identifier "cli"'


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
        if kind == "agy":
            if spec["target"].get("google_login"):
                google_paths()
            elif not os.getenv("GEMINI_API_KEY"):
                raise ValueError(
                    "Set GEMINI_API_KEY in the MCP host environment and restart the host."
                )
        if kind == "codex" or spec["target"].get("codex_login"):
            auth = clients.codex_home() / "auth.json"
            if not auth.is_file() or auth.is_symlink():
                raise ValueError("Codex on Mac requires a file-backed login")
        if kind == "hermes" and not spec["target"].get("codex_login"):
            original = discovery.hermes_profile(config.HOME, spec["target"]["profile"])
            if not (original / "config.yaml").is_file():
                raise ValueError(
                    "Choose an existing Hermes profile or enable Use Codex CLI login"
                )


def google_paths():
    scope = (
        config.HOME / "Library/Application Support/Antigravity/credential-user-scope"
    )
    login = config.HOME / "Library/Keychains/login.keychain-db"
    for item in (scope, login):
        if not item.is_file() or item.resolve() != item:
            raise ValueError("Check your login keychain and run agy login in Terminal")
    return scope, login


def verify_antigravity(exe):
    # Never give an arbitrary PATH replacement access to the Keychain helper.
    result = subprocess.run(
        ["/usr/bin/codesign", "--verify", "--strict", "-R=" + GOOGLE_CLI, exe],
        check=False,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=15,
    )
    if result.returncode:
        raise ValueError("Google login requires the Google-signed Antigravity CLI")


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
    codex_preferences=False,
    antigravity=False,
    google_login=False,
    login_status=False,
):
    # Parameters are data, never interpolated Scheme. Do not mount the job store or user home.
    params = []

    def path(value, mode="subpath"):
        name = f"R{len(params)}"
        params.append(f"-D{name}={value}")
        return f'({mode} (param "{name}"))'

    paths = [home, project, executable, *helpers, *reads]
    if google_login:
        if not antigravity:
            raise ValueError("Google login requires Antigravity")
        scope, login = google_paths()
        helpers = [*helpers, SECURITY]
        paths.extend([scope, SECURITY])
    exe = path(executable, "literal")
    tools = " ".join(path(p, "literal") for p in helpers)
    private = path(home)
    source = path(project)
    allow = " ".join(path(p) for p in reads)
    locked = " ".join(path(p) for p in immutable)
    ancestors = {parent for item in paths for parent in Path(item).parents}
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
    if antigravity and not login_status:
        # ACP starts an embedded language server on an ephemeral loopback port.
        policy += '(allow network-bind network-inbound (local tcp "localhost:*"))\n'
    if google_login:
        # Only the Apple helper may open the encrypted file. Keychain item
        # access is enforced by macOS, not by this process filter.
        policy += f"""
(allow file-read* {path(scope, "literal")})
(with-filter (process-path "{SECURITY}")
    (allow mach-lookup (global-name "com.apple.SecurityServer"))
    (allow file-read-metadata {path(login.parent, "literal")})
    (allow file-read* {path(login, "literal")}))
"""
    if codex_preferences:
        # Codex synchronizes its managed policy more than once at startup.
        policy += f"""
(allow user-preference-read (preference-domain "com.openai.codex"))
(allow mach-lookup (global-name "com.apple.cfprefsd.agent")
    (global-name "com.apple.cfprefsd.daemon"))
(allow ipc-posix-shm-read-data (ipc-posix-name "apple.cfprefs.{os.getuid()}v1")
    (ipc-posix-name "apple.cfprefs.daemonv1"))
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


def antigravity_binary(exe):
    """Homebrew wraps the native client in Bash to disable its self-updater."""
    wrapper = Path(exe)
    if wrapper.name == "agy" and wrapper.parent.name == ".homebrew-command-wrappers":
        version = wrapper.parent.parent
        native = version / "antigravity"
        if (
            version.parent.name != "antigravity-cli"
            or version.parent.parent.name != "Caskroom"
            or native.is_symlink()
            or not native.is_file()
            or not os.access(native, os.X_OK)
        ):
            raise ValueError("Check the Homebrew antigravity-cli installation")
        return str(native)
    return exe


# Explicit SessionManager keeps Hermes 1.x in this process. The default ACP
# entry point attaches to the user's persistent gateway via launchd.
LOCAL_ACP = """
import asyncio, sys
sys.path.insert(0, sys.argv.pop(1))
import hermes_bootstrap
import acp
from acp_adapter.server import HermesACPAgent, SessionManager
asyncio.run(acp.run_agent(HermesACPAgent(SessionManager()), use_unstable_protocol=True))
"""


def hermes_command(exe, home, env):
    """Support the standard Hermes installer and Python venv console scripts."""
    root = config.HOME / ".hermes/hermes-agent"
    if Path(exe) in (config.HOME / ".local/bin/hermes", root / ".hermes/bin/hermes"):
        # Hermes 1.x keeps each checkout's active dependency generation in facts.json.
        install = hashlib.sha256(os.fsencode(root.resolve())).hexdigest()[:16]
        state = root.parent / "installs" / install
        facts = state / "facts.json"
        if facts.is_file():
            try:
                record = json.loads(facts.read_bytes())["packages"]["venv"]
                venv = Path(record["environment"]).resolve(strict=True)
                python = venv / "bin/python"
                binary = python.resolve(strict=True)
                tools = root.parent / "tools"
                if (
                    root.resolve() != root
                    or venv.name != "venv"
                    or venv.parent.parent != state / "environments"
                    or binary.parent.parent.parent != tools
                    or not binary.parent.parent.name.startswith("python-")
                    or not binary.name.startswith("python")
                    or not (venv / "pyvenv.cfg").is_file()
                    or not (root / "hermes").is_file()
                ):
                    raise ValueError
            except (OSError, ValueError, KeyError, TypeError):
                raise ValueError(
                    "Check the Hermes Python installation with hermes update"
                ) from None
            args = ["-I", "-c", LOCAL_ACP, str(root)]
            env["HERMES_INSTALL_STATE_DIR"] = str(home / "install-state")
            env["HERMES_HOME"] = str(home / ".hermes/profiles/work")
            return (
                str(python),
                args,
                [root.resolve(), venv, binary.parent.parent],
                [binary],
            )
    runtime = Path(exe).parent.parent
    if (
        Path(exe) == config.HOME / ".local/bin/hermes"
        and (root / "venv/bin/python").exists()
    ):
        runtime = root / "venv"
    python = runtime / "bin/python"
    if not (runtime / "pyvenv.cfg").is_file() or not python.exists():
        return exe, clients.HERMES_ARGS, [], []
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
    return (
        exe,
        clients.HERMES_ARGS,
        reads,
        [python.resolve(), "/bin/bash", "/usr/bin/env"],
    )


def file_tools(project, editable):
    frozen = getattr(sys, "frozen", False)
    args = ["_files"] if frozen else ["-I", "-m", "agent_routes", "_files"]
    command = Path(sys.executable)
    names = ["list_files", "read_file"] + (["write_file"] if editable else [])
    approvals = ",".join(name + '={approval_mode="approve"}' for name in names)
    definition = (
        "mcp_servers.snapshot={command="
        + json.dumps(str(command), ensure_ascii=False)
        + ",args="
        + json.dumps(args)
        + ",cwd="
        + json.dumps(str(project))
        + ",required=true,enabled_tools="
        + json.dumps(names)
        + ",tools={"
        + approvals
        + "}}"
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
async def guarded(arguments, env, cwd, *, login_status=False):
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
        stdin=asyncio.subprocess.DEVNULL if login_status else asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=sandbox.LOGIN_STATUS_LIMIT if login_status else 32 * 1024**2,
    )
    try:
        yield proc
    finally:
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        if login_status:
            # Drain a rejected oversized response so a paused pipe cannot block wait().
            await proc.communicate()
        else:
            await proc.wait()


async def _signed_in_account(exe):
    """Use the verified CLI and login Keychain helper without access to the project."""
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix=workspace.MAC_WORKER_PREFIX) as temp:
        root = Path(temp)
        home, cwd = root / "home", root / "empty"
        home.mkdir(mode=0o700)
        cwd.mkdir(mode=0o700)
        env = {
            "HOME": str(config.HOME),  # security locates the login keychain relative to HOME
            "TMPDIR": str(home),
            "LANG": "en_US.UTF-8",
            "USER": "worker",
            "PATH": "/usr/bin:/bin",
            "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
        }
        policy = profile(home, cwd, exe, False, antigravity=True, google_login=True, login_status=True)
        async with guarded([*policy, exe, "login", "--status"], env, cwd, login_status=True) as proc:
            return await sandbox.login_fingerprint(proc)


async def verify_account():
    exe = antigravity_binary(discovery.binary("agy"))
    try:
        await asyncio.to_thread(verify_antigravity, exe)
    except subprocess.TimeoutExpired:
        raise ValueError("Antigravity signature verification timed out.") from None
    return await _signed_in_account(exe)


@asynccontextmanager
async def launch(job, target, level, editable, emit, *, credentials=None):
    with ExitStack() as stack:
        root = Path(
            stack.enter_context(
                tempfile.TemporaryDirectory(dir="/private/tmp", prefix=workspace.MAC_WORKER_PREFIX)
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
            codex = home / ".codex"
            config.atomic(codex / "auth.json", credentials)
            immutable.append(codex / "auth.json")
            env["CODEX_HOME"] = str(codex)
            env["CODEX_CA_CERTIFICATE"] = "/private/etc/ssl/cert.pem"
            host = Path(exe).with_name("codex-code-mode-host")
            if host.is_file() and not host.is_symlink() and os.access(host, os.X_OK):
                helpers.append(host)
            args = clients.codex_args(
                target, level, editable, auth_dir=str(codex), project=str(project)
            )
            definition, runtime, helper = file_tools(project, editable)
            # The automatic project doc reader spawns a second sandbox-exec.
            args[-1:-1] = [
                "--disable",
                "shell_tool",
                "-c",
                "project_doc_max_bytes=0",
                "-c",
                definition,
            ]
            reads.extend(runtime)
            helpers.append(helper)
        elif kind == "agy":
            exe = antigravity_binary(exe)
            env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
            args = clients.ANTIGRAVITY_ARGS
            if target.google_login:
                await asyncio.to_thread(verify_antigravity, exe)
                if getattr(emit, "managed", False) is True:
                    sandbox.require_account(await _signed_in_account(exe), credentials)
                # security locates the login keychain relative to HOME.
                # Keep agy state and history inside the disposable job.
                env["HOME"] = str(config.HOME)
                args = [*args, "--gemini-dir", str(home / ".gemini")]
            else:
                env["GEMINI_API_KEY"] = os.environ["GEMINI_API_KEY"]
                settings = home / ".gemini/antigravity-cli/settings.json"
                config.write_json(settings, {"modelProvider": "gemini"})
                immutable.append(settings)
        else:
            if kind == "hermes":
                original = discovery.hermes_profile(config.HOME, target.profile)
                model = target.model
                exe, args, reads, helpers = hermes_command(exe, home, env)
                # A venv rooted in the profile would also grant access to its
                # credentials and skills through the recursive runtime allowance.
                profile_root = original.resolve()
                runtimes = [Path(p).resolve() for p in reads]
                if any(profile_root.is_relative_to(p) or p.is_relative_to(profile_root / "skills")
                       for p in runtimes):
                    raise ValueError("Keep the Hermes runtime separate from its profile directory.")
            else:
                model = target.model.split("/", 1)[1]
            key = secrets.token_urlsafe(32)
            port = stack.enter_context(relay.local(credentials, model, level, key, emit=emit))
            base = f"http://127.0.0.1:{port}/v1"
            env["NO_PROXY"] = "localhost,127.0.0.1"
            if kind == "hermes":
                env["ROUTE_KEY"] = key
                settings = home / ".hermes/profiles/work/config.yaml"
                skills = clients.worker_skills(target, emit)
                generated = clients.hermes_settings(
                    model, level, base, responses=isinstance(credentials, relay.OpenAIResponses),
                    skills=skills is not None,
                )
                if target.codex_login:
                    generated["model"]["provider"] = "openai-codex"
                    del generated["providers"]
                    env["HERMES_CODEX_BASE_URL"] = base
                    # The native Responses client requires both fields. Neither
                    # carries a provider credential or can renew the local key.
                    auth = settings.parent / "auth.json"
                    tokens = {"access_token": key, "refresh_token": "local-only"}
                    config.write_json(
                        auth, {"providers": {"openai-codex": {"tokens": tokens}}}
                    )
                    immutable.append(auth)
                config.atomic(settings, yaml.safe_dump(generated))
                if (
                    skills is not None
                    and clients.hermes_profile_skills()
                    and not target.codex_login
                    and skills.is_dir()
                    and not skills.is_symlink()
                ):
                    (settings.parent / "skills").symlink_to(skills)
                    reads.append(skills.resolve())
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
            codex_preferences=kind == "codex",
            antigravity=kind == "agy",
            google_login=target.google_login,
        )
        async with guarded([*policy, exe, *args], env, project) as proc:
            yield proc
        if editable:
            shutil.move(project, tree)
