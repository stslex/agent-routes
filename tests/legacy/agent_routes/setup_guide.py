"""Local, reviewable setup prompts for the desktop clients. No provider calls."""

import sys
from dataclasses import dataclass

from . import config, hosts


@dataclass(frozen=True)
class Scenario:
    title: str
    detail: str
    en: str
    ru: str


SCENARIOS = {
    "setup": Scenario(
        "Set up Agent Routes",
        "Choose a host, check access and try a first request.",
        """Help me get Agent Routes working for one real task. Ask about my project, available accounts and budget. Explain the host, worker integrations, routes and optional workflows using my task.
1. Check the installation, MCP registration and visible tools. If a terminal is available, use agent-routes hosts and then {doctor}. Substitute any variables locally using the chosen host ID and the confirmed saved Git root. Detailed grant checks in doctor apply only to Antigravity integrations. Verify host and worker access in Projects and the route preview. Separate dependency, login, model and access problems.
2. Walk me through the smallest useful setup in MCP Hosts → Integrations → Routes → Projects. Recommend a host model and worker models from the choices actually available. Check the exact Git root and who may see the code. Explain when a direct answer is enough.
3. Show how to verify the setup with routes_list and a routes_preview for a route I choose. Explain what data would leave the machine, which budget would be used and how to interpret a blocked preview.""",
        """Помоги настроить Agent Routes для одной реальной задачи. Уточни проект, доступные аккаунты и бюджет. На моём примере объясни роли ведущего агента, интеграций, маршрутов и сценариев.
1. Проверь установку, регистрацию MCP и доступность инструментов. Если доступен терминал, используй agent-routes hosts, затем {doctor}. Значения переменных подставь локально по ID выбранного хоста и согласованному корню Git из настроек. Подробная проверка прав в doctor доступна только для интеграций Antigravity. Сверь права хоста и исполнителей в разделе «Проекты» и при предпросмотре маршрута. Раздели проблемы установки, входа в аккаунт, выбора модели и прав.
2. Проведи меня по минимальной настройке через разделы «Хосты MCP» → «Интеграции» → «Маршруты» → «Проекты». Подбери доступные модели для ведущего и исполнителей. Сверь корень Git и получателей кода. Объясни, когда ведущий справится сам.
3. Покажи проверку через routes_list и предварительный просмотр routes_preview для выбранного мной маршрута. Объясни, какие данные уйдут с машины, кто оплачивает вызов и что делать при отказе.""",
    ),
    "routes": Scenario(
        "Add routes and integrations",
        "Pick models, divide tasks and plan a budget.",
        """Help me add integrations and design routes for my tasks. Ask what I do most often, which providers I may use and what I value in speed, cost and quality.
1. Inspect routes_list for the agreed project if available. Check which existing integrations can be reused, which models are actually available to each login and where permissions or defaults are missing. Identify redundant routes.
2. Propose a small table of route IDs, members, model IDs or host choice, effort by phase, concurrency, review policy and budget source. Explain the tradeoffs, including extra review calls and shared quotas. Keep work and personal accounts separate.
3. Guide me through Integrations → Routes → Projects, including the minimum grants. Show a routes_preview for my chosen route and explain its blockers. Give example $route-id requests for an investigation and an independent review.""",
        """Помоги добавить интеграции и собрать маршруты под мои задачи. Уточни частые задачи, разрешённых провайдеров, приоритеты по скорости, цене и качеству.
1. Если доступен routes_list, проверь согласованный проект. Какие интеграции можно использовать повторно, какие модели действительно доступны каждому аккаунту, где не хватает прав или настроек? Найди дублирующие маршруты.
2. Предложи компактную таблицу с ID маршрута, участниками, ID моделей или выбором ведущего, усилием по этапам, параллелизмом, правилами ревью и источником оплаты. Объясни плюсы и минусы, дополнительные вызовы ревью и общие квоты. Раздели рабочие и личные аккаунты.
3. Проведи по разделам «Интеграции» → «Маршруты» → «Проекты» с минимальными правами. Покажи routes_preview для выбранного мной маршрута и объясни причины отказов. Дай примеры запросов с $route-id для исследования и независимого ревью.""",
    ),
    "workflow": Scenario(
        "Check a workflow",
        "Find blocked steps, missing permissions and review gaps.",
        """Help me validate an Agent Routes workflow without starting it. Ask about my project and expected result. Guide me through Routes → Workflows. If I have a workflow, inspect it locally or ask for a sanitized graph. Otherwise, help me draft one with steps, owners, dependencies and outputs. Explain when a single route is enough.
1. Check structure first, then project access. Verify dependencies, cycles, owners, model choices, overlapping writes, required reviews, acceptance criteria and call limits. For each issue identify the step, consequence and smallest fix.
2. Run Check plan → Check structure. Select the saved root under Policy → Project access. Return to Check plan → Check project plan to verify permissions and worker availability. With approved coordination, check routes_capabilities for the phase and use routes_check_plan with the graph, choices and hypothetical accepted steps. Explain pauses, host mismatches and stale reservations.
3. Show the first ready steps, a blocked example and how to recheck after fixes. If the command is installed and recognized, give a sample $workflow-<id> request. If the host cannot load the installed command, show a routes_workflow MCP example with project, workflow and goal. Explain using run_id instead of goal to resume. Do not call routes_workflow, create a run or change consent during validation.""",
        """Помоги проверить сценарий Agent Routes без запуска. Уточни проект и ожидаемый результат. Проведи меня по разделу «Маршруты» → «Сценарии». Если сценарий уже есть, изучи его локально или попроси обезличенный граф. Если нет, помоги составить черновик с этапами, исполнителями, зависимостями и результатами. Объясни, когда хватит одного маршрута.
1. Сначала проверь структуру, затем права проекта. Проверь зависимости, циклы, исполнителей, выбор моделей, пересечения записей, обязательное ревью, критерии приёмки и лимит вызовов. Для каждой проблемы укажи шаг, последствие и минимальное исправление.
2. Открой «Проверка плана» → «Проверить структуру». Выбери сохранённый корень в разделе «Правила» → «Права проекта». Вернись в «Проверка плана» → «Проверить план проекта» для проверки прав и доступности исполнителей. При одобренной координации проверь routes_capabilities для нужной фазы и по возможности routes_check_plan с графом, выбором исполнителей и условно принятыми шагами. Проверь паузу, несовпадение хоста и старые резервирования.
3. Покажи первые доступные шаги, пример блокировки и повторную проверку после исправлений. Если команда установлена и хост её распознаёт, дай пример запроса $workflow-<id>. Если хост не загружает установленную команду, покажи пример вызова routes_workflow через MCP с project, workflow и goal. Объясни, как продолжить запуск с помощью run_id вместо goal. Не вызывай routes_workflow, не создавай запуск и не меняй разрешения во время проверки.""",
    ),
    "mcp": Scenario(
        "Connect MCP hosts",
        "See which clients are connected and which tools to add.",
        """Help me connect Agent Routes to the right AI clients and select useful MCP servers.
1. Compare agent-routes hosts with the tools visible in the current chat. For Codex, Antigravity, OpenCode 2 and ZCode distinguish detection, registration, disabled or managed entries, conflicts and verified live access. Check the host flag and project grant separately.
2. Show how to connect only the clients I select using MCP Hosts → Install MCP, reopen the chat and check routes_list. Preserve custom entries. Explain how to fix each conflict safely.
3. Ask for my allowed MCP list if it is unavailable. Match tools to my tasks and show which are connected, worth adding, redundant or risky. For each useful server give the client, purpose, minimum permissions, data it sees, connection steps and a read-only check. Distinguish the host's servers from isolated workers. Never invent servers or assume access.""",
        """Помоги подключить Agent Routes к подходящим ИИ-клиентам и подобрать полезные MCP-серверы.
1. Сопоставь agent-routes hosts с инструментами текущего чата. Для Codex, Antigravity, OpenCode 2 и ZCode различай обнаружение клиента, регистрацию, отключённые и управляемые записи, конфликты и подтверждённую связь. Отдельно проверь флаг хоста и доступ к проекту.
2. Покажи, как подключить только выбранные мной клиенты через «Хосты MCP» → «Установить MCP», открыть новый чат и проверить routes_list. Сохрани пользовательские записи. Для каждого конфликта объясни безопасный способ исправления.
3. Если список разрешённых MCP недоступен, попроси его у меня. Сопоставь инструменты с моими задачами. Что уже подключено, что добавить, что дублируется или создаёт риск? Для каждого полезного сервера укажи клиент, назначение, минимальные права, видимые данные, шаги подключения и проверку без записи. Различай серверы ведущего и изолированных исполнителей. Не выдумывай серверы и права.""",
    ),
}

# Only fixed labels and aggregate counts may enter a prompt. Host messages,
# project paths, integration IDs and even workflow names can contain private text.
HOST_STATES = {
    "installed": ("MCP installed", "MCP установлен"),
    "available": ("MCP not installed", "MCP не установлен"),
    "missing": ("not detected", "не обнаружен"),
    "conflict": ("check configuration", "проверить настройки"),
    "disabled": ("disabled", "отключён"),
    "managed": ("managed or read-only", "управляется извне или только для чтения"),
    "unknown": ("unknown", "неизвестно"),
}


def _hosts():
    try:
        states = {row["id"]: row["state"] for row in hosts.detect(hosts.launcher())}
    except (OSError, ValueError, RecursionError):
        states = {}
    rows = []
    for spec in hosts.SPECS:
        state = states.get(spec.id)
        rows.append({"id": spec.id, "name": spec.name, "state": state if state in HOST_STATES else "unknown"})
    return rows


def options():
    try:
        settings = config.load()
    except (OSError, ValueError, RecursionError):
        settings = None
    return {
        "scenarios": [
            {"id": key, "title": item.title, "detail": item.detail} for key, item in SCENARIOS.items()
        ],
        "hosts": _hosts(),
        "projects": sorted(settings.projects) if settings else [],
        "summaryAvailable": settings is not None,
    }


def _project_status(settings, project, host, ru):
    from . import coordination

    saved = settings.saved_grants()
    if host:
        allowed = saved.host_allowed(project, host)
        grant = ("есть" if allowed else "нет") if ru else ("yes" if allowed else "no")
        yield f"Сохранённое право выбранного хоста на проект — {grant}." if ru else f"Saved project grant for the chosen host — {grant}."
    try:
        raw, policy = coordination.read_policy(project)
    except FileNotFoundError:
        yield "Координация выключена." if ru else "Coordination is off."
    except (ValueError, OSError):
        yield "Не удалось прочитать правила координации." if ru else "Could not read the coordination policy."
    else:
        yield f"Сохранённый режим координации — {policy.mode}." if ru else f"Saved coordination mode — {policy.mode}."
        if raw["paused"]:
            yield "Координация на паузе." if ru else "Coordination is paused."
        if host and policy.host != host:
            yield "В правилах указан другой хост." if ru else "The policy specifies a different host."


def _summary(scenario, project, host, ru):
    settings = config.load()
    if project and project not in settings.projects:
        raise ValueError("Project list changed. Reopen the setup assistant.")
    yield ("Локальная сводка. Связь и права ещё нужно проверить." if ru else
           "Local summary. Connections and permissions still need verification.")
    yield " · ".join(f"{h['name']} — {HOST_STATES[h['state']][ru]}" for h in _hosts())
    if not config.CONFIG.exists():
        yield "Открыты стартовые примеры." if ru else "Using starter examples."
    targets = len(settings.targets)
    models = sum(bool(t.model) for t in settings.targets.values())
    enabled = sum(r.enabled for r in settings.routes.values())
    routes = len(settings.routes)
    projects = len(settings.projects)
    if ru:
        yield f"Интеграций — {targets}, с моделью по умолчанию — {models}. Включено маршрутов — {enabled}/{routes}. Проектов — {projects}."
    else:
        yield f"Integrations — {targets}, with a default model — {models}. Enabled routes — {enabled}/{routes}. Projects — {projects}."
    if settings.allow_all:
        yield "Для обычных маршрутов включён полный доступ." if ru else "Allow all is on for ordinary routes."
    if project:
        yield from _project_status(settings, project, host, ru)
    if scenario == "workflow":
        from . import workflows

        try:
            rows = [item.summary() for item in workflows.read().items.values()]
        except (ValueError, OSError, RecursionError):
            yield "Библиотека сценариев недоступна." if ru else "Workflow library unavailable."
        else:
            drafts = sum(r["draft"] for r in rows)
            installed = sum(r["installed"] for r in rows)
            if ru:
                yield f"Сценариев в библиотеке — {len(rows)}, черновиков — {drafts}, установленных команд — {installed}."
            else:
                yield f"Workflows in library — {len(rows)}, drafts — {drafts}, installed commands — {installed}."


def _native_guidance(host, ru):
    from . import coordination

    if host and not coordination.host_capabilities(host)["native"]:
        return (
            "Для этого хоста используй режим managed. Регистрация нативных субагентов в Agent Routes недоступна."
            if ru else
            "Use managed mode for this host. Agent Routes cannot register native subagents for it."
        )
    return (
        "Проверь поддержку нативных субагентов и разрешение hybrid в правилах проекта. Иначе предложи managed."
        if ru else
        "Check host support for native subagents and project approval for hybrid mode. Otherwise recommend managed."
    )


def prompt(*, scenario, host="", project="", language="en", include_summary=True):
    if not isinstance(scenario, str) or scenario not in SCENARIOS or language not in ("en", "ru"):
        raise ValueError("Choose a supported task, host and language.")
    if not isinstance(host, str) or (host and host not in hosts.BY_ID):
        raise ValueError("Choose a supported host.")
    if not isinstance(project, str) or type(include_summary) is not bool:
        raise ValueError("Check the setup assistant options.")
    ru = language == "ru"
    item = SCENARIOS[scenario]
    client = f"{hosts.BY_ID[host].name} ({host})" if host else ""
    if ru:
        lead = f"Планирую использовать {client} как ведущего агента." if host else "Помоги выбрать ведущего агента."
        rules = (
            "Сначала проведи проверку без изменений. Если у тебя нет инструментов или доступа к проекту, "
            "дай мне точные шаги и попроси только обезличенный результат. Не запрашивай секреты. "
            "Не запускай исполнителей, не передавай код и не расходуй квоту без отдельного согласия. "
            "Предложи исправления, объясни последствия и дождись подтверждения перед изменениями. "
            "После этого помоги применить их и повторить проверку.\n\n"
            "В конце перечисли, что проверено и что осталось неизвестным. Дай шаблон и пример моего следующего "
            "запроса с целью, контекстом, ограничениями и критерием готовности."
        )
    else:
        lead = f"I plan to use {client} as the leading host." if host else "Help me choose the leading host."
        rules = (
            "Start with read-only checks. If tools or project access are missing, give exact steps and ask for "
            "sanitized results only. Never ask for secrets. Do not start workers, share code or spend quota "
            "without separate consent. Propose fixes, explain their impact and wait for confirmation before "
            "making changes. Then help me apply them and repeat the checks.\n\n"
            "Finish with verified findings, open questions, a reusable request template and a worked example "
            "with a goal, context, constraints and acceptance criteria."
        )
    instructions = item.ru if ru else item.en
    if scenario == "setup":
        doctor = "agent-routes doctor --host " + (host or '"$HOST_ID"')
        if project and include_summary:
            doctor += ' --project "$PROJECT_ROOT"'
        instructions = instructions.format(doctor=doctor)
    parts = [lead, *instructions.splitlines()]
    if scenario == "workflow":
        parts.append(_native_guidance(host, ru))
    if sys.platform == "darwin" and scenario in ("setup", "mcp"):
        parts.append(
            "На macOS, если agent-routes нет в PATH, используй встроенный CLI из установленного Agent Routes.app."
            if ru else
            "On macOS, if agent-routes is missing from PATH, use the bundled CLI inside the installed Agent Routes.app."
        )
    if include_summary:
        parts.append("\n".join(_summary(scenario, project, host, ru)))
    return "\n\n".join([*parts, rules])
