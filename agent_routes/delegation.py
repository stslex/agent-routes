"""Bind the invoking host's explicit, per-call decisions to local destinations."""

from pydantic import TypeAdapter, ValidationError

from . import config, models, permissions
from .permissions import PlanError

Choices = dict[config.Slug, config.Choice]
_adapter = TypeAdapter(Choices)


def levels(target, row):
    """Intersect adapter constraints with any narrower local model evidence."""
    values = []
    for level in (*models.LEVELS, "default"):
        if row.get("levels") and level != "default" and level not in row["levels"]:
            continue
        try:
            target.check_effort({"implement": level})
        except ValueError:
            continue
        if not permissions.effort_issue(target, [level]):
            values.append(level)
    return values


def options(settings, project, keys, *, workflow=False):
    """Local only. Never accept arbitrary model IDs (which can select a provider)."""
    if not keys:
        return {}
    catalog = models.catalog(settings)
    result = {}
    for key in dict.fromkeys(keys):
        listing = catalog[key]
        available = result[key] = {}
        for row in listing["choices"]:
            if listing.get("cache") == "fresh" and row["source"] not in ("listing", "confirmed"):
                continue
            try:
                target = settings.targets[key].with_model(row["id"])
            except ValueError:
                continue
            # The any-project receipt lists and pins all candidates first.
            # Each runtime lookup still intersects them with the current root.
            if not (workflow and project is None) and permissions.denial(settings, project, key, target=target):
                continue
            if settings.policy_for(project):
                resolver = permissions.workflow_recipient if workflow else permissions.resolve
                recipient = resolver(key, target)
                if permissions.denial(settings, project, key, recipient, target=target):
                    continue
            if allowed := levels(target, row):
                available[target.model] = allowed
    return result


def bind(settings, project, route, phase, members, choices=None, review_choices=None, *, preview=None, live=None):
    """Resolve ordinary runs. Repeated on start, supervisor launch, queue wakeup and retry."""
    selected = settings.routes.get(route)
    if not settings.project_allowed(project):
        raise PlanError("Add this exact repository in Agent Routes → Projects")
    if not selected or not selected.enabled:
        raise PlanError("Route disabled or unknown. Call routes_list.")
    current = selected.members if members is None else members
    if not isinstance(current, list) or not current or not set(current) <= set(selected.members):
        raise PlanError("Choose distinct members of this route from routes_list.")
    follow = selected.members if phase == "implement" and selected.review_policy == "always" else []
    required = {
        label: [key for key in keys if selected.delegates(key, settings.targets[key])]
        for label, keys in (("choices", current), ("review_choices", follow))
    }
    # Restore the original maps for digest comparison, but recheck model availability
    # only for this dispatch. Cancelled siblings and future reviews spend no quota here.
    check = required if live is None else {
        "choices": [k for k in required["choices"] if k in live], "review_choices": []
    }
    available = options(settings, project, check["choices"] + check["review_choices"])
    if preview is not None and available:
        preview["host_options"] = {**required, "models": available}
    decisions = {}
    for label, raw, stage in (("choices", choices, phase), ("review_choices", review_choices, "review")):
        try:
            chosen = _adapter.validate_python(raw or {})
        except ValidationError as exc:
            raise PlanError(f"Provide a model and effort per integration in {label}.") from exc
        expected = check[label]
        provided = chosen.keys() if live is None else (chosen.keys() & live if label == "choices" else set())
        if provided - set(expected):
            raise PlanError(f"Use {label} only for selected host-choice integrations.")
        for key in expected:
            if not available[key] and label == "review_choices" and key not in chosen:
                # An unavailable reviewer is advisory for the current implementation.
                continue
            if not available[key]:
                raise PlanError(f"{key} needs a local model and project access. Refresh models or check Projects.")
            if key not in chosen:
                raise PlanError(f"Choose a model and effort for {key} in {label} from host_options.")
            choice = chosen[key]
            if choice.effort not in available[key].get(choice.model, ()):
                raise PlanError(f"Choose an allowed model and effort for {key} from host_options.")
            target = settings.targets[key].with_model(choice.model)
            row, _, state = models.evidence(key, target)
            if state == "absent" or choice.effort not in levels(target, row):
                raise PlanError(f"Check the refreshed model list and supported effort for {key}.")
        if chosen:
            decisions[stage] = chosen
    scoped = settings.for_route(route, {key: c.model for key, c in decisions.get(phase, {}).items()})
    if not decisions:
        return scoped
    active = selected.model_copy()
    active._choices = decisions
    return scoped.model_copy(update={"routes": {**scoped.routes, route: active}})


def decisions(route):
    return {stage: {key: c.model_dump() for key, c in rows.items()} for stage, rows in route._choices.items()}


def restore(settings, info, live):
    saved = info.get("host_choices", {})
    phase = info["phase"]
    return bind(settings, info["project"], info["route"], phase, info.get("members"),
                saved.get(phase), saved.get("review") if phase == "implement" else None, live=live)
