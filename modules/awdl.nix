{ config, lib, pkgs, ... }:
let
  cfg = config.aurora.awdl;
in {
  options.aurora.awdl = {
    enable = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Install the userspace tools for AirDrop over AWDL on Macs with
        Broadcom Wi-Fi (BCM4378, BCM4387, BCM4388; not the MacBook Neo's
        MediaTek radio). Enables the tools, the `airdrop-receiver` user unit,
        and the suspend/resume sleep hook, and keeps `awdl0` unmanaged by
        NetworkManager. It does not create `awdl0` or make the Mac
        discoverable automatically: run `sudo awdl-up`, then
        `pkexec omdrop-discoverable start 600` for a ten-minute window, and
        `systemctl --user start airdrop-receiver` to receive.
      '';
    };
    package = lib.mkPackageOption pkgs "omdrop-awdl" { };
    createAtBoot = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Create awdl0 at boot (awdl0.service), idle until a window opens.";
    };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [
      cfg.package
      # awdl-up, omdrop-discoverable and send-to-peer on PATH under their own names.
      (pkgs.runCommand "omdrop-awdl-bin" { } ''
        mkdir -p $out/bin
        for f in awdl-up omdrop-discoverable send-to-peer; do
          ln -s ${cfg.package}/libexec/omdrop/$f $out/bin/$f
        done
      '')
    ];
    # Units (awdl0.service, awdl-warmup.service, the user airdrop-receiver).
    systemd.packages = [ cfg.package ];
    # The system-sleep hook that removes awdl0 before suspend. systemd.packages
    # links units only: NixOS's systemd-sleep runs the hooks in
    # /etc/systemd/system-sleep (as modules/m5-platform.nix does for its own).
    environment.etc."systemd/system-sleep/omdrop-awdl".source =
      "${cfg.package}/lib/systemd/system-sleep/omdrop-awdl";
    systemd.services.awdl0.wantedBy = lib.mkIf cfg.createAtBoot [ "multi-user.target" ];
    networking.networkmanager.unmanaged = [ "interface-name:awdl0" ];
    security.polkit.enable = true;
  };
}
