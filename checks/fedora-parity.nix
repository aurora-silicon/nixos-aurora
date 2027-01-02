{ pkgs, nixpkgs, self }:
let
  inherit (nixpkgs) lib;
  profiles = lib.attrValues self.nixosConfigurations;
  hasPatch = package: lib.any (patch: lib.hasSuffix "-alsactl-skip-locked-controls.patch" (toString patch))
    (package.patches or [ ]);
  failures = lib.concatMap (value: let inherit (value) config; in
    lib.mapAttrsToList (name: _: "${config.aurora.desktop}: ${name}")
      (lib.filterAttrs (_: passed: !passed) {
        "ALSA restore skips controls owned by another process" = hasPatch value.pkgs.alsa-utils
          && lib.elem value.pkgs.alsa-utils config.environment.systemPackages;
        "the Touch Bar runs tiny-dfr, as on Fedora and ALARM" = config.hardware.apple.touchBar.enable
          && lib.elem config.hardware.apple.touchBar.package config.services.udev.packages
          && lib.elem config.hardware.apple.touchBar.package config.systemd.packages;
        "Aurora artwork is installed on every profile" =
          lib.elem value.pkgs.aurora-logos config.environment.systemPackages;
        "Plasma About uses the immutable Aurora logo" = config.aurora.desktop != "kde"
          || lib.elem "LogoPath=${value.pkgs.aurora-logos}/share/pixmaps/system-logo-white.png"
            (lib.splitString "\n" config.environment.etc."xdg/kcm-about-distrorc".text);
        "a stalled reboot or kexec is reset by the hardware watchdog within its 178 s range" =
          config.systemd.settings.Manager.RebootWatchdogSec == "2min"
          && config.systemd.settings.Manager.KExecWatchdogSec == "2min";
        "shutdown and user-session stop timeouts are bounded, as on Fedora, ALARM, and Debian" =
          config.systemd.settings.Manager.DefaultTimeoutStopSec == "15s"
          && config.systemd.settings.Manager.DefaultTimeoutAbortSec == "10s"
          # Device waits only bound boot; a short one fails slow disks and VMs.
          && !(config.systemd.settings.Manager ? DefaultDeviceTimeoutSec)
          && lib.hasInfix "DefaultTimeoutStopSec=10s"
            config.environment.etc."systemd/user.conf.d/90-aurora-shutdown-timeouts.conf".text
          && lib.hasInfix "DefaultTimeoutAbortSec=5s"
            config.environment.etc."systemd/user.conf.d/90-aurora-shutdown-timeouts.conf".text;
        "systemd mount-monitor burst is raised to 50 to avoid early-boot stalls, as on Fedora, ALARM, and Debian" =
          lib.hasInfix "[Manager]"
            config.environment.etc."systemd/system.conf.d/90-aurora-mount-ratelimit.conf".text
          && lib.hasInfix "ManagerEnvironment=SYSTEMD_DEFAULT_MOUNT_RATE_LIMIT_BURST=50"
            config.environment.etc."systemd/system.conf.d/90-aurora-mount-ratelimit.conf".text;
        "power defaults (ASPM powersupersave, no RT utilization floor) on every Apple silicon Mac, as on Fedora and ALARM" =
          config.systemd.services.aurora-power-defaults.enable
          && lib.elem "sysinit.target" config.systemd.services.aurora-power-defaults.wantedBy
          && config.systemd.services.aurora-power-defaults.unitConfig.ConditionFirmware
            == "device-tree-compatible(apple,arm-platform)";
        "aurora-power-modes runs beside aurora-power-budget with its commented /etc/aurora/power-modes.conf, as on Fedora and ALARM" =
          !config.aurora.powerBudget.enable
          || (config.systemd.services.aurora-power-modes.enable
            && config.systemd.services.aurora-power-modes.wantedBy == [ "multi-user.target" ]
            && config.environment.etc ? "aurora/power-modes.conf");
        "the Mission Control key opens the GNOME overview, as on Fedora and ALARM" =
          config.aurora.desktop != "gnome"
          || lib.hasInfix "[org.gnome.shell.keybindings]\ntoggle-overview=['XF86LaunchA']"
            config.services.desktopManager.gnome.extraGSettingsOverrides;
        "aurora-gnome-topbar splits the GNOME clock around display cutouts, as on Fedora and ALARM" =
          config.aurora.desktop != "gnome"
          || (lib.elem value.pkgs.aurora-gnome-topbar config.environment.systemPackages
            && lib.hasInfix "enabled-extensions=['aurora-topbar@aurorasilicon.org']"
              config.services.desktopManager.gnome.extraGSettingsOverrides
            && lib.any (db: (db.lockAll or false)
              && (db.settings."org/gnome/shell".disable-user-extensions or true) == false
              && lib.elem "aurora-topbar@aurorasilicon.org"
                (db.settings."org/gnome/shell".enabled-extensions or [ ]))
              config.programs.dconf.profiles.gdm.databases
            && lib.elem "graphical-session-pre.target"
              config.systemd.user.services.aurora-gnome-topbar-enable.wantedBy
            && lib.elem "org.gnome.Shell@user.service"
              config.systemd.user.services.aurora-gnome-topbar-enable.before
            && lib.any (lib.hasInfix "aurora-gdm-monitors-sync")
              (config.systemd.services.display-manager.serviceConfig.ExecStartPre or [ ]));
        "GNOME installs include the Extensions app, as on Fedora, ALARM and Debian" =
          config.aurora.desktop != "gnome"
          || (if value.pkgs ? gnome-extensions-app
            then lib.elem value.pkgs.gnome-extensions-app config.environment.systemPackages
            else lib.elem value.pkgs.gnome-shell config.environment.systemPackages
              && lib.versionOlder value.pkgs.gnome-shell.version "51"
              && !(lib.elem "-Dextensions_app=false" (value.pkgs.gnome-shell.mesonFlags or [ ])));
        "/dev/accel is group accel, mode 0660, with the session user's ACL, without aurora.ane, as on Fedora and ALARM" =
          config.users.groups ? accel
          && lib.any (package: (package.name or "") == "aurora-accel-rules"
            && lib.hasInfix ''GROUP="accel", MODE="0660", TAG+="uaccess"'' (package.text or ""))
            config.services.udev.packages
          && config.systemd.services.aurora-accel-permissions.enable
          && lib.elem "multi-user.target" config.systemd.services.aurora-accel-permissions.wantedBy;
        "16 KiB kernels demote 32 MiB PMD THP to madvise, enable 2 MiB contpte mTHP, and cap khugepaged max_ptes_none at 256, as on Fedora, ALARM and Debian" =
          lib.any (package: (package.name or "") == "aurora-mthp-2m"
            && lib.hasInfix "w- /sys/kernel/mm/transparent_hugepage/hugepages-32768kB/enabled - - - - madvise" (package.text or "")
            && lib.hasInfix "w- /sys/kernel/mm/transparent_hugepage/hugepages-2048kB/enabled - - - - always" (package.text or "")
            && lib.hasInfix "w- /sys/kernel/mm/transparent_hugepage/khugepaged/max_ptes_none - - - - 256" (package.text or ""))
            config.systemd.tmpfiles.packages;
        "low-RAM (<= 9 GiB) memory diet tunes mTHP, glibc arenas, volatile journald, and desktop indexers, as on Fedora, ALARM and Debian" =
          config.systemd.services.aurora-mem-8gb.enable
          && config.systemd.services.aurora-mem-8gb.unitConfig.ConditionMemory == "<=9G"
          && config.systemd.services.aurora-journald-8gb.enable
          && config.systemd.services.aurora-journald-8gb.unitConfig.ConditionMemory == "<=9G"
          && config.environment.etc ? "systemd/system-environment-generators/50-aurora-mem-8gb"
          && config.environment.etc ? "systemd/user-environment-generators/50-aurora-mem-8gb"
          && lib.all (unit:
            builtins.hasAttr unit config.systemd.user.units
            && lib.hasInfix "ConditionMemory=|>9G" config.systemd.user.units.${unit}.text)
            [ "kde-baloo.service" "localsearch-3.service" "tracker-miner-fs-3.service" ];
        "trackpad clicks come from the host where the MTP trackpad has an actuator, as on Fedora and ALARM" =
          lib.any (package: (package.name or "") == "aurora-trackpad-clicks-rules") config.services.udev.packages;
        "internal Apple Silicon system and APFS partitions are hidden from udisks2 on every profile, as on Fedora and ALARM" =
          lib.any (package: (package.name or "") == "aurora-hide-apple-partitions-rules"
            && lib.hasInfix ''ATTRS{transport}=="apple-nvme"'' (package.text or "")
            && lib.hasInfix ''ENV{UDISKS_IGNORE}="1"'' (package.text or ""))
            config.services.udev.packages;
        "early display audio carries the sequencer" = lib.elem "snd-seq" config.boot.initrd.availableKernelModules;
        "USB-C keyboards have their controller and HID drivers before root unlock" =
          lib.all (m: lib.elem m config.boot.initrd.availableKernelModules)
            [ "dwc3-apple" "xhci-plat-hcd" "xhci-pci" "usbhid" "hid-apple"
              "hid-logitech-dj" "hid-logitech-hidpp" "hid-logitech" "hid-cherry"
              "hid-microsoft" "hid-corsair" "hid-holtek-kbd" "hid-chicony"
              "hid-redragon" "hid-multitouch" "hid-steelseries" "hid-macally" ]
          && (if config.aurora.edge.enable
            then lib.all (m: !(lib.elem m config.boot.initrd.availableKernelModules))
              [ "hid-lenovo" "hid-topre" "hid-asus" "hid-razer" "hid-hyperx" "hid-rapoo" ]
            else lib.all (m: lib.elem m config.boot.initrd.availableKernelModules)
              [ "hid-lenovo" "hid-topre" "hid-asus" "hid-razer" "hid-hyperx" "hid-rapoo" ]);
        "the Type-C port controllers find their USB4 router in the initrd" =
          lib.all (m: lib.elem m config.boot.initrd.availableKernelModules) [ "tps6598x" "thunderbolt_apple" ];
        "bolt authorizes USB4 and Thunderbolt PCIe tunnels on every profile, with Plasma's Thunderbolt settings on KDE, as on Fedora and ALARM" =
          config.services.hardware.bolt.enable
          && lib.elem config.services.hardware.bolt.package config.services.udev.packages
          && lib.elem config.services.hardware.bolt.package config.systemd.packages
          && (config.aurora.desktop != "kde"
            || lib.elem value.pkgs.kdePackages.plasma-thunderbolt config.environment.systemPackages);
        "the display chain and its PMP come up before the root is unlocked" =
          lib.all (m: lib.elem m config.boot.initrd.availableKernelModules)
            [ "apple-pmp" "mux-apple-display-crossbar" "appledrm" ];
        "the external displays' Type-C chain comes up with the display" =
          lib.all (m: lib.elem m config.boot.initrd.availableKernelModules)
            [ "i2c-pasemi-platform" "phy-apple-atc" "phy-ti-cd2e22" "tps6598x" ];
        "every external display's DP PHY comes up with the display, as on Fedora and ALARM" =
          lib.all (m: lib.elem m config.boot.initrd.availableKernelModules)
            [ "phy-apple-dptx" "atc-t6050-dp" "phy-apple-t6040-usb2" ];
        "the display audio DMA controller comes up with the display so isochronous DARTs can runtime-suspend" =
          lib.elem "apple-admac" config.boot.initrd.availableKernelModules;
        "the PipeWire daemon carries the filter-graph volume and latency fixes" = let
          package = config.services.pipewire.package;
          patched = suffix: lib.any (patch: lib.hasSuffix suffix (toString patch)) (package.patches or [ ]);
        in package.doCheck
          && patched "-1005-filter-graph-follow-plugin-latency-after-activation.patch"
          && patched "-1006-filter-graph-keep-the-software-volume-at-unity-on-ev.patch"
          && patched "-1007-alsa-back-off-a-refused-snd_pcm_start-and-rate-limit.patch"
          && patched "-1008-alsa-a-start-on-a-suspended-PCM-is-expected-not-an-error.patch";
        "PipeWire and WirePlumber use the pinned audio and UCM profiles" =
          lib.elem value.pkgs.asahi-audio config.services.pipewire.configPackages
          && lib.elem value.pkgs.asahi-audio config.services.pipewire.wireplumber.configPackages
          && config.environment.variables.ALSA_CONFIG_UCM2 == "${value.pkgs.alsa-ucm-conf-asahi}/share/alsa/ucm2";
        "PulseAudio clients wait for pipewire-pulse instead of launching a daemon" =
          config.services.pipewire.pulse.enable
          && (config.environment.etc."pulse/client.conf".text or null) == "autospawn = no\n";
        "Mesa development and OpenCL interfaces match the native pin" =
          value.pkgs.mesa ? dev
          && value.pkgs.mesa.opencl.outPath == value.pkgs.aurora-rusticl.outPath
          && value.pkgs.mesa.auroraCommit == value.pkgs.aurora-rusticl.auroraCommit
          && lib.elem value.pkgs.mesa.opencl config.hardware.graphics.extraPackages;
        "CPU Vulkan is installed from the native Mesa pin" =
          value.pkgs.mesa.auroraCommit == value.pkgs.aurora-lavapipe.auroraCommit
          && lib.elem value.pkgs.aurora-lavapipe config.hardware.graphics.extraPackages;
        "FEX switches stop and remount the immutable layer" =
          config.systemd.services.aurora-fex-mesa.stopIfChanged
          && config.systemd.services.aurora-fex-mesa.restartIfChanged
          && lib.elem config.aurora.fexMesa.package config.systemd.services.aurora-fex-mesa.restartTriggers;
        "the camera denoise filter starts with every PipeWire session" = config.aurora.cameraDenoise.enable
          && config.services.pipewire.enable
          && lib.elem config.aurora.cameraDenoise.package config.systemd.packages
          && lib.elem "pipewire.service" config.systemd.user.services.aurora-camera-denoise.wantedBy;
        "desktop profiles ship Center Stage framing, matching Fedora and Debian" =
          config.aurora.cameraDenoise.framing.enable == (config.aurora.desktop != "minimal")
          && config.aurora.cameraDenoise.package.enableFraming == (config.aurora.desktop != "minimal");
        "the camera denoise unit skips root and system users, as on Fedora and ALARM" =
          config.aurora.cameraDenoise.package.doCheck
          && config.aurora.cameraDenoise.package.passthru.commit != "456c567527d6bbba27d0aaeec1199032e0ec88c3";
        "the keyboard backlight follows the light sensor from boot" = config.aurora.kbdLight.enable
          && lib.elem value.pkgs.aurora-kbd-light config.systemd.packages
          && lib.elem value.pkgs.aurora-kbd-light config.services.udev.packages
          && lib.elem "multi-user.target" config.systemd.services.aurora-kbd-light.wantedBy;
        "the built-in panel shares its brightness with the boot loader through NVRAM" = config.aurora.panelNits.enable
          && lib.elem value.pkgs.aurora-panel-nits config.systemd.packages
          && lib.elem value.pkgs.aurora-panel-nits config.services.udev.packages;
        "the Bluetooth pairings made in macOS reach BlueZ, as with aurora-btsync on Fedora and ALARM" = config.aurora.btsync.enable
          && lib.elem value.pkgs.aurora-btsync config.systemd.packages
          && lib.elem value.pkgs.aurora-btsync config.services.udev.packages;
        "HDMI-CEC TV power, input switch, and volume control run on built-in HDMI ports" = config.aurora.cec.enable
          && lib.elem value.pkgs.aurora-cec config.environment.systemPackages
          && lib.elem value.pkgs.aurora-cec config.services.udev.packages
          && config.systemd.services.aurora-cec-sleep.enable
          && config.systemd.services.aurora-cec-sleep.wantedBy == [ "sleep.target" ];
        "aurora-nvram (and its asahi-nvram name) is on the PATH, as on Fedora and ALARM" =
          lib.elem value.pkgs.aurora-nvram config.environment.systemPackages;
        "aurora-sep status is on the PATH, as on Fedora and ALARM" =
          lib.elem value.pkgs.aurora-sep config.environment.systemPackages;
        "the sep-key group gets /dev/sep-key for Secure Enclave SSH keys" = config.users.groups ? sep-key
          && lib.elem value.pkgs.aurora-sep-sk config.services.udev.packages
          && lib.elem value.pkgs.aurora-sep-sk config.environment.systemPackages;
        "the Touch ID security key stays off unless asked for" = !config.aurora.fido.enable
          && !(config.systemd.services ? aurora-fido);
        "AirDrop over AWDL stays off unless asked for" = !config.aurora.awdl.enable
          && !(lib.elem value.pkgs.omdrop-awdl config.systemd.packages);
        "aurora-diag stays off unless asked for, as on Fedora and ALARM" = !config.aurora.diag.enable
          && !(lib.elem value.pkgs.aurora-diag config.environment.systemPackages);
        "Flatpak and FEX use the native Mesa revision" = config.services.flatpak.enable
          && config.aurora.flatpak.enable
          && config.aurora.flatpak.package.commit == config.hardware.graphics.package.auroraCommit
          && config.aurora.fexMesa.package.commit == config.hardware.graphics.package.auroraCommit;
        "the image installs and pins GL before desktop login" =
          lib.elem "multi-user.target" config.systemd.services.aurora-flatpak-gl.wantedBy
          && lib.elem "display-manager.service" config.systemd.services.aurora-flatpak-gl.before;
        "shutdown keeps installed Flatpak runtimes" =
          config.systemd.services.aurora-flatpak-gl.unitConfig.DefaultDependencies == false;
        "FEX carries both guest architectures" = config.aurora.fexMesa.enable
          && lib.elem config.aurora.fexMesa.package config.environment.systemPackages;
        "drkonqi's user units do not deadlock a Plasma session stop" = config.aurora.desktop != "kde"
          || lib.all (name: let unit = config.systemd.user.units.${name}; in
            unit.overrideStrategy == "asDropin" && lib.hasInfix "DefaultDependencies=no" unit.text
            && lib.hasInfix "Before=shutdown.target" unit.text)
            [ "drkonqi-coredump-cleanup.timer" "drkonqi-sentry-postman.path" ];
        "all four malcontent overrides name their retirement fix" = lib.all (name:
          let unit = config.systemd.units."${name}.service"; in
          unit.overrideStrategy == "asDropin" && lib.hasInfix "af8226a7d3c3" unit.text
          && lib.hasInfix "SystemCallFilter=@signal" unit.text
          && (name == "malcontent-webd-update" || lib.hasInfix "SuccessExitStatus=71" unit.text))
          [ "malcontent-timerd" "malcontent-timer-extension-agent" "malcontent-webd" "malcontent-webd-update" ];
      })) profiles;
in pkgs.runCommand "aurora-fedora-parity-evaluation" {
  failures = lib.concatStringsSep "\n" failures;
} ''
  if [[ -n "$failures" ]]; then printf '%s\n' "$failures" >&2; exit 1; fi
  touch $out
''
