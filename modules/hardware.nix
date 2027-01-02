# Decoupled Apple Silicon hardware module for NixOS hosts that keep their own
# nixpkgs input. Pulls Aurora's binary-cached kernel, Mesa/graphics, firmware,
# speaker protection, and platform tools directly from Aurora's own package set
# without applying overlays.default to the host's nixpkgs.
{ auroraPkgs, auroraSpeakerPkgs }:
{ config, lib, options, pkgs, ... }:
let
  cfg = config.aurora.hardware;
  kernelPkgs = if cfg.edge then auroraPkgs.auroraEdgePackages.linux-asahi else auroraPkgs.linux-asahi;
  mesaPkg = if cfg.edge then auroraPkgs.auroraEdgePackages.mesa else auroraPkgs.mesa;
  rusticlPkg = if cfg.edge then auroraPkgs.auroraEdgePackages.aurora-rusticl else auroraPkgs.aurora-rusticl;
  lavapipePkg = if cfg.edge then auroraPkgs.auroraEdgePackages.aurora-lavapipe else auroraPkgs.aurora-lavapipe;
  userpagesPkg = if cfg.edge then auroraPkgs.auroraEdgePackages.aurora-userpages else auroraPkgs.aurora-userpages;
  avdFirmware = auroraPkgs.aurora-avd-firmware;
  minAvdFirmware = config.boot.kernelPackages.kernel.auroraMinAvdFirmware or null;

  firmwareHelper = import ../firmware/package.nix { inherit pkgs; };
  inherit (firmwareHelper) admission extractFirmware loadFirmware firmwareTools;

  speakerTools = [
    auroraPkgs.aurora-alsa-utils
    auroraPkgs.aurora-pipewire
    pkgs.systemd
    pkgs.util-linux
    auroraSpeakerPkgs.speakerguardd-v2
  ];
  ucmDir = "${auroraPkgs.alsa-ucm-conf-asahi}/share/alsa/ucm2";

  accelRules = pkgs.writeTextFile {
    name = "aurora-accel-rules";
    destination = "/lib/udev/rules.d/70-aurora-accel.rules";
    text = builtins.readFile ./70-aurora-accel.rules;
  };
  mthp2mTmpfiles = pkgs.writeTextFile {
    name = "aurora-mthp-2m";
    destination = "/lib/tmpfiles.d/99-aurora-mthp-2m.conf";
    text = builtins.readFile ./99-aurora-mthp-2m.conf;
  };
  udevadm = "${config.systemd.package}/bin/udevadm";
  gpuReady = pkgs.writeShellScript "aurora-gpu-ready" (''
    export PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.kmod config.systemd.package ]}
  '' + lib.removePrefix "#!/bin/bash\n" (builtins.readFile ./aurora-gpu-ready.sh));
  plasmaLogin = config.services.displayManager.plasma-login-manager.enable or false;
  dmEnabled = config.services.displayManager.enable or false;
  greetdEnabled = config.services.greetd.enable or false;
  gpuReadyGate = {
    wants = [ "aurora-gpu-ready.service" ];
    after = [ "aurora-gpu-ready.service" ];
  };
in
{
  imports = [ ./kernel-image.nix ];
  options.aurora.hardware = {
    edge = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Select Aurora's Edge kernel, userpages launcher, and Mesa stack instead
        of Testing. All packages are pulled directly from Aurora's pre-built
        flake package set without adding a global nixpkgs overlay.
      '';
    };
    substituter.enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Configure Aurora's binary cache (`pkgs.aurorasilicon.org/nixos-aurora/cache`)
        so Aurora's kernel, Mesa, firmware, and hardware tools are substituted
        rather than built locally.
      '';
    };
    kernel.enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Use Aurora's Apple Silicon kernel, initrd module list, `user4k=on`
        default, `aurora.hardware.lockdown` kernel parameter, and
        `aurora-dtb-abi` generation marker.
      '';
    };
    lockdown = lib.mkOption {
      type = lib.types.enum [ "integrity" "confidentiality" "none" ];
      default = "integrity";
      description = ''
        Kernel lockdown level added to `boot.kernelParams` when
        `aurora.hardware.kernel.enable` is true. `integrity` refuses unsigned
        kernel modules, unsigned kexec images, and raw memory or I/O access;
        `confidentiality` additionally blocks reading kernel memory; `none`
        disables kernel lockdown and is required for unsigned
        `boot.extraModulePackages` on the default shared kernel or writable
        debugfs interfaces. Linux cannot lower `lockdown=` via an extra
        `boot.kernelParams` entry, so set this option instead.
      '';
    };
    graphics.enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Configure `hardware.graphics` with Aurora's pre-built Mesa, RustiCL,
        Lavapipe, and AVD VA-API driver, plus Apple Silicon GPU udev metadata.
      '';
    };
    audio.enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Configure PipeWire, WirePlumber, Aurora's ALSA UCM profiles,
        `speakerguardd-v2`, and `aurora-speaker-upgrade` directly from Aurora's
        pre-built packages while keeping `speakersafetyd.service` masked.
      '';
    };
    firmware.enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Enable Aurora's initrd/runtime ESP vendor firmware handoff, AVD
        firmware, wireless regulatory database, and macOS Wi-Fi firmware sync.
      '';
    };
    platform.enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Install Aurora's hardware tools and rules (`aurora-bless`,
        `aurora-nvram`, `aurora-kbd-light`, `aurora-panel-nits`, M5 sleep
        policy, Neo Wi-Fi config, power defaults, mTHP tmpfiles, and udev
        rules).
      '';
    };
    packages = {
      aura = lib.mkOption {
        type = lib.types.package;
        default = auroraPkgs.m1n1;
        readOnly = true;
        description = "Aurora's binary-cached Stage 2 loader (`aura` / `m1n1`).";
      };
      uboot = lib.mkOption {
        type = lib.types.package;
        default = auroraPkgs.uboot-asahi;
        readOnly = true;
        description = "Aurora's binary-cached Apple Silicon U-Boot build.";
      };
      kernel = lib.mkOption {
        type = lib.types.package;
        default = kernelPkgs.kernel;
        readOnly = true;
        description = "Selected Aurora kernel derivation (Testing or Edge).";
      };
      mesa = lib.mkOption {
        type = lib.types.package;
        default = mesaPkg;
        readOnly = true;
        description = "Selected Aurora Mesa derivation (Testing or Edge).";
      };
    };
  };

  config = lib.mkMerge [
    {
      nixpkgs.hostPlatform = lib.mkDefault "aarch64-linux";
      assertions = [
        {
          assertion = !(config.aurora ? desktop);
          message = "Do not import both aurora.nixosModules.hardware and aurora.nixosModules.default; use hardware alone when bringing your own nixpkgs, or default with Aurora's pinned nixpkgs and overlay.";
        }
        {
          assertion = !cfg.firmware.enable || minAvdFirmware == null || lib.versionAtLeast avdFirmware.version minAvdFirmware;
          message = "This kernel needs aurora-avd-firmware ${toString minAvdFirmware} or later (found ${avdFirmware.version}).";
        }
        {
          assertion = !cfg.audio.enable || (auroraSpeakerPkgs.speakerguardd-v2.passthru.dualInterface or false);
          message = "aurora.hardware.audio requires speakerguardd-v2 RC8.2 or later (dual-interface kernel).";
        }
        {
          assertion = !cfg.audio.enable || (auroraPkgs.asahi-audio.noSpeakerGraphs or false);
          message = "aurora.hardware.audio requires Aurora's aurora-audio (>= 4.1-18) with legacy speaker graphs removed.";
        }
      ];
    }

    (lib.mkIf (cfg.kernel.enable || cfg.firmware.enable) {
      # Apple silicon Macs have no ACPI TPM and the shared kernel has no
      # tpm-tis / tpm-crb drivers.
      boot.initrd.systemd.tpm2.enable = lib.mkDefault false;
    })
    (lib.mkIf ((cfg.kernel.enable || cfg.firmware.enable)
      && (options.boot.initrd.systemd.enable.type.name or null) == "bool") {
      # On nixpkgs releases that still offer scripted stage-1 (<= 26.05),
      # enable systemd stage-1 so aurora-vendor-firmware runs in initrd.
      # NixOS 26.11+ removed scripted initrd and always uses systemd stage-1.
      boot.initrd.systemd.enable = lib.mkDefault true;
    })

    (lib.mkIf cfg.substituter.enable {
      nix.settings.extra-substituters = [ "https://pkgs.aurorasilicon.org/nixos-aurora/cache" ];
      nix.settings.extra-trusted-public-keys = [ (lib.removeSuffix "\n" (builtins.readFile ../keys/cache.pub)) ];
      nix.settings.http-connections = lib.mkDefault 8;
    })

    (lib.mkIf cfg.kernel.enable {
      boot.kernelPackages = lib.mkDefault kernelPkgs;
      boot.loader.efi.canTouchEfiVariables = lib.mkDefault false;
      boot.initrd.includeDefaultModules = lib.mkDefault false;
      boot.initrd.kernelModules = [ "apple-mailbox" "nvme_apple" ];
      boot.initrd.compressor = lib.mkDefault "zstd";
      boot.initrd.compressorArgs = lib.mkDefault [ "-1" "-T0" ];
      boot.initrd.availableKernelModules = [
        "apple-mailbox" "apple_nvmem_spmi" "nvme_apple" "pinctrl-apple-gpio"
        "macsmc" "macsmc-power" "macsmc-input" "macsmc-hwmon" "macsmc-reboot"
        "i2c-pasemi-platform" "tps6598x" "sn201202x" "thunderbolt_apple" "apple-dart" "dwc3"
        "dwc3-apple" "dwc3-of-simple" "xhci-pci" "pcie-apple" "gpio_macsmc" "phy-apple-atc"
        "nvmem_apple_efuses" "spi-apple" "spi-hid-apple" "spi-hid-apple-of"
        "rtc-macsmc" "spmi-apple-controller" "apple-dockchannel" "dockchannel-hid"
        "apple-rtkit-helper" "usb-storage" "xhci-plat-hcd" "usbhid" "hid_generic" "hid-apple"
        # Common vendor USB keyboard and wireless receiver HID drivers omitted by
        # includeDefaultModules = false (e.g. Logitech Unifying/Bolt receivers
        # cannot be driven by hid-generic during early LUKS unlock).
        "hid-logitech-dj" "hid-logitech-hidpp" "hid-logitech" "hid-cherry" "hid-microsoft"
        "hid-corsair" "hid-holtek-kbd" "hid-chicony" "hid-redragon" "hid-multitouch"
        "hid-steelseries" "hid-macally"
        "nvme" "virtio_blk" "virtio_pci" "virtio_scsi" "btrfs" "ext4" "vfat"
        "nls_cp437" "nls_iso8859-1" "snd-seq"
        # The display chain, its PMP, its display audio DMA controller
        # (apple-admac) and every external display's Type-C and DP PHY. An
        # external DCP whose PHY or PMP only reaches it from the root gives up
        # at the deferred probe timeout (before a LUKS passphrase is typed, or
        # while the initrd still runs) and leaves its display off; an unbound
        # display ADMAC holds T8152's isochronous DART in RPM_ACTIVE and fails
        # dcp_iboot_wait_audio_dma_idle() with -EBUSY.
        "apple-admac" "apple-pmp" "mux-apple-display-crossbar" "appledrm" "phy-ti-cd2e22"
        "phy-apple-dptx" "atc-t6050-dp" "phy-apple-t6040-usb2"
      ] ++ lib.optionals (!cfg.edge) [
        # Enabled in the Testing kernel config but not yet in kernel/edge/config;
        # modules-closure.sh fails if an unavailable module is listed.
        "hid-lenovo" "hid-topre" "hid-asus" "hid-razer" "hid-hyperx" "hid-rapoo"
      ];
      # nixpkgs always lists atkbd and cpufreq_schedutil; this kernel has no
      # PS/2 driver and builds schedutil in, so leaving them degrades
      # systemd-modules-load.service at boot.
      environment.etc."modules-load.d/nixos.conf".source = lib.mkForce (pkgs.writeText "nixos.conf"
        (lib.concatStringsSep "\n" (lib.subtractLists [ "atkbd" "cpufreq_schedutil" ] config.boot.kernelModules) + "\n"));
      boot.kernelParams = lib.mkBefore [ "user4k=on" ];
      environment.systemPackages = [ userpagesPkg ];
      system.systemBuilderCommands = ''
        echo ${toString (config.boot.kernelPackages.kernel.auroraDtbAbi or 0)} > $out/aurora-dtb-abi
      '';
    })

    (lib.mkIf (cfg.kernel.enable && cfg.lockdown != "none") {
      boot.kernelParams = [ "lockdown=${cfg.lockdown}" ];
      assertions = [
        {
          assertion = config.boot.extraModulePackages == [ ]
            || (config.boot.kernelPackages.kernel.auroraModuleCertificates or true);
          message = "aurora.hardware.lockdown = \"${cfg.lockdown}\": the shared Aurora kernel refuses unsigned modules in "
            + "boot.extraModulePackages (-EKEYREJECTED). Build the kernel from source instead "
            + "(boot.kernelPackages = lib.mkForce (pkgs.linuxPackagesFor config.aurora.hardware.packages.kernel.fromSource);) "
            + "or disable lockdown (aurora.hardware.lockdown = \"none\";).";
        }
      ];
    })

    (lib.mkIf cfg.graphics.enable {
      hardware.graphics = {
        enable = lib.mkDefault true;
        # Beat NixOS graphics.nix mkDefault (1000) while letting user settings (100) win.
        package = lib.mkOverride 900 mesaPkg;
        extraPackages = [ rusticlPkg lavapipePkg auroraPkgs.libvaV4l2RequestAvd ];
      };
      services.udev.packages = [
        (pkgs.writeTextFile {
          name = "aurora-gpu-switcheroo-hwdb";
          destination = "/lib/udev/hwdb.d/60-aurora-gpu-switcheroo.hwdb";
          text = builtins.readFile ./60-aurora-gpu-switcheroo.hwdb;
        })
        (pkgs.writeTextFile {
          name = "aurora-gpu-render-only-rules";
          destination = "/lib/udev/rules.d/62-aurora-gpu-render-only.rules";
          text = builtins.readFile ./62-aurora-gpu-render-only.rules;
        })
      ];
      systemd.services.aurora-gpu-ready = {
        description = "Wait for Apple GPU render node";
        unitConfig.DefaultDependencies = false;
        after = [ "systemd-udevd.service" "local-fs.target" "aurora-vendor-firmware.service" ];
        before = [ "display-manager.service" "plasmalogin.service" "greetd.service" "plymouth-quit.service" "shutdown.target" ];
        conflicts = [ "shutdown.target" ];
        wantedBy = [ "graphical.target" ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${gpuReady}";
          StandardInput = "null";
          StandardOutput = "journal";
          StandardError = "journal";
        };
      };
      systemd.services.plasmalogin = lib.mkIf plasmaLogin gpuReadyGate;
      systemd.services.display-manager = lib.mkIf (dmEnabled && !plasmaLogin) gpuReadyGate;
      systemd.services.greetd = lib.mkIf greetdEnabled gpuReadyGate;
      systemd.services.plymouth-quit = lib.mkIf (config.boot.plymouth.enable or false) {
        after = [ "aurora-gpu-ready.service" ];
      };
    })

    (lib.mkIf cfg.audio.enable {
      services.pipewire = {
        enable = lib.mkDefault true;
        alsa.enable = lib.mkDefault true;
        pulse.enable = lib.mkDefault true;
        package = lib.mkDefault auroraPkgs.aurora-pipewire;
        wireplumber.enable = lib.mkDefault true;
        wireplumber.configPackages = [ auroraPkgs.asahi-audio ];
        extraLv2Packages = [ auroraSpeakerPkgs.speakerguardd-v2 ];
      };
      environment.variables.ALSA_CONFIG_UCM2 = lib.mkDefault ucmDir;
      # As in audio.nix: libpulse waits for pipewire-pulse.
      environment.etc."pulse/client.conf" = lib.mkIf
        (config.services.pipewire.pulse.enable && !config.services.pulseaudio.enable)
        { text = lib.mkDefault "autospawn = no\n"; };
      environment.pathsToLink = [ "/lib/lv2" ];
      environment.systemPackages = [
        auroraPkgs.aurora-alsa-utils
        auroraSpeakerPkgs.speakerguardd-v2
        auroraSpeakerPkgs.aurora-speaker-upgrade
        auroraSpeakerPkgs.aurora-speaker-stack
      ];
      systemd.packages = [
        auroraSpeakerPkgs.speakerguardd-v2
        auroraSpeakerPkgs.aurora-speaker-upgrade
      ];
      systemd.services.speakersafetyd.enable = lib.mkDefault false;
      systemd.services.speakerguardd-v2 = { wantedBy = [ "multi-user.target" ]; path = speakerTools; };
      systemd.services.speakerguardd-v2-provision.path = speakerTools;
      systemd.services.speakerguardd-v2-selfcheck.path = speakerTools;
      systemd.services.speakerguardd-v2-switchtest.path = speakerTools;
      systemd.services.speakerguardd-v2-seat.path = speakerTools;
      systemd.services.speakerguardd-v2-sleep = { wantedBy = [ "sleep.target" ]; path = speakerTools; };
      systemd.paths.speakerguardd-v2-seat.wantedBy = [ "multi-user.target" ];
      systemd.user.services.speakerguardd-v2-graph = { wantedBy = [ "pipewire.service" ]; path = speakerTools; };
      systemd.user.services.speakerguardd-v2-session = { wantedBy = [ "pipewire.service" ]; path = speakerTools; };
      systemd.user.services.speakerguardd-v2-ready = { wantedBy = [ "graphical-session-pre.target" ]; path = speakerTools; };
      systemd.services.aurora-speaker-upgrade = {
        wantedBy = [ "multi-user.target" ];
        path = [ auroraPkgs.aurora-alsa-utils pkgs.util-linux pkgs.systemd ];
      };
    })

    (lib.mkIf cfg.firmware.enable {
      hardware.enableRedistributableFirmware = lib.mkDefault true;
      hardware.wirelessRegulatoryDatabase = lib.mkDefault true;
      # A host may already supply the same AVD filenames (see platform.nix).
      hardware.firmware = lib.mkBefore [ avdFirmware ];
      boot.kernelParams = [ "firmware_class.path=/run/aurora-firmware/vendorfw" ];
      system.activationScripts.auroraFirmwarePath = lib.mkIf config.boot.kernel.enable {
        deps = [ "udevd" ];
        text = ''
          ${pkgs.runtimeShell} ${../firmware/restore-search-path.sh}
        '';
      };
      boot.blacklistedKernelModules = [
        "aop" "mt7932-fullmac" "mt7932_bt_pcie" "dockchannel-hid"
        "brcmfmac" "hci_bcm4377" "apple_z2" "aop_als"
      ];
      boot.initrd.availableKernelModules = [
        "vfat" "nvme_apple" "apple-mailbox" "aop" "mt7932-fullmac" "mt7932_bt_pcie" "dockchannel-hid"
      ];
      boot.initrd.systemd.services.aurora-vendor-firmware = {
        description = "Extract this Mac's vendor firmware before peripheral admission";
        wantedBy = [ "initrd.target" ];
        after = [ "systemd-udevd.service" "systemd-udev-trigger.service" ];
        wants = [ "systemd-udevd.service" "systemd-udev-trigger.service" ];
        before = [ "sysroot.mount" "cryptsetup-pre.target" ];
        serviceConfig.Type = "oneshot";
        serviceConfig.ExecStart = "${loadFirmware}/bin/aurora-load-vendor-firmware";
      };
      boot.initrd.systemd.storePaths = [ loadFirmware extractFirmware admission ] ++ map lib.getBin firmwareTools;
      systemd.services.aurora-vendor-firmware = {
        description = "Maintain Aurora per-device firmware handoff";
        wantedBy = [ "multi-user.target" ];
        after = [ "local-fs.target" ];
        before = [ "bluetooth.service" ];
        serviceConfig.Type = "oneshot";
        serviceConfig.RemainAfterExit = true;
        serviceConfig.ExecStart = "${loadFirmware}/bin/aurora-load-vendor-firmware runtime";
      };
      environment.systemPackages = [ auroraPkgs.aurora-wifi-firmware ];
      systemd.packages = [ auroraPkgs.aurora-wifi-firmware ];
      systemd.services.aurora-wifi-firmware.wantedBy = [ "multi-user.target" ];
    })

    (lib.mkIf cfg.platform.enable {
      environment.systemPackages = [
        auroraPkgs.aurora-bless
        auroraPkgs.aurora-nvram
        auroraPkgs.aurora-stub-tools
        auroraPkgs.aurora-kbd-light
        auroraPkgs.aurora-panel-nits
      ];
      environment.etc."aurora/channel".text = lib.mkDefault "beta\n";
      environment.loginShellInit = builtins.readFile ./upgrade-offer-snippet.sh;
      systemd.packages = [
        auroraPkgs.aurora-stub-tools
        auroraPkgs.aurora-kbd-light
        auroraPkgs.aurora-panel-nits
        auroraPkgs.aurora-m5-platform-config
      ];
      systemd.services.aurora-stub-finish.wantedBy = [ "multi-user.target" ];
      services.udev.packages = [
        auroraPkgs.aurora-kbd-light
        auroraPkgs.aurora-panel-nits
        (pkgs.writeTextFile {
          name = "aurora-dmi-id-rules";
          destination = "/lib/udev/rules.d/61-aurora-dmi-id.rules";
          text = builtins.replaceStrings [ "@sed@" ] [ "${pkgs.gnused}/bin/sed" ]
            (builtins.readFile ./61-aurora-dmi-id.rules);
        })
        (pkgs.writeTextFile {
          name = "aurora-dmi-vendor-hwdb";
          destination = "/lib/udev/hwdb.d/60-aurora-dmi-vendor.hwdb";
          text = builtins.readFile ./60-aurora-dmi-vendor.hwdb;
        })
        (pkgs.writeTextFile {
          name = "aurora-trackpad-clicks-rules";
          destination = "/lib/udev/rules.d/64-aurora-trackpad-clicks.rules";
          text = builtins.readFile ./64-aurora-trackpad-clicks.rules;
        })
        (pkgs.writeTextFile {
          name = "aurora-hide-apple-partitions-rules";
          destination = "/lib/udev/rules.d/85-aurora-hide-apple-partitions.rules";
          text = builtins.readFile ./85-aurora-hide-apple-partitions.rules;
        })
        accelRules
      ];
      systemd.tmpfiles.packages = [ mthp2mTmpfiles ];
      users.groups.accel = { };
      systemd.services.aurora-accel-permissions = {
        description = "Apply udev permissions to existing /dev/accel nodes";
        wantedBy = [ "multi-user.target" ];
        after = [ "systemd-udevd.service" ];
        restartTriggers = [ accelRules ];
        unitConfig.ConditionPathExistsGlob = "/dev/accel/accel*";
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = [
            "${udevadm} control --reload"
            "${udevadm} trigger --action=add --subsystem-match=accel --settle"
          ];
        };
      };
      systemd.services.aurora-kbd-light.wantedBy = [ "multi-user.target" ];
      systemd.user.services.aurora-display-light.wantedBy = [ "graphical-session.target" ];
      systemd.services.aurora-m5-sleep-policy.wantedBy = [ "sysinit.target" ];
      systemd.services.aurora-power-defaults = {
        description = "Apple silicon power defaults";
        unitConfig = {
          ConditionFirmware = "device-tree-compatible(apple,arm-platform)";
          DefaultDependencies = false;
        };
        wantedBy = [ "sysinit.target" ];
        after = [ "systemd-sysctl.service" ];
        before = [ "sysinit.target" "aurora-power-modes.service" "shutdown.target" ];
        conflicts = [ "shutdown.target" ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = [
            "-${pkgs.runtimeShell} -c 'echo powersupersave > /sys/module/pcie_aspm/parameters/policy'"
            "${pkgs.procps}/bin/sysctl -q -w kernel.sched_util_clamp_min_rt_default=0"
          ];
        };
      };
      environment.etc."NetworkManager/conf.d/80-aurora-neo-mt7932.conf".source =
        "${auroraPkgs.aurora-neo-platform-config}/lib/NetworkManager/conf.d/80-aurora-neo-mt7932.conf";
    })
  ];
}
