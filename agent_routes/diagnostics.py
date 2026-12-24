"""Local Antigravity readiness checks for the CLI and desktop panel."""

import os
import re
import selectors
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

from . import config, discovery, hosts, permissions

PROBE_TIMEOUT = 3
PROBE_LIMIT = 64 * 1024
BWRAP_ROOTS = tuple(Path(root) for root in ("/usr/bin", "/usr/local/bin", "/bin", "/nix/store"))
PROBE_ENV = {
    "HOME": "/nonexistent",
    "PATH": "/usr/bin:/bin",
    "LANG": "C",
    "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
}
VERSION = re.compile(
    rb"(?im)^(?:(?:agy|antigravity(?: cli)?)[ \t]+)?(?:version[ \t]+)?"
    rb"v?([0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4})(?:[-+][a-z0-9.+-]{1,40})?[ \t]*\r?$"
)
ACP_COMMAND = re.compile(rb"(?m)^[ \t]+acp(?:[ \t]+[^\r\n]*)?\r?$")


def _probe(argv):
    """Read bounded help and version output from a local command with no inherited login environment."""
    deadline = time.monotonic() + PROBE_TIMEOUT
    try:
        process = subprocess.Popen(
            argv, cwd="/", env=PROBE_ENV, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
        )
    except OSError:
        return None

    output = bytearray()
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while len(output) <= PROBE_LIMIT:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    return None
                chunk = os.read(process.stdout.fileno(), min(8192, PROBE_LIMIT + 1 - len(output)))
                if not chunk:
                    remaining = max(0, deadline - time.monotonic())
                    return bytes(output) if process.wait(timeout=remaining) == 0 else None
                output.extend(chunk)
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        # A helper retaining stdout must share the probe's deadline.
        with suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
        process.stdout.close()
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=0.1)
    return None


def _host_registration(add, host):
    try:
        state = hosts._inspect(hosts.BY_ID[host], hosts.launcher(), hosts._home()).row["state"]
    except (OSError, ValueError, RuntimeError):
        state = "conflict"
    label = hosts.BY_ID[host].name
    status, detail = {
        "installed": ("ok", "The Antigravity MCP entry matches the local launcher."),
        "available": ("missing", "Agent Routes is absent from Antigravity MCP configuration."),
        "missing": ("missing", "Agent Routes is absent from Antigravity MCP configuration."),
        "disabled": ("failed", "The Antigravity MCP entry is disabled."),
        "conflict": ("failed", "Antigravity has a different or unreadable MCP entry. It was left unchanged."),
        "managed": ("unchecked", "The Antigravity MCP configuration is managed or read-only."),
    }[state]
    add("host_registration", status, detail.replace("Antigravity", label),
        "" if status == "ok" else "Compare the command and arguments with MCP Hosts. Preserve any custom options.")


def _auth(add, target, platform):
    if platform == "macos":
        if target.google_login:
            from . import mac_sandbox

            try:
                mac_sandbox.google_paths()
            except ValueError:
                add("auth", "missing", "Google sign-in requires the local login files.",
                    "Check the login keychain and sign in through the Antigravity CLI.")
            except (OSError, RuntimeError):
                add("auth", "failed", "The local Google login files could not be inspected.",
                    "Check the login keychain and Antigravity CLI installation.")
            else:
                add("auth", "ok", "The Google sign-in files are present.")
        elif os.getenv("GEMINI_API_KEY"):
            add("auth", "ok", "GEMINI_API_KEY is set in this environment.")
        else:
            add("auth", "missing", "Gemini API mode requires GEMINI_API_KEY in this environment.",
                "Set GEMINI_API_KEY in the MCP host environment. Only unrestricted projects "
                "can use Google login in Integrations instead.")
    elif platform == "linux":
        if target.google_login:
            add("auth", "failed", "This Google login option requires macOS.",
                "Review the account before choosing the Linux keyring in Integrations.")
            return
        try:
            scope = (config.HOME / ".config/antigravity/credential-user-scope").is_file()
            bus = Path(f"/run/user/{os.getuid()}/bus").is_socket()
        except OSError:
            add("auth", "failed", "The local sign-in prerequisites could not be inspected.",
                "Check the desktop keyring and Antigravity CLI installation.")
        else:
            if scope and bus:
                add("auth", "ok", "The sign-in marker and desktop session bus are present.")
            else:
                add("auth", "missing", "The sign-in marker or desktop session bus is absent.",
                    "Check the desktop keyring session and sign in through the Antigravity CLI.")
    else:
        add("auth", "unchecked", "This platform has no Antigravity worker backend.")


def _grants(add, settings, integration, project, host, *, source):
    if settings.allow_all and (project is None or settings.project_allowed(project)):
        for check in ("host_grant", "recipient_grant"):
            add(check, "ok", "Allow all is on for ordinary routes.")
        return
    if project is None:
        for check in ("host_grant", "recipient_grant"):
            add(check, "unchecked", "No project selected.", "Choose a saved project.")
        return
    if isinstance(project, Path):
        project = str(project)
    if not isinstance(project, str) or not settings.project_allowed(project):
        for check in ("host_grant", "recipient_grant"):
            add(check, "missing", "The selected project is absent from saved settings.",
                "Choose a saved project root.")
        return

    if settings.host_allowed(project, host):
        add("host_grant", "ok", f"The project grants {hosts.BY_ID[host].name} host access.")
    else:
        add("host_grant", "missing", f"The project has no {hosts.BY_ID[host].name} host grant.",
            "Review host access in Projects.")

    from . import coordination

    if source == "local" and coordination.path(project).exists():
        try:
            coord_host = coordination.local_host(project)
        except ValueError:
            add(
                "coordination_host",
                "failed",
                "The saved Coordination v1 policy is invalid.",
                "Open Workflows and review the project policy locally.",
            )
        else:
            coord_name = hosts.BY_ID[coord_host].name
            if coord_host == host:
                add("coordination_host", "ok", f"Coordination v1 approves {coord_name} for this project.")
            else:
                add(
                    "coordination_host",
                    "ok",
                    f"Coordination v1 approves {coord_name} for this project (checked MCP host: {hosts.BY_ID[host].name}).",
                )

    if project in settings.policies and settings.targets[integration].google_login:
        add("recipient_grant", "failed", "The active Google account cannot be pinned for restricted access.",
            "Choose a recipient with a verifiable identity and review the project grant.")
        return
    if permissions.denial(settings, project, integration):
        add("recipient_grant", "missing", "The project has no grant for this worker recipient.",
            "Review worker recipients in Projects.")
        return
    policy = settings.policies.get(project)
    if policy:
        # Antigravity resolution is local and supplies the same pin as the editor.
        recipient = permissions.resolve(integration, settings.targets[integration])
        if policy.workers[integration] != recipient.fingerprint:
            add("recipient_grant", "failed", "The saved worker recipient pin has changed.",
                "Review the selected worker recipient in Projects.")
            return
    add("recipient_grant", "ok", "The project grants access to the selected worker recipient.")


def _mac_prefix(add, executable):
    from . import mac_sandbox

    profile = (
        '(version 1)(deny default)(allow sysctl-read file-read-metadata)'
        '(allow mach-lookup (global-name "com.apple.system.logger"))'
        '(allow file-write* file-ioctl (literal "/dev/null"))'
        '(allow file-read* (literal "/") (subpath "/usr/bin") (subpath "/dev/fd") '
        '(literal "/private/etc/localtime") (subpath "/private/var/db/timezone"))'
        '(allow file-read* (subpath "/System") (subpath "/usr/lib") (subpath "/usr/share") '
        '(literal "/dev/null") (literal "/dev/urandom") (literal "/dev/random") '
        '(literal (param "PROBE_EXE")))(allow process-exec (literal (param "PROBE_EXE")))'
    )
    sandbox_ready = False
    if not os.access(mac_sandbox.SANDBOX, os.X_OK):
        add("mac_sandbox", "missing", "The macOS sandbox executable is unavailable.",
            "Check the macOS worker isolation installation.")
    elif _probe([mac_sandbox.SANDBOX, "-DPROBE_EXE=/usr/bin/true", "-p", profile, "/usr/bin/true"]) is None:
        add("mac_sandbox", "failed", "The macOS sandbox could not run a local readiness probe.",
            "Check whether the launching app can start worker isolation.")
    else:
        sandbox_ready = True
        add("mac_sandbox", "ok", "The macOS sandbox ran a local readiness probe.")

    if executable is None:
        add("mac_wrapper", "unchecked", "The Antigravity executable is unavailable.")
        return None
    try:
        native = mac_sandbox.antigravity_binary(str(Path(executable).resolve(strict=True)))
    except (OSError, ValueError, RuntimeError):
        add("mac_wrapper", "failed", "The Antigravity launcher did not resolve to a usable client.",
            "Check the Antigravity CLI installation, including the Homebrew cask if used.")
        return None
    add("mac_wrapper", "ok", "The Antigravity launcher resolves to the worker executable.")
    if sandbox_ready:
        return [mac_sandbox.SANDBOX, f"-DPROBE_EXE={native}", "-p", profile, native]
    return None


def _linux_prefix(executable):
    try:
        bwrap = Path(discovery.command("bwrap")).resolve(strict=True)
        executable = str(Path(executable).resolve(strict=True))
    except (OSError, ValueError, RuntimeError):
        return None
    # Trust the isolator only from system installation directories.
    if not any(bwrap.is_relative_to(root) for root in BWRAP_ROOTS):
        return None
    # Match the worker's system runtime mounts without its workspace, session
    # bus, home, or network. A standalone client outside these roots gets one bind.
    command = [
        str(bwrap), "--unshare-all", "--die-with-parent", "--new-session",
        "--dev", "/dev", "--chdir", "/",
    ]
    system = [Path(p) for p in ("/nix/store", "/usr", "/bin", "/lib", "/lib64") if Path(p).exists()]
    for path in system:
        command.extend(("--ro-bind", str(path), str(path)))
    if not any(Path(executable).is_relative_to(root) for root in system):
        command.extend(("--ro-bind", executable, "/agy"))
        executable = "/agy"
    return [*command, "--", executable]


def _google_signature(add, prefix):
    from . import mac_sandbox

    if not prefix:
        add("google_signature", "unchecked", "No usable isolated CLI for the Google signature check.",
            "Check the CLI installation and worker isolation.")
        return
    try:
        mac_sandbox.verify_antigravity(prefix[-1])
    except (OSError, ValueError, subprocess.SubprocessError):
        add("google_signature", "failed", "Could not verify the required Google signature.",
            "Use the Google-signed Antigravity CLI and check the installation.")
    else:
        add("google_signature", "ok", "The CLI meets the Google signature requirement.")


def test_connection(integration, project=None, *, settings=None, select_default=False, host="agy",
                    source="local", agy_login=None):
    """Inspect saved local readiness without starting an ACP session."""
    platform = {"darwin": "macos", "linux": "linux"}.get(sys.platform, "unsupported")
    checks = []

    def add(id, status, detail, repair=""):
        checks.append({"id": id, "status": status, "detail": detail, "repair": repair})

    result = {"environment": {"platform": platform, "scope": source, "host": host}, "checks": checks}
    if settings is None:
        try:
            settings = config.load()
        except (OSError, ValueError, RecursionError):
            add("settings", "failed", "Saved settings could not be loaded.",
                "Review the Agent Routes configuration.")
            return result
    if select_default and integration is None:
        choices = [key for key, target in settings.targets.items() if target.kind == "agy"]
        if len(choices) == 1:
            integration = choices[0]
    target = settings.targets.get(integration) if isinstance(integration, str) else None
    if target is None or target.kind != "agy":
        add("integration", "missing", "Choose a saved Antigravity integration.",
            "Select an Antigravity integration in the saved catalog.")
        return result

    if agy_login is not None and (platform != "macos" or agy_login not in ("google", "gemini")):
        add("login", "failed", "The login override requires macOS and a supported mode.")
        return result
    if platform == "macos":
        saved = "Google login" if target.google_login else "Gemini API key"
        detail = f"agy acp · saved login mode is {saved}."
        if agy_login is not None:
            target = target.model_copy(update={"google_login": agy_login == "google"})
            settings = settings.model_copy(update={"targets": {**settings.targets, integration: target}})
            mode = "Google login" if target.google_login else "Gemini API key"
            detail += f" Checking {mode} for this invocation only."
        add("login", "ok", detail)
    _host_registration(add, host)
    try:
        executable = discovery.command("agy")
    except (OSError, ValueError):
        executable = None
        add("executable", "missing", "The Antigravity CLI is absent from PATH.",
            "Install the Antigravity CLI or make agy available on PATH.")
    else:
        add("executable", "ok", "The Antigravity CLI is available on PATH.")

    prefix = None
    if platform == "macos":
        prefix = _mac_prefix(add, executable)
        if target.google_login:
            _google_signature(add, prefix)
    elif platform == "linux" and executable:
        prefix = _linux_prefix(executable)
    if prefix is None:
        for check in ("version", "acp"):
            add(check, "unchecked", "An isolated Antigravity probe is unavailable.",
                "Check the CLI installation and worker isolation tools.")
    else:
        output = _probe([*prefix, "--version"])
        version = VERSION.search(output or b"")
        if version:
            add("version", "ok", f"Antigravity version {version[1].decode('ascii')}.")
        else:
            add("version", "failed", "The isolated version probe returned no recognized version.",
                "Check the Antigravity CLI installation and worker isolation.")
        output = _probe([*prefix, "--help"])
        if output is None:
            add("acp", "failed", "The isolated help probe was unsuccessful.",
                "Check the Antigravity CLI installation and worker isolation.")
        elif ACP_COMMAND.search(output):
            add("acp", "ok", "The Antigravity CLI advertises an ACP command.")
        else:
            add("acp", "missing", "The help text does not list an ACP command.",
                "Check that the installed Antigravity CLI supports ACP.")

    _auth(add, target, platform)
    _grants(add, settings, integration, project, host, source=source)
    return result
