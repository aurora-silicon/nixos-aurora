{ config, lib, pkgs, ... }:
let
  cfg = config.aurora.cec;
in {
  options.aurora.cec = {
    enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        HDMI-CEC TV power, input switch, and volume control on the built-in
        HDMI port (`apple-dcp` CEC adapters). Turns the TV on and selects this
        Mac at boot, resume, and hotplug, puts the TV in standby on sleep
        unless another device is the active source, grants the local seat
        `uaccess` on the built-in adapter, and installs the `aurora-cec` CLI.
        Macs without an HDMI port, kernels without `CONFIG_DRM_APPLE_CEC`, and
        USB CEC dongles are left untouched.
      '';
    };
    package = lib.mkPackageOption pkgs "aurora-cec" { };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ cfg.package ];
    services.udev.packages = [ cfg.package ];

    systemd.services."aurora-cec@" = {
      description = "HDMI-CEC: turn the TV on and select this Mac (%I)";
      documentation = [ "https://github.com/aurora-silicon/aurora-platform/blob/main/cec/README.md" ];
      bindsTo = [ "dev-%i.device" ];
      after = [ "dev-%i.device" ];
      serviceConfig = {
        Type = "simple";
        ExecStart = "${cfg.package}/bin/aurora-cec watch %I";
        Restart = "on-failure";
        RestartSec = 2;
        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectHome = true;
        ProtectSystem = "strict";
      };
    };

    systemd.services.aurora-cec-sleep = {
      description = "HDMI-CEC: TV standby on sleep, TV on after resume";
      documentation = [ "https://github.com/aurora-silicon/aurora-platform/blob/main/cec/README.md" ];
      before = [ "sleep.target" ];
      wantedBy = [ "sleep.target" ];
      unitConfig = {
        ConditionPathExistsGlob = "/dev/cec*";
        StopWhenUnneeded = true;
      };
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${cfg.package}/bin/aurora-cec suspend";
        ExecStop = "${config.systemd.package}/bin/systemctl --no-block restart aurora-cec@*.service";
        TimeoutStartSec = 2;
        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectHome = true;
        ProtectSystem = "strict";
      };
    };
  };
}
