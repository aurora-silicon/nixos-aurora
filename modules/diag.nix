{ config, lib, pkgs, ... }:
let
  cfg = config.aurora.diag;
in {
  options.aurora.diag = {
    enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Install `aurora-diag` for hardware inspection and regression checks
        (sensors, clocks, hardware blocks, services, GPU APIs, plus `check`,
        `snapshot`, `diff`, and `report`), `aurora-help` to write a redacted
        support report, and `aurora-panic-log` to read the last panic recorded
        by iBoot.
      '';
    };
    package = lib.mkPackageOption pkgs "aurora-diag" { };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ cfg.package ];
  };
}
