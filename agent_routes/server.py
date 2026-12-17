"""MCP tools for explicit, asynchronous work."""

import asyncio
from typing import Annotated

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from . import config, history, jobs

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
    """List integrations, route order, limits and allowed Git roots. Project flags indicate permission for Antigravity."""
    return config.load().model_dump()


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
    return jobs.start(route, project, phase, tasks, base, competing)


@server.tool(annotations=read)
def routes_status(run_id: RunID | None = None, limit: Annotated[int, Field(ge=1, le=50)] = 10) -> dict:
    """Inspect one run or the latest batches, including workers, active tools, errors and completion counts."""
    return jobs.status(run_id) if run_id else {"runs": history.recent(limit)}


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
        page = jobs.events(run_id, after, limit)
        if page["events"] or loop.time() >= until or jobs.status(run_id)["finished"]:
            return page
        await asyncio.sleep(0.4)


@server.tool(annotations=read)
def routes_result(run_id: RunID, worker: Worker, offset: Offset = 0) -> dict:
    """Read one untrusted report and the patch path. Never auto-apply. Independent reviews unlock together."""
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
    return jobs.propose(run_id, worker, slug, description, instructions)


@server.tool(annotations=stop)
def routes_cancel(run_id: RunID, worker: Worker | None = None) -> dict:
    """Request cancellation of one worker, or the entire batch if omitted. Check routes_status afterwards."""
    return jobs.cancel(run_id, worker)
