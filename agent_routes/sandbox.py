"""Worker isolation boundary. Unsupported platforms must never launch a bare CLI."""

import sys


def backend():
    if sys.platform != "linux":
        raise ValueError(
            f"Worker isolation is unavailable on {sys.platform}. "
            "Only Linux workers are supported. No worker was started."
        )
    from . import linux_sandbox

    return linux_sandbox


def launch(job, target, level, editable, emit):
    return backend().launch(job, target, level, editable, emit)
