{ pkgs, nixpkgs, self }:
let
  inherit (nixpkgs) lib;
  packages = self.packages.aarch64-linux;
  matches = desktop: suffix: edge: let
    config = self.nixosConfigurations."aurora-${desktop}${suffix}".config;
  in config.aurora.edge.enable == edge
    && config.boot.kernelPackages.kernel.outPath == packages."kernel${suffix}".outPath
    # The shared kernel build needs no image per generation (pkgs/kernel-shared.nix).
    && (config.boot.kernelPackages.kernel.auroraModuleCertificates ->
      config.system.build.auroraKernelImage.moduleCertificates ==
        "${config.system.modulesTree}/lib/modules/${config.boot.kernelPackages.kernel.modDirVersion}/modules.cer")
    && config.hardware.graphics.package.outPath == packages."mesa${suffix}".outPath
    && config.aurora.fexMesa.package.outPath == packages."fex-mesa${suffix}".outPath
    && config.aurora.flatpak.package.outPath == packages."flatpak-gl${suffix}".outPath;
in
assert lib.assertMsg (lib.all (desktop: matches desktop "" false && matches desktop "-edge" true)
  [ "kde" "gnome" "minimal" ]) "Image profiles must boot the selected kernel and matching graphics packages";
assert lib.assertMsg (lib.all (profile:
  profile.config.aurora.speakerguardd.v2.package.outPath == packages.speakerguardd-v2.outPath
  && profile.pkgs.aurora-speaker-upgrade.outPath == packages.speaker-upgrade.outPath
  && profile.pkgs.aurora-speaker-stack.outPath == packages.speaker-stack.outPath)
  (builtins.attrValues self.nixosConfigurations)) "Image speaker packages must match the cache exports";
assert lib.assertMsg (lib.all (profile:
  profile.config.services.fwupd.enable == (profile.config.aurora.desktop != "minimal"))
  (builtins.attrValues self.nixosConfigurations)) "Only desktop images should enable fwupd by default";
assert lib.assertMsg (lib.all (profile:
  profile.config.services.printing.enable == (profile.config.aurora.desktop != "minimal"))
  (builtins.attrValues self.nixosConfigurations)) "Desktop images, and only they, should enable CUPS printing by default";
pkgs.runCommand "aurora-profile-evaluation" {
  profiles = builtins.toJSON (lib.mapAttrs (_: value: {
    kernel = value.config.boot.kernelPackages.kernel.version;
    desktop = value.config.aurora.desktop;
    system = value.config.nixpkgs.hostPlatform.system;
  }) self.nixosConfigurations);
} ''printf '%s\n' "$profiles" > $out''
