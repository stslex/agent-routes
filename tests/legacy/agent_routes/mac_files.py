"""File tools for shell-less Codex on macOS, rooted in its disposable snapshot."""

from pathlib import Path

from mcp.server import MCPServer

from . import workspace


def serve():
    root = Path.cwd().resolve()
    server = MCPServer("snapshot")

    def checked(name):
        path = root / name
        if (
            not (workspace.safe(name) or name == ".agent-routes.diff")
            or path.resolve() != path
        ):
            raise ValueError("Choose a relative path inside the snapshot")
        return path

    @server.tool()
    def list_files(directory: str = ".", offset: int = 0) -> list[str]:
        """List a directory in the snapshot. Directories end with a slash. Pages of 500."""
        path = root if directory == "." else checked(directory)
        return sorted(
            child.name + ("/" if child.is_dir() else "")
            for child in path.iterdir()
            if not child.is_symlink()
        )[offset : offset + 500]

    @server.tool()
    def read_file(path: str, offset: int = 0) -> str:
        """Read a relative text file, including .agent-routes.diff, in 32000-character pages."""
        with checked(path).open(errors="replace") as stream:
            stream.read(max(0, min(offset, workspace.MAX_FILE)))
            return stream.read(32000)

    @server.tool()
    def write_file(path: str, content: str) -> str:
        """Replace a relative text file during implementation. Other phases are read-only."""
        dest = checked(path)
        if not workspace.safe(path) or len(content.encode()) > workspace.MAX_FILE:
            raise ValueError("Invalid path or size")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content)
        return "Saved"

    server.run()
