{ pkgs, nixpkgs, self, imageProbe }:
let
  inherit (nixpkgs) lib;
  kde = self.nixosConfigurations.aurora-kde.config;
  gnome = self.nixosConfigurations.aurora-gnome.config;
  minimal = self.nixosConfigurations.aurora-minimal.config;
  firstboot = imageProbe.config.systemd.services.aurora-firstboot;
  plasmaSetup = kde.systemd.services.plasma-setup;
  plasmaSetupPackage = self.nixosConfigurations.aurora-kde.pkgs.kdePackages.plasma-setup;
  gnomePkgs = self.nixosConfigurations.aurora-gnome.pkgs;
  installs = packages: lib.any (package: package.pname or "" == "plasma-setup") packages;
  patchedWith = name: package: lib.any (patch: lib.hasSuffix "-${name}" (toString patch)) (package.patches or [ ]);
  launchAuth = lib.splitString "\n" gnome.security.pam.services.gdm-launch-environment.text;
  autologinAuth = lib.filter (lib.hasPrefix "auth ")
    (lib.splitString "\n" kde.security.pam.services.plasmalogin-autologin.text);
  greeter = kde.systemd.services.plasmalogin;
  kdeWith = module: (self.nixosConfigurations.aurora-kde.extendModules { modules = [ module ]; }).config;
  # What the rekey writes into owner.nix once the password unlocks the disk.
  kdeRekeyed = kdeWith { aurora.firstboot.passwordHooks = false; };
  kdeGerman = kdeWith { services.xserver.xkb.layout = "de"; };
  kdeGermanFrenchConsole = kdeWith { services.xserver.xkb.layout = "de"; console.keyMap = "fr"; };
  kdeSshAtBoot = kdeWith { aurora.openssh.startAtBoot = true; };
  kdeSshAtBootClosed = kdeWith { aurora.openssh.startAtBoot = true; services.openssh.openFirewall = false; };
  kdeSshClosedExplicit = kdeWith { services.openssh.openFirewall = false; };
  kdeSshSocket = kdeWith { services.openssh.startWhenNeeded = true; };
  kdeSshCustomPort = kdeWith { services.openssh.ports = [ 2222 ]; };
  kdeSshNftables = kdeWith { networking.nftables.enable = true; };
  kdeOwnerNoWheel = kdeWith {
    users.users.alice = { isNormalUser = true; extraGroups = [ "accel" ]; };
  };
  kdeOwnerWithWheel = kdeWith {
    users.users.alice = { isNormalUser = true; extraGroups = [ "wheel" "accel" ]; };
  };
  kdeOwnerCustomSudo = kdeWith {
    users.users.alice = { isNormalUser = true; };
    security.sudo.extraRules = [{ users = [ "alice" ]; commands = [{ command = "ALL"; }]; }];
  };
  kdeLockedRootNoWheel = kdeWith {
    users.users.root.hashedPassword = "!";
    users.users.alice = { isNormalUser = true; };
  };
  consumerSystem = machineModule: (nixpkgs.lib.nixosSystem {
    system = pkgs.stdenv.hostPlatform.system;
    modules = [
      self.inputs.apple-silicon.nixosModules.default
      self.nixosModules.default
      self.nixosModules.image
      self.nixosModules.installed
      {
        nixpkgs.overlays = [ self.inputs.apple-silicon.overlays.default self.overlays.default ];
        nix.registry.nixpkgs.flake = lib.mkDefault nixpkgs;
      }
      machineModule
    ];
  }).config;
  factoryLayouts = builtins.fromJSON (builtins.readFile ../images/layouts.json);
  existingKdeInstall = consumerSystem ({ lib, ... }: {
    aurora.desktop = "kde";
    system.stateVersion = "26.05";
    aurora.imageLayout = lib.mkForce factoryLayouts.kde;
  });
  rebuiltNewKdeInstall = consumerSystem ({ lib, ... }: {
    aurora.desktop = "kde";
    system.stateVersion = "26.05";
    aurora.imageLayout = lib.mkForce {
      rootUUID = "eb688499-cc41-4c4c-b00b-dbf33e05427c";
      bootUUID = "3429647d-29a2-411c-8924-2545fda1ec34";
      efiUUID = "1E08-14ED";
      perInstallDevices = true;
    };
  });
  localedKeyboard = c: c.systemd.services.systemd-localed.environment.SYSTEMD_ETC_VCONSOLE_CONF;
  # Graphical first boot: each failed expectation is reported by name.
  desktopExpectations = {
    "factory fstab and initrd use the same per-install devices" = lib.all (profile: let
      c = profile.config;
      initrd = c.boot.initrd.systemd;
    in c.fileSystems."/".device == "/dev/disk/aurora/root"
      && c.fileSystems."/home".device == c.fileSystems."/".device
      && c.fileSystems."/boot".device == "/dev/disk/aurora/boot"
      && c.fileSystems."/boot/efi".device == "/dev/disk/aurora/efi"
      && lib.hasInfix "/boot/aurora/install-ids.applied" c.boot.loader.grub.extraInstallCommands
      && lib.hasInfix "JobRunningTimeoutSec=infinity" initrd.units."dev-disk-aurora-root.device".text
      && lib.hasSuffix " --factory-efi ${c.aurora.imageLayout.efiUUID}"
        initrd.services.aurora-initrd-root.serviceConfig.ExecStart)
      (lib.attrValues self.nixosConfigurations);
    "existing installs with factory layout IDs keep by-uuid mounts when perInstallDevices is unset" = let
      c = existingKdeInstall;
      layout = c.aurora.imageLayout;
    in !layout.perInstallDevices
      && c.fileSystems."/".device == "/dev/disk/by-uuid/${layout.rootUUID}"
      && c.fileSystems."/home".device == c.fileSystems."/".device
      && c.fileSystems."/boot".device == "/dev/disk/by-uuid/${layout.bootUUID}"
      && c.fileSystems."/boot/efi".device == "/dev/disk/by-uuid/${layout.efiUUID}"
      && lib.hasSuffix "/aurora-initrd-root" c.boot.initrd.systemd.services.aurora-initrd-root.serviceConfig.ExecStart;
    "new installs keep /dev/disk/aurora mounts across rebuilds after UUID rotation" = let
      c = rebuiltNewKdeInstall;
      initrd = c.boot.initrd.systemd;
    in c.aurora.imageLayout.perInstallDevices
      && c.fileSystems."/".device == "/dev/disk/aurora/root"
      && c.fileSystems."/home".device == c.fileSystems."/".device
      && c.fileSystems."/boot".device == "/dev/disk/aurora/boot"
      && c.fileSystems."/boot/efi".device == "/dev/disk/aurora/efi"
      && lib.hasInfix "/boot/aurora/install-ids.applied" c.boot.loader.grub.extraInstallCommands
      && lib.hasInfix "JobRunningTimeoutSec=infinity" initrd.units."dev-disk-aurora-root.device".text
      && lib.hasSuffix " --factory-efi ${c.aurora.imageLayout.efiUUID}"
        initrd.services.aurora-initrd-root.serviceConfig.ExecStart;
    "a layout with perInstallDevices false mounts UUIDs directly" = let
      c = imageProbe.config;
      layout = c.aurora.imageLayout;
    in c.fileSystems."/".device == "/dev/disk/by-uuid/${layout.rootUUID}"
      && c.fileSystems."/home".device == c.fileSystems."/".device
      && c.fileSystems."/boot".device == "/dev/disk/by-uuid/${layout.bootUUID}"
      && c.fileSystems."/boot/efi".device == "/dev/disk/by-uuid/${layout.efiUUID}"
      && lib.hasSuffix "/aurora-initrd-root" c.boot.initrd.systemd.services.aurora-initrd-root.serviceConfig.ExecStart;
    "every factory image includes installed-system update commands" = lib.all (profile:
      lib.all (name: lib.any (package: package.name or "" == name) profile.config.environment.systemPackages)
        [ "aurora-update" "aurora-install-stage2" ]
      && !(profile.config.boot.loader.grub.extraFiles ? "m1n1/boot.bin")
      && lib.hasInfix "aurora-install-stage2" profile.config.boot.loader.grub.extraInstallCommands)
      (lib.attrValues self.nixosConfigurations);
    "activation restores per-device firmware after udev changes its path" =
      lib.elem "udevd" minimal.system.activationScripts.auroraFirmwarePath.deps;
    "desktop images boot with the Aurora splash" = kde.boot.plymouth.enable && gnome.boot.plymouth.enable
      && kde.boot.plymouth.theme == "aurora" && gnome.boot.plymouth.theme == "aurora"
      && lib.all (c: lib.any (p: (p.pname or "") == "plymouth-theme-aurora") c.boot.plymouth.themePackages) [ kde gnome ]
      && lib.all (c: lib.hasInfix "DeviceScale=1" c.boot.plymouth.extraConfig) [ kde gnome ];
    "every profile selects the patched Plymouth" = lib.all (c:
      c.boot.plymouth.package.drvPath == pkgs.plymouth.drvPath
      && patchedWith "0001-ply-device-manager-Fix-race-in-fb_device_has_drm_dev.patch" c.boot.plymouth.package
      && patchedWith "0001-ply-device-manager-fix-default-XKB-keymap-fallback-o.patch" c.boot.plymouth.package
      && patchedWith "0001-ply-terminal-Keep-terminal-input-nonblocking.patch" c.boot.plymouth.package
      && patchedWith "0001-Fix-splash-keyboard-lifetime.patch" c.boot.plymouth.package
      && c.boot.plymouth.package.scriptKeyboardLifetime >= 1
      && patchedWith "0002-drm-Reset-inherited-HDR-connector-state-before-SDR.patch" c.boot.plymouth.package
      && patchedWith "0003-drm-Flush-only-the-damaged-areas.patch" c.boot.plymouth.package
      && c.boot.plymouth.package.doCheck) [ kde gnome minimal ];
    # nixos-apple-silicon turns iio-sensor-proxy on. With a sensor and no default
    # curve, automatic brightness in KWin holds the panel at 100%.
    "every profile reads the light sensor, and KWin has a curve to follow it with" = lib.all (c:
      c.hardware.sensor.iio.enable
      && patchedWith "iio-sensor-proxy-ambient-colour-temperature.patch" c.hardware.sensor.iio.package) [ kde gnome minimal ]
      && patchedWith "kwin-default-auto-brightness-curve.patch" self.nixosConfigurations.aurora-kde.pkgs.kdePackages.kwin;
    "minimal images boot without a splash" = !minimal.boot.plymouth.enable
      && !(minimal.boot.initrd.systemd.services ? plymouth-start)
      && !(minimal.systemd.services ? plymouth-start);
    "the initrd asks for no TPM drivers, which the shared kernel lacks" = lib.all (c:
      !(lib.elem "tpm-tis" c.boot.initrd.availableKernelModules)
      && !(lib.elem "tpm-crb" c.boot.initrd.availableKernelModules)) [ kde gnome minimal ];
    "every image has an OpenSSH server that starts only on request and opens the firewall while running" = lib.all (c:
      let fw = c.systemd.services.aurora-sshd-firewall; in
      c.services.openssh.enable && !c.services.openssh.startWhenNeeded
      && c.systemd.services.sshd.wantedBy == [ ] && c.systemd.services.sshd-keygen.wantedBy == [ ]
      && lib.elem "sshd-keygen.service" c.systemd.services.sshd.wants
      && !(lib.elem 22 c.networking.firewall.allowedTCPPorts)
      && c.systemd.services ? aurora-sshd-firewall
      && fw.wantedBy == [ "sshd.service" ]
      && lib.elem "sshd.service" fw.bindsTo
      && lib.elem "firewall.service" fw.partOf
      && lib.elem "sshd.service" fw.after
      && lib.elem "firewall.service" fw.after
      && fw.unitConfig.ReloadPropagatedFrom == "firewall.service"
      && lib.hasInfix "--backend iptables open 22" fw.serviceConfig.ExecStart
      && lib.hasInfix "--backend iptables open 22" fw.serviceConfig.ExecReload
      && lib.hasInfix "--backend iptables close 22" fw.serviceConfig.ExecStop
      && lib.hasInfix "aurora-sshd-firewall --backend iptables sync 22" c.networking.firewall.extraCommands) [ kde gnome minimal ];
    "aurora.openssh.startAtBoot starts the OpenSSH server at boot and opens its firewall ports by default" =
      lib.elem "multi-user.target" kdeSshAtBoot.systemd.services.sshd.wantedBy
      && lib.elem "multi-user.target" kdeSshAtBoot.systemd.services.sshd-keygen.wantedBy
      && kdeSshAtBoot.services.openssh.openFirewall
      && lib.elem 22 kdeSshAtBoot.networking.firewall.allowedTCPPorts
      && !(kdeSshAtBoot.systemd.services ? aurora-sshd-firewall);
    "explicit services.openssh.openFirewall = false keeps SSH ports closed in all modes" =
      !(lib.elem 22 kdeSshAtBootClosed.networking.firewall.allowedTCPPorts)
      && !(kdeSshAtBootClosed.systemd.services ? aurora-sshd-firewall)
      && !(lib.elem 22 kdeSshClosedExplicit.networking.firewall.allowedTCPPorts)
      && !(kdeSshClosedExplicit.systemd.services ? aurora-sshd-firewall);
    "socket-activated OpenSSH opens its firewall ports declaratively" =
      kdeSshSocket.services.openssh.openFirewall
      && lib.elem 22 kdeSshSocket.networking.firewall.allowedTCPPorts
      && !(kdeSshSocket.systemd.services ? aurora-sshd-firewall);
    "dynamic SSH firewall follows custom ports and nftables backend" =
      lib.hasInfix "--backend iptables open 2222" kdeSshCustomPort.systemd.services.aurora-sshd-firewall.serviceConfig.ExecStart
      && lib.hasInfix "--backend nftables open 22" kdeSshNftables.systemd.services.aurora-sshd-firewall.serviceConfig.ExecStart
      && lib.elem "nftables.service" kdeSshNftables.systemd.services.aurora-sshd-firewall.partOf
      && kdeSshNftables.systemd.services.aurora-sshd-firewall.unitConfig.ReloadPropagatedFrom == "nftables.service"
      && kdeSshNftables.networking.firewall.extraCommands == "";
    "desktop images start graphical.target" = kde.systemd.defaultUnit == "graphical.target"
      && gnome.systemd.defaultUnit == "graphical.target";
    "the owner's session is shown the disk recovery key with the desktop's own dialog" = let
      dialogs = c: map (package: package.pname or "") c.systemd.user.services.aurora-recovery-key-show.path;
    in lib.all (c: lib.elem "multi-user.target" c.systemd.services.aurora-recovery-key.wantedBy
      && lib.elem "multi-user.target" c.systemd.paths.aurora-recovery-key-done.wantedBy
      && lib.elem "graphical-session.target" c.systemd.user.paths.aurora-recovery-key-show.wantedBy) [ kde gnome minimal ]
      && lib.elem "kdialog" (dialogs kde) && lib.elem "zenity" (dialogs gnome);
    "the splash quits only after first-boot setup" = !(lib.elem "plymouth-quit.service" firstboot.after)
      && lib.elem "aurora-firstboot.service" kde.systemd.services.plymouth-quit.after
      && lib.elem "aurora-firstboot.service" gnome.systemd.services.plymouth-quit.after;
    "first boot runs while pending, or for aurora.firstboot=text" =
      firstboot.unitConfig.ConditionPathExists == "|/var/lib/aurora/firstboot/pending"
      && firstboot.unitConfig.ConditionKernelCommandLine == "|aurora.firstboot=text";
    "first boot never takes tty1 from Plymouth" = firstboot.serviceConfig.StandardInput == "null"
      && !(firstboot.serviceConfig ? TTYPath) && !(firstboot.serviceConfig ? TTYVHangup);
    "images create the owner imperatively" = kde.users.mutableUsers && gnome.users.mutableUsers && minimal.users.mutableUsers;
    "Plasma Setup runs on KDE images only" = kde.aurora.plasmaSetup.enable
      && !gnome.aurora.plasmaSetup.enable && !minimal.aurora.plasmaSetup.enable;
    "Plasma Setup is enabled after the disk step" = lib.elem "multi-user.target" plasmaSetup.wantedBy
      && lib.elem "aurora-firstboot.service" plasmaSetup.after
      && plasmaSetup.unitConfig.ConditionPathExists == [ "!/var/lib/aurora/firstboot/pending" "!/var/lib/aurora/firstboot/complete" ];
    "Plasma Setup's unit, D-Bus helper, tmpfiles and polkit files are installed" = installs kde.systemd.packages
      && installs kde.services.dbus.packages && installs kde.systemd.tmpfiles.packages && installs kde.environment.systemPackages;
    "Plasma Setup is patched for NixOS paths" = patchedWith "plasma-setup-nixos-paths.patch" plasmaSetupPackage;
    "Plasma Setup's autostart entry is not executable" =
      kde.systemd.tmpfiles.settings.plasma-setup-xdg-autostart."/run/plasma-setup/.config/autostart/*.desktop".z.mode == "0640";
    "the setup user is a system user with its sysusers home" = kde.users.users.plasma-setup.isSystemUser
      && kde.users.users.plasma-setup.home == "/run/plasma-setup" && kde.users.groups ? plasma-setup;
    "KDE signs in with Plasma Login Manager, whose greeter runs on KWin Wayland, not SDDM" =
      kde.services.displayManager.plasma-login-manager.enable && !kde.services.displayManager.sddm.enable
      && !gnome.services.displayManager.plasma-login-manager.enable
      && !minimal.services.displayManager.plasma-login-manager.enable;
    "Plasma Login is the display-manager.service alias and the only KDE greeter unit" =
      lib.elem "display-manager.service" greeter.aliases && lib.elem "graphical.target" greeter.wantedBy
      && !(kde.systemd.services ? display-manager);
    "Plasma starts on the picture below the notch, after the boot splash quits" =
      lib.any (lib.hasSuffix "plymouth quit") greeter.serviceConfig.ExecStartPre
      && lib.hasInfix "aurora-plasma-notch" (lib.last greeter.serviceConfig.ExecStartPre)
      && !(gnome.systemd.services ? plasmalogin);
    "the KDE greeter waits for the disk step" = lib.elem "aurora-firstboot.service" greeter.after
      && greeter.unitConfig.ConditionPathExists == "!/var/lib/aurora/firstboot/pending";
    "graphical display managers wait for the Apple GPU render node" =
      lib.elem "aurora-gpu-ready.service" greeter.after
      && lib.elem "aurora-gpu-ready.service" greeter.wants
      && lib.elem "aurora-gpu-ready.service" gnome.systemd.services.display-manager.after
      && lib.elem "aurora-gpu-ready.service" gnome.systemd.services.display-manager.wants
      && lib.elem "aurora-gpu-ready.service" kde.systemd.services.plymouth-quit.after
      && lib.elem "aurora-gpu-ready.service" gnome.systemd.services.plymouth-quit.after;
    "Plasma Login may log the setup user in automatically: no UID floor" = autologinAuth != [ ]
      && !(lib.any (lib.hasInfix "pam_succeed_if.so") autologinAuth);
    "Plasma Login reads Plasma Setup's autologin from /etc/plasmalogin.conf.d" =
      kde.environment.etc ? "plasmalogin.conf.d/00-nixos-defaults.conf";
    "Plasma Setup's autologin session exists" = lib.elem "plasma" kde.services.displayManager.sessionData.sessionNames;
    "the Nix build users are not counted as accounts" = kde.security.loginDefs.settings.UID_MAX < kde.ids.uids.nixbld;
    "Plasma Login keeps the splash for the disk password, as GDM does" =
      lib.elem "plymouth-quit.service" greeter.conflicts && lib.elem "plymouth-quit.service" greeter.onFailure
      && kde.systemd.services.plymouth-quit.wantedBy == [ ]
      && lib.elem "plymouth-quit.service" gnome.systemd.services.display-manager.conflicts;
    "GNOME Initial Setup runs on GNOME images only" = gnome.aurora.gnomeInitialSetup.enable
      && gnome.services.gnome.gnome-initial-setup.enable
      && !kde.aurora.gnomeInitialSetup.enable && !minimal.aurora.gnomeInitialSetup.enable;
    "GDM finds GNOME Initial Setup's session via XDG_DATA_DIRS" =
      lib.versionAtLeast gnomePkgs.gdm.version "51"
      && lib.elem "${builtins.unsafeDiscardStringContext (toString gnomePkgs.gnome-initial-setup)}/share"
        (lib.splitString ":" (builtins.unsafeDiscardStringContext (gnome.systemd.services.display-manager.environment.XDG_DATA_DIRS or "")))
      && lib.any (package: package.pname or "" == "gnome-initial-setup") gnome.services.displayManager.gdm.extraPackages;
    "GNOME Initial Setup keeps its account and password pages" =
      lib.any (lib.hasInfix "aurora-gnome-initial-setup-vendor.conf") gnomePkgs.gnome-initial-setup.mesonFlags;
    "GDM runs the setup session as its gnome-initial-setup users" =
      lib.all (name: let user = gnome.users.users.${name} or { }; in
        user.isSystemUser or false && user.group or "" == "gnome-initial-setup"
        && user.home or "" == "/run/gdm/home/${name}")
        [ "gnome-initial-setup" "gnome-initial-setup-2" "gnome-initial-setup-5" ]
      && lib.length (lib.filter (lib.hasInfix "user ingroup gdm:gnome-initial-setup") launchAuth) == 3;
    "the setup session keeps gnome-session's template" =
      gnome.systemd.user.targets."gnome-session@gnome-initial-setup".overrideStrategy == "asDropin";
    "GDM's setup-done marker is cleared only before the display manager starts" =
      lib.elem "display-manager.service" gnome.systemd.services.aurora-gnome-initial-setup.wantedBy
      && lib.elem "display-manager.service" gnome.systemd.services.aurora-gnome-initial-setup.before
      && gnome.systemd.services.aurora-gnome-initial-setup.unitConfig.ConditionPathExists == "/run/gdm/gdm.ran-initial-setup";
    "GNOME declares its account setup to aurora-firstboot" =
      gnome.environment.etc."aurora/desktop-account-setup".text == "gnome-initial-setup\n"
      && !(kde.environment.etc ? "aurora/desktop-account-setup")
      && !(minimal.environment.etc ? "aurora/desktop-account-setup");
    "the first password sign-in hooks are declared until the rekey" =
      kde.security.pam.services.plasmalogin.rules.auth ? aurora-password-hook
      && kde.security.pam.services.plasmalogin-autologin.rules.auth ? aurora-password-gate
      && lib.hasInfix "aurora-password-hook" kde.security.pam.services.plasmalogin.text
      && gnome.security.pam.services.gdm-password.rules.auth ? aurora-password-hook
      && kde.environment.etc."aurora/password-hooks".text == "plasmalogin plasmalogin-autologin\n"
      && gnome.environment.etc."aurora/password-hooks".text == "gdm-password\n";
    "a rebuild after the rekey removes the hooks" =
      !(kdeRekeyed.security.pam.services.plasmalogin.rules.auth ? aurora-password-hook)
      && !(kdeRekeyed.security.pam.services.plasmalogin-autologin.rules.auth ? aurora-password-gate)
      && !(lib.hasInfix "aurora-password-hook" kdeRekeyed.security.pam.services.plasmalogin.text)
      && !(kdeRekeyed.environment.etc ? "aurora/password-hooks");
    "the login screen gets the keyboard chosen in the first setup" = lib.all (c: localedKeyboard c == "/etc/aurora/vconsole.conf"
        && !(c.environment.etc ? "aurora/keyboard")) [ kde gnome ]
      && localedKeyboard minimal == "/etc/static/vconsole.conf";
    "the disk password prompt can load the keyboard chosen in the first setup" = lib.all (c:
        lib.any (entry: toString (entry.source or entry) == toString (lib.getBin gnomePkgs.kbd))
          c.boot.initrd.systemd.storePaths) [ kde gnome minimal ]
      && lib.all (c: c.systemd.paths.aurora-initrd-keymap.pathConfig.PathChanged == [ "/etc/aurora/vconsole.conf" "/etc/aurora/keyboard" ]
        && lib.all (unit: c.systemd.services.${unit}.environment.AURORA_VCONSOLE_CONF == "/etc/aurora/vconsole.conf")
          [ "aurora-disk-rekey" "aurora-initrd-keymap" ]) [ kde gnome ];
    "the language and the console stay declared" = lib.all (c: !c.i18n.imperativeLocale
        && c.environment.etc ? "locale.conf" && c.environment.etc ? "vconsole.conf"
        && c.systemd.services.systemd-localed.environment.SYSTEMD_ETC_LOCALE_CONF == "/etc/static/locale.conf") [ kde gnome minimal ];
    "a keyboard in the configuration wins over the one chosen in the setup" =
      localedKeyboard kdeGerman == "/etc/static/vconsole.conf";
    "the console keymap follows the XKB layout unless set" = kde.console.keyMap == "us"
      && lib.hasSuffix "-xkb-console-keymap" (toString kdeGerman.console.keyMap)
      && kdeGermanFrenchConsole.console.keyMap == "fr"
      && lib.hasInfix "layout=de\n" kdeGerman.environment.etc."aurora/keyboard".text;
    "the initrd unlock prompt waits for the console keymap" = lib.elem "systemd-vconsole-setup.service"
      imageProbe.config.boot.initrd.systemd.services.aurora-initrd-root.after;
    "NetworkManager's dispatcher stays on the bus until NetworkManager stops" = lib.all (c: let
        dispatcher = c.systemd.services.NetworkManager-dispatcher;
      in lib.elem "NetworkManager.service" dispatcher.before
        && dispatcher.serviceConfig.ExecStart
          == [ "" "${c.networking.networkmanager.package}/libexec/nm-dispatcher --persist" ])
      [ kde gnome minimal ];
    "systemd-modules-load asks only for modules this kernel provides" = lib.all (c: let
        conf = lib.splitString "\n" c.environment.etc."modules-load.d/nixos.conf".source.text;
      in lib.elem "loop" conf && !(lib.elem "atkbd" conf) && !(lib.elem "cpufreq_schedutil" conf))
      [ kde gnome minimal ];
    # dbus-broker logs "Ignoring duplicate name" for each service file
    # it reads a second time (modules/dbus.nix).
    # GDM's sessions have no system-path in XDG_DATA_DIRS.
    "each bus reads system-path, and no package that is in it once more" = lib.all (c: let
        sw = toString c.system.path;
        linked = map toString (lib.concatMap (output: output.paths) c.system.path.chosenOutputs);
        dirs = c.environment.etc."dbus-1".source.busServiceDirectories or { system = [ ]; session = [ ]; };
        once = list: list == lib.unique list && !(lib.any (p: p != sw && lib.elem p linked) list);
      in once dirs.system && once dirs.session && lib.elem sw dirs.system && lib.elem sw dirs.session)
      [ kde gnome minimal ];
    "installer images refuse switches that would strip the last wheel administrator" = lib.all (c:
      lib.hasInfix "check-owner-wheel.py" (c.system.preSwitchChecks.aurora-owner-wheel or ""))
      [ kde gnome minimal ];
  };
in pkgs.runCommand "aurora-firstboot-image-evaluation" {
  rootUnit = let
    units = imageProbe.config.boot.initrd.systemd.units;
  in lib.concatMapStrings (name: units.${name}.text)
    (lib.filter (lib.hasPrefix "dev-disk-by\\x2duuid-") (lib.attrNames units));
  desktopFailures = lib.concatStringsSep "\n" (lib.attrNames (lib.filterAttrs (_: met: !met) desktopExpectations));
  stage2Preserved = if builtins.hasAttr "m1n1/boot.bin" imageProbe.config.boot.loader.grub.extraFiles
    || builtins.hasAttr "m1n1/boot.bin" minimal.boot.loader.grub.extraFiles
    || !(nixpkgs.lib.hasInfix "aurora-install-stage2" imageProbe.config.boot.loader.grub.extraInstallCommands)
    || imageProbe.config.system.autoUpgrade.enable
    then "0" else "1";
  units = builtins.toJSON {
    firstboot = imageProbe.config.systemd.services.aurora-firstboot.serviceConfig;
    initrd = imageProbe.config.boot.initrd.systemd.services.aurora-initrd-root.serviceConfig;
    kernelModules = imageProbe.config.boot.initrd.kernelModules;
    sysroot = imageProbe.config.boot.initrd.systemd.units."sysroot.mount".text;
    rootDevice = imageProbe.config.boot.initrd.systemd.units."dev-mapper-root.device".text;
    mounts = map (mount: { inherit (mount) what where; }) imageProbe.config.boot.initrd.systemd.mounts;
    layout = imageProbe.config.aurora.imageLayout;
  };
  ownerWheelChecks = builtins.toJSON {
    kde = kde.system.preSwitchChecks.aurora-owner-wheel;
    gnome = gnome.system.preSwitchChecks.aurora-owner-wheel;
    minimal = minimal.system.preSwitchChecks.aurora-owner-wheel;
    noWheel = kdeOwnerNoWheel.system.preSwitchChecks.aurora-owner-wheel;
    withWheel = kdeOwnerWithWheel.system.preSwitchChecks.aurora-owner-wheel;
    customSudo = kdeOwnerCustomSudo.system.preSwitchChecks.aurora-owner-wheel;
    lockedRootNoWheel = kdeLockedRootNoWheel.system.preSwitchChecks.aurora-owner-wheel;
  };
} ''
  [[ "$stage2Preserved" == 1 ]] || { echo 'installed rebuilds must install Stage 2 through aurora-install-stage2 only, and never upgrade unattended' >&2; exit 1; }
  if [[ -n "$desktopFailures" ]]; then
    printf 'graphical first boot: %s\n' "$desktopFailures" >&2
    exit 1
  fi
  ${pkgs.python3.interpreter} - ${../scripts/check-owner-wheel.py} <<'PY'
import json, os, re, subprocess, sys, tempfile
from pathlib import Path

script = sys.argv[1]
checks = json.loads(os.environ["ownerWheelChecks"])

def extract_cfg(snippet: str) -> Path:
    m = re.search(r"--config\s+(\S+)", snippet)
    assert m, f"missing --config in {snippet!r}"
    return Path(m.group(1))

with tempfile.TemporaryDirectory() as td:
    d = Path(td)
    grp = d / "group"
    pwd = d / "passwd"
    shd = d / "shadow"
    grp.write_text("wheel:x:1:alice\nusers:x:100:\n", encoding="utf-8")
    pwd.write_text("root:x:0:0::/root:/bin/sh\nalice:x:1000:100::/home/alice:/bin/bash\n", encoding="utf-8")
    shd.write_text("root:!:1::::::\n", encoding="utf-8")

    for name in ("kde", "gnome", "minimal"):
        cfg_path = extract_cfg(checks[name])
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert cfg["hasCustomSudo"] is False, (name, cfg)
        assert cfg["hasRootPassword"] is False, (name, cfg)
        r = subprocess.run([sys.executable, script, "--config", str(cfg_path),
                            "--group", str(grp), "--passwd", str(pwd), "--shadow", str(shd)],
                           capture_output=True, text=True)
        assert r.returncode == 0, (name, r.stdout, r.stderr)

    for name in ("noWheel", "lockedRootNoWheel"):
        cfg_path = extract_cfg(checks[name])
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert cfg["hasCustomSudo"] is False, (name, cfg)
        assert cfg["hasRootPassword"] is False, (name, cfg)
        r = subprocess.run([sys.executable, script, "--config", str(cfg_path),
                            "--group", str(grp), "--passwd", str(pwd), "--shadow", str(shd)],
                           capture_output=True, text=True)
        assert r.returncode != 0 and "alice" in r.stderr, (name, r.returncode, r.stderr)

    for name, expect_custom in (("withWheel", False), ("customSudo", True)):
        cfg_path = extract_cfg(checks[name])
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert cfg["hasCustomSudo"] is expect_custom, (name, cfg)
        r = subprocess.run([sys.executable, script, "--config", str(cfg_path),
                            "--group", str(grp), "--passwd", str(pwd), "--shadow", str(shd)],
                           capture_output=True, text=True)
        assert r.returncode == 0, (name, r.stdout, r.stderr)
PY
  case "$units" in
    *'What=/dev/mapper/root'*) echo 'initrd sysroot must not wait for the mapper of a root that may stay plaintext' >&2; exit 1 ;;
  esac
  case "$rootUnit" in
    *'JobRunningTimeoutSec=infinity'*) ;;
    *) echo 'initrd root device must not time out during first-boot conversion' >&2; exit 1 ;;
  esac
  case "$units" in
    *'JobRunningTimeoutSec=infinity'*) ;;
    *) echo 'initrd root mapper must not time out during first-boot conversion' >&2; exit 1 ;;
  esac
  case "$units" in
    *'modprobe apple_wdt'*) ;;
    *) echo 'initrd must take over the watchdog before conversion' >&2; exit 1 ;;
  esac
  printf '%s\n' "$units" > $out
''
