{ pkgs, package }:
let
  runSuite = pkgs.writeShellScript "agent-routes-offline" ''
    set -eu
    export PATH=${pkgs.lib.makeBinPath package.tools}
    test "$(id -u)" -ne 0
    export AR_BIN=${pkgs.lib.getExe package}
    export AR_ISOLATION_TEST=1
    printf 'Worker shell: %s, coreutils applet: %s\n' "$(readlink -f "$(type -P bash)")" "$(readlink -f "$(type -P true)")"
    "$AR_BIN" doctor
    exec ${pkgs.python3}/bin/python3 -B ${../tests/contracts/test_engine.py} -v
  '';
in
pkgs.testers.runNixOSTest {
  name = "agent-routes-isolated-workers";
  nodes.machine = {
    users.users.tester.isNormalUser = true;
    virtualisation.cores = 2;
    virtualisation.memorySize = 2048;
  };
  testScript = ''
    from datetime import timedelta

    machine.wait_for_unit("multi-user.target")
    print(machine.succeed("su - tester -c ${runSuite} 2>&1", timeout=timedelta(minutes=4)))
  '';
}
