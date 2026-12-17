{
  lib,
  runCommand,
  makeWrapper,
  python3,
  bash,
  bubblewrap,
  coreutils,
  git,
  gnugrep,
  gnused,
  socat,
  xdg-dbus-proxy,
  qt6,
  openCodeCA ? null,
}:
let
  pyproject = builtins.fromTOML (builtins.readFile ../pyproject.toml);
  pname = pyproject.project.name;
  version = pyproject.project.version;
  python = python3.withPackages (p: [
    p.mcp
    p.pydantic
    p.pyside6
    p.python-dotenv
    p.pyyaml
  ]);
  tools = [
    bash
    bubblewrap
    coreutils
    git
    gnugrep
    gnused
    socat
    xdg-dbus-proxy
  ];
  qtQmlPath = "${qt6.qtdeclarative}/${qt6.qtbase.qtQmlPrefix}";
  qtPluginPath = "${qt6.qtbase}/${qt6.qtbase.qtPluginPrefix}:${qt6.qtwayland}/${qt6.qtbase.qtPluginPrefix}";
  modules = builtins.path {
    path = ../agent_routes;
    name = "${pname}-src";
    filter =
      path: _type:
      let
        base = baseNameOf path;
      in
      base != "__pycache__" && !lib.hasSuffix ".pyc" base && !lib.hasSuffix ".pyo" base;
  };
in
runCommand "${pname}-${version}"
  {
    inherit pname version;
    nativeBuildInputs = [ makeWrapper ];
    passthru = {
      inherit
        python
        qtPluginPath
        qtQmlPath
        tools
        ;
    };
    meta = {
      description = pyproject.project.description;
      mainProgram = "agent-routes";
      platforms = lib.platforms.linux;
    };
  }
  ''
    mkdir -p "$out/lib" "$out/bin" "$out/share/applications"
    cp -r ${modules} "$out/lib/agent_routes"
    makeWrapper ${python}/bin/python3 "$out/bin/agent-routes" \
      --add-flags "-P -m agent_routes" \
      ${
        lib.optionalString (
          openCodeCA != null
        ) "--set-default AGENT_ROUTES_OPENCODE_CA ${lib.escapeShellArg openCodeCA}"
      } \
      --set PYTHONSAFEPATH 1 \
      --set PYTHONPATH "$out/lib" \
      --set AGENT_ROUTES_BIN "$out/bin/agent-routes" \
      --prefix PATH : ${lib.makeBinPath tools} \
      --prefix QML_IMPORT_PATH : "${qtQmlPath}" \
      --prefix QT_PLUGIN_PATH : "${qtPluginPath}"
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
