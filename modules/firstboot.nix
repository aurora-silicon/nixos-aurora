{ config, lib, pkgs, utils, ... }:
let
  layout = config.aurora.imageLayout;
  isApfsRoot = layout != null && layout.rootFstype == "apfs";
  apfsPartUUID = if isApfsRoot && layout.rootPartUUID != null then layout.rootPartUUID else "";
  apfsVolumeUUID = if isApfsRoot && layout.rootVolumeUUID != null then layout.rootVolumeUUID else "";
  inherit (layout) perInstallDevices;
  device = name: uuid: if perInstallDevices then "/dev/disk/aurora/${name}" else "/dev/disk/by-uuid/${uuid}";
  rootDevice =
    if isApfsRoot then "/dev/disk/by-partuuid/${apfsPartUUID}"
    else device "root" layout.rootUUID;
  # Protect the root device named by this generation during conversion.
  rootDeviceUnits =
    if isApfsRoot then [
      "${utils.escapeSystemdPath "/dev/disk/by-partuuid/${apfsPartUUID}"}.device"
    ] else [
      "${utils.escapeSystemdPath rootDevice}.device"
      "${utils.escapeSystemdPath "/dev/disk/by-label/AURORA_ROOT"}.device"
    ];
  layoutFile = pkgs.writeText "aurora-image-layout" (
    if isApfsRoot then ''
      format=2
      root_fstype=apfs
      boot_uuid=${layout.bootUUID}
      root_partuuid=${apfsPartUUID}
      root_volume_uuid=${apfsVolumeUUID}
      root_encrypted=${if layout.rootEncrypted then "1" else "0"}
    '' else ''
      format=1
      root_uuid=${layout.rootUUID}
      boot_uuid=${layout.bootUUID}
      root_subvolume=root
    ''
  );
  xkb = config.services.xserver.xkb;
  # A desktop image whose configuration names no layout keeps the one chosen in
  # the first setup.
  keepChosenKeyboard = (config.aurora.gnomeInitialSetup.enable || config.aurora.plasmaSetup.enable)
    && xkb.layout == "us" && xkb.variant == "";
  chosenKeyboardFile = lib.optionalAttrs keepChosenKeyboard { AURORA_VCONSOLE_CONF = "/etc/aurora/vconsole.conf"; };
  plasmaLogin = config.services.displayManager.plasma-login-manager.enable;
  # On the first boot, the greeter waits for account setup and its final
  # state write. A completed setup is skipped on later boots, but the greeter
  # must still start.
  greeterGate = {
    after = [ "aurora-firstboot.service" ];
    unitConfig.ConditionPathExists = "!/var/lib/aurora/firstboot/pending";
  };
  # The shared recovery-key system units' sandbox.
  recoveryKeySandbox = {
    NoNewPrivileges = true;
    PrivateTmp = true;
    ProtectHome = true;
    ProtectSystem = "strict";
  };
  rootUser = config.users.users.root or { };
  unlockedHash = h: h != null && h != "" && !(lib.hasPrefix "!" h) && !(lib.hasPrefix "*" h);
  ownerWheelConfig = pkgs.writeText "aurora-owner-wheel.json" (builtins.toJSON {
    inherit (config.users) mutableUsers;
    declaredUsers = builtins.attrNames config.users.users;
    declaredWheelMembers = lib.unique (
      (config.users.groups.wheel.members or [ ])
      ++ lib.attrNames (lib.filterAttrs (_: u:
        (u.group or "") == "wheel" || lib.elem "wheel" (u.extraGroups or [ ])
      ) config.users.users)
    );
    hasRootPassword =
      unlockedHash (rootUser.hashedPassword or null)
      || unlockedHash (rootUser.initialHashedPassword or null)
      || (rootUser.hashedPasswordFile or null) != null
      || ((rootUser.initialPassword or null) != null && rootUser.initialPassword != "")
      || ((rootUser.password or null) != null && rootUser.password != "");
    # NixOS populates security.sudo.extraRules with root and wheel rules and
    # renders security.sudo.configFile from them; count only rules for another
    # user or group.
    hasCustomSudo = lib.any (r:
      r.commands != [ ]
      && (lib.any (u: u != "root") r.users || lib.any (g: g != "wheel") r.groups)
    ) config.security.sudo.extraRules;
  });
in {
  options.aurora.firstboot.passwordHooks = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = ''
      Declare PAM hooks that make the owner's first password sign-in unlock
      the encrypted disk. Used only with `aurora.imageLayout`. After rekeying,
      the hooks become inert and the generated `owner.nix` disables them for
      the next rebuild; hand-edited files receive instructions in the journal.
      False omits these hooks, not the rest of first-boot setup.
    '';
  };
  options.aurora.imageLayout = lib.mkOption {
    default = null;
    description = ''
      Filesystem identities of an Aurora installer layout. Non-null enables
      its root-unlock, first-boot and GRUB filesystem-lookup adapters and selects
      these devices for `/`, `/home`, `/boot` and `/boot/efi`. Identities must
      match an installer-prepared layout; this does not create that layout.
      Null omits those adapters. The image module
      supplies profile defaults; generated `machine.nix` preserves installed
      identities.
    '';
    type = lib.types.nullOr (lib.types.submodule {
      options = {
        rootUUID = lib.mkOption {
          type = lib.types.strMatching "[a-f0-9-]{36}";
          example = "eb688499-cc41-4c4c-b00b-dbf33e05427c";
          description = ''
            Lowercase Btrfs filesystem UUID shared by the `root` and `home`
            subvolumes. Use the filesystem UUID, not the GPT partition or LUKS UUID.
          '';
        };
        bootUUID = lib.mkOption {
          type = lib.types.strMatching "[a-f0-9-]{36}";
          example = "3429647d-29a2-411c-8924-2545fda1ec34";
          description = "Lowercase ext4 filesystem UUID for the separate `/boot` filesystem.";
        };
        efiUUID = lib.mkOption {
          type = lib.types.strMatching "[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}";
          example = "1E08-14ED";
          description = "FAT filesystem UUID for `/boot/efi`, in `XXXX-XXXX` form; not its GPT PARTUUID.";
        };
        perInstallDevices = lib.mkOption {
          type = lib.types.bool;
          default = false;
          description = ''
            Mount `/`, `/home`, `/boot` and `/boot/efi` through the per-install
            `/dev/disk/aurora/{root,boot,efi}` udev links published by the
            initrd, instead of `/dev/disk/by-uuid/*`. Kept false by default so
            existing installations keep their `by-uuid` mount paths across
            rebuilds; enabled on new installer images and preserved in
            `machine.nix` so the factory generation and later rebuilds share one
            mount naming scheme.
          '';
        };
        rootFstype = lib.mkOption {
          type = lib.types.enum [ "btrfs" "apfs" ];
          default = "btrfs";
          description = ''
            Root filesystem type for this Aurora installation (`btrfs` by
            default, or `apfs` for opt-in experimental APFS root installs).
          '';
        };
        rootPartUUID = lib.mkOption {
          type = lib.types.nullOr (lib.types.strMatching "[a-fA-F0-9-]{36}");
          default = null;
          description = "GPT PARTUUID of the APFS root container partition when `rootFstype = \"apfs\"`.";
        };
        rootVolumeUUID = lib.mkOption {
          type = lib.types.nullOr (lib.types.strMatching "[a-fA-F0-9-]{36}");
          default = null;
          description = "APFS volume UUID of the Linux root volume when `rootFstype = \"apfs\"`.";
        };
        rootEncrypted = lib.mkOption {
          type = lib.types.bool;
          default = false;
          description = "Whether the APFS root volume uses native APFS FileVault encryption.";
        };
      };
    });
  };
  config = lib.mkIf (layout != null) {
    assertions = [
      {
        assertion = !isApfsRoot || layout.rootPartUUID != null;
        message = "aurora.imageLayout.rootPartUUID must be set when aurora.imageLayout.rootFstype = \"apfs\".";
      }
      {
        assertion = !isApfsRoot || layout.rootVolumeUUID != null;
        message = "aurora.imageLayout.rootVolumeUUID must be set when aurora.imageLayout.rootFstype = \"apfs\".";
      }
    ];
    environment.systemPackages = [ pkgs.aurora-firstboot ];
    environment.etc."aurora/image-layout".source = layoutFile;
    # These identities persist in machine.nix across nixos-rebuild generations.
    fileSystems."/" = lib.mkMerge [
      (lib.mkIf (!isApfsRoot) { device = lib.mkForce rootDevice; })
      (lib.mkIf isApfsRoot {
        device = lib.mkForce "/dev/disk/by-partuuid/${apfsPartUUID}";
        fsType = lib.mkForce "apfs";
        options = lib.mkForce (
          [ "rw" "volume_uuid=${apfsVolumeUUID}" ]
          ++ lib.optional layout.rootEncrypted "experiment"
        );
      })
    ];
    fileSystems."/home".device = lib.mkIf (!isApfsRoot) (lib.mkForce rootDevice);
    fileSystems."/boot".device = lib.mkForce (device "boot" layout.bootUUID);
    fileSystems."/boot/efi".device = lib.mkForce (device "efi" layout.efiUUID);
    boot.initrd.systemd.storePaths = [ pkgs.aurora-firstboot ] ++ pkgs.aurora-firstboot.initrdInputs;
    boot.initrd.systemd.contents."/sbin/mount.apfs".source = "${pkgs.mount-apfs}/bin/mount.apfs";
    # GRUB must never probe other disks or NVMe namespaces (probing them can
    # wedge U-Boot), and a core image grub-install builds on this layout names
    # a fixed partition slot. After every bootloader install, rebuild the core
    # so its EFI stub finds the UUID-named marker on the startup disk only.
    # pkgs.grub2_efi is what the bootloader module installs (no ZFS support here).
    boot.loader.grub.extraInstallCommands = let
      grubEfi = pkgs.grub2_efi;
    in ''
      boot_uuid=${layout.bootUUID}
      efi_uuid=${layout.efiUUID}
      # Reinstalling the factory generation after a rollback must preserve
      # the installed marker. The image builder has no completion record.
      ${lib.optionalString perInstallDevices ''
        if [[ -f /boot/aurora/install-ids.applied ]]; then
          boot_uuid=$(${pkgs.util-linux}/bin/findmnt -nro UUID --mountpoint /boot)
          efi_uuid=$(${pkgs.util-linux}/bin/findmnt -nro UUID --mountpoint /boot/efi)
          [[ -n $boot_uuid && -n $efi_uuid ]] || exit 1
        fi
      ''}
      ${pkgs.python3.interpreter} ${pkgs.aurora-firstboot}/lib/aurora/aurora-harden-grub / --flavor arch \
        --boot-uuid "$boot_uuid" --efi-uuid "$efi_uuid" \
        --grub-mkimage ${grubEfi}/bin/grub-mkimage --grub-modules ${grubEfi}/lib/grub/arm64-efi
    '';
    boot.initrd.systemd.contents."/etc/aurora/image-layout".source = layoutFile;
    # Take over any watchdog still running at handoff before a long in-place
    # encryption pass can outlast its timeout.
    boot.initrd.kernelModules = [ "apple_wdt" "dm-crypt" "btrfs" "ext4" "vfat" ];
    boot.initrd.systemd.services.aurora-initrd-root = {
      description = "Prepare and unlock the Aurora root filesystem";
      wantedBy = [ "initrd.target" ];
      wants = [ "systemd-udev-settle.service" ];
      # The unlock prompt reads the disk password with the console keymap.
      after = [ "systemd-udev-settle.service" "aurora-vendor-firmware.service" "plymouth-start.service"
        "systemd-vconsole-setup.service" ];
      before = [ "sysroot.mount" "cryptsetup-pre.target" "initrd-root-device.target" ];
      unitConfig.DefaultDependencies = false;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        TimeoutStartSec = "infinity";
        ExecStartPre = "${pkgs.kmod}/bin/modprobe apple_wdt";
        ExecStart = "${pkgs.aurora-firstboot}/lib/aurora/aurora-initrd-root"
          + lib.optionalString perInstallDevices " --factory-efi ${layout.efiUUID}";
        Environment = "AURORA_IMAGE_LAYOUT=${layoutFile}";
      };
    };
    boot.initrd.systemd.services.aurora-apfs-stage-cleanup = {
      description = "Unmount Aurora APFS staging mount after sysroot is mounted";
      wantedBy = [ "initrd.target" ];
      after = [ "sysroot.mount" ];
      before = [ "initrd-switch-root.target" ];
      unitConfig = {
        DefaultDependencies = false;
        ConditionPathIsMountPoint = "/run/aurora-root/apfs-stage";
      };
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.util-linux}/bin/umount /run/aurora-root/apfs-stage";
      };
    };
    # sysroot.mount keeps the root device fileSystems names. When
    # aurora-initrd-root opens an encrypted root it points sysroot at
    # /dev/mapper/root itself (a runtime drop-in and a daemon-reload), as on
    # Fedora and ALARM. A root left plaintext (encryption declined at install,
    # or a layout the service leaves alone) mounts as it is; a static
    # What=/dev/mapper/root would wait for a mapper that never appears.
    boot.initrd.systemd.units = {
      "sysroot.mount" = {
        overrideStrategy = "asDropin";
        text = ''
          [Unit]
          Requires=aurora-initrd-root.service
          After=aurora-initrd-root.service
        '';
      };
    } // lib.genAttrs ([ "dev-mapper-root.device" ] ++ rootDeviceUnits) (_: {
      overrideStrategy = "asDropin";
      # The first-boot LUKS conversion replaces the plaintext device while the
      # initrd runs and can outlast systemd's default device-job timeout. The
      # root device returns as the opened mapper (same Btrfs UUID); keep
      # waiting while the conversion service runs, which reports its own
      # failures.
      text = ''
        [Unit]
        JobRunningTimeoutSec=infinity
      '';
    });
    # The shared aurora-firstboot.service, declared here because the package
    # carries no unit files. On desktop images the desktop's own setup creates
    # the owner (Plasma Setup on KDE, GNOME Initial Setup on GNOME), whose
    # password then also protects the disk. Minimal images and
    # any boot with aurora.firstboot=text use the text wizard on tty1, which
    # creates the owner itself; that option also starts it for recovery while
    # setup is no longer pending but no owner exists.
    systemd.services.aurora-firstboot = {
      description = "Aurora first-boot setup";
      wantedBy = [ "multi-user.target" ];
      # Plymouth must have started before setup uses or releases it.
      after = [ "local-fs.target" "systemd-user-sessions.service" "systemd-vconsole-setup.service" "plymouth-start.service" ];
      before = [ "display-manager.service" "getty@tty1.service" ];
      unitConfig.RequiresMountsFor = [ "/boot" "/boot/efi" "/home" ];
      unitConfig.ConditionPathExists = "|/var/lib/aurora/firstboot/pending";
      unitConfig.ConditionKernelCommandLine = "|aurora.firstboot=text";
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        TimeoutStartSec = "infinity";
        ExecStart = "${pkgs.aurora-firstboot}/lib/aurora/aurora-firstboot";
        # Keep tty1 available to Plymouth. The text wizard opens tty1 itself
        # after releasing the splash; the default desktop path uses PAM hooks.
        StandardInput = "null"; StandardOutput = "journal"; StandardError = "journal";
      };
    };
    # The owner's password, at its first sign-in, also becomes the disk
    # password (aurora-firstboot); first boot asks nothing on the splash,
    # which stops updating on the MacBook Neo once the system has started.
    # NixOS generates /etc/pam.d, so the hooks are declared here. While the
    # disk opens with its temporary key, the gate holds the new owner's
    # automatic login (Plasma Setup's) so the greeter asks for the password
    # once. After the rekey they return at once (the disk-rekeyed marker), and
    # the rekey sets aurora.firstboot.passwordHooks = false in owner.nix, so
    # the next rebuild removes them.
    environment.etc."aurora/password-hooks" = lib.mkIf config.aurora.firstboot.passwordHooks {
      text = lib.concatStringsSep " " (lib.optionals plasmaLogin [ "plasmalogin" "plasmalogin-autologin" ]
        ++ lib.optionals config.services.displayManager.sddm.enable [ "sddm" "sddm-autologin" ]
        ++ lib.optional config.services.displayManager.gdm.enable "gdm-password") + "\n";
    };
    security.pam.services = lib.mkIf config.aurora.firstboot.passwordHooks (let
      pamExec = "${config.security.pam.package}/lib/security/pam_exec.so";
      hook = "${pkgs.aurora-firstboot}/lib/aurora/aurora-password-hook";
      signIn = {
        order = 0;
        control = "optional";
        modulePath = pamExec;
        args = [ "quiet" "expose_authtok" hook ];
      };
      gate = {
        order = 0;
        control = "requisite";
        modulePath = pamExec;
        args = [ "quiet" hook "--gate" ];
      };
    in lib.mkMerge [
      (lib.mkIf plasmaLogin {
        plasmalogin.rules.auth.aurora-password-hook = signIn;
        plasmalogin-autologin.rules.auth.aurora-password-gate = gate;
      })
      (lib.mkIf config.services.displayManager.sddm.enable {
        sddm.rules.auth.aurora-password-hook = signIn;
        sddm-autologin.rules.auth.aurora-password-gate = gate;
      })
      (lib.mkIf config.services.displayManager.gdm.enable {
        gdm-password.rules.auth.aurora-password-hook = signIn;
      })
    ]);
    # The disk password is typed at the initrd prompt with console.keyMap and
    # at the greeter with the XKB layout. Derive the console keymap from the
    # XKB settings, as console.useXkbConfig does, but with mkDefault priority:
    # an explicit console.keyMap or console.useXkbConfig still wins.
    console.keyMap = lib.mkIf (xkb.layout != "us" || xkb.variant != "") (lib.mkDefault
      (pkgs.runCommand "xkb-console-keymap" { preferLocalBuild = true; } ''
        '${pkgs.buildPackages.ckbcomp}/bin/ckbcomp' \
          ${lib.optionalString (config.environment.sessionVariables ? XKB_CONFIG_ROOT)
            "-I${config.environment.sessionVariables.XKB_CONFIG_ROOT}"} \
          -model '${xkb.model}' -layout '${xkb.layout}' \
          -option '${xkb.options}' -variant '${xkb.variant}' > "$out"
      ''));
    # The first setup stores the chosen keyboard through localed, and the login
    # screen reads it from there. NixOS keeps localed from vconsole.conf and
    # restores the declared 00-keyboard.conf at every start, so after a restart
    # the login screen had the US keyboard again and refused a password typed
    # with another one. Give localed a keyboard file of its own, until the owner's
    # configuration names a layout. The language and the console stay declared
    # (i18n.imperativeLocale would release them too). The initrd is built with
    # console.keyMap; aurora-firstboot leaves the chosen keyboard on Boot for the
    # disk password prompt.
    systemd.services.systemd-localed.environment.SYSTEMD_ETC_VCONSOLE_CONF =
      lib.mkIf keepChosenKeyboard (lib.mkForce "/etc/aurora/vconsole.conf");
    # With a declared layout, tell aurora-firstboot which one the greeter uses,
    # so the rekey can compare it with the console keymap.
    environment.etc."aurora/keyboard" = lib.mkIf (!keepChosenKeyboard) {
      text = ''
        layout=${xkb.layout}
        variant=${xkb.variant}
      '';
    };
    # Later changes of the system's keyboard reach the disk password prompt too;
    # a layout from the configuration removes the one saved on Boot.
    systemd.paths.aurora-initrd-keymap = {
      description = "Follow keyboard changes for the disk password prompt";
      wantedBy = [ "paths.target" ];
      pathConfig.PathChanged = [ "/etc/aurora/vconsole.conf" "/etc/aurora/keyboard" ];
    };
    systemd.services.aurora-initrd-keymap = {
      description = "Give the Aurora disk password prompt the system keyboard";
      unitConfig.RequiresMountsFor = [ "/boot" ];
      environment = chosenKeyboardFile;
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.aurora-firstboot}/lib/aurora/aurora-firstboot --sync-initrd-keymap";
      };
    };
    systemd.services.aurora-disk-rekey = {
      description = "Let the Aurora owner password unlock the disk";
      unitConfig.ConditionPathExists = "/run/aurora-firstboot/password";
      unitConfig.RequiresMountsFor = [ "/boot" ];
      environment = chosenKeyboardFile;
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.aurora-firstboot}/lib/aurora/aurora-firstboot --rekey";
        StandardOutput = "journal";
        StandardError = "journal";
      };
    };
    # The shared recovery-key units. Sealing the disk to the owner's password
    # also makes a recovery key with a keyslot of its own; aurora-firstboot
    # starts these units then, and enables them on other distributions but
    # not on NixOS, so they are declared and enabled here. Their conditions
    # keep them idle where no key was made or once it was shown.
    systemd.services.aurora-recovery-key = {
      description = "Hand the disk recovery key to its owner's session once";
      wantedBy = [ "multi-user.target" ];
      unitConfig.ConditionPathExists = [ "/var/lib/aurora/firstboot/recovery-key" "!/var/lib/aurora/firstboot/recovery-key-shown" ];
      serviceConfig = recoveryKeySandbox // {
        Type = "oneshot";
        ExecStart = "${pkgs.aurora-firstboot}/lib/aurora/aurora-recovery-key --publish";
        ReadWritePaths = [ "/run" ];
      };
    };
    systemd.paths.aurora-recovery-key-done = {
      description = "Watch for the owner's confirmation of the disk recovery key";
      wantedBy = [ "multi-user.target" ];
      unitConfig.ConditionPathExists = "/var/lib/aurora/firstboot/recovery-key";
      pathConfig.PathExists = "/run/aurora-recovery-key/acknowledged";
    };
    systemd.services.aurora-recovery-key-done = {
      description = "Delete the stored copies of the disk recovery key once it was shown";
      serviceConfig = recoveryKeySandbox // {
        Type = "oneshot";
        ExecStart = "${pkgs.aurora-firstboot}/lib/aurora/aurora-recovery-key --acknowledged";
        ReadWritePaths = [ "/run" "/var/lib/aurora/firstboot" ];
      };
    };
    # Every graphical session watches for the owner-only copy; only the
    # owner's can read it. The dialog is the desktop's own (kdialog on KDE,
    # zenity on GNOME), which the program finds on PATH; notify-send points
    # any other session to the console fallback.
    systemd.user.paths.aurora-recovery-key-show = {
      description = "Show the disk recovery key in the owner's session once it is handed over";
      wantedBy = [ "graphical-session.target" ];
      partOf = [ "graphical-session.target" ];
      pathConfig = {
        PathExists = "/run/aurora-recovery-key/key";
        Unit = "aurora-recovery-key-show.service";
      };
    };
    systemd.user.services.aurora-recovery-key-show = {
      description = "Show the disk recovery key once";
      partOf = [ "graphical-session.target" ];
      after = [ "graphical-session.target" ];
      path = lib.optional config.services.desktopManager.plasma6.enable pkgs.kdePackages.kdialog
        ++ lib.optional config.services.desktopManager.gnome.enable pkgs.zenity
        ++ lib.optional (config.aurora.desktop != "minimal") pkgs.libnotify;
      serviceConfig = {
        Type = "oneshot";
        # Stays active for the rest of the session, so the key is offered
        # once per session and the path unit does not start it again.
        RemainAfterExit = true;
        ExecStart = "${pkgs.aurora-firstboot}/lib/aurora/aurora-recovery-key --show";
      };
    };
    # The shared plymouth-quit.service drop-in: the splash stays up until
    # first-boot setup has finished, with any display manager.
    systemd.services.plymouth-quit = lib.mkIf config.boot.plymouth.enable {
      after = [ "aurora-firstboot.service" ];
    };
    # Plasma Setup waits for the desktop handoff, and is skipped, never failed,
    # while first boot is pending or when the text wizard created the owner.
    systemd.services.plasma-setup = lib.mkIf config.aurora.plasmaSetup.enable {
      after = [ "aurora-firstboot.service" ];
      unitConfig.ConditionPathExists = [ "!/var/lib/aurora/firstboot/pending" "!/var/lib/aurora/firstboot/complete" ];
    };
    # Until the owner performs the first rebuild, the factory generation still
    # contains its generic hostname. Restore the chosen name after activation.
    # Once owner.nix is built, its normal user declaration removes this bridge.
    systemd.services.aurora-owner-hostname = lib.mkIf
      (lib.filterAttrs (_: user: user.isNormalUser) config.users.users == {}) {
      description = "Restore the Aurora owner's hostname before the first rebuild";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-pre.target" ];
      after = [ "local-fs.target" ];
      before = [ "network-pre.target" "NetworkManager.service" "systemd-hostnamed.service" ];
      unitConfig.ConditionPathExists = "/var/lib/aurora/firstboot/complete";
      serviceConfig.Type = "oneshot";
      path = [ pkgs.coreutils ];
      script = ''
        state=/var/lib/aurora/firstboot
        [[ -f $state/owner && ! -L $state/owner ]] || exit 1
        mapfile -t owner < "$state/owner"
        (( ''${#owner[@]} == 2 )) || exit 1
        [[ $(<"$state/complete") == "''${owner[0]}" ]] || exit 1
        hostname=''${owner[1]}
        [[ $hostname =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$ ]] || exit 1
        printf '%s\n' "$hostname" > /etc/hostname.aurora-new
        chmod 0644 /etc/hostname.aurora-new
        mv -Tf /etc/hostname.aurora-new /etc/hostname
        printf '%s\n' "$hostname" > /proc/sys/kernel/hostname
      '';
    };
    # NixOS normally directs hostnamed to its immutable generation's hostname.
    # The factory generation must instead read the owner-updated /etc file.
    systemd.services.systemd-hostnamed = lib.mkIf
      (lib.filterAttrs (_: user: user.isNormalUser) config.users.users == {}) {
      environment.SYSTEMD_ETC_HOSTNAME = lib.mkForce "/etc/hostname";
    };
    # Plasma Login's unit is plasmalogin.service, which NixOS also links as
    # display-manager.service: a display-manager definition beside it would be
    # replaced by that link. The GDM and SDDM modules define
    # display-manager.service itself.
    systemd.services.plasmalogin = lib.mkIf (config.aurora.desktop != "minimal" && plasmaLogin) greeterGate;
    systemd.services.display-manager = lib.mkIf (config.aurora.desktop != "minimal" && !plasmaLogin) greeterGate;
    systemd.services."getty@" = {
      overrideStrategy = "asDropin";
      unitConfig.ConditionPathExists = "!/var/lib/aurora/firstboot/pending";
      after = [ "aurora-firstboot.service" ];
    };
    systemd.services."serial-getty@" = {
      overrideStrategy = "asDropin";
      unitConfig.ConditionPathExists = "!/var/lib/aurora/firstboot/pending";
      after = [ "aurora-firstboot.service" ];
    };
    # Desktop images create the owner imperatively in wheel while root stays
    # locked. Declaring users.users.<owner> later without "wheel" keeps wheel on
    # the first switch and strips it on the next activation. Refuse a switch
    # that would leave no wheel administrator while root is locked.
    system.preSwitchChecks.aurora-owner-wheel = lib.mkIf config.security.sudo.enable ''
      case "$2" in
        switch|boot|test)
          ${pkgs.python3.interpreter} ${../scripts/check-owner-wheel.py} --config ${ownerWheelConfig}
          ;;
      esac
    '';
  };
}
