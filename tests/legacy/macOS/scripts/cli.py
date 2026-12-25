"""Entry point for the frozen helper, including supervisor re-exec."""

import os
import sys
from pathlib import Path

from agent_routes.__main__ import main

if __name__ == "__main__":
    os.environ["AGENT_ROUTES_BIN"] = sys.executable
    paths = [p for p in os.get_exec_path() if p.startswith("/")]
    paths.extend(
        [
            str(Path.home() / ".local/bin"),
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
            "/usr/sbin",
            "/sbin",
        ]
    )
    os.environ["PATH"] = os.pathsep.join(dict.fromkeys(paths))
    main()
