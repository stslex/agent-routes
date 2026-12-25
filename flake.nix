{
  description = "Agent Routes for Linux";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { nixpkgs, ... }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      package = import ./default.nix { inherit pkgs; };
    in
    {
      devShells.${system}.default = pkgs.mkShell {
        packages = with pkgs; [ cargo rustc clippy rustfmt cmake ninja qt6.qtbase qt6.qtdeclarative qt6.qtwayland qt6.wrapQtAppsHook python3 ] ++ package.tools;
      };
      packages.${system} = {
        agent-routes = package;
        isolated-workers = import ./nix/isolated-workers.nix { inherit pkgs package; };
        default = package;
      };
      apps.${system}.default = {
        type = "app";
        program = pkgs.lib.getExe package;
        inherit (package) meta;
      };
      checks.${system} = import ./nix/checks.nix { inherit pkgs package; };
    };
}
