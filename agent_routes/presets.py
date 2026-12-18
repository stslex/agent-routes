"""Portable route descriptions. Only explicit local bindings can become a Route."""

import json
import os
from collections import Counter

from pydantic import ConfigDict, Field, ValidationError

from . import config, permissions


class Effort(config.Schema):
    implement: config.Level
    investigate: config.Level
    review: config.Level


class Slot(config.Schema):
    # Position is the identity. Several independent reviewers may have the same focus.
    role: config.ReviewRole | None
    effort: Effort


class Preset(config.Schema):
    model_config = ConfigDict(str_strip_whitespace=False)

    version: int = Field(ge=1, le=1)
    id: config.Slug
    roles: list[Slot] = Field(min_length=1)
    review_policy: config.ReviewPolicy
    review_mode: config.ReviewMode
    limit: config.Parallelism
    public_instructions: config.PublicInstructions


def describe(settings, key):
    """Build the wire format by allowlist. Never serialize a local target or route."""
    route = settings.routes[key]
    return Preset(
        version=1,
        id=key,
        roles=[
            Slot(
                role=route.review_roles.get(member),
                effort=Effort(
                    **{
                        phase: route.level(member, settings.targets[member], phase)
                        for phase in Effort.model_fields
                    }
                ),
            )
            for member in route.members
        ],
        review_policy=route.review_policy,
        review_mode=route.review_mode,
        limit=route.limit,
        public_instructions=route.public_instructions,
    )


def clipboard_text(text):
    # Qt's plain text clipboard converts these separators to line breaks or spaces.
    return text.translate({0x2028: r"\u2028", 0x2029: r"\u2029", 0xA0: r"\u00a0"})


def export(settings, key):
    return clipboard_text(describe(settings, key).model_dump_json(indent=2))


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field. Keep one value per field.")
        result[key] = value
    return result


def parse(text, *, available=0):
    # Bound untrusted clipboard input while leaving room for a formatted role
    # per local integration. A valid import binds each integration at most once.
    size = 65536 + 256 * available
    if not isinstance(text, str) or len(text) > size:
        raise ValueError(f"Provide at most {size:,} characters of preset JSON for this catalog.")
    try:
        data = json.loads(text, object_pairs_hook=_unique)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Invalid preset JSON.") from exc
    if (
        not isinstance(data, dict)
        or type(data.get("version")) is not int
        or data["version"] != 1
    ):
        raise ValueError("Unsupported preset version. Expected version 1.")
    try:
        preset = Preset.model_validate(data, strict=True)
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        field = ".".join(map(str, error["loc"]))[:100]
        reason = "Unknown field" if error["type"] == "extra_forbidden" else error["msg"]
        raise ValueError(f"{field} · {reason}") from exc
    return preset


def _plan(settings, text, bindings):
    preset = parse(text, available=len(settings.targets))
    if not isinstance(bindings, list) or not all(isinstance(k, str) for k in bindings):
        raise ValueError("Choose local integrations in role order.")
    if not bindings:
        bindings = [""] * len(preset.roles)
    if len(bindings) != len(preset.roles):
        raise ValueError("Provide one binding per role.")
    key = preset.id
    lines = [
        f"${key} · {preset.review_mode} · review {preset.review_policy} · parallelism {preset.limit}",
        "New route · disabled until enabled locally. Project permissions stay unchanged.",
    ]
    issues = []
    if key in settings.routes:
        old = describe(settings, key)
        changed = [
            name
            for name in Preset.model_fields
            if getattr(old, name) != getattr(preset, name)
        ]
        issues.append("Route ID already exists. Change the ID to keep both routes.")
        lines[1] = "Changed fields · " + (", ".join(changed) or "none")
    elif os.path.lexists(config.HOME / ".agents/skills" / key):
        issues.append("A local skill already uses this ID.")
    counts = Counter(bindings)
    labels = []
    for i, (slot, member) in enumerate(zip(preset.roles, bindings, strict=True), 1):
        role = slot.role or "general"
        labels.append(role)
        effort = slot.effort.model_dump()
        label = f"{i}. {role}"
        lines.append(f"{label} → {member or 'Unbound'}")
        lines.append(" · ".join(f"{p} {value}" for p, value in effort.items()))
        target = settings.targets.get(member)
        if not member:
            issues.append(f"{label} needs a local integration.")
        elif target is None:
            issues.append(f"{label} · unknown integration.")
        elif counts[member] > 1:
            issues.append(f"{label} · choose a different integration for each role.")
        else:
            try:
                target.check_effort(effort)
            except ValueError as exc:
                issues.append(f"{label} · {exc}")
            if issue := permissions.effort_issue(target, effort.values()):
                issues.append(f"{label} · {issue}")
            changes = [
                f"{p} {target.level(p)} → {v}"
                for p, v in effort.items()
                if target.level(p) != v
            ]
            if changes:
                lines.append("Route overrides · " + ", ".join(changes))
    if issues:
        lines.extend(["", *issues])
    lines.extend(["", "Public instructions · for reference only", preset.public_instructions or "—"])
    preview = {"roles": labels, "summary": "\n".join(lines), "ready": not issues}
    return preset, preview


def preview(settings, text, bindings):
    try:
        return _plan(settings, text, bindings)[1]
    except ValueError as exc:
        return {"roles": [], "summary": str(exc), "ready": False}


def apply(settings, text, bindings):
    preset, plan = _plan(settings, text, bindings)
    if not plan["ready"]:
        raise ValueError(
            "Resolve the preset conflicts and bind every role before importing."
        )
    slots = dict(zip(bindings, preset.roles, strict=True))
    route = config.Route(
        name=preset.id,
        members=bindings,
        enabled=False,
        limit=preset.limit,
        review_policy=preset.review_policy,
        review_mode=preset.review_mode,
        review_roles={k: v.role for k, v in slots.items() if v.role},
        member_effort={k: v.effort.model_dump() for k, v in slots.items()},
        public_instructions=preset.public_instructions,
    )
    return config.add_disabled_route(settings, preset.id, route)
