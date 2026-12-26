"""Portable workflow templates and the local, non-executing graph validator."""

from typing import Literal

from pydantic import Field, model_serializer, model_validator

from . import config, history, ownership, permissions, workspace

# A 100-node graph can span 27,000 units in either orientation.
MAX_LAYOUT_COORDINATE = 32768


class Step(config.Schema):
    id: config.Slug
    outcome: str = Field(min_length=3, max_length=200)
    acceptance: str = Field(min_length=3, max_length=500)
    phase: config.Phase
    owners: list[Literal["self", "native", "route"]] = Field(min_length=1)
    alternatives: list[config.Slug] = Field(default_factory=list)
    models: dict[config.Slug, config.ModelID] = Field(default_factory=dict)
    requires: list[config.Slug] = Field(default_factory=list)
    reads: list[str] = Field(default_factory=list)
    writes: list[str] = Field(default_factory=list)
    host_paths: bool = Field(default=False, strict=True)
    effort: Literal["inherit", "fixed", "choose"] = "inherit"
    levels: list[config.Level] = Field(default_factory=list)
    reviews: config.Slug | None = None
    optional: bool = False

    def reviewers(self, route):
        """Only an approved manual review node can narrow the team. Keep route order."""
        if set(route.members) <= set(self.alternatives):
            return route.members
        if route.review_policy == "manual" and set(self.alternatives) <= set(route.members):
            return [key for key in route.members if key in self.alternatives]
        return []

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        row = handler(self)
        if not self.models:
            row.pop("models", None)
        if not self.host_paths:
            row.pop("host_paths", None)  # Keep existing revisions and approvals intact.
        return row


class Graph(config.Schema):
    version: Literal[1]
    id: config.Slug
    nodes: list[Step] = Field(min_length=1, max_length=100)

    def check_scopes(self, assigned):
        """Check the same dependency boundaries before and after the host chooses paths."""
        index = {n.id: n for n in self.nodes}
        if len(index) != len(self.nodes):
            raise ValueError("Choose distinct node IDs.")
        parents = {}

        def visit(key, stack):
            if key not in index:
                raise ValueError(f"Missing dependency · {key} · Restore this node or remove the link.")
            if key in stack:
                raise ValueError(f"Node · {key} · Cycle detected. Remove the link back to this node.")
            if key not in parents:
                deps = index[key].requires
                parents[key] = set(deps).union(*(visit(d, stack | {key}) for d in deps))
            return parents[key]

        for node in self.nodes:
            visit(node.id, set())
        paths = {n.id: assigned.get(n.id, []) if n.host_paths else n.writes for n in self.nodes}
        for a in self.nodes:
            for b in self.nodes:
                if (
                    a.id < b.id
                    and b.id not in parents[a.id]
                    and a.id not in parents[b.id]
                    and ownership.intersects(paths[a.id], paths[b.id])
                ):
                    raise ValueError(f"{a.id} · {b.id} · Parallel writes overlap. Add a dependency.")

    @model_validator(mode="after")
    def valid(self):
        self.check_scopes({})
        for node in self.nodes:
            if len(set(node.requires)) != len(node.requires):
                raise ValueError(f"Node · {node.id} · Remove duplicate links.")
            if len(set(node.alternatives)) != len(node.alternatives) or len(set(node.owners)) != len(
                node.owners
            ):
                raise ValueError(f"Node · {node.id} · Remove duplicate executors or integrations.")
            if not node.models.keys() <= set(node.alternatives):
                raise ValueError(f"Node · {node.id} · Select the integration or remove its model override.")
            if ("route" in node.owners) != bool(node.alternatives):
                raise ValueError(f"Node · {node.id} · Choose at least one integration for Route in Agents.")
            if (
                node.reviews
                and node.reviews not in node.requires
                or (node.phase == "review") != bool(node.reviews)
            ):
                raise ValueError(f"Node · {node.id} · Select the reviewed result in Links and connect it first.")
            if node.host_paths and node.writes:
                raise ValueError(f"Node · {node.id} · Clear fixed paths before letting the host choose.")
            if node.phase == "implement" and not (node.writes or node.host_paths):
                raise ValueError(f"Node · {node.id} · Enter patch paths or let the host choose.")
            if (node.writes or node.host_paths) and (node.phase != "implement" or "native" in node.owners):
                raise ValueError(f"Node · {node.id} · Only implementation nodes write files. Native nodes are read-only.")
            if any(not workspace.safe(p) for p in node.reads + node.writes):
                raise ValueError(f"Node · {node.id} · Choose safe relative paths.")
            if (
                node.effort == "fixed"
                and len(node.levels) != 1
                or (node.effort == "inherit") == bool(node.levels)
            ):
                raise ValueError(
                    f"Node · {node.id} · Specify allowed levels for choose, one level for fixed, none for inherit."
                )
        return self

    @property
    def revision(self):
        return permissions.digest(self.model_dump())

    def reviews_for(self, task, members):
        return [
            step
            for step in self.nodes
            if step.reviews == task
            and not step.optional
            and step.owners == ["route"]
            and set(members) <= set(step.alternatives)
        ]

    def required_review(self, task, members):
        # Reserve one full team. Pick the first eligible check in dependency order,
        # even when the editor created a dependent review earlier.
        candidates = self.reviews_for(task, members)
        by_id = {n.id: n for n in self.nodes}
        checks = {n.id for n in candidates}
        for step in candidates:
            pending, seen = list(step.requires), set()
            while pending:
                dep = pending.pop()
                if dep in checks:
                    break
                if dep not in seen:
                    seen.add(dep)
                    pending.extend(by_id[dep].requires)
            else:
                return step
        raise permissions.PlanError(f"{task} requires a full mandatory review after integration.")

    def check(self, settings, policy):
        if self.id != policy.graph:
            raise permissions.PlanError("Select the approved template.")
        for n in self.nodes:
            if "native" in n.owners and policy.native != "hybrid":
                raise permissions.PlanError(f"Node · {n.id} · Subagents require Hybrid mode in Policy.")
            for key in n.alternatives:
                binding = policy.targets.get(key)
                if not binding or n.phase not in binding.phases:
                    raise permissions.PlanError(f"Node · {n.id} · {key} · {n.phase} · Check the integration and allowed phases in Policy.")
                if binding.mode != n.effort or not set(n.levels) <= set(binding.levels):
                    raise permissions.PlanError(f"Node · {n.id} · {key} · Match the reasoning level to the project policy.")
                routes = [settings.routes[r] for r in policy.routes if key in settings.routes[r].members]
                if (
                    not routes
                    or n.phase == "review"
                    and not any(n.reviewers(route) for route in routes)
                ):
                    raise permissions.PlanError(f"Node · {n.id} · {key} · Choose an approved route. Mandatory review requires the full team.")
                for route in routes:
                    if (
                        n.phase != "implement"
                        or key not in route.members
                        or route.review_policy != "always"
                    ):
                        continue
                    reviews = {step.id for step in self.reviews_for(n.id, route.members)}
                    if not reviews:
                        raise permissions.PlanError(f"Node · {n.id} · Add a mandatory review with the full team after integration.")
                    for child in self.nodes:
                        if (
                            n.id in child.requires
                            and child.id not in reviews
                            and not reviews.intersection(child.requires)
                        ):
                            raise permissions.PlanError(
                                f"Node · {child.id} · This step must depend on the mandatory review of · {n.id}"
                            )

    def match(self, node, phase, workers):
        step = next((s for s in self.nodes if s.id == node.task_id), None)
        if (
            not step
            or node.owner not in step.owners
            or step.phase != phase
            or step.effort == "choose"
            and any(w["computed"] not in step.levels for w in workers)
            or any(w["integration"] not in step.alternatives for w in workers)
            or not step.host_paths and step.writes != node.writes
            or any(
                getattr(step, f) != getattr(node, f)
                for f in ("requires", "reads", "reviews", "outcome", "acceptance")
            )
        ):
            raise permissions.PlanError("Node differs from the approved template.")
        if step.host_paths and (
            not node.writes or any(not workspace.safe(p) or "*" in p or "?" in p for p in node.writes)
        ):
            raise permissions.PlanError("Choose concrete relative patch paths before preview. Do not use wildcards.")

    def dry(self, accepted=(), choices=None):
        rows = []
        choices = choices or {}
        if (set(choices) | set(accepted)) - {n.id for n in self.nodes}:
            raise permissions.PlanError("Unknown fixture node.")
        for n in self.nodes:
            choice = choices.get(n.id)
            if choice and choice not in [*n.alternatives, *(x for x in n.owners if x != "route")]:
                raise permissions.PlanError(f"{n.id} cannot use {choice}.")
            missing = sorted(set(n.requires) - set(accepted))
            if n.id in accepted and missing:
                raise permissions.PlanError(f"{n.id} cannot be accepted before its dependencies.")
            state = (
                "accepted"
                if n.id in accepted
                else "waiting"
                if missing
                else "optional"
                if n.optional and not choice
                else "ready"
            )
            rows.append({"task": n.id, "state": state, "missing": missing, "selection": choice})
            if n.host_paths:
                rows[-1]["host_paths"] = True
        return {"revision": self.revision, "nodes": rows, "simulation": True}

    def portable(self):
        slots = {}
        nodes = []
        for n in self.nodes:
            # No local text, path, recipe, integration or ID is a portable grant.
            nodes.append(
                {
                    "phase": n.phase,
                    "owners": n.owners,
                    "effort": n.effort,
                    "levels": n.levels,
                    "slots": [slots.setdefault(k, len(slots)) for k in n.alternatives],
                    "requires": [self.ids.index(k) for k in n.requires],
                    "reviews": self.ids.index(n.reviews) if n.reviews else None,
                    "optional": n.optional,
                    **({"host_paths": True} if n.host_paths else {}),
                }
            )
        return {"version": 1, "nodes": nodes}

    @property
    def ids(self):
        return [n.id for n in self.nodes]


def paths(project):
    root = config.CONFIG.parent / "templates-v1" / permissions.digest(project)
    return root / "graph.json", root / "layout.json"


def load(project):
    return Graph.model_validate(history.read_json(paths(project)[0]))


def coordinates(ids, layout):
    coords = {k: [int(x), int(y)] for k, (x, y) in layout.items() if k in ids}
    if any(not 0 <= v <= MAX_LAYOUT_COORDINATE for pair in coords.values() for v in pair):
        raise ValueError(f"Keep node coordinates between 0 and {MAX_LAYOUT_COORDINATE}.")
    return coords


def save(project, graph, layout, *, expected_host=None):
    data, positions = paths(project)
    with ownership.locked(project, expected_host=expected_host):
        coords = coordinates(graph.ids, layout)
        config.write_json(data, graph.model_dump())
        config.write_json(positions, coords)


def demo():
    def step(key, outcome, owner, deps=(), writes=(), choices=(), optional=False):
        return Step(
            id=key,
            outcome=outcome,
            owners=[owner],
            requires=list(deps),
            writes=list(writes),
            alternatives=list(choices),
            optional=optional,
            phase="implement" if writes else "investigate",
            acceptance="Report evidence, checks and remaining uncertainty.",
        )

    return Graph(
        version=1,
        id="android",
        nodes=[
            step("contract", "Host defines the public KMP contract", "self"),
            step(
                "implementation",
                "Implement the agreed behavior",
                "route",
                ["contract"],
                ["shared/src/commonMain"],
                ["glm-slot"],
            ),
            step(
                "tests",
                "Test the public contract independently",
                "route",
                ["contract"],
                ["shared/src/commonTest"],
                ["qwen-slot"],
            ),
            step("integrate", "Host checks patches and runs Gradle", "self", ["implementation", "tests"]),
            step("race", "Inspect the remaining race question", "native", ["integrate"], optional=True),
        ],
    )


class PortableStep(config.Schema):
    phase: config.Phase
    owners: list[Literal["self", "native", "route"]]
    effort: Literal["inherit", "fixed", "choose"]
    levels: list[config.Level]
    slots: list[int]
    requires: list[int]
    reviews: int | None
    optional: bool
    host_paths: bool = Field(default=False, strict=True)


class Portable(config.Schema):
    version: Literal[1]
    nodes: list[PortableStep] = Field(min_length=1, max_length=100)


class LocalStep(config.Schema):
    id: config.Slug
    outcome: str
    acceptance: str
    reads: list[str] = Field(default_factory=list)
    writes: list[str] = Field(default_factory=list)


class Rebind(config.Schema):
    template: Portable
    bindings: list[config.Slug]
    local: list[LocalStep]
    id: config.Slug

    def graph(self, settings):
        if len(self.template.nodes) != len(self.local) or set(self.bindings) - settings.targets.keys():
            raise ValueError("Provide one local result per node and a saved integration for each slot.")
        result = []
        for n, local in zip(self.template.nodes, self.local, strict=True):
            if (
                any(i < 0 or i >= len(self.local) for i in n.requires)
                or n.reviews is not None
                and n.reviews not in n.requires
                or any(i < 0 or i >= len(self.bindings) for i in n.slots)
            ):
                raise ValueError("Unknown slot or dependency. Bind every position locally.")
            result.append(
                Step(
                    **local.model_dump(),
                    phase=n.phase,
                    owners=n.owners,
                    alternatives=[self.bindings[i] for i in n.slots],
                    requires=[self.local[i].id for i in n.requires],
                    reviews=self.local[n.reviews].id if n.reviews is not None else None,
                    effort=n.effort,
                    levels=n.levels,
                    optional=n.optional,
                    host_paths=n.host_paths,
                )
            )
        return Graph(version=1, id=self.id, nodes=result)
