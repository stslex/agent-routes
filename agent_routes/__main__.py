import argparse
import json
import os
import shutil
import sys
from pathlib import Path


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="agent-routes")
    sub = parser.add_subparsers(dest="action", required=True)
    register = sub.add_parser("register")
    register.add_argument("--command", help="Stable absolute launcher path")
    serve = sub.add_parser("mcp")
    for p in (register, serve):
        p.add_argument("--host", default="codex", choices=("codex", "agy", "opencode", "zcode"))
    bar_parser = sub.add_parser("bar")
    bar_parser.add_argument("--watch", action="store_true")
    bar_parser.add_argument(
        "--details",
        action="store_true",
        help="Include local task labels, project names and recent actions",
    )
    sub.add_parser("panel").add_argument("--routes", action="store_true")
    for name in ("hosts", "tray", "doctor", "sync", "init"):
        sub.add_parser(name)
    for name in ("status", "cancel", "_worker"):
        p = sub.add_parser(name)
        if name == "status":
            p.add_argument("run_id", nargs="?")
        else:
            p.add_argument("run_id")
        if name == "cancel":
            p.add_argument("worker", type=int, nargs="?")
    args = parser.parse_args()
    action = args.action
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

    from . import config, history, hosts, jobs

    if action == "mcp":
        from . import server

        server.host = args.host
        return server.server.run()
    if action == "_worker":
        import asyncio

        return asyncio.run(jobs.work(args.run_id))
    if action in ("panel", "tray"):
        from .desktop import show

        return show(action == "tray", routes=action == "panel" and args.routes)
    info = config.load()
    if action == "init":
        if not config.CONFIG.exists():
            config.save(info)
        print(config.CONFIG)
    elif action == "hosts":
        print(json.dumps(hosts.detect(hosts.launcher()), indent=2))
    elif action in ("register", "sync"):
        if action == "register":
            command = str(Path(args.command).absolute()) if args.command else hosts.launcher()
            hosts.install(args.host, command)
        config.sync_skills(info)
    elif action == "doctor":
        print("Settings", config.CONFIG, " | Projects", len(info.projects))
        for binary in ("bwrap", "socat", "xdg-dbus-proxy", "git", "hermes", "agy", "opencode", "codex", "zcode"):
            print(binary, "found" if shutil.which(binary) else "missing")
        for key, t in info.targets.items():
            ready = (
                t.kind != "hermes"
                or (Path.home() / ".hermes/profiles" / t.profile / "config.yaml").is_file()
            )
            print(key, t.kind, t.effort, t.deep, "configured" if ready else "profile missing")
    else:
        response = (
            jobs.cancel(args.run_id, args.worker)
            if action == "cancel"
            else (jobs.status(args.run_id) if args.run_id else history.recent())
        )
        print(json.dumps(response, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
