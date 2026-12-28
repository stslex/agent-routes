{pkgs, package}:
let
  panel = package.overrideAttrs (old: {
    pname = "agent-routes-panel-test";
    cmakeFlags = [ "-DAR_PANEL_TEST=ON" ];
  });
in {
  panel = pkgs.runCommand "agent-routes-qt-contract" {
    AR_PANEL = "${panel}/bin/agent-routes-panel";
    FONTCONFIG_FILE = pkgs.writeText "agent-routes-fonts.conf" ''
      <fontconfig>
        <dir>${pkgs.dejavu_fonts}/share/fonts</dir>
        <cachedir prefix="xdg">fontconfig</cachedir>
      </fontconfig>
    '';
    AR_BIN = pkgs.lib.getExe package;
    nativeBuildInputs = [pkgs.python3 pkgs.dbus];
  } ''
    AR_THEME=light AR_LANGUAGE=en python3 -B ${../tests/contracts/panel.py}
    AR_THEME=dark AR_LANGUAGE=ru AR_PORTAL_TEST=1 dbus-run-session \
      --config-file=${pkgs.dbus}/share/dbus-1/session.conf -- python3 -B ${../tests/contracts/panel.py}
    AR_COMPACT=1 AR_THEME=dark AR_LANGUAGE=ru python3 -B ${../tests/contracts/panel.py}
    touch "$out"
  '';

  contracts = pkgs.runCommand "agent-routes-contracts" {
    nativeBuildInputs = package.tools ++ [pkgs.python3];
    AR_BIN = pkgs.lib.getExe package;
  } ''
    export HOME="$TMPDIR/home"
    mkdir -p "$HOME"
    "$AR_BIN" init
    # The builder checks tool discovery. The VM also checks actual launches.
    "$AR_BIN" doctor | grep '"sandbox_installed":true'
    "$AR_BIN" analytics --json
    "$AR_BIN" register --host codex
    grep 'agent-routes' "$HOME/.codex/config.toml"
    python3 -B ${../tests/contracts/test_engine.py}
    touch "$out"
  '';
}
