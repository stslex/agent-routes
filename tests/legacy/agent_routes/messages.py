"""Short desktop diagnostics shared by both clients. Never include validation inputs."""

import re

from pydantic import ValidationError

# The engine already redacts provider errors. Only return static UI strings here.
_WORKER_ERRORS = (
    (
        ["unsupported_country_region_territory", "region availability"],
        "Provider unavailable in this region",
        "Check where the provider is available. Choose an available integration before trying again.",
        "integrations",
    ),
    (
        ["antigravity account changed", "cannot verify the antigravity account"],
        "Could not verify the Antigravity account",
        "Check sign-in and verify the account again in workflow policy before approval.",
        "integrations",
    ),
    (
        [
            "http 401",
            "invalid_api_key",
            "unauthorized",
            "sign in",
            "authentication",
            "login keychain",
            "api key",
            "api_key",
            "agy login",
            "opencode auth",
        ],
        "Could not sign in",
        "Check the login or API key for this integration and test the connection.",
        "integrations",
    ),
    (
        [
            "http 403",
            "forbidden",
            "insufficient_permissions",
            "model_not_found",
            "model is not in this hermes profile",
            "did not confirm the requested model",
        ],
        "Model or API access denied",
        "Check the model ID and the permissions of the selected account.",
        "integrations",
    ),
    (
        [
            "http 429",
            "rate limit",
            "rate_limit",
            "insufficient_quota",
            "limit_exceeded",
            "credit_balance",
            "spend_limit",
            "api quota",
            "slow_down",
        ],
        "Rate limit or quota reached",
        "Check the provider’s usage limits and balance before retrying.",
        "integrations",
    ),
    (
        ["timed out", "timeout"],
        "Worker timed out",
        "Check the connection and the worker timeout. Check for a partial result before retrying.",
        "settings",
    ),
    (
        [
            "proxy",
            "tls certificate",
            "dns lookup",
            "connection refused",
            "connection failed",
            "unreachable",
            "stream interrupted",
        ],
        "Connection failed",
        "Check the network and proxy settings, then test the connection.",
        "integrations",
    ),
    (
        ["http 5", "upstream failure"],
        "Provider service error",
        "Check the provider status and try again later.",
        "",
    ),
    (
        ["http 400", "context_length_exceeded", "max_tokens", "reasoning.effort"],
        "Request rejected",
        "Check the model, reasoning level and size of the task.",
        "integrations",
    ),
    (
        [
            "plan changed",
            "recipient changed",
            "changed while queued",
            "access or source changed",
            "enclosing repository changed",
            "disabled in projects",
            "no access to the project",
        ],
        "Project access or plan changed",
        "Check project access and run the preview again.",
        "projects",
    ),
    (
        [
            "git ",
            "repository root",
            "review base",
            "snapshot",
            "worker copy differs",
            "existing absolute folder",
        ],
        "Could not prepare the code snapshot",
        "Check the folder, Git root and review base. Preview again after correcting them.",
        "projects",
    ),
    (
        ["outside assigned paths", "outside allowed paths", "prohibited path", "oversized file"],
        "Patch could not be collected",
        "Check the assigned paths and file sizes in the task.",
        "",
    ),
    (
        ["no longer available", "report unavailable", "skill draft unavailable"],
        "Run data unavailable",
        "Refresh Activity to reload this run.",
        "refresh",
    ),
    (
        [],
        "Worker error",
        "Check the diagnostic below and the settings of the affected integration.",
        "integrations",
    ),
)


def worker(error, state=None):
    if not error:
        if state not in ("failed", "interrupted"):
            return None
        return {
            "title": "Worker stopped without a final status" if state == "interrupted" else "Worker returned no diagnostic",
            "action": "Check the last events and any partial result before retrying. The provider may still have processed the task.",
            "destination": "",
        }
    text = error.casefold()
    for terms, title, action, destination in _WORKER_ERRORS:
        if not terms or any(term in text for term in terms):
            return {"title": title, "action": action, "destination": destination}


_ACTIONS = {
    "draft": "To finish this workflow",
    "structure": "Could not check the workflow",
    "check": "Could not check the project plan",
    "review-policy": "Could not review project access",
    "verify-account": "Could not verify the Antigravity account",
    "confirm-policy": "Could not approve project access",
    "library-install": "Could not install the command",
    "library-load": "Could not open the workflow",
    "library-save": "Could not save the workflow",
    "library-delete": "Could not delete the workflow",
    "overview": "Could not load project access",
    "delivery-panel": "Could not check delivery",
    "transfer": "Could not import the workflow",
    "export": "Could not export the workflow",
}

_FIELDS = {
    "outcome": "Enter the expected result in 3–200 characters.",
    "acceptance": "Enter the acceptance criteria in 3–500 characters.",
    "owners": "Choose at least one executor in Agents.",
    "nodes": "Add at least one node, up to 100.",
    "id": "Use 1–40 lowercase ASCII letters, digits or hyphens, starting with a letter.",
    "host": "Choose one coordinating host.",
    "workflow": "Enter the run ID using lowercase letters, digits or hyphens.",
    "parallel": "Set a positive number of simultaneous workers.",
    "calls": "Set a positive call limit per workflow.",
}


def _validation(issue, graph):
    loc = list(issue["loc"])
    label = []
    if "nodes" in loc:
        index = loc.index("nodes") + 1
        if index < len(loc) and isinstance(loc[index], int):
            i = loc[index]
            nodes = graph.get("nodes", [])
            node = nodes[i] if isinstance(nodes, list) and i < len(nodes) else None
            name = node.get("id") if isinstance(node, dict) else None
            label = [
                "Node",
                name
                if isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,39}", name)
                else f"#{i + 1}",
            ]
            loc = loc[index + 1 :]
    if loc:
        field = str(loc[-1])
        if field in _FIELDS:
            return " · ".join([*label, _FIELDS[field]])
        label.append(".".join(map(str, loc)))
    return " · ".join([*label, issue["msg"].removeprefix("Value error, ")])


def workflow(operation, data, exc):
    """Render a heading and concrete fields as translatable plain text."""
    title = _ACTIONS.get(operation, "Workflow operation failed")
    if isinstance(exc, ValidationError):
        graph = data.get("graph") if isinstance(data, dict) else None
        issues = exc.errors(include_url=False, include_context=False, include_input=False)
        lines = [_validation(item, graph if isinstance(graph, dict) else {}) for item in issues[:8]]
        if len(issues) > 8:
            lines.append("Fix these fields and check again to see the remaining issues.")
    elif isinstance(exc, OSError):
        lines = ["Check the folder permissions and available disk space.", str(exc)]
    else:
        lines = [str(exc)]
    return "\n".join([title, *lines])[:2000]
