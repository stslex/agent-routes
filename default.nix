{
  pkgs,
  openCodeCA ? null,
}:
let
  python = pkgs.python3.withPackages (p: [
    p.mcp
    p.python-dotenv
    p.pyyaml
    p.pyside6
  ]);
  tools = with pkgs; [
    bash
    bubblewrap
    coreutils
    git
    gnugrep
    gnused
    socat
    xdg-dbus-proxy
  ];
  modules = builtins.path {
    path = ./agent_routes;
    name = "agent-routes-src";
    filter = path: type: baseNameOf path != "__pycache__";
  };
in
pkgs.runCommand "agent-routes-0.3.0" { nativeBuildInputs = [ pkgs.makeWrapper ]; } ''
  mkdir -p "$out/lib" "$out/bin" "$out/share/applications"
  cp -r ${modules} "$out/lib/agent_routes"
  makeWrapper ${python}/bin/python3 "$out/bin/agent-routes" \
    --add-flags "-P -m agent_routes" \
    ${
      pkgs.lib.optionalString (
        openCodeCA != null
      ) "--set-default AGENT_ROUTES_OPENCODE_CA ${pkgs.lib.escapeShellArg openCodeCA}"
    } \
    --set PYTHONSAFEPATH 1 \
    --set PYTHONPATH "$out/lib" \
    --set AGENT_ROUTES_BIN "$out/bin/agent-routes" \
    --prefix PATH : ${pkgs.lib.makeBinPath tools} \
    --prefix QML_IMPORT_PATH : "${pkgs.qt6.qtdeclarative}/${pkgs.qt6.qtbase.qtQmlPrefix}" \
    --prefix QT_PLUGIN_PATH : "${pkgs.qt6.qtbase}/${pkgs.qt6.qtbase.qtPluginPrefix}:${pkgs.qt6.qtwayland}/${pkgs.qt6.qtbase.qtPluginPrefix}"
  cat > "$out/share/applications/agent-routes.desktop" <<EOF
  [Desktop Entry]
  Type=Application
  Name=Agent Routes
  Comment=Worker activity and route settings
  Exec=$out/bin/agent-routes panel
  Icon=network-workgroup
  Categories=Development;
  Terminal=false
  EOF
''
