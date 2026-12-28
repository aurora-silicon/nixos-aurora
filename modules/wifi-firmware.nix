{ config, lib, pkgs, ... }:
{
  # Keep the existing option name for compatibility.
  options.aurora.wifiFirmware.followMacOS = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = ''
      Update Wi-Fi and Bluetooth firmware from the Apple restore image
      (IPSW) matching the Mac's stub firmware version. The service stages
      changes on the EFI system partition for the next boot and checks
      driver initialization before accepting the update.
    '';
  };
  config = lib.mkIf config.aurora.wifiFirmware.followMacOS {
    environment.systemPackages = [ pkgs.aurora-wifi-firmware ];
    systemd.packages = [ pkgs.aurora-wifi-firmware ];
    systemd.services.aurora-wifi-firmware.wantedBy = [ "multi-user.target" ];
  };
}
