import argparse
import json
import os
import sys
from pathlib import Path


def main():
    os.umask(0o077)
    if sys.platform == "darwin" and sys.argv[1:2] == ["_guard"]:
        from .mac_guard import watch

        sys.exit(watch())
    if sys.platform == "darwin" and sys.argv[1:] == ["_files"]:
        from .mac_files import serve

        return serve()
    from typing import get_args

    from . import discovery

    host_ids = get_args(discovery.HostId)
    parser = argparse.ArgumentParser(prog="agent-routes")
    sub = parser.add_subparsers(dest="action", required=True)
    management = sub.add_parser("coordinate", help="Local Coordination v1 management")
    if sys.argv[1:2] == ["coordinate"]:
        from . import coordinator

        coordinator.cli(management)
    register = sub.add_parser("register")
    register.add_argument("--command", help="Stable absolute launcher path")
    serve = sub.add_parser("mcp")
    for p in (register, serve):
        p.add_argument("--host", default="codex", choices=host_ids)
    bar_parser = sub.add_parser("bar")
    bar_parser.add_argument("--watch", action="store_true")
    bar_parser.add_argument(
        "--details",
        action="store_true",
        help="Include local task labels, project names and recent actions",
    )
    sub.add_parser("panel").add_argument("--routes", action="store_true")
    preview = sub.add_parser("preview", help="Check a typical assignment locally without launching workers")
    preview.add_argument("route")
    preview.add_argument("--project", default=os.getcwd(),
                         help="Saved Git root, or with Allow all an absolute folder or '' for task text only")
    preview.add_argument("--host", default="codex", choices=host_ids)
    preview.add_argument("--phase", default="implement", choices=("implement", "investigate", "review"))
    preview.add_argument("--member", action="append", help="Select a route integration, repeat in assignment order")
    stats = sub.add_parser("analytics", help="Summarize finished runs from local history")
    stats.add_argument("--json", action="store_true", help="Print machine-readable totals and coverage")
    findings = sub.add_parser("findings", help="Inspect or label a finished review locally")
    findings.add_argument("run")
    findings.add_argument("worker", type=int)
    findings.add_argument("--set", nargs=2, metavar=("ID", "DECISION"))
    models = sub.add_parser("models", help="Read model IDs locally unless --refresh is supplied")
    models.add_argument("kind", choices=("codex", "hermes", "agy", "zai", "opencode"))
    models.add_argument("--profile", default="default")
    models.add_argument("--codex-login", action="store_true")
    models.add_argument("--google-login", action="store_true")
    models.add_argument("--refresh", action="store_true", help="May contact your provider and consume quota")
    doctor = sub.add_parser("doctor")
    doctor.add_argument("--integration", help="Saved Antigravity integration ID")
    doctor.add_argument("--agy-login", choices=("google", "gemini"),
                        help="Check an agy acp login mode on macOS without changing saved settings")
    doctor.add_argument("--host", choices=host_ids, default="agy",
                        help="MCP host to check (default: agy)")
    doctor.add_argument("--project", help="Saved project root for grant checks")
    doctor.add_argument("--json", action="store_true", help="Print Antigravity checks as JSON")
    for name in ("_panel", "hosts", "tray", "sync", "init"):
        sub.add_parser(name)
    for name in ("status", "cancel", "_worker"):
        p = sub.add_parser(name)
        if name == "status":
            p.add_argument("run_id", nargs="?")
        else:
            p.add_argument("run_id")
        if name == "cancel":
            p.add_argument("worker", type=int, nargs="?")
    argv = sys.argv[1:]
    command = []
    if argv[:2] == ["coordinate", "verify"] and "--" in argv:
        start = argv.index("--")
        command, argv = argv[start + 1:], argv[:start]
    args = parser.parse_args(argv)
    args.argv = command
    action = args.action
    if action == "coordinate":
        try:
            result = coordinator.run(args)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            if args.operation == "verify" and result["state"] != "passed":
                raise SystemExit(1)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            parser.error(str(exc)[:280])
        return
    if action == "preview":
        from .panel import preview

        result = preview(args.project, args.route, args.host, args.phase, members=args.member)
        print(result["summary"])
        if not result["allowed"]:
            raise SystemExit(1)
        return
    if action == "models":
        from .models import discover

        print(json.dumps(discover(args.kind, profile=args.profile, codex_login=args.codex_login,
                                  google_login=args.google_login, refresh=args.refresh), indent=2))
        return
    if action in ("analytics", "findings"):
        from . import analytics, panel

        if action == "findings":
            try:
                if args.set:
                    analytics.set_finding(args.run, args.worker, *args.set)
                details = panel.inspect(args.run, args.worker)
                if details.get("locked") or "reviewSummary" not in details:
                    parser.error("Choose an unlocked, successful reviewer.")
                print(json.dumps({k: details[k] for k in ("reviewSummary", "findings") if k in details},
                                 ensure_ascii=False, indent=2))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                parser.error(str(exc)[:280])
        elif args.json:
            print(json.dumps(analytics.snapshot(), indent=2, ensure_ascii=False))
        else:
            view = analytics.display()
            print(view["overview"] or "No completed runs recorded yet.")
            for section in view["sections"]:
                print("\n" + section["title"])
                for row in section["rows"]:
                    print(row["label"], row["detail"], sep="\n")
        return
    if action == "_panel":
        from . import panel

        return panel.serve()
    if action == "bar":
        from . import bar

        try:
            return bar.emit(args.watch, details=args.details)
        except BrokenPipeError:
            # CPython retries the buffered write on shutdown unless redirected.
            with open(os.devnull, "w") as sink:
                os.dup2(sink.fileno(), sys.stdout.fileno())
            return
        except KeyboardInterrupt:
            return

    from . import config, discovery, history, hosts, jobs, sandbox

    if action == "mcp":
        from . import server

        server.host = args.host
        return server.server.run()
    if action == "_worker":
        import asyncio

        return asyncio.run(jobs.work(args.run_id))
    if action in ("panel", "tray"):
        if sys.platform == "darwin" and getattr(sys, "frozen", False):
            import subprocess

            app = Path(sys.executable).parents[3]
            command = ["/usr/bin/open"]
            for name in ("HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
                         "CODEX_HOME", "OPENCODE_CONFIG"):
                if value := discovery.env_path(name):
                    command += ["--env", f"{name}={value}"]
            if action == "tray":
                import fcntl

                try:
                    with (history.STATE / "panel.lock").open("rb") as lock:
                        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    return
                except FileNotFoundError:
                    pass
                # Leave the current app focused. --tray already suppresses the
                # window, so Launch Services need not hide the whole process.
                return subprocess.run([*command, "-g", str(app), "--args", "--tray"], check=True)
            history.STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
            config.atomic(history.STATE / "show", "routes" if args.routes else "panel")
            return subprocess.run([*command, str(app)], check=True)
        from .desktop import show

        return show(action == "tray", routes=action == "panel" and args.routes)
    if action == "init":
        config.initialize()
        print(config.CONFIG)
    elif action == "hosts":
        print(json.dumps(hosts.detect(hosts.launcher()), indent=2))
    elif action in ("register", "sync"):
        if action == "register":
            command = str(Path(args.command).absolute()) if args.command else hosts.launcher()
            hosts.install(args.host, command)
        config.sync_skills()
    elif action == "doctor":
        from . import diagnostics

        if args.json:
            result = diagnostics.test_connection(args.integration, args.project, select_default=True,
                                                 host=args.host, agy_login=args.agy_login)
            print(json.dumps(result, indent=2))
            return
        try:
            info = config.load()
        except (OSError, ValueError, RecursionError):
            print("Saved settings could not be loaded. Review the Agent Routes configuration.")
            return
        print("Projects", len(info.projects), "· Allow all" if info.allow_all else "· Saved grants")
        try:
            tools = sandbox.backend().REQUIRED_TOOLS
        except ValueError as exc:
            tools = ()
            print(str(exc))
        for binary in (*tools, "git", "hermes", *(spec.binary for spec in hosts.SPECS)):
            print(binary, "found" if discovery.which(binary) else "missing")
        for key, t in info.targets.items():
            try:
                ready = (
                    t.kind != "hermes"
                    or (discovery.hermes_profile(config.HOME, t.profile) / "config.yaml").is_file()
                )
                if t.codex_login:
                    ready = (discovery.codex_home(config.HOME) / "auth.json").is_file()
            except OSError:
                ready = False
            levels = " ".join(f"{phase}={t.level(phase)}" for phase in ("implement", "investigate", "review"))
            print(key, t.kind, levels, "settings saved · login and quota unverified" if ready else "profile missing")
        integrations = (
            [args.integration] if args.integration is not None
            else [key for key, target in info.targets.items() if target.kind == "agy"]
        )
        for integration in integrations:
            result = diagnostics.test_connection(integration, args.project, settings=info, host=args.host,
                                                 agy_login=args.agy_login)
            label = integration if integration in info.targets else "Antigravity"
            print(f"\n{label} · {result['environment']['platform']} · local checks")
            for check in result["checks"]:
                print(f"{check['id']} [{check['status']}] {check['detail']}")
                if check["repair"]:
                    print("  " + check["repair"])
    else:
        response = (
            jobs.cancel(args.run_id, args.worker)
            if action == "cancel"
            else (jobs.status(args.run_id) if args.run_id else history.recent())
        )
        print(json.dumps(response, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
