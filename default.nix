{
  pkgs,
  openCodeCA ? null,
  proxyPorts ? { },
}:
pkgs.callPackage ./nix/package.nix { inherit openCodeCA proxyPorts; }
