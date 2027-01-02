{ config, lib, pkgs, ... }:
let
  daemons = [ "malcontent-timerd" "malcontent-timer-extension-agent" "malcontent-webd" ];
  signalFix = name: {
    overrideStrategy = "asDropin";
    # Keep the retirement note in each generated drop-in, including on
    # nixpkgs revisions that do not yet ship these optional daemons.
    text = ''
      # Remove when malcontent includes upstream af8226a7d3c3
      # (Fix system call filters for signal handling) and exits cleanly
      # on SIGTERM as the init of its PrivatePIDs namespace.
      [Service]
      SystemCallFilter=@signal
      ${lib.optionalString (lib.elem (lib.removeSuffix ".service" name) daemons) "SuccessExitStatus=71"}
    '';
  };
  wakeForNetwork = pkgs.writeShellScriptBin "aurora-wake-for-network"
    (builtins.replaceStrings [ "export PATH=/usr/sbin:/usr/bin" ]
      [ "export PATH=${lib.makeBinPath [ pkgs.ethtool pkgs.iw pkgs.coreutils pkgs.gnugrep ]}" ]
      (builtins.readFile ./aurora-wake-for-network.sh));
in {
  imports = [
    ./mem-8gb.nix
    (lib.mkRemovedOptionModule [ "aurora" "systemFixes" "nmDispatcherPersist" ]
      "NetworkManager's dispatcher now always runs with --persist and stops after NetworkManager.")
    (lib.mkRemovedOptionModule [ "aurora" "systemFixes" "drkonqiOrdering" ]
      "The drkonqi ordering-cycle fix (KDE bug 528003) is now always applied with Plasma.")
    (lib.mkRemovedOptionModule [ "aurora" "systemFixes" "nmKeepWakeOnLan" ]
      "NetworkManager now always keeps a Wake-on-LAN/WLAN device that is still activated after wake.")
  ];
  options.aurora.systemFixes.wakeForNetwork = lib.mkOption {
    type = lib.types.enum [ "power-adapter" "always" "never" ];
    default = "power-adapter";
    description = ''
      Wake for network access (magic packet on wired interfaces that support
      it and on Wi-Fi phys with magic-packet WoWLAN). The default follows the
      power adapter, as macOS laptops do: armed on AC, disarmed on battery.
    '';
  };
  options.aurora.systemFixes.malcontentSignal = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = ''
      Add the signal-handling and exit-status drop-ins for malcontent's optional
      daemons. This does not start or install absent daemons; false omits the
      drop-ins and retains their packaged behavior.
    '';
  };
  config = lib.mkMerge [
    {
      # The Apple SoC watchdog (24 MHz, 32-bit counter) cannot time out later
      # than about 178 s. With systemd's default of 10 min the kernel keeps
      # feeding it, so a reboot or kexec that stalls with the kernel running
      # is not reset for over 10 minutes; 2 min is within the hardware range.
      systemd.settings.Manager = {
        RebootWatchdogSec = lib.mkDefault "2min";
        KExecWatchdogSec = lib.mkDefault "2min";
        # Bound shutdown/reboot stop timeouts (same policy as
        # Fedora, ALARM, and Debian). Units needing longer override
        # TimeoutStopSec= in their own unit. The device timeout stays at the
        # systemd default: it only bounds how long boot waits for a device.
        DefaultTimeoutStopSec = lib.mkDefault "15s";
        DefaultTimeoutAbortSec = lib.mkDefault "10s";
      };
      environment.etc."systemd/user.conf.d/90-aurora-shutdown-timeouts.conf".text = lib.mkDefault ''
        [Manager]
        DefaultTimeoutStopSec=10s
        DefaultTimeoutAbortSec=5s
      '';
      # Raise systemd's mount-monitor-dispatch burst above its 5/s default
      # (same drop-in as Fedora, ALARM, and Debian) so early-boot API and
      # local-fs mounts do not trip mount_subsystem_ratelimited() twice in a
      # row and stall sysinit.target / basic.target / graphical.target by >1.1 s.
      environment.etc."systemd/system.conf.d/90-aurora-mount-ratelimit.conf".text = lib.mkDefault ''
        [Manager]
        ManagerEnvironment=SYSTEMD_DEFAULT_MOUNT_RATE_LIMIT_BURST=50
      '';
      # Mount binfmt_misc eagerly before local-fs.target completes so
      # systemd-binfmt does not stall sysinit.target for ~1 s waiting on the
      # automount ratelimit.
      systemd.services.systemd-binfmt.wants = [ "proc-sys-fs-binfmt_misc.mount" ];
    }
    (lib.mkIf config.aurora.systemFixes.malcontentSignal {
      systemd.units = lib.genAttrs (map (name: "${name}.service")
        (daemons ++ [ "malcontent-webd-update" ])) signalFix;
    })
    (lib.mkIf config.services.desktopManager.plasma6.enable {
      # drkonqi orders these user units after the target that their default
      # dependencies order them before: the cleanup timer after timers.target,
      # the sentry path after default.target, which comes after paths.target.
      # Keep the dependencies a user unit needs without that implicit ordering.
      # Same drop-in as Fedora's aurora-release and ALARM's aurora-system-fixes.
      systemd.user.units = lib.genAttrs [ "drkonqi-coredump-cleanup.timer" "drkonqi-sentry-postman.path" ] (_: {
        overrideStrategy = "asDropin";
        text = ''
          # KDE bug 528003. Remove when drkonqi's units no longer order
          # themselves after the targets they are wanted by.
          [Unit]
          DefaultDependencies=no
          Conflicts=shutdown.target
          Before=shutdown.target
        '';
      });
    })
    (lib.mkIf config.networking.networkmanager.enable {
      # NetworkManager leaves Wake-on-LAN devices up at sleep so they stay
      # armed, but at wake it takes every one of them down and reconnects it,
      # even when its Wi-Fi association or Ethernet carrier survived. The
      # patch keeps such a device and only refreshes its IP configuration.
      # Same patch as fedora-aurora's networkmanager-aurora (1.58.1).
      networking.networkmanager.package = lib.mkDefault (pkgs.networkmanager.overrideAttrs (old: {
        patches = (old.patches or [ ]) ++ [ ../patches/networkmanager-keep-activated-wake-on-lan.patch ];
      }));
    })
    (lib.mkIf config.networking.networkmanager.enable {
      # NetworkManager dispatches dns-change and connectivity-change events
      # while it stops. The dispatcher exits after 10 s idle, and once shutdown
      # is queued systemd refuses to start it, so its D-Bus activation fails on
      # every shutdown. NetworkManager issue 1643.
      systemd.services.NetworkManager-dispatcher = {
        before = [ "NetworkManager.service" ];
        serviceConfig.ExecStart = [ "" "${config.networking.networkmanager.package}/libexec/nm-dispatcher --persist" ];
      };
    })
    {
      # Same policy script and udev triggers as fedora-aurora's aurora-platform.
      environment.etc."aurora/wake-for-network".text = config.aurora.systemFixes.wakeForNetwork + "\n";
      # extraRules lands in 99-local.rules, after the seat ACLs are applied.
      services.udev.packages = [
        (pkgs.writeTextFile {
          name = "aurora-ddc-i2c-rules";
          destination = "/lib/udev/rules.d/66-aurora-ddc-i2c.rules";
          text = builtins.readFile ./66-aurora-ddc-i2c.rules;
        })
      ];
      services.udev.extraRules = ''
        SUBSYSTEM=="power_supply", ACTION=="change", ATTR{type}=="Mains", RUN+="${wakeForNetwork}/bin/aurora-wake-for-network"
        SUBSYSTEM=="net", ACTION=="add", ENV{DEVTYPE}!="wlan", RUN+="${wakeForNetwork}/bin/aurora-wake-for-network"
        SUBSYSTEM=="ieee80211", ACTION=="add", RUN+="${wakeForNetwork}/bin/aurora-wake-for-network"
        SUBSYSTEM=="usb", ACTION=="add", ENV{DEVTYPE}=="usb_interface", ATTR{bInterfaceClass}=="03", RUN+="/bin/sh -c 'test -w \"$$1\" && echo enabled > \"$$1\" || true' -- /sys%p/../power/wakeup"
      '';
    }
    {
      # Only contributes ordering when this optional swapfile unit exists.
      # Btrfs activates swapfiles under an exclusive filesystem operation.
      systemd.units."var-swap-swapfile2.swap" = {
        overrideStrategy = "asDropin";
        text = ''
          [Unit]
          After=var-swap-swapfile.swap
        '';
      };
    }
    (lib.mkIf config.services.fwupd.enable {
      # On first boot, fwupd-refresh.timer can trigger while systemd-timesyncd
      # is still correcting the system clock; TLS certificate and LVFS metadata
      # signature checks fail against a skewed or stepping clock, leaving the
      # oneshot unit failed until the next hourly tick. Order after
      # time-sync.target and retry transient failures briefly.
      systemd.services.fwupd-refresh = {
        after = [ "time-sync.target" ];
        startLimitIntervalSec = lib.mkDefault 600;
        startLimitBurst = lib.mkDefault 3;
        serviceConfig = {
          Restart = lib.mkDefault "on-failure";
          RestartSec = lib.mkDefault "15s";
        };
      };
    })
  ];
}
