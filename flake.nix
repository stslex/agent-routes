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
      packages.${system} = {
        agent-routes = package;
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
