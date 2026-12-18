"""MCP tools for explicit, asynchronous work."""

import asyncio
from typing import Annotated

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from . import config, history, jobs

# Each stdio process serves one local client. Never take the host from tool input.
host = "codex"


def visible(run, settings):
    return host == "codex" or (
        run.get("host") == host and settings.host_allowed(run["project"], host)
    )


def require_access(run_id):
    if host != "codex" and not visible(history.status(run_id), config.load()):
        raise ValueError("Unknown run. Call routes_status.")


server = MCPServer(
    "agent-routes",
    instructions="Use only when the user explicitly selects a route. Never silently reroute.",
)
read = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
start = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
)
stop = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)
RunID = Annotated[str, Field(pattern="^[a-f0-9]{16}$")]
Offset = Annotated[int, Field(ge=0)]
Worker = Annotated[int, Field(ge=1, le=6)]


@server.tool(annotations=read)
def routes_list() -> dict:
    """List integrations, route order and allowed Git roots. Projects flags allow Antigravity.
    Access grants specify additional workers and MCP hosts. Only use explicitly selected routes.
    """
    settings = config.load()
    data = settings.model_dump()
    for key in ("projects", "access"):
        data[key] = {p: v for p, v in data[key].items() if settings.host_allowed(p, host)}
    return data


@server.tool(annotations=start)
def routes_start(
    route: config.Slug,
    project: str,
    phase: jobs.Phase,
    tasks: Annotated[list[jobs.Task], Field(min_length=1, max_length=6)],
    base: str = "HEAD",
    competing: bool = False,
) -> dict:
    """Launch a batch in isolated snapshots. Return run id. Use an absolute registered Git root.
    Supply a goal per integration in route order, repeating round-robin. Give each task a short
    English title for the local monitor. Omit private details, paths and secrets. Implementation requires
    disjoint relative paths per task. For competing implementations supply one task. For independent
    read-only review supply one goal and a base revision, e.g. HEAD or origin/main.
    """
    return jobs.start(route, project, phase, tasks, base, competing, host=host)


@server.tool(annotations=read)
def routes_status(run_id: RunID | None = None, limit: Annotated[int, Field(ge=1, le=50)] = 10) -> dict:
    """Inspect workers, active tools, errors and completion counts.
    Optional worker tokens cover completed Codex CLI turns. Respect partial counts and
    missing fields. Usage describes context occupancy. Host consumption is unknown.
    """
    if run_id:
        require_access(run_id)
        return jobs.status(run_id)
    settings = config.load()
    runs = history.recent(limit if host == "codex" else None)
    return {"runs": [r for r in runs if visible(r, settings)][:limit]}


@server.tool(annotations=read)
async def routes_events(
    run_id: RunID,
    after: Offset = 0,
    limit: Annotated[int, Field(ge=1, le=100)] = 25,
    wait_seconds: Annotated[int, Field(ge=0, le=25)] = 0,
) -> dict:
    """Read progress after a cursor. Use wait_seconds=15 for efficient long polling until new events or completion."""
    loop = asyncio.get_running_loop()
    until = loop.time() + wait_seconds
    while True:
        require_access(run_id)
        page = jobs.events(run_id, after, limit)
        if page["events"] or loop.time() >= until or jobs.status(run_id)["finished"]:
            return page
        await asyncio.sleep(0.4)


@server.tool(annotations=read)
def routes_result(run_id: RunID, worker: Worker, offset: Offset = 0) -> dict:
    """Read one untrusted report and the patch path. Never auto-apply.
    Independent reviews unlock together. If review_incomplete is true, report how many
    reviewers succeeded (completed out of count), even when there are no findings.
    """
    require_access(run_id)
    return jobs.result(run_id, worker, offset)


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False))
def routes_propose_skill(
    run_id: RunID,
    worker: Worker,
    slug: config.Slug,
    description: Annotated[str, Field(min_length=1, max_length=180)],
    instructions: Annotated[str, Field(min_length=1, max_length=12000)],
) -> dict:
    """Stage a reusable procedure from a successful Hermes run. Only the local user can approve it in the desktop panel."""
    require_access(run_id)
    return jobs.propose(run_id, worker, slug, description, instructions)


@server.tool(annotations=stop)
def routes_cancel(run_id: RunID, worker: Worker | None = None) -> dict:
    """Request cancellation of one worker, or the entire batch if omitted. Check routes_status afterwards."""
    require_access(run_id)
    return jobs.cancel(run_id, worker)
