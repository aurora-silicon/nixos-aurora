{ self, nixpkgs, pkgs, system }:
let
  inherit (nixpkgs) lib;
  # Evaluate a host using plain nixpkgs with ZERO overlays and WITHOUT
  # apple-silicon.nixosModules.default, importing only nixosModules.hardware.
  baseHost = nixpkgs.lib.nixosSystem {
    inherit system;
    modules = [
      self.nixosModules.hardware
      {
        system.stateVersion = "26.05";
        fileSystems."/" = { device = "/dev/disk/by-label/ROOT"; fsType = "ext4"; };
        boot.loader.grub.device = "nodev";
        boot.kernelModules = [ "atkbd" "cpufreq_schedutil" "loop" ];
      }
    ];
  };
  edgeHost = baseHost.extendModules {
    modules = [ { aurora.hardware.edge = true; } ];
  };
  combined = nixpkgs.lib.nixosSystem {
    inherit system;
    modules = [
      self.inputs.apple-silicon.nixosModules.default
      self.nixosModules.default
      self.nixosModules.hardware
      {
        nixpkgs.overlays = [ self.inputs.apple-silicon.overlays.default self.overlays.default ];
        system.stateVersion = "26.05";
        fileSystems."/" = { device = "/dev/disk/by-label/ROOT"; fsType = "ext4"; };
      }
    ];
  };
  speakerPkgs = pkgs.extend (final: _: { alsa-utils = final.aurora-alsa-utils; });
  asserted =
    assert lib.assertMsg (baseHost.config.nixpkgs.overlays == [ ])
      "nixosModules.hardware must not add global nixpkgs overlays";
    assert lib.assertMsg (baseHost.config.boot.kernelPackages.kernel.drvPath == pkgs.linux-asahi.kernel.drvPath)
      "nixosModules.hardware must pull Aurora's cached Testing kernel directly";
    assert lib.assertMsg (lib.all (host:
      host.config.boot.kernelPackages.kernel.auroraModuleCertificates ->
        lib.hasPrefix "${host.config.system.modulesTree}/" host.config.system.build.auroraKernelImage.moduleCertificates
    ) [ baseHost edgeHost ]) "Hardware-only hosts must rebuild a kernel compiled by Nix with their module certificates";
    assert lib.assertMsg (baseHost.config.hardware.graphics.package.drvPath == pkgs.mesa.drvPath)
      "nixosModules.hardware must pull Aurora's cached Testing Mesa directly";
    assert lib.assertMsg (baseHost.config.aurora.hardware.packages.aura.drvPath == pkgs.m1n1.drvPath)
      "nixosModules.hardware must expose Aurora's cached aura loader";
    assert lib.assertMsg (baseHost.config.aurora.hardware.packages.uboot.drvPath == pkgs.uboot-asahi.drvPath)
      "nixosModules.hardware must expose Aurora's cached U-Boot";
    assert lib.assertMsg (lib.any (p: p.drvPath == pkgs.aurora-avd-firmware.drvPath) (lib.flatten baseHost.options.hardware.firmware.definitions))
      "nixosModules.hardware must install Aurora's cached AVD firmware";
    assert lib.assertMsg (lib.any (p: p.drvPath == speakerPkgs.speakerguardd-v2.drvPath) baseHost.config.environment.systemPackages)
      "nixosModules.hardware must install Aurora's cached speakerguardd-v2";
    assert lib.assertMsg (lib.any (p: p.drvPath == pkgs.aurora-stub-tools.drvPath) baseHost.config.environment.systemPackages)
      "nixosModules.hardware must install aurora-stub-tools by default";
    assert lib.assertMsg (lib.any (p: p.drvPath == pkgs.aurora-stub-tools.drvPath) baseHost.config.systemd.packages)
      "nixosModules.hardware must register aurora-stub-tools systemd units";
    assert lib.assertMsg (lib.any (p: (p.name or "") == "aurora-hide-apple-partitions-rules") baseHost.config.services.udev.packages)
      "nixosModules.hardware must install the internal Apple partition udisks2 ignore rule";
    assert lib.assertMsg (baseHost.config.environment.etc."aurora/channel".text == "beta\n")
      "nixosModules.hardware must default /etc/aurora/channel to beta";
    assert lib.assertMsg (lib.elem "multi-user.target" baseHost.config.systemd.services.aurora-stub-finish.wantedBy)
      "nixosModules.hardware must enable aurora-stub-finish.service";
    assert lib.assertMsg (lib.hasInfix "AURORA_OFFER_CHOSEN_DIR" baseHost.config.environment.loginShellInit && lib.hasInfix "aurora-stub upgrade-stub" baseHost.config.environment.loginShellInit)
      "nixosModules.hardware must wire the deferrable upgrade offer into loginShellInit";
    assert lib.assertMsg (baseHost.config.services.pipewire.package.drvPath == pkgs.aurora-pipewire.drvPath)
      "nixosModules.hardware must select Aurora's cached aurora-pipewire";
    assert lib.assertMsg (!(baseHost.config.systemd.services.speakersafetyd.enable or true))
      "nixosModules.hardware must keep speakersafetyd masked";
    assert lib.assertMsg ((baseHost.config.environment.etc."pulse/client.conf".text or null) == "autospawn = no\n")
      "nixosModules.hardware must stop libpulse launching a PulseAudio daemon";
    assert lib.assertMsg (lib.hasInfix "[aurora-sdr]" (baseHost.config.environment.etc."mpv/mpv.conf".text or "")
      && lib.hasInfix "vulkan-async-compute=no" (baseHost.config.environment.etc."mpv/mpv.conf".text or "")
      && lib.hasInfix "vulkan-async-transfer=no" (baseHost.config.environment.etc."mpv/mpv.conf".text or ""))
      "nixosModules.hardware must ship Aurora's SDR-safe mpv defaults";
    assert lib.assertMsg (lib.elem "https://pkgs.aurorasilicon.org/nixos-aurora/cache" baseHost.config.nix.settings.extra-substituters)
      "nixosModules.hardware must register Aurora's binary cache substituter";
    assert lib.assertMsg (lib.all (host:
      lib.all (user: user == "root") (host.config.nix.settings.trusted-users or [])
    ) [ baseHost edgeHost ])
      "nixosModules.hardware must leave trusted-users at root";
    assert lib.assertMsg ((baseHost.options.boot.initrd.systemd.enable.type.name or null) != "bool" || baseHost.config.boot.initrd.systemd.enable)
      "nixosModules.hardware must ensure systemd stage-1 initrd is enabled so aurora-vendor-firmware runs";
    assert lib.assertMsg (baseHost.config.boot.initrd.systemd.services ? aurora-vendor-firmware)
      "nixosModules.hardware must register aurora-vendor-firmware in stage-1 initrd";
    assert lib.assertMsg (lib.all (host:
      lib.all (m: lib.elem m host.config.boot.initrd.availableKernelModules)
        [ "dwc3-apple" "phy-apple-atc" "tps6598x" "xhci-plat-hcd" "xhci-pci" "usbhid" "hid-apple"
          "hid-logitech-dj" "hid-logitech-hidpp" "hid-logitech" "hid-cherry" "hid-microsoft"
          "hid-corsair" "hid-holtek-kbd" "hid-chicony" "hid-redragon" "hid-multitouch"
          "hid-steelseries" "hid-macally" ]
    ) [ baseHost edgeHost ])
      "nixosModules.hardware must include the USB-C keyboard chain for early root unlock";
    assert lib.assertMsg (lib.all (m: lib.elem m baseHost.config.boot.initrd.availableKernelModules)
      [ "hid-lenovo" "hid-topre" "hid-asus" "hid-razer" "hid-hyperx" "hid-rapoo" ]
      && lib.all (m: !(lib.elem m edgeHost.config.boot.initrd.availableKernelModules))
      [ "hid-lenovo" "hid-topre" "hid-asus" "hid-razer" "hid-hyperx" "hid-rapoo" ])
      "nixosModules.hardware must gate Testing-only USB HID keyboard drivers off Edge";
    assert lib.assertMsg (!baseHost.config.boot.initrd.systemd.tpm2.enable)
      "nixosModules.hardware must default boot.initrd.systemd.tpm2.enable to false on Apple Silicon";
    assert lib.assertMsg (lib.all (m: lib.elem m baseHost.config.boot.initrd.availableKernelModules)
      [ "apple-admac" "apple-pmp" "mux-apple-display-crossbar" "appledrm" "i2c-pasemi-platform" "tps6598x" "phy-apple-atc"
        "phy-ti-cd2e22" "phy-apple-dptx" "atc-t6050-dp" "phy-apple-t6040-usb2" ])
      "nixosModules.hardware must bring the display chain, display ADMAC and every external display's PHY up in the initrd";
    assert lib.assertMsg (edgeHost.config.boot.kernelPackages.kernel.drvPath == pkgs.auroraEdgePackages.linux-asahi.kernel.drvPath)
      "aurora.hardware.edge = true must select Aurora's cached Edge kernel";
    assert lib.assertMsg (edgeHost.config.hardware.graphics.package.drvPath == pkgs.auroraEdgePackages.mesa.drvPath)
      "aurora.hardware.edge = true must select Aurora's cached Edge Mesa";
    assert lib.assertMsg (lib.any (a: !a.assertion && lib.hasInfix "nixosModules.hardware" a.message) combined.config.assertions)
      "importing both nixosModules.hardware and nixosModules.default must trigger a clear assertion";
    {
      testing = baseHost.config.system.build.toplevel.drvPath;
      edge = edgeHost.config.system.build.toplevel.drvPath;
    };
in
pkgs.runCommand "aurora-hardware-module-check" {
  testingToplevel = builtins.unsafeDiscardStringContext asserted.testing;
  edgeToplevel = builtins.unsafeDiscardStringContext asserted.edge;
  modulesLoad = baseHost.config.environment.etc."modules-load.d/nixos.conf".source;
} ''
  test -n "$testingToplevel"
  test -n "$edgeToplevel"
  grep -qxF loop "$modulesLoad"
  ! grep -qxE 'atkbd|cpufreq_schedutil' "$modulesLoad"
  printf 'testing=%s\nedge=%s\n' "$testingToplevel" "$edgeToplevel" > "$out"
''
