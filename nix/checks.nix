{ pkgs, package }:
let
  # The same public entry point used by non-flake consumers.
  withCA = import ../default.nix {
    inherit pkgs;
    openCodeCA = "/etc/ssl/certs/agent-routes-test.pem";
    proxyPorts.work-lab = 3128;
  };
  tests = builtins.path {
    path = ../tests;
    name = "agent-routes-tests";
    filter =
      path: type:
      baseNameOf path != "__pycache__"
      && (type == "directory" || pkgs.lib.hasSuffix ".py" path || pkgs.lib.hasSuffix ".json" path);
  };
in
{
  smoke = pkgs.runCommand "agent-routes-smoke" { } ''
    set -euo pipefail
    bin="${pkgs.lib.getExe package}"
    grep -Fx "Exec=$bin panel" "${package}/share/applications/agent-routes.desktop"
    grep -Fq "/etc/ssl/certs/agent-routes-test.pem" "${pkgs.lib.getExe withCA}"
    grep -F "AGENT_ROUTES_PROXY_WORK_LAB" "${pkgs.lib.getExe withCA}" | grep -Fq 'http://127.0.0.1:3128'
    if grep -Fq "AGENT_ROUTES_PROXY_" "$bin"; then exit 1; fi

    # Clients can start the MCP from an arbitrary working directory.
    export HOME="$TMPDIR/home"
    mkdir -p "$HOME" agent_routes
    echo 'raise RuntimeError("shadowed")' > agent_routes/__init__.py
    run_cli() {
      env -i HOME="$HOME" PYTHONPATH="$PWD" "$bin" "$@"
    }
    run_cli init
    run_cli bar
    run_cli analytics --json | grep -F '"estimated_api_usd": null'
    run_cli hosts
    run_cli register --host codex
    grep -Fx "command = \"$bin\"" "$HOME/.codex/config.toml"
    run_cli doctor > doctor.txt
    for tool in bwrap socat xdg-dbus-proxy git; do
      grep -Fx "$tool found" doctor.txt
    done
    touch "$out"
  '';

  unittest =
    pkgs.runCommand "agent-routes-unittest"
      {
        nativeBuildInputs = package.tools;
        FONTCONFIG_FILE = pkgs.makeFontsConf { fontDirectories = [ pkgs.dejavu_fonts ]; };
        QT_QPA_PLATFORM = "offscreen";
        QT_QUICK_BACKEND = "software";
        QML_IMPORT_PATH = package.qtQmlPath;
        QT_PLUGIN_PATH = package.qtPluginPath;
        PYTHONPATH = "${package}/lib";
      }
      ''
        export HOME="$TMPDIR/home" XDG_RUNTIME_DIR="$TMPDIR/runtime"
        mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"
        # The offline pilot is a test helper, not part of the installed engine.
        mkdir -p macOS/scripts
        cp ${../macOS/scripts/review_fixtures.py} macOS/scripts/review_fixtures.py
        ${package.python}/bin/python3 -B -m unittest discover -s ${tests} -v
        touch "$out"
      '';
}
