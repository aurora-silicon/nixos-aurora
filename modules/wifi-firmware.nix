{ config, lib, pkgs, ... }:
{
  # macOS runs the Wi-Fi firmware its system volume ships, so a macOS update
  # brings new Wi-Fi firmware. This follows it: at every boot the installed
  # macOS's Wi-Fi firmware goes to the ESP when it differs, for the next boot.
  options.aurora.wifiFirmware.followMacOS = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = ''
      Keep the ESP's Broadcom Wi-Fi firmware synced with the installed macOS
      system volume at boot (`aurora-wifi-firmware`), with automatic rollback
      if `brcmfmac` fails to initialize. Macs without Broadcom Wi-Fi skip it.
    '';
  };
  config = lib.mkIf config.aurora.wifiFirmware.followMacOS {
    environment.systemPackages = [ pkgs.aurora-wifi-firmware ];
    systemd.packages = [ pkgs.aurora-wifi-firmware ];
    systemd.services.aurora-wifi-firmware.wantedBy = [ "multi-user.target" ];
  };
}
