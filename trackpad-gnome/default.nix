# The desktop profile owns the controls, independent of first-run setup.
{ config, lib, pkgs, ... }:
let
  click = pkgs.callPackage ./package.nix { };
in {
  config = lib.mkIf (config.aurora.desktop == "gnome") {
    security.polkit.enable = true;
    security.polkit.enablePkexecWrapper = lib.mkDefault true;
    environment.systemPackages = [ click ];
    services.udev.packages = [ click ];
    systemd.tmpfiles.rules = [ "d /var/lib/aurora-trackpad 0755 root root -" ];

    # Replay after local mounts, even if the pad bound in the initrd.
    systemd.packages = [ click ];
    systemd.services.aurora-trackpad-restore.wantedBy = [ "multi-user.target" ];

    nixpkgs.overlays = [
      (_: prev: {
        gnome-control-center = prev.gnome-control-center.overrideAttrs (old: {
          patches = (old.patches or [ ]) ++ [
            (pkgs.writeText "mouse-trackpad-click-settings.patch"
              (builtins.readFile ./0003-mouse-trackpad-click-settings.patch))
          ];
          postPatch = (old.postPatch or "") + ''
            substitute ${./cc-trackpad-click.h} panels/mouse/cc-trackpad-click.h \
              --replace-fail /usr/libexec/aurora-trackpad-click ${click}/libexec/aurora-trackpad-click \
              --replace-fail /usr/bin/pkexec /run/wrappers/bin/pkexec
          '';
        });
      })
    ];
  };
}
