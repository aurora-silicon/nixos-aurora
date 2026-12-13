{ config, lib, ... }:
{
  options.aurora.edge.enable = lib.mkEnableOption
    "Aurora's Edge kernel and Mesa packages, including the matching FEX and Flatpak graphics providers";

  config = lib.mkIf config.aurora.edge.enable {
    # Switch the package set together so the Asahi kernel module keeps applying
    # boot.kernelPatches and every consumer selects the matching Mesa.
    nixpkgs.overlays = lib.mkAfter [ (_: prev: prev.auroraEdgePackages) ];
  };
}
