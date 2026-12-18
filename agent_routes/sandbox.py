"""Worker isolation boundary. Unsupported platforms must never launch a bare CLI."""

import sys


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
