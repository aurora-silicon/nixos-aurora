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
  kde = self.nixosConfigurations.aurora-kde;
  gnome = self.nixosConfigurations.aurora-gnome;
  minimal = self.nixosConfigurations.aurora-minimal;
  withDiskSwap = (kde.extendModules {
    modules = [ { swapDevices = [{ device = "/dev/disk/by-label/swap"; }]; } ];
  }).config;
  withZramOverride = (kde.extendModules {
    modules = [ { zramSwap = { enable = false; memoryPercent = 60; }; } ];
  }).config;
  withZramSizeOverride = (kde.extendModules {
    modules = [ { zramSwap.memoryPercent = 80; } ];
  }).config;
  usesDesktopZram = profile:
    let
      inherit (profile.config.zramSwap) enable memoryMax memoryPercent;
    in enable && memoryPercent == 100 && memoryMax == 8 * 1024 * 1024 * 1024;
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
assert usesDesktopZram kde && usesDesktopZram gnome;
assert lib.assertMsg (lib.all (profile: let unit = profile.config.systemd.user.units."app.slice"; in
  unit.overrideStrategy == "asDropinIfExists"
  && lib.hasInfix "ManagedOOMMemoryPressure=kill" unit.text && lib.hasInfix "ManagedOOMSwap=kill" unit.text)
  [ kde gnome ]) "Desktop images should let systemd-oomd end apps, and only apps";
assert !lib.hasInfix "ManagedOOM" minimal.config.systemd.user.units."app.slice".text;
assert !minimal.config.zramSwap.enable;
assert !withDiskSwap.zramSwap.enable && (builtins.head withDiskSwap.swapDevices).device == "/dev/disk/by-label/swap";
assert !withZramOverride.zramSwap.enable && withZramOverride.zramSwap.memoryPercent == 60;
assert lib.assertMsg (lib.all (profile:
  profile.config.systemd.services ? aurora-zram-8gb
  && lib.hasInfix "ConditionMemory=<=9G" profile.config.systemd.units."aurora-zram-8gb.service".text
  && lib.hasInfix "Before=systemd-zram-setup@zram0.service" profile.config.systemd.units."aurora-zram-8gb.service".text
  && profile.config.systemd.units."systemd-zram-setup@zram0.service".overrideStrategy == "asDropin"
  && lib.hasInfix "Wants=aurora-zram-8gb.service" profile.config.systemd.units."systemd-zram-setup@zram0.service".text)
  [ kde gnome ]) "Desktop images should size zram0 to 1.5x RAM on <=9G Macs";
assert !(minimal.config.systemd.services ? aurora-zram-8gb);
assert !(withDiskSwap.systemd.services ? aurora-zram-8gb);
assert !(withZramOverride.systemd.services ? aurora-zram-8gb);
assert !(withZramSizeOverride.systemd.services ? aurora-zram-8gb);
pkgs.runCommand "aurora-profile-evaluation" {
  profiles = builtins.toJSON (lib.mapAttrs (_: value: {
    kernel = value.config.boot.kernelPackages.kernel.version;
    desktop = value.config.aurora.desktop;
    system = value.config.nixpkgs.hostPlatform.system;
  }) self.nixosConfigurations);
} ''printf '%s\n' "$profiles" > $out''
