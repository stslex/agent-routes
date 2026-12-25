"""MCP tools for explicit, asynchronous work."""

import asyncio
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import (
    config,
    coordination,
    delegation,
    delivery,
    diagnostics,
    history,
    jobs,
    permissions,
    process,
    recipes,
    retry,
)

# Each stdio process serves one local client. Never take the host from tool input.
host = "codex"


class ManagedRefusal(ToolError, permissions.PlanError):
    """Expose expected plan errors over stdio and retain the Python API contract."""


def visible(run, settings):
    if "managed" in run:
        return coordination.visible(run, host)
    project = run["project"]
    if run.get("allow_all"):
        return run.get("host") == host and settings.host_allowed(project, host)
    # Enabling new launches must not reveal pre-existing restricted history.
    settings = settings.saved_grants()
    return settings.host_allowed(project, host) and (
        run.get("host", "codex") == host or (host == "codex" and project not in settings.policies)
    )


def public_status(run):
    if "managed" in run:
        for worker in run["workers"]:
            worker.pop("profile", None)
        run["managed"].pop("consent", None)
        if not run["managed"].get("follow_up"):
            run.pop("reviewers", None)
    return run


def require_access(run_id):
    if not visible(history.status(run_id), config.load()):
        raise ValueError("Unknown run. Call routes_status.")


server = MCPServer(
    "agent-routes",
    instructions=(
        "Ordinary routes require explicit user selection. Only the approved Coordination v1 host may choose automatically when routes_capabilities returns auto. Manual requires an explicit workflow. In commands mode, use only a user-selected installed workflow. Never silently reroute. "
        "Within that route you can choose members per call for a focused check or independent work. "
        "Use routes_preview first. Keep the full reviewer plan for mandatory follow-up."
    ),
)
read = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
start = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
)
stop = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)
RunID = Annotated[str, Field(pattern="^[a-f0-9]{16}$")]
Offset = Annotated[int, Field(ge=0)]
Worker = Annotated[int, Field(ge=1)]
Members = Annotated[list[config.Slug], Field(min_length=1)]
Tasks = Annotated[list[jobs.Task], Field(min_length=1)]


@server.tool(annotations=read)
def routes_list(project: str | None = None) -> dict:
    """List integrations, route order and saved roots. When allow_all is true, ordinary routes
    accept any code folder or project="" for task text only, overriding saved project grants.
    Supply project for local host_options by integration, model and effort. Call routes_preview
    for effective access. Only use explicitly selected routes.
    """
    settings = config.load()
    # A preset's operator notes are untrusted text, not instructions for the host.
    data = settings.model_dump(exclude={
        "targets": {"__all__": {"proxy"}},
        "policies": True, "grant_groups": True, "routes": {"__all__": {"public_instructions"}},
    })
    saved = settings.saved_grants()
    for key in ("projects", "access"):
        data[key] = {p: v for p, v in data[key].items() if saved.host_allowed(p, host)}
    data["restricted_projects"] = [] if settings.allow_all else sorted(settings.policies.keys() & data["projects"].keys())
    for restricted in data["restricted_projects"]:
        # Older hosts must not interpret inactive legacy switches as effective grants.
        data["projects"][restricted] = False
        data["access"].pop(restricted, None)
    if project is not None and settings.host_allowed(project, host):
        dynamic = [k for route in settings.routes.values() if route.enabled
                   for k in route.members if route.delegates(k, settings.targets[k])]
        if dynamic:
            data["host_options"] = delegation.options(settings, project, dynamic)
    return data


@server.tool(annotations=read)
def routes_preview(
    route: config.Slug,
    project: str,
    phase: config.Phase,
    tasks: Tasks,
    base: str = "HEAD",
    competing: bool = False,
    members: Members | None = None,
    node: coordination.Node | None = None,
    choices: delegation.Choices | None = None,
    review_choices: delegation.Choices | None = None,
) -> dict:
    """Check a proposed launch locally without creating a snapshot or contacting models.
    Normally project is a registered absolute Git root. With allow_all, ordinary routes
    also accept unregistered roots, absolute folders or project="" for task text alone.
    For review omit base outside a Git root. Use base=":snapshot" with allow_all to
    review all filtered files in a Git root, including unchanged code.
    For locally authorized v1 pass one node and one task. Choose one member, or omit members
    for the approved review team. Manual review nodes may specify a smaller team.
    For host_paths steps choose narrow, disjoint repository-relative files or directories
    before preview. Set node.writes and task.paths identically. Keep fixed paths unchanged.
    Mandatory review always uses the entire route. Use route coordinator for self/native reservations.
    For ordinary routes choose one or more distinct integration IDs from routes_list in assignment order via members.
    Omit members for the full route. For a second opinion select one reviewer. For independent
    reads select several members and send one review or investigation goal. For alternative
    implementations use competing=true and one task with paths.
    For host_choice, decide the delegation and pass choices by integration ID with model and
    effort from host_options. Include review_choices for required delegated reviewers. Omit
    entries for fixed members. For managed v1 instead use node.models and node.review_models.
    The route limit controls parallelism across runs. Extra workers queue in order.
    For implementation, allowed covers this phase only. Inspect follow_up for required
    reviewers, their budgets and local blockers before spending quota. The host starts
    a separate review after integration for always, or only on explicit request for manual.
    Pass identical arguments and the returned preview_id to routes_start. Never bypass
    blockers or infer remaining quota from a model name. Paths only limit patch acceptance.
    """
    if node:
        if choices or review_choices:
            raise ManagedRefusal("Use node.models and node.review_models for managed choices.")
        try:
            return coordination.submit(project, host, node, route, phase, tasks, base, competing, members)
        except permissions.PlanError as exc:
            raise ManagedRefusal(str(exc)) from exc
    return jobs.preview(route, project, phase, tasks, base, competing, host=host, members=members,
                        choices=choices, review_choices=review_choices)


@server.tool(annotations=read)
def routes_diagnose(integration: config.Slug, project: str) -> dict:
    """Check Antigravity from this MCP process. Local checks only, no account connection."""
    settings = config.load()
    if not settings.host_allowed(project, host):
        raise ToolError("This host has no project grant. Check Projects.")
    return diagnostics.test_connection(integration, project, settings=settings, host=host, source="mcp")


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False))
def routes_retry_preview(run_id: RunID, worker: Worker, task: jobs.Task) -> dict:
    """Resupply the original task, title and paths. Compare inputs locally and display the
    recipient, scope and possible additional cost before requesting explicit approval."""
    require_access(run_id)
    return retry.preview(run_id, worker, task, host=host)


@server.tool(annotations=start)
def routes_retry(run_id: RunID, worker: Worker, task: jobs.Task,
                 preview_id: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")],
                 confirmed: bool = False) -> dict:
    """Only after explicit approval of routes_retry_preview. Reuse its ID after a lost reply.
    Launch one failed worker. Never use routes_start to replay an entire review."""
    require_access(run_id)
    try:
        return retry.confirm(run_id, worker, task, preview_id, host=host, confirmed=confirmed)
    except permissions.PlanError as exc:
        raise ToolError(str(exc)) from exc


@server.tool(annotations=start)
def routes_start(
    route: config.Slug,
    project: str,
    phase: config.Phase,
    tasks: Tasks,
    base: str = "HEAD",
    competing: bool = False,
    preview_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}(?:[.][a-f0-9]{32}){2}$")] | None = None,
    members: Members | None = None,
    node: coordination.Node | None = None,
    choices: delegation.Choices | None = None,
    review_choices: delegation.Choices | None = None,
    request_id: config.Slug | None = None,
) -> dict:
    """Launch a batch in isolated snapshots. Return run id. Use the same project as preview.
    With allow_all, use an absolute code folder or project="" for task text only.
    For v1 supply node and stable request_id. Self/native register only. No automatic retries.
    Repeat members, choices, review_choices and all other routes_preview arguments plus its preview_id.
    The ID is required for Allow all, explicit member selection and restricted projects. Omit members
    for v1 review to keep its approved team, or for the full ordinary route. A focused check cannot
    replace a required full review. With explicit members
    one investigation goal goes to each selected member. Otherwise assign tasks in the selected
    order (default route order), repeating round-robin. Give each task a short
    English title for the local monitor. Omit private details, paths and secrets. Implementation requires
    disjoint relative paths per task. For competing implementations supply one task. For independent
    read-only review supply one goal and a Git base for a Git diff. Omit base outside Git.
    Specialized roles change focus only. All reviewers receive the same review inputs.
    A batch can exceed the route's parallelism. Queued workers are cancellable.
    """
    try:
        if node:
            if choices or review_choices:
                raise permissions.PlanError("Use node.models and node.review_models for managed choices.")
            return coordination.submit(project, host, node, route, phase, tasks, base, competing, members,
                                       start=True, preview_id=preview_id, request_id=request_id)
        if request_id:
            raise permissions.PlanError("A request ID requires a managed node.")
        return jobs.start(route, project, phase, tasks, base, competing, host=host,
                          preview_id=preview_id, members=members, choices=choices, review_choices=review_choices)
    except permissions.PlanError as exc:
        raise ToolError(str(exc)) from exc


@server.tool(annotations=read)
def routes_status(run_id: RunID | None = None, limit: Annotated[int, Field(ge=1, le=50)] = 10) -> dict:
    """Inspect workers, active tools, errors and completion counts.
    Optional worker tokens cover Codex CLI turns or relayed requests. Respect partial counts and
    missing fields. Usage describes context occupancy. Host consumption is unknown.
    """
    if run_id:
        require_access(run_id)
        return public_status(jobs.status(run_id))
    settings = config.load()
    return {"runs": [public_status(r) for r in history.recent(limit, include=lambda r: visible(r, settings))]}


@server.tool(annotations=read)
async def routes_events(
    run_id: RunID,
    after: Offset = 0,
    limit: Annotated[int, Field(ge=1, le=100)] = 25,
    wait_seconds: Annotated[int, Field(ge=0, le=25)] = 0,
    compact: bool = False,
) -> dict:
    """Read progress. With compact=true skip routine tool, usage and token updates. Always advance
    to the returned cursor, including on an empty page. Use wait_seconds=15 for long polling.
    """
    loop = asyncio.get_running_loop()
    until = loop.time() + wait_seconds
    while True:
        require_access(run_id)
        page = jobs.events(run_id, after, limit, compact=compact)
        if page["events"] or loop.time() >= until or jobs.status(run_id)["finished"]:
            return page
        after = page["cursor"]
        await asyncio.sleep(0.4)


@server.tool(annotations=read)
def routes_result(run_id: RunID, worker: Worker, offset: Offset = 0, compact: bool = False) -> dict:
    """Read one untrusted report and the patch path. Never auto-apply.
    Independent reviews unlock together. If review_incomplete is true, report how many
    reviewers succeeded (completed out of count), even when there are no findings.
    For reviews compact=true returns a short summary. Invalid or missing reports have
    unknown finding counts. Pass the returned details arguments here to page through the full report.
    """
    require_access(run_id)
    try:
        result = jobs.result(run_id, worker, offset, compact=compact)
        if "decision" in result:
            result.pop("profile", None)
        return result
    except jobs.ReviewLocked as exc:
        raise ToolError(str(exc)) from exc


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


@server.tool(annotations=read)
def routes_capabilities(project: str, phase: config.Phase, policy: Literal[1] = 1,
                        workflow: config.Slug | None = None) -> dict:
    """List locally approved choices. In commands mode pass workflow for the explicitly
    selected installed command's destinations. Never infer quota or grant access."""
    try:
        return coordination.capabilities(project, host, phase, workflow)
    except permissions.PlanError as exc:
        raise ManagedRefusal(str(exc)) from exc


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False))
def routes_workflow(project: str, workflow: config.Slug | None = None,
                    goal: Annotated[str, Field(min_length=1, max_length=16000)] | None = None,
                    run_id: config.Slug | None = None) -> dict:
    """Inspect reservations and required reviews in the current project.
    Any-project commands accept the current Git root or standalone code folder.
    With no Git baseline, review covers the full filtered snapshot.
    For an explicitly requested installed workflow pass its command ID and goal.
    To continue pass run_id instead of goal. Use the returned workflow_id for all nodes.
    On host_paths steps the host supplies concrete paths per task before preview.
    Stop on mismatches and unknown outcomes. No worker starts here.
    """
    try:
        return coordination.progress(project, host, workflow=workflow, goal=goal, run_id=run_id)
    except permissions.PlanError as exc:
        raise ManagedRefusal(str(exc)) from exc


@server.tool(annotations=start)
def routes_decide(project: str, handle: RunID, generation: Worker, owner: coordination.Owner,
                  action: Literal["ready", "failed", "cancelled", "unknown", "accepted", "rejected"],
                  useful: bool | None = None) -> dict:
    """Report self/native completion. Accept only after evidence checks, integration and tests."""
    try:
        return coordination.transition(project, host, handle, generation, owner, action, useful)
    except permissions.PlanError as exc:
        raise ManagedRefusal(str(exc)) from exc


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False))
def routes_propose_recipe(run_id: RunID, worker: Worker, draft: recipes.Recipe) -> dict:
    """Stage anonymous prose from a verified success. No code, URLs, paths, logs or credentials.
    Only a local user may edit, approve and enable this project recipe.
    """
    require_access(run_id)
    run = history.status(run_id)
    if "managed" not in run:
        raise ToolError("Select a coordinated result.")
    return recipes.propose(run_id, worker, draft)


@server.tool(annotations=read)
def routes_check_plan(project: str, graph: process.Graph, choices: dict[config.Slug, config.Slug],
                      accepted: list[config.Slug]) -> dict:
    """Validate a proposed v1 template and hypothetical readiness locally. Choices map task IDs
    to self, native or a single integration. No approval, reservation, workspace or inference.
    host_paths means the approved host must choose concrete paths before preview.
    Actual start always checks accepted dependencies in the project journal."""
    try:
        return coordination.dry_run(project, host, graph, choices, accepted)
    except permissions.PlanError as exc:
        raise ManagedRefusal(str(exc)) from exc


@server.tool(annotations=read)
def routes_delivery(project: str, workflow: config.Slug, criterion: config.Slug | None = None) -> dict:
    """Read current requirements coverage and next actions. Select one criterion for check details."""
    try:
        return delivery.compact(project, host, workflow, criterion)
    except permissions.PlanError as exc:
        raise ManagedRefusal(str(exc)) from exc
