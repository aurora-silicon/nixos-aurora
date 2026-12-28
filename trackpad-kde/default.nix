# The KDE profile owns the KCM and its policy, independent of the setup wizard.
{ config, lib, pkgs, ... }:
let
  # aurora-platform #127 provides the common validation, lock and replay format.
  shared = pkgs.fetchurl {
    url = "https://raw.githubusercontent.com/aurora-silicon/aurora-platform/4814bff71842679f32e72a0dbe576a9dc3a5e5aa/trackpad/aurora-trackpad-click";
    hash = "sha256-DTJDEYwUEYBvrFkwSoqTCG78urKs8kcsMO1rsbQ6jYU=";
  };
  python = pkgs.python3.withPackages (ps: [ ps.dbus-python ]);
  click = pkgs.runCommand "aurora-trackpad-click" { } ''
    install -Dm444 ${shared} "$out/libexec/trackpad.py"
    substitute ${./aurora-trackpad-click} "$out/libexec/aurora-trackpad-click" \
      --replace-fail /usr/bin/python3 ${pkgs.python3}/bin/python3
    chmod 0555 "$out/libexec/aurora-trackpad-click"
    PYTHONPATH="$out/libexec" ${python}/bin/python3 -B -m unittest discover -s ${./.}/tests
  '';
  helper = "${click}/libexec/aurora-trackpad-click";
  desktop = pkgs.writeShellScript "aurora-trackpad-desktop" ''
    exec ${python}/bin/python3 ${pkgs.replaceVars ./desktop.py {
      inherit helper;
      pkexec = "/run/wrappers/bin/pkexec";
    }} "$@"
  '';
  policy = pkgs.writeTextDir "share/polkit-1/actions/org.aurorasilicon.trackpad.policy"
    (builtins.replaceStrings [ "@helper@" ] [ "${helper}" ]
      (builtins.readFile ./org.aurorasilicon.trackpad.policy));
in {
  config = lib.mkIf (config.aurora.desktop == "kde") {
    security.polkit.enable = true;
    security.polkit.enablePkexecWrapper = lib.mkDefault true;
    environment.systemPackages = [ policy ];
    systemd.tmpfiles.rules = [ "d /var/lib/aurora-trackpad 0755 root root -" ];
    services.udev.packages = [
      (pkgs.writeTextDir "lib/udev/rules.d/65-aurora-trackpad-level.rules"
        (builtins.replaceStrings [ "@helper@" ] [ helper ]
          (builtins.readFile ./65-aurora-trackpad-level.rules)))
    ];
    # An initrd bind may precede the mount containing saved preferences.
    systemd.services.aurora-trackpad-restore = {
      description = "Restore built-in trackpad clicks after local mounts";
      wantedBy = [ "multi-user.target" ];
      after = [ "local-fs.target" "systemd-tmpfiles-setup.service" ];
      unitConfig.ConditionPathExists = [
        "|/var/lib/aurora-trackpad/level"
        "|/var/lib/aurora-trackpad/silent"
      ];
      serviceConfig = {
        Type = "oneshot";
        ExecCondition = helper;
        ExecStart = "${helper} --restore";
      };
    };

    nixpkgs.overlays = [
      (_: prev: {
        kdePackages = prev.kdePackages.overrideScope (_: kde: {
          kwin = kde.kwin.overrideAttrs (old: {
            patches = (old.patches or [ ]) ++ [ ./kwin-info.patch ];
          });
          plasma-desktop = kde.plasma-desktop.overrideAttrs (old: {
            patches = (old.patches or [ ]) ++ [
              ./plasma-desktop.patch
              ../patches/plasma-desktop/0003-lockscreen-keep-alt-letters.patch
            ];
            postPatch = (old.postPatch or "") + ''
              cp ${pkgs.replaceVars ./forceclick.h { inherit desktop; }} kcms/touchpad/forceclick.h
              cp ${./ForceTouch.qml} kcms/touchpad/ui/ForceTouch.qml
            '';
          });
        });
      })
    ];
  };
}
