{ config, lib, pkgs, ... }:
let
  cfg = config.services.aurora-memory-pager;
in {
  options.services.aurora-memory-pager = {
    enable = lib.mkEnableOption "zswap and on-demand encrypted swapfiles in place of desktop zram";
    package = lib.mkPackageOption pkgs "aurora-memory-pager" { };
  };

  config = lib.mkIf cfg.enable {
    assertions = [ {
      assertion = !config.zramSwap.enable;
      message = "Disable zramSwap when using services.aurora-memory-pager to avoid double compression.";
    } ];

    environment.systemPackages = [ cfg.package ];
    environment.etc."aurora/pager.conf".source = "${cfg.package}/etc/aurora/pager.conf";
    environment.etc."systemd/zram-generator.conf.d/90-aurora-pagerd.conf".source =
      "${cfg.package}/lib/systemd/zram-generator.conf.d/90-aurora-pagerd.conf";

    # Keep upstream sandboxing, conflicts and optional modprobe ordering.
    systemd.packages = [ cfg.package ];
    systemd.services.aurora-pagerd = {
      overrideStrategy = "asDropin";
      wantedBy = [ "multi-user.target" ];
      path = [ pkgs.cryptsetup pkgs.btrfs-progs ];
    };
  };
}
