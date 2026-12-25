"""Deployment conventions shared by Nix packaging and the Linux worker."""

from pathlib import Path

STORE = Path("/nix/store")
MANAGED_ROOTS = (STORE, Path("/gnu/store"))


def stable_launcher(state_home: Path) -> Path:
    # Home Manager can point "current" at the active generation.
    return state_home / "agent-routes/current/bin/agent-routes"
