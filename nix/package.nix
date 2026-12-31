{ lib, rustPlatform, sqlite, pkg-config, stdenv, qt6, makeWrapper, cmake, ninja, bash, bubblewrap,
  coreutils, git, gnugrep, gnused, socat, xdg-dbus-proxy, openCodeCA ? null, proxyPorts ? { } }:
let
  version = (builtins.fromTOML (builtins.readFile ../Cargo.toml)).workspace.package.version;
  tools = [ bash bubblewrap coreutils git gnugrep gnused socat xdg-dbus-proxy ];
  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [ ../Cargo.toml ../Cargo.lock ../crates ];
  };
  engine = rustPlatform.buildRustPackage {
    pname = "agent-routes-engine";
    inherit version src;
    cargoLock.lockFile = ../Cargo.lock;
    buildInputs = [ sqlite ];
    nativeBuildInputs = [ pkg-config ];
    nativeCheckInputs = [ git ];
  };
  proxyArgs = lib.concatStringsSep " " (lib.mapAttrsToList (name: port:
    assert builtins.match "[a-z][a-z0-9-]{0,39}" name != null && builtins.isInt port && port > 0 && port < 65536;
    "--set AGENT_ROUTES_PROXY_${lib.toUpper (lib.replaceStrings ["-"] ["_"] name)} http://127.0.0.1:${toString port}") proxyPorts);
in stdenv.mkDerivation {
  pname = "agent-routes";
  inherit version;
  src = ../desktop/linux;
  nativeBuildInputs = [ cmake ninja qt6.wrapQtAppsHook makeWrapper ];
  buildInputs = [ qt6.qtbase qt6.qtdeclarative qt6.qtwayland ];
  dontWrapQtApps = true;
  postInstall = ''
    mkdir -p "$out/share/applications"
    cp ${engine}/bin/agent-routes "$out/bin/agent-routes-engine"
    makeWrapper "$out/bin/agent-routes-engine" "$out/bin/agent-routes" \
      --set AGENT_ROUTES_BIN "$out/bin/agent-routes" \
      --run 'case "$0" in /*) export AGENT_ROUTES_BIN="$0" ;; esac' \
      --prefix PATH : ${lib.makeBinPath tools} \
      ${lib.optionalString (openCodeCA != null) "--set-default AGENT_ROUTES_OPENCODE_CA ${lib.escapeShellArg openCodeCA}"} \
      ${proxyArgs}
    wrapQtApp "$out/bin/agent-routes-panel" --set AGENT_ROUTES_BIN "$out/bin/agent-routes"
    cat > "$out/share/applications/agent-routes.desktop" <<EOF
    [Desktop Entry]
    Type=Application
    Name=Agent Routes
    Exec=$out/bin/agent-routes panel
    Icon=network-workgroup
    Categories=Development;
    Terminal=false
    EOF
  '';
  passthru = { inherit engine tools; };
  meta = {
    mainProgram = "agent-routes";
    description = "Caller-led local agent workflows";
    platforms = lib.platforms.linux;
  };
}
