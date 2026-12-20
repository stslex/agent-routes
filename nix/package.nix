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
  proxyPorts ? { },
}:
let
  # Make local endpoints available by name. No integration uses them until selected.
  proxyArgs = lib.concatStringsSep " " (
    lib.mapAttrsToList (
      name: port:
      let
        key = lib.toUpper (lib.replaceStrings [ "-" ] [ "_" ] name);
      in
      if
        builtins.match "[a-z][a-z0-9-]{0,39}" name == null
        || !builtins.isInt port
        || port < 1
        || port > 65535
      then
        throw "agent-routes proxyPorts needs lowercase integration-style names and ports from 1 to 65535"
      else
        "--set AGENT_ROUTES_PROXY_${key} http://127.0.0.1:${toString port}"
    ) proxyPorts
  );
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
      ${proxyArgs} \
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
