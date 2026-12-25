"""Resolve a worker's identity locally. Only the desktop sees destination labels."""

import hashlib
import json
import os
import sys
from dataclasses import dataclass, field, replace

import yaml

from . import clients, config, discovery, proxy, relay


class PlanError(ValueError):
    """Expected launch refusal whose message is safe for the coordinating host."""


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@dataclass
class Recipient:
    auth: str
    budget: str
    destination: str = ""
    issue: str = ""
    denied: bool = False
    openai_responses: bool = False
    fingerprint: str = ""
    # Only the supervisor uses the credentials, never serialize this object.
    credentials: object = field(default=None, repr=False)
    quota_login: bytes | None = field(default=None, repr=False)
    quota_scope: str = field(default="", repr=False)
    network: str = ""
    proxy_detail: str = field(default="", repr=False)

    @property
    def local_network(self):
        """Only desktop previews and grant dialogs can include the proxy address."""
        return f"{self.network} · {self.proxy_detail}" if self.proxy_detail else self.network

    def message(self, key):
        return f"{key} · {self.issue}"

    @property
    def auth_mode(self):
        # A local OpenCode preview never exports database credentials.
        return self.auth.removesuffix(" (unverified)")


def _codex(target, recipient, prepare):
    path = clients.codex_home() / "auth.json"
    recipient.destination = "OpenAI"
    if not path.is_file() or path.is_symlink():
        recipient.issue = "Codex needs a file-backed login."
        return
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        raw = stream.read()
    auth = json.loads(raw)
    if not target.codex_login and auth.get("OPENAI_API_KEY"):
        if not isinstance(auth["OPENAI_API_KEY"], str) or auth.get("tokens"):
            raise ValueError("Check the active Codex login")
        recipient.auth, recipient.budget = "Codex API key", "OpenAI API"
        if prepare:
            recipient.credentials = raw
        return "api"
    login = relay.chatgpt_login(auth)
    recipient.auth, recipient.budget = "ChatGPT login", "ChatGPT account"
    recipient.quota_scope = digest(["openai", "chatgpt", login.account])
    if prepare:
        recipient.credentials = login if target.codex_login else raw
        recipient.quota_login = raw
    return ["chatgpt", login.account]


def unbound_budget(target):
    """Show the account group for local policy editing without granting an empty ID."""
    recipient = Recipient("Unknown", "Unknown")
    if target.kind == "codex" or target.codex_login:
        try:
            _codex(target, recipient, False)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            pass
    return recipient.budget


def _provider(target, recipient, prepare):
    responses = False
    if target.kind == "hermes":
        recipient.auth = "Hermes profile key"
        profile = discovery.hermes_profile(config.HOME, target.profile)
        if not (profile / "config.yaml").is_file():
            recipient.issue = "Hermes profile configuration is missing."
            return
        endpoint, token, ca, responses = relay.provider_settings(profile, target.model)
        if responses:
            recipient.openai_responses = True
            recipient.auth, recipient.budget = "Hermes OpenAI API key", "OpenAI API"
    else:
        recipient.auth = "Provider API key"
        recipient.budget = (
            "Z.ai coding plan"
            if target.model.startswith("zai-coding-plan/")
            else "Provider API"
        )
        endpoint, token, ca = clients.provider_key(target, preview=not prepare)
    tls, bundle = relay.transport(ca, prepare=prepare)
    # A gateway path may itself contain a secret. Distinguish it locally by digest.
    recipient.destination = endpoint.netloc
    if endpoint.path.strip("/"):
        recipient.destination += " · path " + digest(endpoint.path)[:12]
    if token is None and target.kind != "hermes" and not prepare:
        recipient.auth += " (unverified)"
    elif not token:
        recipient.issue = "Provider key missing in this environment."
    elif prepare:
        recipient.credentials = (
            relay.OpenAIResponses(token, tls) if responses else (endpoint, token, tls)
        )
    identity = [endpoint.geturl(), bundle]
    return [*identity, "openai-api", "responses"] if responses else identity


UNBOUND = "Choose a model in the route or workflow, or let the host choose a model and effort."


def resolve(key, target, *, prepare=False):
    """Fingerprint configuration, never a credential. Do not fetch accounts for previews."""
    if not target.model:
        return Recipient("Unknown", "Unknown", issue=UNBOUND, denied=True)
    kind = target.kind
    recipient = Recipient("Unknown", "Unknown")
    identity = None
    try:
        if target.codex_login or kind == "codex":
            recipient.auth = "Codex file login"
            if target.codex_login and sys.platform != "darwin":
                recipient.issue = "Hermes with Codex login requires macOS."
            else:
                identity = _codex(target, recipient, prepare)
        elif kind == "agy":
            identity = recipient.destination = "Google"
            if target.google_login:
                # The login files alone never identify the active account.
                # Ordinary restricted routes cannot rely on a workflow grant.
                identity = None
                recipient.auth = "Antigravity Google login"
                recipient.budget = "Google account"
                if sys.platform != "darwin":
                    recipient.issue = "The agy Google login option requires macOS."
                else:
                    from . import mac_sandbox

                    try:
                        mac_sandbox.google_paths()
                    except ValueError:
                        recipient.issue = "Check your login keychain and run agy login in Terminal."
            elif sys.platform == "darwin":
                recipient.auth = "Gemini API key"
                recipient.budget = "Gemini API"
                if not os.getenv("GEMINI_API_KEY"):
                    recipient.issue = (
                        "Gemini API mode needs GEMINI_API_KEY in the MCP host. "
                        "Google login in restricted projects requires a verified workflow."
                    )
            else:
                recipient.auth = "Antigravity sign-in (system keyring)"
        else:
            identity = _provider(target, recipient, prepare)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
        yaml.YAMLError,
    ):
        # Provider errors can contain private config fragments and absolute paths.
        recipient.issue = "Check the selected provider, model and login."
    # An editor may know the destination but lack a key supplied only to the MCP host.
    if identity is not None:
        if kind in ("hermes", "opencode", "zai"):
            try:
                address = proxy.resolve(target.proxy, responses=recipient.openai_responses)
            except proxy.ProxyError as exc:
                recipient.issue = str(exc)
                recipient.denied = True
                recipient.credentials = None
                return recipient
            recipient.network = "Local proxy" if address else "Direct"
            if address:
                host, port = address
                label = f"{target.proxy} → " if target.proxy.startswith("@") else ""
                recipient.proxy_detail = label + (f"[{host}]:{port}" if ":" in host else f"{host}:{port}")
            # Before network pins only Responses could use an environment proxy.
            # Its old pins cannot prove even a direct connection. Other legacy
            # integrations always went direct, so their default pins still work.
            if recipient.openai_responses or target.proxy != "default":
                identity = [identity, "network", target.proxy, address]
            if address and recipient.credentials is not None:
                credentials = recipient.credentials
                if isinstance(credentials, (relay.OpenAIResponses, relay.CodexLogin)):
                    recipient.credentials = replace(credentials, proxy=address)
                else:
                    recipient.credentials = relay.ProxiedChat(credentials, address)
        recipient.fingerprint = digest(
            [
                key,
                kind,
                target.model,
                target.profile,
                target.codex_login,
                sys.platform,
                identity,
            ]
        )
    return recipient


def system_login(target):
    return target.kind == "agy" and (
        sys.platform == "linux" and not target.google_login
        or sys.platform == "darwin" and target.google_login
    )


def google_workflow_pin(key, target):
    """Pin only the destination and auth mode. The workflow separately binds the account."""
    return digest(["google-workflow-v1", key, target.kind, target.model, sys.platform])


def workflow_recipient(key, target, **kwargs):
    """Only policy checks and grant editors may use this workflow-only destination."""
    item = resolve(key, target, **kwargs)
    if target.google_login and system_login(target) and target.model:
        item.fingerprint = google_workflow_pin(key, target)
    return item


def label(target, dest):
    parts = [target.name, target.model, dest.auth]
    if target.kind == "hermes" and not target.codex_login:
        parts.append(target.profile)
    if dest.destination:
        parts.append(dest.destination)
    if dest.network:
        parts.append(dest.local_network)
    return " · ".join(parts)


def recipients(settings, project=None):
    """Offer separate grants for each exact model. Never transfer an existing pin."""
    choices = {k: (k, t) for k, t in settings.targets.items() if t.model}
    policy = settings.policies.get(project)
    if project:
        from . import models, process, workflows

        extra = {k: [r["id"] for r in v["choices"]] for k, v in models.catalog(settings).items()}
        # A saved model can be granted before the first approval, even when
        # model discovery is unavailable. Showing an option never grants access.
        graphs = []
        try:
            graphs.extend(entry.graph for entry in workflows.read().items.values())
        except (OSError, ValueError):
            pass  # An unreadable library must not prevent revocation.
        if process.paths(project)[0].is_file():
            try:
                graphs.append(process.load(project))
            except (OSError, ValueError):
                pass
        for graph in graphs:
            for step in graph.nodes:
                for key, model in step.models.items():
                    if key in extra:
                        extra[key].append(model)
        if policy:
            for pin in policy.workers:
                key, _, model = pin.partition("@")
                if key in extra and model:
                    extra[key].append(model)
        for key, values in extra.items():
            target = settings.targets[key]
            for model in dict.fromkeys(values):
                pin = f"{key}@{model}"
                if model != target.model or policy and pin in policy.workers:
                    try:
                        choices[pin] = (key, target.with_model(model))
                    except ValueError:
                        continue
    result = {}
    for pin, (key, target) in choices.items():
        dest = workflow_recipient(key, target)
        result[pin] = {
            "label": label(target, dest) + (" · Verified workflows only" if target.google_login else ""),
            "fingerprint": dest.fingerprint,
            "issue": dest.issue,
        }
    if policy:
        for key in policy.workers.keys() - result.keys():
            result[key] = {"label": key, "fingerprint": "", "issue": "Integration removed."}
    return result


def denial(settings, project, key, recipient=None, *, target=None):
    target = target or settings.targets[key]
    if not target.model:
        return UNBOUND
    if target.codex_login and sys.platform != "darwin":
        return "Hermes with Codex login requires macOS."
    if policy := settings.policy_for(project):
        pin = policy.workers.get(target.grant_id(key))
        if not pin:
            return "Integration disabled in Projects."
        if recipient is None:
            return ""
        if recipient.issue:
            return recipient.issue
        if target.google_login and not recipient.fingerprint:
            return "Cannot verify the Google account for restricted access. Choose a verifiable recipient."
        if recipient.fingerprint != pin:
            if recipient.network:
                return "Recipient changed. Check the provider and connection, then renew access in Projects."
            return "Recipient changed. Review it in Projects."
    else:
        # Direct OpenAI API access shares the existing OpenAI worker grant.
        openai = target.codex_login or (recipient and recipient.openai_responses)
        kind = "codex" if openai else target.kind
        if not settings.allows(project, kind):
            if recipient and recipient.openai_responses:
                return "Enable Codex · OpenAI in Projects to use Hermes with the OpenAI API."
            label = {
                "agy": "Antigravity",
                "codex": "Codex",
                "opencode": "OpenCode",
                "zai": "Z.ai",
            }[kind]
            return f"{label} is disabled in Projects. No data sent."
    return ""


def effort_issue(target, levels, recipient=None):
    """Share known Responses constraints between local preset binding and launch."""
    if (
        target.kind != "hermes" or target.codex_login
        or target.model not in ("gpt-5.2", "gpt-5.2-2025-12-11") or "max" not in levels
    ):
        return ""
    if recipient is None:
        # A preset check needs the provider mode only. Leave credential resolution
        # and login errors to the per-project launch preview.
        profile = discovery.hermes_profile(config.HOME, target.profile)
        try:
            selected = yaml.safe_load((profile / "config.yaml").read_text())["model"]
            responses = relay.uses_openai_responses(selected)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, yaml.YAMLError):
            return ""
    else:
        responses = recipient.openai_responses
    if responses:
        return "Choose an effort up to xhigh for GPT-5.2."
    return ""


def _variant_issue(key, target, level):
    if target.grant_id(key) == key:
        return ""
    from . import models

    row, _, availability = models.evidence(key, target)
    if availability == "absent":
        return f"{target.model} is missing from the refreshed catalog."
    levels = row.get("levels")
    if levels and level != "default" and level not in levels:
        return f"{target.model} supports {', '.join(levels)}. Check the route effort."
    return ""


def assess(settings, project, specs, *, prepare=False, workflow=False):
    """Resolve each integration once per batch, using the same grants for preview and launch."""
    result = {}
    for spec in specs:
        key = spec["integration"]
        if key in result:
            continue
        target = settings.targets[key]
        if blocked := denial(settings, project, key):
            result[key] = Recipient("Unknown", "Unknown", issue=blocked, denied=True)
            continue
        resolver = workflow_recipient if workflow else resolve
        item = resolver(key, target, prepare=prepare)
        if blocked := denial(settings, project, key, item):
            item.issue = blocked
            item.denied = True
        elif not item.issue and (problem := (
            effort_issue(target, [spec["level"]], item) or _variant_issue(key, target, spec["level"])
        )):
            item.issue = problem
        elif not item.issue and not discovery.which(
            "opencode" if target.kind == "zai" else target.kind
        ):
            item.issue = f"{target.kind} client not found."
        result[key] = item
    return result


def require(recipients, *, grants_only=False):
    """Legacy clients can queue before client preflight. The supervisor checks all issues."""
    for key, item in recipients.items():
        if item.denied or (item.issue and not grants_only):
            raise PlanError(item.message(key))
