"""Local workflow library. Only an approved graph is visible to an MCP host."""

import hashlib
import re
import uuid
from contextlib import ExitStack
from typing import Literal

from pydantic import Field, model_validator

from . import config, history, ownership, process
from .permissions import PlanError, digest


class DraftStep(process.Step):
    outcome: str = Field(default="", max_length=200)
    acceptance: str = Field(default="", max_length=500)
    owners: list[Literal["self", "native", "route"]] = Field(default_factory=list)


class Draft(config.Schema):
    version: Literal[1]
    id: config.Slug
    nodes: list[DraftStep] = Field(max_length=100)

    @model_validator(mode="after")
    def unique(self):
        if len({n.id for n in self.nodes}) != len(self.nodes):
            raise ValueError("Choose distinct node IDs.")
        return self


class Entry(config.Schema):
    # A recreated command never inherits consent from its previous occupant.
    key: str = Field(default_factory=lambda: uuid.uuid4().hex)
    name: config.Name
    graph: Draft
    layout: dict[str, tuple[int, int]]
    skill: str | None = None

    @property
    def version(self):
        return digest(self.model_dump(exclude={"skill"}))

    def ready(self):
        try:
            return process.Graph.model_validate(self.graph.model_dump())
        except ValueError:
            return None

    def summary(self):
        installed = bool(self.skill and _managed(self))
        return {
            "id": self.graph.id,
            "key": self.key,
            "name": self.name,
            "version": self.version,
            "count": len(self.graph.nodes),
            "draft": self.ready() is None,
            "installed": installed,
            "needsUpdate": installed and self.skill != hashlib.sha256(_command_bytes(self.graph)).hexdigest(),
        }

    def document(self):
        return {
            **self.summary(),
            "graph": self.graph.model_dump(),
            "layout": self.model_dump(mode="json")["layout"],
        }


class Library(config.Schema):
    version: Literal[1] = 1
    items: dict[config.Slug, Entry] = Field(default_factory=dict)
    imported: dict[str, str] = Field(default_factory=dict)

    def lookup(self, slug):
        entry = self.items.get(slug)
        if not entry or entry.graph.id != slug:
            raise PlanError("Workflow not found. Reopen the library.")
        return entry

    def available(self, base):
        name = base
        i = 1
        while name in self.items:
            i += 1
            suffix = f"-{i}"
            name = base[: 40 - len(suffix)] + suffix
        return name

    def migrate(self):
        """Copy each legacy save once, even for removed roots. Never modify it."""
        folder = config.CONFIG.parent / "templates-v1"
        warnings = 0
        if not folder.is_dir() or folder.is_symlink():
            return warnings
        for parent in sorted(folder.iterdir()):
            if (
                not re.fullmatch(r"[a-f0-9]{64}", parent.name)
                or parent.is_symlink()
                or not parent.is_dir()
            ):
                continue
            path, positions = parent / "graph.json", parent / "layout.json"
            try:
                # A legacy save replaces graph and layout under the same lock.
                with ownership.locked_digest(parent.name):
                    if not path.is_file() or path.is_symlink():
                        continue
                    raw = history.read_json(path)
                    layout = None
                    if not positions.is_symlink():
                        try:
                            layout = (
                                history.read_json(positions)
                                if positions.exists()
                                else {}
                            )
                        except (OSError, ValueError):
                            pass
                stamp = digest([raw, layout])
                if self.imported.get(parent.name) == stamp:
                    continue
                graph = process.Graph.model_validate(raw)
                slug = self.available(graph.id)
                graph.id = slug
                try:
                    coords = process.coordinates(graph.ids, layout)
                except (TypeError, ValueError, AttributeError, OverflowError):
                    warnings += 1
                    coords = {}
                item = Entry(name=slug, graph=graph.model_dump(), layout=coords)
            except (OSError, ValueError, TypeError):
                warnings += 1
                continue
            self.items[slug] = item
            self.imported[parent.name] = stamp
        return warnings


def _path():
    return config.CONFIG.parent / "workflows-v1.json"


def read():
    path = _path()
    return (
        Library.model_validate_json(path.read_bytes()) if path.exists() else Library()
    )


def resolve(slug, key):
    """Never use a legacy graph as fallback for a missing or invalid library entry."""
    entry = read().lookup(slug)
    if entry.key != key or not (graph := entry.ready()):
        raise PlanError(
            "Workflow changed or incomplete. Save it and review project access again."
        )
    return graph


def installed(slug):
    """Only expose complete, explicitly installed library entries to command policies."""
    entry = read().lookup(slug)
    graph = entry.ready()
    if not graph or not entry.skill or not _managed(entry):
        raise PlanError("Open Workflows, finish this workflow and install its command again.")
    return entry.key, graph


def _files(slug):
    folder = config.HOME / ".agents/skills" / ("workflow-" + slug)
    return folder / "SKILL.md", folder / "agents/openai.yaml"


def _state(entry):
    """Match exact bytes. Missing generated files can be repaired, foreign files never can."""
    text, policy = _files(entry.graph.id)

    def state(path, matches):
        try:
            if (
                text.parent.is_symlink()
                or path.parent.is_symlink()
                or path.is_symlink()
            ):
                return "foreign"
            if not path.exists():
                return "missing"
            if (
                entry.skill
                and path.is_file()
                and path.stat().st_size <= 65536
                and matches(path.read_bytes())
            ):
                return "owned"
        except OSError:
            pass
        return "foreign"

    return (
        state(text, lambda raw: hashlib.sha256(raw).hexdigest() == entry.skill),
        state(policy, lambda raw: raw == config._POLICY),
    )


def _managed(entry):
    # Keep Git-only commands with run IDs working until their owner updates
    # the instructions. Older commands without run IDs still need reinstallation.
    return (
        any(entry.skill == hashlib.sha256(_command_bytes(entry.graph, legacy=old)).hexdigest()
            for old in (False, True))
        and _state(entry) == ("owned", "owned")
    )


def _command_bytes(graph, *, legacy=False):
    from .coordinator import FIXED_PATHS_SKILL, SKILL

    slug = graph.id
    skill = SKILL if any(n.host_paths for n in graph.nodes) else FIXED_PATHS_SKILL
    if legacy:
        root = "Git\nroot"
        project = "current Git root"
        guidance = ""
    else:
        root = "Git root or standalone code folder"
        project = "absolute current project root"
        guidance = f"""Pass workflow="{slug}" to routes_capabilities for this command's choices. Without a Git
baseline, review covers the full filtered snapshot. Check scope first.
"""
    # Only the validated ASCII slug enters the skill. No graph, prompt, root or grants.
    command = f"""---
name: workflow-{slug}
description: Run the saved {slug} workflow on explicit request in an approved project.
---

Use only when the user explicitly selects $workflow-{slug}. Use the current task's {root}. Never pick another project or change permissions. For a new task call
routes_workflow(project=<{project}>, workflow="{slug}", goal=<user task>).
{guidance}To resume, pass run_id=<previous workflow_id> instead of goal. Stop on any error.
Use only the returned template and the returned workflow_id for each node. Inspect
existing attempts before continuing. Reuse this ID throughout the task, including
review and delivery. A manual policy may require local approval of a new run ID.

""" + skill.split("---\n", 2)[2].lstrip()
    return command.encode()


def _install(entry, undo):
    if not entry.ready():
        raise ValueError("Complete the draft before installing the command.")
    text, policy = _files(entry.graph.id)
    state = _state(entry)
    if "foreign" in state or (
        "owned" not in state and text.parent.exists() and any(text.parent.iterdir())
    ):
        raise ValueError("Move the edited or unrelated skill aside first.")
    command = _command_bytes(entry.graph)
    for folder in (text.parent, policy.parent):
        if not folder.exists():
            undo.callback(config._remove_empty, folder)
    config._update_file(undo, text, command)
    config._update_file(undo, policy, config._POLICY)
    entry.skill = hashlib.sha256(command).hexdigest()


def _remove(entry, undo):
    if not entry.skill:
        return
    from . import command_access

    approval = command_access.path(entry.graph.id)
    if approval.exists():
        config._update_file(undo, approval, None)
    text, policy = _files(entry.graph.id)
    skill_state, policy_state = _state(entry)
    if skill_state == "owned":
        config._update_file(undo, text, None)
    if policy_state == "owned" and skill_state != "foreign":
        config._update_file(undo, policy, None)


def _slug(name):
    letters = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"
    latin = (
        "a b v g d e yo zh z i y k l m n o p r s t u f kh ts ch sh shch - y - e yu ya"
    )
    ascii_name = name.lower().translate(
        str.maketrans(dict(zip(letters, latin.split(), strict=True)))
    )
    value = re.sub("[^a-z0-9]+", "-", ascii_name).strip("-")
    if not value:
        return "workflow"
    return (value if value[0].isalpha() else "w-" + value)[:40].rstrip("-")


def _save(lib, data, old, undo):
    raw = dict(data["graph"])
    if not raw.get("id"):
        base = _slug(data["name"])
        raw["id"] = base if old and base == old.graph.id else lib.available(base)
    slug = raw["id"] = raw["id"].strip()
    if not re.fullmatch(config.SLUG, slug):
        raise ValueError(
            "Use 1–40 lowercase ASCII letters, digits or hyphens, starting with a letter."
        )
    if len(data["name"].strip()) > 65:
        raise ValueError("Use a name of up to 65 characters.")
    graph = Draft.model_validate(raw)
    for step in graph.nodes:
        # Older editors could leave an invalid level behind a hidden control.
        if "route" not in step.owners:
            step.effort, step.levels = "inherit", []
    if slug in lib.items and old is not lib.items[slug]:
        raise ValueError(
            "Command already exists. Open the saved workflow or choose another command."
        )
    item = Entry(
        name=data["name"].strip() or slug,
        graph=graph,
        layout=process.coordinates([n.id for n in graph.nodes], data.get("layout", {})),
    )
    if old:
        del lib.items[old.graph.id]
        if old.graph.id == slug:
            item.key = old.key
            if item.graph == old.graph:
                item.skill = old.skill
        if not item.skill:
            _remove(old, undo)
    lib.items[slug] = item
    return item.document()


def editor(action, data):
    with config._catalog_lock(), ExitStack() as undo:
        lib = read()
        if action == "library-list":
            before = lib.imported.copy()
            warnings = lib.migrate()
            if before != lib.imported:
                config.write_json(_path(), lib.model_dump())
            items = sorted(
                lib.items.values(),
                key=lambda item: (item.name.casefold(), item.graph.id),
            )
            return {"items": [item.summary() for item in items], "warnings": warnings}
        if action == "library-load":
            return lib.lookup(data["id"]).document()
        old = None
        if action != "library-save" or "id" in data or "version" in data:
            old = lib.lookup(data.get("id"))
            if old.version != data.get("version"):
                raise ValueError(
                    "Workflow changed elsewhere. Reopen it before making changes."
                )
        result = {}
        if action == "library-save":
            result = _save(lib, data, old, undo)
        elif action == "library-delete":
            _remove(old, undo)
            del lib.items[old.graph.id]
        elif action == "library-install":
            _install(old, undo)
        else:
            raise ValueError("Unknown workflow library action.")
        config.write_json(_path(), lib.model_dump())
        undo.pop_all()
        if (
            old
            and old.skill
            and old.skill != getattr(lib.items.get(old.graph.id), "skill", None)
        ):
            folder = _files(old.graph.id)[0].parent
            if not folder.is_symlink():
                config._remove_empty(folder / "agents")
                config._remove_empty(folder)
        return result
