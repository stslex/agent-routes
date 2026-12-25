"""Private project recipes, deliberately separate from named Hermes profiles."""

import difflib
import re
from typing import Annotated, Literal

from pydantic import Field, field_validator

from . import activity, config, history, ownership, permissions

Text = Annotated[str, Field(min_length=4, max_length=700)]


class Recipe(config.Schema):
    scope: config.Slug
    when: Text
    steps: Text
    verify: Text

    @field_validator("when", "steps", "verify")
    @classmethod
    def prose(cls, value):
        if (
            value != activity.clean(value, 700)
            or not re.fullmatch(r"[\w ,.:–-]+", value)
            or re.search(
                r"\.\.|\w\.\w|\w{26}|\b(key|token|password|secret|bearer|auth|curl|wget|https?|"
                r"eval|sudo|bash|ssh|import|class|fun|return|export)\b|"
                r"^(echo|printf|python[0-9]*|sh|zsh|node|cat|rm|chmod|git|gradlew)\s",
                value,
                re.IGNORECASE,
            )
        ):
            raise ValueError("Use brief plain prose without credentials, code, paths, commands or links.")
        return value

    def text(self):
        value = f"When {self.when}\nSteps · {self.steps}\nVerify · {self.verify}"
        if len(value.encode()) > 3000:
            raise ValueError("Recipe exceeds 3000 bytes.")
        return value

    @property
    def sha(self):
        return permissions.digest(self.model_dump())


class Enable(config.Schema):
    clients: list[Literal["hermes", "agy", "zai", "opencode", "codex"]] = Field(min_length=1)
    phases: list[config.Phase] = Field(min_length=1)


def path(project):
    return config.CONFIG.parent / "recipes-v1" / (permissions.digest(project) + ".json")


def load(project):
    return history.read_json(path(project)) if path(project).exists() else {}


def propose(run_id, worker, recipe):
    run = history.status(run_id)
    if not run["finished"] or run["workers"][worker - 1]["state"] != "done":
        raise ValueError("Select a finished successful worker.")
    project = run["project"]
    recipe.text()
    with ownership.locked(project):
        db = load(project)
        entry = db.setdefault(recipe.scope, {"versions": [], "drafts": {}, "rejected": []})
        if recipe.sha in entry["rejected"] or any(v["hash"] == recipe.sha for v in entry["versions"]):
            return {"status": "duplicate"}
        entry["drafts"].setdefault(
            recipe.sha, {"body": recipe.model_dump(), "run": run_id, "worker": worker}
        )
        config.write_json(path(project), db)
    return {"status": "pending", "hash": recipe.sha}


def inspect(project):
    entries = load(project)
    for entry in entries.values():
        versions = entry["versions"]
        old = (
            Recipe.model_validate(versions[entry["active"] - 1]["body"]).text()
            if entry.get("active")
            else ""
        )
        for draft in entry["drafts"].values():
            new = Recipe.model_validate(draft["body"]).text()
            draft["diff"] = "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm=""))
    return entries


def decide(project, action, scope, *, draft=None, body=None, enable=None, version=None, expected_host=None):
    with ownership.locked(project, expected_host=expected_host):
        db = load(project)
        entry = db[scope]
        versions = entry["versions"]
        if action == "disable":
            entry.pop("active", None)
        elif action == "rollback":
            if type(version) is not int or not 1 <= version <= len(versions):
                raise ValueError("Choose an existing version.")
            entry["active"] = version
        elif action in ("reject", "approve"):
            proposal = entry["drafts"].pop(draft)
            if Recipe.model_validate(proposal["body"]).sha != draft:
                raise ValueError("Draft changed.")
            if action == "reject":
                entry["rejected"].append(draft)
            else:
                recipe = Recipe.model_validate(body)
                if recipe.scope != scope:
                    raise ValueError("Cannot change scope.")
                recipe.text()
                versions.append(
                    {
                        **proposal,
                        "version": len(versions) + 1,
                        "body": recipe.model_dump(),
                        "hash": recipe.sha,
                        "enable": Enable.model_validate(enable).model_dump(),
                    }
                )
                entry["active"] = len(versions)
        else:
            raise ValueError("Choose approve, reject, rollback or disable.")
        config.write_json(path(project), db)
    return {"version": entry.get("active")}


def selected(project, scope, kind, phase):
    entry = load(project).get(scope, {})
    if not entry.get("active"):
        raise ValueError("Project recipe disabled.")
    record = entry["versions"][entry["active"] - 1]
    enabled = Enable.model_validate(record["enable"])
    if kind not in enabled.clients or phase not in enabled.phases:
        raise ValueError("Recipe disabled for this client or phase.")
    recipe = Recipe.model_validate(record["body"])
    if recipe.sha != record["hash"] or recipe.scope != scope or record["version"] != entry["active"]:
        raise ValueError("Recipe changed. Review it again.")
    return {"scope": scope, "version": entry["active"], "hash": recipe.sha}, recipe.text()
