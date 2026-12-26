{ config, lib, pkgs, ... }:
{
  options.aurora.wifiRegdom.enable = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = ''
      Use the geographic time zone selected at setup to fill an unset Wi-Fi
      country. UTC and unknown locations leave the world domain unchanged.
      Disable this if the selected time zone does not reflect your location.
    '';
  };

  config = lib.mkIf config.aurora.wifiRegdom.enable {
    services.udev.extraRules = ''
      ACTION=="add", SUBSYSTEM=="ieee80211", TAG+="systemd", ENV{SYSTEMD_WANTS}+="aurora-wifi-regdom.service"
    '';
    systemd.services.aurora-wifi-regdom = {
      description = "Set an unset Wi-Fi country from the selected location";
      wantedBy = [ "multi-user.target" ];
      after = [ "local-fs.target" ];
      before = [ "NetworkManager.service" "iwd.service" ];
      path = [ pkgs.iw pkgs.systemd ]
        ++ lib.optional config.networking.networkmanager.enable pkgs.networkmanager;
      serviceConfig = {
        Type = "oneshot";
        TimeoutStartSec = "15s";
        ExecStart = "${pkgs.python3}/bin/python3 ${./aurora-wifi-regdom}";
        SyslogLevel = "warning";
        LogLevelMax = "notice";
      };
    };
    systemd.timers.aurora-wifi-regdom = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnActiveSec = "1min";
        OnUnitInactiveSec = "1min";
        AccuracySec = "5s";
      };
    };
  };
}
