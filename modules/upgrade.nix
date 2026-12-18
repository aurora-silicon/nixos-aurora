{ config, lib, pkgs, ... }:
let
  cfg = config.aurora.upgrade;
in {
  options.aurora.upgrade = {
    enable = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Install `aurora-upgrade`, `aurora-stub` and `apfuse`, the tools that
        upgrade an existing Aurora or Asahi boot stub in place from Linux,
        and enable `aurora-stub-finish.service`, which verifies the first
        Linux boot after an upgrade. Run `sudo aurora-upgrade --check` first;
        it changes nothing. The package ships the beta Stage 1 metadata keys
        and sets the update channel to `beta` unless `/etc/aurora/channel` is
        configured elsewhere.
      '';
    };
    package = lib.mkPackageOption pkgs "aurora-stub-tools" { };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ cfg.package ];
    systemd.packages = [ cfg.package ];
    systemd.services.aurora-stub-finish.wantedBy = [ "multi-user.target" ];
    environment.etc."aurora/channel".source = lib.mkDefault "${cfg.package}/etc/aurora/channel";
    # aurora-stub reads its Stage 1 signing keys and OpenSSL from FHS paths.
    systemd.tmpfiles.rules = [
      "L+ /usr/share/aurora-stub/keys/stage1-metadata - - - - ${cfg.package}/share/aurora-stub/keys/stage1-metadata"
      "L+ /usr/bin/openssl - - - - ${lib.getExe pkgs.openssl}"
    ];
  };
}
