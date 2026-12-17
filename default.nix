{
  pkgs,
  openCodeCA ? null,
}:
pkgs.callPackage ./nix/package.nix { inherit openCodeCA; }
