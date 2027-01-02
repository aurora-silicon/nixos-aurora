# Compressed swap for Macs with 8 GB of memory (matching aurora-platform#187).
#
# NixOS's zramSwap module writes /etc/systemd/zram-generator.conf directly, so
# aurora-platform's generic unit (which checks !/etc/systemd/zram-generator.conf)
# cannot be used as-is. Instead, when Aurora's default desktop zram settings
# remain untouched, install a ConditionMemory=<=9G unit that writes
# /run/systemd/zram-generator.conf (which zram-generator reads before /etc)
# before systemd-zram-setup@zram0.service starts.
{ config, lib, pkgs, options, ... }:
let
  zramCfg = config.zramSwap;
  defaultDesktopZram = config.aurora.desktop != "minimal"
    && config.swapDevices == [ ]
    && zramCfg.enable
    && zramCfg.swapDevices == 1
    && zramCfg.writebackDevice == null
    && options.zramSwap.memoryPercent.highestPrio >= (lib.mkDefault 100).priority
    && options.zramSwap.memoryMax.highestPrio >= (lib.mkDefault 0).priority;
  zram8gbConf = pkgs.writeText "zram-8gb.conf" ''
    [zram0]
    zram-size = ram * 1.5
    compression-algorithm = ${zramCfg.algorithm}
    swap-priority = ${toString zramCfg.priority}
  '';
in
{
  config = lib.mkIf defaultDesktopZram {
    systemd.services.aurora-zram-8gb = {
      description = "Size compressed swap for 8 GB of memory";
      documentation = [ "man:zram-generator.conf(5)" ];
      before = [ "systemd-zram-setup@zram0.service" ];
      restartIfChanged = false;
      unitConfig = {
        DefaultDependencies = false;
        # 8 GB Macs report 7.3 to 7.9 GiB. Larger ones keep the distribution's size.
        ConditionMemory = "<=9G";
        ConditionPathExists = "!/run/systemd/zram-generator.conf";
      };
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${pkgs.coreutils}/bin/install -Dm644 ${zram8gbConf} /run/systemd/zram-generator.conf";
      };
    };

    systemd.services."systemd-zram-setup@zram0" = {
      overrideStrategy = "asDropin";
      wants = [ "aurora-zram-8gb.service" ];
    };
  };
}
