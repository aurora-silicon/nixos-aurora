{ config, lib, pkgs, options, ... }:
let
  sshCfg = config.services.openssh;
  fwCfg = config.networking.firewall;
  sshPortsArgs = lib.concatMapStringsSep " " toString sshCfg.ports;
  dynamicSshFirewall = sshCfg.enable
    && !sshCfg.startWhenNeeded
    && !config.aurora.openssh.startAtBoot
    && fwCfg.enable
    && !sshCfg.openFirewall
    && sshCfg.ports != [ ]
    # Respect an explicit services.openssh.openFirewall = false; only manage
    # firewall rules dynamically when openFirewall stays at mkDefault or below.
    && options.services.openssh.openFirewall.highestPrio >= (lib.mkDefault false).priority;
  fwUnit =
    if fwCfg.backend == "nftables" then "nftables.service"
    else if fwCfg.backend == "firewalld" then "firewalld.service"
    else "firewall.service";
  sshdFirewallBackendPkg =
    if fwCfg.backend == "firewalld" then [ config.services.firewalld.package ]
    else [ fwCfg.package ];
  sshdFirewall = pkgs.writeShellScriptBin "aurora-sshd-firewall"
    (builtins.replaceStrings
      [ ''export PATH="''${AURORA_SSHD_FIREWALL_PATH:-/usr/sbin:/usr/bin}"'' ]
      [ "export PATH=${lib.escapeShellArg (lib.makeBinPath ([ pkgs.systemd ] ++ sshdFirewallBackendPkg))}" ]
      (builtins.readFile ./aurora-sshd-firewall.sh));
in
{
  imports = [ ./kernel-image.nix ./ane.nix ./firmware.nix ./platform.nix ./gpu-ready.nix ./audio.nix ./system-fixes.nix
    ./flatpak.nix ./fex-mesa.nix ./parity.nix ./branding.nix ./dbus.nix ./edge.nix
    ./firstboot.nix ./plasma-setup.nix ./gnome-initial-setup.nix ./sep.nix ./camera-denoise.nix ./kbd-light.nix ./panel-nits.nix ./btsync.nix ./wifisync.nix ./fido.nix ./awdl.nix ./sep-luks.nix
    ./userpages.nix ./boot-splash.nix ./speakerguardd-v2.nix ./speaker-upgrade.nix ./wifi-firmware.nix ./steam.nix
    ./power-budget.nix ./gamemode.nix ./diag.nix ./secure-boot.nix ./cec.nix ./control.nix ./m5-platform.nix
    ./nixpkgs-grub.nix ./nixpkgs-systemd-boot.nix ./video.nix ];
  options.aurora.desktop = lib.mkOption {
    type = lib.types.enum [ "kde" "gnome" "minimal" ];
    default = "kde";
    description = ''
      Desktop profile: KDE with Plasma Login Manager, GNOME with GDM, or
      `minimal` without a desktop or greeter. Shared hardware services remain
      enabled in all three profiles.
    '';
  };
  options.aurora.openssh.startAtBoot = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = ''
      Start the OpenSSH server and generate its host keys at boot, and open
      its configured firewall ports by default. When false, manual or socket
      activation remains available and the firewall opens the SSH ports only
      while `sshd.service` is running unless `services.openssh.openFirewall`
      is set explicitly.
    '';
  };
  config = {
    hardware.asahi.enable = true;
    nixpkgs.hostPlatform = lib.mkDefault "aarch64-linux";
    # Keep Steam's GTK 2 runtime available with a warning, as in flake.nix.
    # Remove this exception when Steam no longer needs GTK 2.
    # https://github.com/NixOS/nixpkgs/issues/410814
    nixpkgs.config.problems.handlers."gtk+".broken = lib.mkDefault "warn";
    nix.settings.extra-substituters = [ "https://pkgs.aurorasilicon.org/nixos-aurora/cache" ];
    nix.settings.extra-trusted-public-keys = [ (lib.removeSuffix "\n" (builtins.readFile ../keys/cache.pub)) ];
    nix.settings.experimental-features = [ "nix-command" "flakes" ];
    # Limit concurrent HTTP connections to avoid burst rate-limiting (HTTP 429)
    # against the binary cache while staying overridable.
    nix.settings.http-connections = lib.mkDefault 8;
    nix.channel.enable = lib.mkDefault false;
    nix.nixPath = lib.mkDefault [ "nixpkgs=${pkgs.path}" ];
    networking.hostName = lib.mkDefault "aurora";
    networking.networkmanager.enable = lib.mkDefault true;
    boot.loader.grub.enable = lib.mkDefault (!config.boot.loader.systemd-boot.enable);
    boot.loader.grub.efiSupport = lib.mkDefault true;
    boot.loader.grub.efiInstallAsRemovable = lib.mkDefault true;
    boot.loader.grub.device = lib.mkDefault "nodev";
    # MTE stays off on the M5 (T8142) until it is qualified there. The M5 Pro
    # and Max (T6050) run with MTE: aura reserves the tag storage, and without
    # that reservation the kernel keeps MTE off by itself.
    boot.loader.grub.extraInstallCommands = ''
      if ${pkgs.coreutils}/bin/tr '\0' '\n' < /proc/device-tree/compatible 2>/dev/null \
          | ${pkgs.gnugrep}/bin/grep -qx 'apple,t8142'; then
        for cfg in ${lib.concatMapStringsSep " " (b: lib.escapeShellArg "${b.path}/grub/grub.cfg") config.boot.loader.grub.mirroredBoots}; do
          ${pkgs.gnused}/bin/sed -i -E '/^[[:space:]]*linux[[:space:]]/{/[[:space:]]arm64\.nomte([[:space:]]|$)/!s/$/ arm64.nomte/}' "$cfg"
        done
      fi
    '';
    # Every generation, the image's included, records its kernel's DT ABI
    # generation (kernel/dtb-abi), so Stage 2 updates know which device trees
    # each configuration GRUB lists can boot (modules/installed.nix). A kernel
    # that declares none is generation 0.
    system.systemBuilderCommands = ''
      echo ${toString (config.boot.kernelPackages.kernel.auroraDtbAbi or 0)} > $out/aurora-dtb-abi
    '';
    boot.loader.efi.canTouchEfiVariables = false;
    # Keep the Apple/USB/NVMe initrd set explicit. Native module additions
    # (including audio, sensors and systemd) still merge into this list.
    boot.initrd.includeDefaultModules = false;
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
      "nvme" "virtio_blk" "virtio_pci" "uas" "sd_mod"
      "vfat" "dm-crypt" "btrfs" "ext4" "aop" "mt7932-fullmac" "mt7932_bt_pcie"
      # The display chain, its PMP and the display audio DMA controller
      # (apple-admac). On the M4 Pro the T6041 display gate brings the external
      # display processors up only once apple-pmp binds and gives up 20 s into
      # the boot; on T8152 iBoot external DCPs wait in
      # dcp_iboot_wait_audio_dma_idle() for their connected apple,dpaudio ADMAC
      # and isochronous DART to runtime-suspend, which fails with -EBUSY while
      # apple-admac remains unbound on an encrypted root. udev loads them during
      # coldplug.
      "apple-admac" "apple-pmp" "mux-apple-display-crossbar" "appledrm"
    ] ++ lib.optionals (!config.aurora.edge.enable) [
      # Enabled in the Testing kernel config but not yet in kernel/edge/config;
      # modules-closure.sh fails if an unavailable module is listed.
      "hid-lenovo" "hid-topre" "hid-asus" "hid-razer" "hid-hyperx" "hid-rapoo"
    ];
    # Apple silicon Macs have no TPM, and the shared distribution kernel has no
    # TPM drivers (its TPM 2.0 CRB interface would need ACPI). Do not ask the
    # systemd initrd for tpm-tis and tpm-crb.
    boot.initrd.systemd.tpm2.enable = lib.mkDefault false;
    # nixpkgs always lists atkbd and the schedutil governor module; this
    # kernel has no PS/2 driver and builds schedutil in.
    environment.etc."modules-load.d/nixos.conf".source = lib.mkForce (pkgs.writeText "nixos.conf"
      (lib.concatStringsSep "\n" (lib.subtractLists [ "atkbd" "cpufreq_schedutil" ] config.boot.kernelModules) + "\n"));
    boot.supportedFilesystems = [ "ext4" "btrfs" ];
    # Quiet by default: failures still reach the console, and systemd shows
    # status only when a unit fails or stalls.
    boot.consoleLogLevel = lib.mkDefault 3;
    boot.kernelParams = [ "quiet" "rd.udev.log_level=3" "udev.log_level=3" "systemd.show_status=auto" ];
    hardware.graphics.enable = lib.mkDefault true;
    hardware.graphics.extraPackages = [
      pkgs.aurora-rusticl
      pkgs.aurora-lavapipe
      pkgs.libvaV4l2RequestAvd
    ];
    # Enable non-Intel/AMD/NVIDIA VA-API drivers (v4l2_request / Apple AVD) in
    # GStreamer's gst-plugin-va without replacing an explicit user choice.
    environment.extraInit = ''
      export GST_VA_ALL_DRIVERS="''${GST_VA_ALL_DRIVERS:-1}"
    '';
    environment.etc."environment.d/60-aurora-vaapi.conf".text = ''
      GST_VA_ALL_DRIVERS=''${GST_VA_ALL_DRIVERS:-1}
    '';
    services.desktopManager.plasma6.enable = lib.mkDefault (config.aurora.desktop == "kde");
    # Plasma Login Manager, as on Fedora 44 and Aurora Alarm: its greeter runs
    # on KWin Wayland at the display's scale.
    services.displayManager.plasma-login-manager.enable = lib.mkDefault (config.aurora.desktop == "kde");
    # KWin does not know about the camera notch: title bars and fullscreen
    # windows would end up behind it and the rounded corners. Give Plasma the
    # picture that starts below the notch, as aurora-platform's
    # plasmalogin.service drop-in does on the other distributions. Last, so
    # that the boot splash (boot-splash.nix) has already left the display.
    systemd.services.plasmalogin = lib.mkIf config.services.displayManager.plasma-login-manager.enable {
      serviceConfig.ExecStartPre = lib.mkAfter [
        "-+${pkgs.writeShellScript "aurora-plasma-notch" ''
          # A saved 'aurora-control notch on' wins. Every write is a display
          # commit, so a notch that is hidden already is left alone.
          if [ "$(cat /var/lib/aurora/control/notch 2>/dev/null)" = shown ]; then exit 0; fi
          for f in /sys/class/drm/card*-eDP-*/notch; do
            if [ "$(cat "$f" 2>/dev/null)" = shown ]; then echo hidden > "$f"; fi
          done
        ''}"
      ];
    };
    services.fwupd.enable = lib.mkIf (config.aurora.desktop == "gnome") (lib.mkDefault true);
    services.desktopManager.gnome.enable = lib.mkDefault (config.aurora.desktop == "gnome");
    services.displayManager.gdm.enable = lib.mkDefault (config.aurora.desktop == "gnome");
    # USB4 and Thunderbolt devices get their PCIe tunnel only once userspace
    # authorizes them (the kernel's domain is at security level "user"), as on
    # Fedora and ALARM. boltd starts at the first Thunderbolt device and enrolls
    # a new one itself only where the domain reports IOMMU DMA protection
    # (bolt's iommu policy). GNOME turned it on already; Plasma adds its
    # Thunderbolt settings (plasma-thunderbolt) when it is on.
    services.hardware.bolt.enable = lib.mkDefault true;
    # The Mission Control key (F3 on every Apple silicon laptop keyboard and the
    # Magic Keyboards: KEY_SCALE, keysym XF86LaunchA) shows every open window
    # on macOS. GNOME binds nothing to it; give it the Activities overview, as
    # Fedora and ALARM do. Super still opens the overview, and a user's own
    # value for the binding wins.
    services.desktopManager.gnome.extraGSettingsOverrides = ''
      [org.gnome.shell]
      enabled-extensions=['aurora-topbar@aurorasilicon.org']
      favorite-apps=['firefox.desktop', 'org.gnome.Calendar.desktop', 'org.gnome.Nautilus.desktop', 'org.gnome.Software.desktop', 'org.gnome.TextEditor.desktop', 'org.gnome.Calculator.desktop']

      [org.gnome.shell.keybindings]
      toggle-overview=['XF86LaunchA']
    '';
    # Aurora ships Firefox as the desktop browser (with Apple silicon hardware
    # video decode/encode); leave out GNOME Web (Epiphany) and point default
    # web handlers at Firefox instead.
    environment.gnome.excludePackages = lib.mkIf (config.aurora.desktop == "gnome") [ pkgs.epiphany ];
    xdg.mime.defaultApplications = lib.mkIf (config.aurora.desktop == "gnome" && config.programs.firefox.enable) {
      "text/html" = lib.mkDefault "firefox.desktop";
      "x-scheme-handler/http" = lib.mkDefault "firefox.desktop";
      "x-scheme-handler/https" = lib.mkDefault "firefox.desktop";
      "x-scheme-handler/about" = lib.mkDefault "firefox.desktop";
      "x-scheme-handler/unknown" = lib.mkDefault "firefox.desktop";
    };
    programs.dconf.profiles.gdm.databases = lib.mkIf config.services.desktopManager.gnome.enable [
      {
        lockAll = true;
        settings."org/gnome/shell" = {
          disable-user-extensions = false;
          enabled-extensions = [ "aurora-topbar@aurorasilicon.org" ];
        };
      }
    ];
    systemd.services.display-manager = lib.mkIf config.services.displayManager.gdm.enable {
      serviceConfig.ExecStartPre = [
        "-${pkgs.aurora-gnome-topbar}/libexec/aurora-gdm-monitors-sync"
      ];
    };
    systemd.services."user@" = lib.mkIf config.services.displayManager.gdm.enable {
      serviceConfig = {
        ExecStartPre = [ "+-${pkgs.aurora-gnome-topbar}/libexec/aurora-gdm-monitors-sync --uid %i" ];
        ExecStopPost = [ "+-${pkgs.aurora-gnome-topbar}/libexec/aurora-gdm-monitors-sync --from-uid %i" ];
      };
    };
    systemd.user.services.aurora-gnome-topbar-enable = lib.mkIf config.services.desktopManager.gnome.enable {
      description = "Enable Aurora Top Bar GNOME Shell extension once for existing users";
      wantedBy = [ "graphical-session-pre.target" ];
      partOf = [ "graphical-session-pre.target" ];
      before = [ "org.gnome.Shell@user.service" "org.gnome.Shell@gdm.service" "org.gnome.Shell@wayland.service" ];
      unitConfig.ConditionPathExists = "!%E/aurora-topbar-enabled";
      path = [ pkgs.glib ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.aurora-gnome-topbar}/libexec/aurora-gnome-topbar-enable";
      };
    };
    # Every Aurora desktop image comes with a web browser, as Fedora and ALARM do.
    programs.firefox.enable = lib.mkDefault (config.aurora.desktop != "minimal");
    programs.firefox.preferences."media.use-remote-encoder.video.platform" = lib.mkDefault true;
    # Use Fedora's zram sizing on desktops that have no configured disk swap.
    zramSwap = lib.mkIf (config.aurora.desktop != "minimal" && config.swapDevices == [ ]) {
      enable = lib.mkDefault true;
      memoryPercent = lib.mkDefault 100;
      memoryMax = lib.mkDefault (8 * 1024 * 1024 * 1024);
    };
    # NixOS runs systemd-oomd but gives it nothing to watch. Let it end the app
    # that fills swap or stalls the system, and only apps: the compositor runs
    # in session.slice. Same settings as Fedora's aurora-platform and ALARM's
    # aurora-system-fixes.
    systemd.user.slices.app.sliceConfig = lib.mkIf (config.aurora.desktop != "minimal") {
      ManagedOOMMemoryPressure = lib.mkDefault "kill";
      ManagedOOMSwap = lib.mkDefault "kill";
    };
    # Desktop images can print, as the stock NixOS graphical installer's
    # configuration does (services.printing for every desktop choice): without
    # CUPS, GNOME Settings' Printers page and KDE's printer settings report no
    # printing service and print dialogs offer only "Print to File". Minimal
    # images, like the installer's "No desktop" choice, leave it off.
    services.printing.enable = lib.mkDefault (config.aurora.desktop != "minimal");
    # Every image has the OpenSSH server, but nothing starts it at boot: no
    # unit at boot wants sshd or its host key generation, and port 22 stays
    # closed while sshd is off. Starting sshd (`sudo systemctl start sshd` or
    # GNOME Settings) generates host keys on first use and opens its ports in
    # the active firewall via aurora-sshd-firewall.service, closing them again
    # when sshd stops (unless services.openssh.openFirewall is explicitly
    # configured). aurora.openssh.startAtBoot starts sshd at every boot and
    # opens the firewall ports declaratively by default.
    services.openssh.enable = lib.mkDefault true;
    services.openssh.openFirewall = lib.mkDefault (config.aurora.openssh.startAtBoot || sshCfg.startWhenNeeded);
    systemd.services.sshd = lib.mkIf (sshCfg.enable && !sshCfg.startWhenNeeded
      && !config.aurora.openssh.startAtBoot) { wantedBy = lib.mkForce [ ]; };
    systemd.services.sshd-keygen = lib.mkIf (sshCfg.enable && sshCfg.generateHostKeys
      && !config.aurora.openssh.startAtBoot) { wantedBy = lib.mkForce [ ]; };
    systemd.services.aurora-sshd-firewall = lib.mkIf dynamicSshFirewall {
      description = "Open firewall ports while OpenSSH server is running";
      bindsTo = [ "sshd.service" ];
      partOf = [ fwUnit ];
      after = [ "sshd.service" fwUnit ];
      wantedBy = [ "sshd.service" ];
      unitConfig.ReloadPropagatedFrom = fwUnit;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${sshdFirewall}/bin/aurora-sshd-firewall --backend ${fwCfg.backend} open ${sshPortsArgs}";
        ExecReload = "${sshdFirewall}/bin/aurora-sshd-firewall --backend ${fwCfg.backend} open ${sshPortsArgs}";
        ExecStop = "-${sshdFirewall}/bin/aurora-sshd-firewall --backend ${fwCfg.backend} close ${sshPortsArgs}";
      };
    };
    networking.firewall.extraCommands = lib.mkIf (dynamicSshFirewall && fwCfg.backend == "iptables") ''
      ${sshdFirewall}/bin/aurora-sshd-firewall --backend iptables sync ${sshPortsArgs}
    '';
    environment.systemPackages = [ pkgs.aurora-bless pkgs.aurora-nvram pkgs.aurora-stub-tools pkgs.git pkgs.cryptsetup pkgs.btrfs-progs ]
      ++ lib.optional config.services.desktopManager.gnome.enable pkgs.aurora-gnome-topbar
      # GNOME 50 builds gnome-extensions-app inside pkgs.gnome-shell; GNOME 51+
      # splits it into a standalone package. Pull it in automatically once
      # nixpkgs provides it so GNOME installs keep the Extensions app across upgrades.
      ++ lib.optionals (config.aurora.desktop == "gnome" && pkgs ? gnome-extensions-app) [ pkgs.gnome-extensions-app ];
    # Ship the beta Stage 1 channel pin, deferrable login upgrade offer, and
    # enable aurora-stub-finish.service (inert via ConditionPathExistsGlob
    # unless an upgrade staged state).
    environment.etc."aurora/channel".text = lib.mkDefault "beta\n";
    environment.loginShellInit = builtins.readFile ./upgrade-offer-snippet.sh;
    systemd.packages = [ pkgs.aurora-stub-tools ];
    systemd.services.aurora-stub-finish.wantedBy = [ "multi-user.target" ];
  };
}
