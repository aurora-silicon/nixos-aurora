{ config, lib, pkgs, ... }:
let
  avdFirmware = pkgs.aurora-avd-firmware;
  # The oldest avd-fw the booted kernel's device trees work with (pkgs/kernel.nix).
  minAvdFirmware = config.boot.kernelPackages.kernel.auroraMinAvdFirmware or null;
  # /dev/accel (the Neural Engine) for the accel group and the local
  # session user, instead of systemd's mode 0666; with or without
  # aurora.ane. Same rule as Fedora's aurora-platform-core and ALARM's
  # aurora-system-fixes.
  accelRules = pkgs.writeTextFile {
    name = "aurora-accel-rules";
    destination = "/lib/udev/rules.d/70-aurora-accel.rules";
    text = builtins.readFile ./70-aurora-accel.rules;
  };
  # Apple Silicon 16 KiB page kernels: demote 32 MiB PMD THP to madvise,
  # enable 2 MiB contpte mTHP unconditionally, and cap khugepaged empty-PTE
  # collapse at 256 (leaving global THP and 64 KiB mTHP untouched for user4k).
  # Same drop-in as Fedora's aurora-platform-core, ALARM's aurora-system-fixes,
  # and Debian's aurora-system-fixes.
  mthp2mTmpfiles = pkgs.writeTextFile {
    name = "aurora-mthp-2m";
    destination = "/lib/tmpfiles.d/99-aurora-mthp-2m.conf";
    text = builtins.readFile ./99-aurora-mthp-2m.conf;
  };
  udevadm = "${config.systemd.package}/bin/udevadm";
in {
  hardware.bluetooth.enable = lib.mkDefault true;
  # BlueZ 5.87 includes the empty default-parameter transaction fix.
  assertions = [ {
    assertion = lib.versionAtLeast pkgs.bluez.version "5.87";
    message = "Aurora requires BlueZ >= 5.87 (empty default system config fix).";
  } {
    assertion = minAvdFirmware == null || lib.versionAtLeast avdFirmware.version minAvdFirmware;
    message = "This kernel needs aurora-avd-firmware ${toString minAvdFirmware} or later, "
      + "whose v4 image fits the T8122 CM3 SRAM window at +0x90000 (linux#2586); "
      + "with ${avdFirmware.version} the M3 video decoder fails to probe.";
  } ];
  # The Touch Bar of the 13-inch M1 and M2 MacBook Pros (J293, J493), as Fedora
  # (aurora-platform requires tiny-dfr) and ALARM (in every image) ship it.
  # tiny-dfr's udev rule starts it only when a Touch Bar display appears, so
  # it stays inert on every other Mac.
  hardware.apple.touchBar.enable = lib.mkDefault true;
  hardware.enableRedistributableFirmware = lib.mkDefault true;
  # nixos-apple-silicon also adds pkgs.avd-fw. At equal package priority
  # NixOS keeps the first copy, so put the kernel-checked package first.
  hardware.firmware = lib.mkBefore [ avdFirmware ];
  services.upower.enable = lib.mkDefault true;
  # aurora-kbd-light writes sysfs directly. Give the system daemon UPower
  # 1.91.6's LED monitor and event fixes while retaining the macsmc fork.
  services.upower.package = lib.mkDefault (if pkgs.upower.version != "1.91.5" then pkgs.upower else
    pkgs.upower.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ [
        ../patches/upower/0001-kbd-backlight-clamp-brightness.patch
        ../patches/upower/0002-kbd-backlight-external-changes.patch
        ../patches/upower/0003-kbd-backlight-init-fd.patch
      ];
      postConfigure = (old.postConfigure or "") + ''
        meson test --list | grep kbd-backlight-watch
      '';
    }));
  hardware.wirelessRegulatoryDatabase = lib.mkDefault true;
  # speakersafetyd does not run by default: nixos-apple-silicon's sound module
  # adds its unit (overlay.nix ships that attribute empty and keeps nixpkgs'
  # build as speakersafetyd-nixpkgs), and this masks speakersafetyd.service.
  # Setting aurora.speakers.stack = "speakersafetyd" unmasks and wires it.
  systemd.services.speakersafetyd.enable = lib.mkDefault false;
  services.udev.packages = [
    # Keep the firmware's product name unchanged in ID_MODEL (hostnamed's
    # hardware model): udev turns parentheses into underscores in $attr{}.
    (pkgs.writeTextFile {
      name = "aurora-dmi-id-rules";
      destination = "/lib/udev/rules.d/61-aurora-dmi-id.rules";
      text = builtins.replaceStrings [ "@sed@" ] [ "${pkgs.gnused}/bin/sed" ]
        (builtins.readFile ./61-aurora-dmi-id.rules);
    })
    # Name the DMI vendor "Apple" instead of "Apple Inc." for hostnamed.
    (pkgs.writeTextFile {
      name = "aurora-dmi-vendor-hwdb";
      destination = "/lib/udev/hwdb.d/60-aurora-dmi-vendor.hwdb";
      text = builtins.readFile ./60-aurora-dmi-vendor.hwdb;
    })
    # Name Apple Silicon platform GPUs for switcheroo-control instead of
    # falling back to "Unknown Graphics Controller".
    (pkgs.writeTextFile {
      name = "aurora-gpu-switcheroo-hwdb";
      destination = "/lib/udev/hwdb.d/60-aurora-gpu-switcheroo.hwdb";
      text = builtins.readFile ./60-aurora-gpu-switcheroo.hwdb;
    })
    # The GPU card only renders (the display is the apple-drm card): tag it
    # mutter-device-ignore so mutter stops failing to open it at every login.
    (pkgs.writeTextFile {
      name = "aurora-gpu-render-only-rules";
      destination = "/lib/udev/rules.d/62-aurora-gpu-render-only.rules";
      text = builtins.readFile ./62-aurora-gpu-render-only.rules;
    })
    # Trackpad clicks from the host, as macOS does, where the MTP trackpad
    # has a haptic actuator (hid_magicmouse haptic_press).
    (pkgs.writeTextFile {
      name = "aurora-trackpad-clicks-rules";
      destination = "/lib/udev/rules.d/64-aurora-trackpad-clicks.rules";
      text = builtins.readFile ./64-aurora-trackpad-clicks.rules;
    })
    # Hide internal Apple Silicon system and APFS partitions from desktop
    # file managers and docks while leaving external APFS drives visible.
    (pkgs.writeTextFile {
      name = "aurora-hide-apple-partitions-rules";
      destination = "/lib/udev/rules.d/85-aurora-hide-apple-partitions.rules";
      text = builtins.readFile ./85-aurora-hide-apple-partitions.rules;
    })
    accelRules
  ];
  systemd.tmpfiles.packages = [ mthp2mTmpfiles ];
  users.groups.accel = { };
  # A switch gives an existing /dev/accel node the rule's group and mode, not
  # only the next boot: NixOS restarts udevd when the rules change but replays
  # no events, and only an add event reapplies GROUP and MODE (a change event
  # does not). Fedora (%posttrans) and ALARM (a pacman hook) do the same.
  systemd.services.aurora-accel-permissions = {
    description = "Apply the /dev/accel permissions to existing nodes";
    wantedBy = [ "multi-user.target" ];
    after = [ "systemd-udevd.service" "systemd-udev-trigger.service" ];
    restartTriggers = [ accelRules ];
    unitConfig.ConditionPathExists = "/run/udev/control";
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = [
        "-${udevadm} control --reload"
        "-${udevadm} trigger --action=add --subsystem-match=accel --settle"
      ];
    };
  };
  # Power defaults for every Apple silicon Mac, the same unit as Fedora's
  # aurora-platform-core and ALARM's aurora-system-fixes. Neither setting
  # depends on the SoC. To keep the kernel's defaults:
  #   systemd.services.aurora-power-defaults.enable = false;
  systemd.services.aurora-power-defaults = {
    description = "Apple silicon power defaults";
    unitConfig = {
      ConditionFirmware = "device-tree-compatible(apple,arm-platform)";
      DefaultDependencies = false;
    };
    wantedBy = [ "sysinit.target" ];
    after = [ "systemd-sysctl.service" ];
    # aurora-power-modes records the values it finds at start as the boot
    # baseline and puts them back outside Power Saver, so they must be these.
    before = [ "sysinit.target" "aurora-power-modes.service" "shutdown.target" ];
    conflicts = [ "shutdown.target" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = [
        # PCIe ASPM with the L1.1 and L1.2 substates. The kernel enables them
        # per link, only where both ends advertise the substates, and keeps
        # the states a driver or the host bridge took away for hardware
        # errata off (the BCM4377 Bluetooth link; pcie-apple's tunnel root
        # ports and T6050 adopted ports). The default policy leaves the
        # substates off everywhere. A kernel booted with pcie_aspm=off
        # refuses the write; "-" lets the sysctl below run anyway.
        "-${pkgs.runtimeShell} -c 'echo powersupersave > /sys/module/pcie_aspm/parameters/policy'"
        # Realtime threads (threaded IRQs, PipeWire's data loop) get no
        # utilization floor, so they no longer run their CPU at its top clock
        # whenever they run; schedutil still raises the clock for the work
        # they do. The kernel's default is 1024.
        "${pkgs.procps}/bin/sysctl -q -w kernel.sched_util_clamp_min_rt_default=0"
      ];
    };
  };
  environment.etc."NetworkManager/conf.d/80-aurora-neo-mt7932.conf".source =
    "${pkgs.aurora-neo-platform-config}/lib/NetworkManager/conf.d/80-aurora-neo-mt7932.conf";
  # The choice of the MacBook Neo's Wi-Fi driver. The service is there on every Mac
  # but does nothing without the ticket that "aurora-wifi-driver softmac" writes.
  environment.systemPackages = [ pkgs.aurora-neo-platform-config ];
  systemd.packages = [ pkgs.aurora-neo-platform-config ];
  systemd.services.aurora-wifi-driver = {
    wantedBy = [ "multi-user.target" ];
    restartIfChanged = false;
    stopIfChanged = false;
  };
}
