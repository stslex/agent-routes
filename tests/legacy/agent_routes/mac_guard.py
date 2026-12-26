"""Small parent monitor. The supervisor starts this process in a fresh session."""

import os
import select
import signal
import subprocess
import sys
from contextlib import closing


def watch():
    parent = int(sys.argv[2])
    if os.getpgrp() != os.getpid() or os.getppid() != parent:
        return 1
    with closing(select.kqueue()) as queue:
        event = select.kevent(
            parent,
            filter=select.KQ_FILTER_PROC,
            flags=select.KQ_EV_ADD,
            fflags=select.KQ_NOTE_EXIT,
        )
        queue.control([event], 0, 0)
        if os.getppid() != parent:
            return 1
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("_PYI", "PYINSTALLER", "DYLD_"))
        }
        child = subprocess.Popen(["/usr/bin/sandbox-exec", *sys.argv[3:]], env=env)
        while child.poll() is None:
            if queue.control([], 1, 0.1):
                os.killpg(0, signal.SIGKILL)
        # Descendants must not hold the protocol pipes open after the CLI exits.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        os.killpg(0, signal.SIGTERM)
        return child.returncode


if __name__ == "__main__":
    sys.exit(watch())
