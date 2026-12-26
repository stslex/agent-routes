"""Worker isolation boundary. Unsupported platforms must never launch a bare CLI."""

import asyncio
import re
import sys

from . import permissions

LOGIN_STATUS_LIMIT = 2048


async def login_fingerprint(proc):
    """Parse only a successful, unambiguous agy status. Never return or log CLI output."""
    try:
        async with asyncio.timeout(20):
            line = await proc.stdout.readline()
            if len(line) > LOGIN_STATUS_LIMIT or await proc.stdout.read(1) or await proc.wait() != 0:
                raise ValueError
        match = re.fullmatch(
            rb"Signed in as ([\w.+-]+@[\w-]+(?:\.[\w-]+)+)(?: \(Google [\w -]+\))?\.?", line.strip()
        )
        if match:
            return permissions.digest(["agy-login-v1", match[1].decode("ascii").lower()])
    except (TimeoutError, OSError, ValueError):
        pass
    raise permissions.PlanError(
        "Cannot verify the Antigravity account. Check agy login --status and the desktop keyring."
    )


def require_account(actual, expected):
    if not expected or actual != expected:
        raise permissions.PlanError(
            "Antigravity account changed. Verify the account and approve the workflow policy again."
        )


def backend():
    if sys.platform == "darwin":
        from . import mac_sandbox

        return mac_sandbox
    if sys.platform != "linux":
        raise ValueError(
            f"Worker isolation is unavailable on {sys.platform}. "
            "Linux or macOS is required. No worker was started."
        )
    from . import linux_sandbox

    return linux_sandbox


def launch(job, target, level, editable, emit, *, credentials=None):
    return backend().launch(job, target, level, editable, emit, credentials=credentials)
